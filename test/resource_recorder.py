"""Record what a Pulumi program registers, under mocks, to compare resource names and aliases.

`pulumi.runtime.mocks.MockMonitor` builds URNs from the parent's last type only and keeps the
last of two registrations with the same URN. The recorder keeps every registration and
rebuilds the URN the engine would compute (the parent's full type chain), so tests can check
that URNs are unique and which existing URNs an alias would claim.
"""

import json
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pulumi
import pytest
from pulumi.runtime import mocks, rpc

from orbitcloud_graviton.az_lib import types as az_lib_types
from orbitcloud_graviton.pulumi_lib import azure_base
from orbitcloud_graviton.pulumi_mocks import set_mocks

ROOT_STACK_TYPE = "pulumi:pulumi:Stack"
APP_TYPES = ("azure-native:app:ContainerApp", "azure-native:app:Job")

MOCK_ENDPOINTS = {
    "blob": "https://mock.blob.core.windows.net/",
    "file": "https://mock.file.core.windows.net/",
    "queue": "https://mock.queue.core.windows.net/",
    "table": "https://mock.table.core.windows.net/",
}

ENVIRONMENT_REF = "stack://appzone/test/containerapp_env"
"""A stack reference the mocks resolve to `ENVIRONMENT_OUTPUT`."""
ENVIRONMENT_OUTPUT = {
    "id": (
        "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-cae"
        "/providers/Microsoft.App/managedEnvironments/cae-mock"
    ),
    "name": "cae-mock",
    "static_ip": "10.0.0.4",
    "custom_domain_verification_id": "mock-verification-id",
}


class RecorderMocks(pulumi.runtime.Mocks):
    """Mocks returning the outputs the storage, app and environment components read."""

    def new_resource(self, args: pulumi.runtime.MockResourceArgs) -> tuple[str, dict]:
        state = dict(args.inputs)
        if args.typ == "azure-native:storage:StorageAccount":
            state["primaryEndpoints"] = {**MOCK_ENDPOINTS, "microsoftEndpoints": MOCK_ENDPOINTS}
        elif args.typ in APP_TYPES:
            state["identity"] = {"principalId": f"{args.name}-principal", "type": "SystemAssigned"}
        elif args.typ == "azure-native:app:ManagedEnvironment":
            state.setdefault(
                "customDomainConfiguration",
                {"customDomainVerificationId": "mock-verification-id", "dnsSuffix": None},
            )
        elif args.typ == "pulumi:pulumi:StackReference":
            state = {
                "name": args.name,
                "outputs": {"containerapp_env": ENVIRONMENT_OUTPUT},
                "secretOutputNames": [],
            }
        return f"{args.name}_id", state

    def call(self, args: pulumi.runtime.MockCallArgs) -> dict[Any, Any]:
        if args.token == "azure-native:storage:listStorageAccountKeys":
            return {"keys": [{"keyName": "key1", "value": "mock-key", "permissions": "Full"}]}
        return {}


@dataclass(frozen=True)
class Registration:
    """One `RegisterResource` call. URNs leave out the `urn:pulumi:{stack}::{project}::` part."""

    type: str
    name: str
    urn: str
    parent: str
    aliases: tuple[str, ...]
    """Names of the alias specs that carry a name (azure-native's type aliases carry none)."""
    alias_urns: tuple[str, ...]
    secrets: tuple[str, ...] | None = None
    """`configuration.secrets[].name` of a ContainerApp or Job."""
    secret_refs: tuple[str, ...] | None = None
    """`secretRef` of every container env var of a ContainerApp or Job."""

    def snapshot(self) -> dict[str, Any]:
        entry: dict[str, Any] = {"urn": self.urn, "parent": self.parent}
        if self.aliases:
            entry["aliases"] = sorted(self.aliases)
        if self.secrets is not None:
            entry["secrets"] = sorted(self.secrets)
        if self.secret_refs is not None:
            entry["secret_refs"] = sorted(self.secret_refs)
        return entry


@dataclass
class Recording:
    registrations: list[Registration] = field(default_factory=list)
    exports: list[str] = field(default_factory=list)

    def of_type(self, type_: str) -> list[Registration]:
        return [r for r in self.registrations if r.type == type_]

    def named(self, name: str) -> Registration:
        (match,) = [r for r in self.registrations if r.name == name]
        return match

    def duplicate_urns(self) -> list[str]:
        counts = Counter(r.urn for r in self.registrations)
        return sorted(urn for urn, count in counts.items() if count > 1)

    def aliases_claiming_registered_urns(self) -> list[tuple[str, str]]:
        """(resource URN, alias URN) pairs whose alias is another registration's own URN.

        The engine fails the preview ("Duplicate resource alias") when that URN is in the
        state, so a correct program never declares such an alias.
        """
        own = {r.urn for r in self.registrations}
        return sorted(
            (r.urn, alias)
            for r in self.registrations
            for alias in r.alias_urns
            if alias in own and alias != r.urn
        )

    def snapshot(self) -> dict[str, Any]:
        return {
            "resources": sorted(
                (r.snapshot() for r in self.registrations), key=lambda e: (e["urn"], e["parent"])
            ),
            "exports": sorted(self.exports),
        }


def _short(urn: str) -> str:
    return urn.split("::", 2)[2] if urn.startswith("urn:pulumi:") else urn


def _type_of(urn: str) -> str:
    return _short(urn).split("::")[0].split("$")[-1]


class RecordingMonitor(mocks.MockMonitor):
    def __init__(self, mocks_: pulumi.runtime.Mocks, recording: Recording) -> None:
        super().__init__(mocks_)
        self.recording = recording
        self._chains: dict[str, str] = {}

    def _chain(self, parent: str, type_: str) -> str:
        if not parent or _type_of(parent) == ROOT_STACK_TYPE:
            return type_
        return f"{self._parent_chain(parent)}${type_}"

    def _parent_chain(self, parent: str) -> str:
        return self._chains.get(parent, _short(parent).split("::")[0])

    def _real_urn(self, mock_urn: str) -> str:
        """The URN the engine would give a resource that the mock registered as `mock_urn`."""
        if not mock_urn or _type_of(mock_urn) == ROOT_STACK_TYPE:
            return _short(mock_urn)
        return f"{self._parent_chain(mock_urn)}::{_short(mock_urn).split('::', 1)[1]}"

    def RegisterResource(self, request):  # noqa: N802 - gRPC method name
        response = super().RegisterResource(request)
        if request.type == ROOT_STACK_TYPE:
            return response

        chain = self._chain(request.parent, request.type)
        self._chains[response.urn] = chain

        aliases: list[str] = []
        alias_urns: list[str] = []
        for alias in request.aliases:
            if not alias.HasField("spec") or not alias.spec.name:
                continue
            spec = alias.spec
            alias_parent = "" if spec.noParent else (spec.parentUrn or request.parent)
            aliases.append(spec.name)
            alias_urns.append(
                f"{self._chain(alias_parent, spec.type or request.type)}::{spec.name}"
            )

        secrets = secret_refs = None
        if request.type in APP_TYPES:
            inputs = rpc.deserialize_properties(request.object)
            configuration = inputs.get("configuration") or {}
            secrets = tuple(s["name"] for s in configuration.get("secrets") or [])
            containers = (inputs.get("template") or {}).get("containers") or []
            secret_refs = tuple(
                env["secretRef"]
                for container in containers
                for env in container.get("env") or []
                if env.get("secretRef")
            )

        self.recording.registrations.append(
            Registration(
                type=request.type,
                name=request.name,
                urn=f"{chain}::{request.name}",
                parent=self._real_urn(request.parent),
                aliases=tuple(aliases),
                alias_urns=tuple(alias_urns),
                secrets=secrets,
                secret_refs=secret_refs,
            )
        )
        return response


@contextmanager
def recording_mocks(
    mocks_: pulumi.runtime.Mocks | None = None,
) -> Iterator[Recording]:
    """Install mocks that record registrations and export keys while the block runs."""
    recording = Recording()
    mocks_ = mocks_ or RecorderMocks()
    pulumi.runtime.set_mocks(
        mocks_,
        project="mock-project",
        stack="stack",
        preview=False,
        organization="mock-org",
        monitor=RecordingMonitor(mocks_, recording),
    )

    def _export(name: str, value: Any) -> None:  # noqa: ARG001 - pulumi.export's signature
        recording.exports.append(name)

    with patch("pulumi.export", side_effect=_export):
        yield recording


def record(program: Callable[[], Any], mocks_: pulumi.runtime.Mocks | None = None) -> Recording:
    """Run `program` under recording mocks and wait for every registration."""
    with recording_mocks(mocks_) as recording:
        pulumi.runtime.test(program)()
    return recording


STACK_CONFIG = {
    "azure-native:subscriptionId": "00000000-0000-0000-0000-000000000000",
    "azure-native:tenantId": "00000000-0000-0000-0000-000000000000",
    "azure-native:location": "northeurope",
    "azuread:tenantId": "00000000-0000-0000-0000-000000000000",
    "mock-project:env": "test",
    "mock-project:workload_name": "workload",
}


def clear_stack_caches() -> None:
    azure_base.get_azure_stack.cache_clear()
    azure_base.get_entra_stack.cache_clear()
    az_lib_types.known_stacks.clear()


@contextmanager
def base_deployment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    """Isolate a base's `deploy()`: fresh stack caches, a scratch working directory (it writes
    `.stack_schema.json`) and a role lookup that does not call Azure. Restores the default
    mocks afterwards."""
    monkeypatch.chdir(tmp_path)
    clear_stack_caches()
    with patch("orbitcloud_graviton.az_iam.assignment.get_role_id_by_name", return_value="role-id"):
        yield
    clear_stack_caches()
    set_mocks()


def record_deploy(
    deploy: Callable[[], Any], config: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> Recording:
    """Run a base's `deploy()` with `config` (project settings) as its stack config."""
    settings = {f"mock-project:{key}": json.dumps(value) for key, value in config.items()}
    monkeypatch.setenv("PULUMI_CONFIG", json.dumps({**STACK_CONFIG, **settings}))
    return record(deploy)
