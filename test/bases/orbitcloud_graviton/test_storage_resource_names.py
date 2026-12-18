"""Single-account storage stacks keep every resource name, parent, input, secret and output.

The snapshot `storage_resource_names.json` was recorded with the code before storage child
resources were named per account. Each case registers a single storage account (or managed
storage) the way a stack deployed back then does, and must register the same resources under
the same parents, with the same inputs (Azure names, account and resource group, role scope
and principal, app secrets and their values, secret markings), the same replace and delete
options, the same component aliases and the same stack outputs.

A child may gain one alias: the name the same resource gets once its account uses scoped
names (`stctr-alpha.data-...` for container `data` of account `alpha`). Such a name occurs
nowhere in the snapshot, so it cannot match a resource of a stack deployed before, and the
engine ignores an alias that matches nothing.

Set `STORAGE_NAMES_SNAPSHOT=write` to record the snapshot again. Only do that on a commit
whose names are the ones deployed stacks have.
"""

import json
import os
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from uuid import UUID

import pulumi
import pytest

from orbitcloud_graviton.pulumi_mocks import set_mocks

set_mocks()

from orbitcloud_graviton.app_workload import app_workload_base  # noqa: E402
from orbitcloud_graviton.app_zone import app_zone_base  # noqa: E402
from orbitcloud_graviton.az_app.containerapp_env import (  # noqa: E402
    ContainerAppEnv,
    ContainerAppEnvConfig,
    ManagedStorage,
    ManagedStorageFileShare,
)
from orbitcloud_graviton.az_storage import (  # noqa: E402
    StorageAccount,
    StorageAccountConfig,
    create_storage_accounts,
)
from orbitcloud_graviton.datazone import datazone_base  # noqa: E402
from orbitcloud_graviton.pulumi_lib import AzureStack  # noqa: E402
from test.resource_recorder import (  # noqa: E402
    ENVIRONMENT_REF,
    Recording,
    base_deployment,
    record,
    record_deploy,
)

SNAPSHOT = Path(__file__).with_name("storage_resource_names.json")
WRITE_SNAPSHOT = os.environ.get("STORAGE_NAMES_SNAPSHOT") == "write"

CHILDREN: dict[str, Any] = {
    "storage_containers": ["data", "logs"],
    "storage_tables": ["events"],
    "storage_queues": ["tasks"],
    "file_shares": [{"name": "share"}, {"name": "backup"}],
    "sftp_users": [
        {
            "username": "bob",
            "containers": [
                {"container_name": "data", "permissions": ["r", "l"]},
                {"container_name": "logs", "permissions": ["r"]},
            ],
        }
    ],
}
ALL_PERMISSIONS = {
    "blobs": {"contributor": True},
    "queues": {"contributor": True},
    "tables": {"contributor": True},
}


def _stack() -> AzureStack:
    return AzureStack(
        subscription_id=UUID("00000000-0000-0000-0000-000000000000"),
        tenant_id=UUID("00000000-0000-0000-0000-000000000000"),
        location="northeurope",
        workload_name="workload",
        env="test",
    )


def _account(**overrides: Any) -> StorageAccountConfig:
    return StorageAccountConfig.model_validate({**CHILDREN, **overrides})


def _under_parent(create: Callable[[AzureStack, pulumi.ResourceOptions], Any]) -> Callable:
    def program() -> None:
        parent = pulumi.ComponentResource("test:index:Parent", "parent")
        create(_stack(), pulumi.ResourceOptions(parent=parent))

    return program


def _storage_account(config: StorageAccountConfig) -> Callable:
    return _under_parent(lambda stack, opts: StorageAccount(stack=stack, config=config, opts=opts))


def _create_storage_accounts(config: StorageAccountConfig) -> Callable:
    return _under_parent(
        lambda stack, opts: create_storage_accounts(stack=stack, configs=[config], opts=opts)
    )


def _container_app_env() -> None:
    ContainerAppEnv(
        stack=_stack(),
        config=ContainerAppEnvConfig(
            storage=[
                ManagedStorage(
                    name="data",
                    file_shares=[
                        ManagedStorageFileShare(name="s1"),
                        ManagedStorageFileShare(name="s2", access_mode="ReadOnly"),
                    ],
                )
            ]
        ),
    )


def _app(name: str, **extra: Any) -> dict[str, Any]:
    return {
        "name": name,
        "environment_output_ref": ENVIRONMENT_REF,
        "workload_profile_name": "Consumption",
        "containers": [{"name": name, "image": "nginx", **extra}],
    }


def _app_zone_config(account: dict[str, Any]) -> dict[str, Any]:
    return {
        "storage_accounts": [{**CHILDREN, **account}],
        "containerapp_env": {
            "storage": [{"name": "data", "file_shares": [{"name": "s1"}, {"name": "s2"}]}]
        },
    }


def _app_workload_config(account: dict[str, Any]) -> dict[str, Any]:
    return {
        "storage_accounts": [
            {
                "sku": "Standard_LRS",
                "storage_containers": ["data"],
                "app_permissions": ALL_PERMISSIONS,
                **account,
            }
        ],
        "apps": [
            _app("api", env_secrets={"BLOB_URL": "blob-endpoint", "QUEUE_URL": "queue-endpoint"})
        ],
        "jobs": [
            {
                **_app("worker", env_secrets={"TABLES_URL": "tables-endpoint"}),
                "trigger": {"trigger_type": "Manual", "replica_timeout_seconds": 60},
            }
        ],
    }


def _extended_account(name: str | None, smb_secure_defaults: bool) -> dict[str, Any]:
    """An account with every child kind, SFTP, an explicit export prefix and a Standard SKU."""
    return {
        **CHILDREN,
        "name": name,
        "smb_secure_defaults": smb_secure_defaults,
        "sku": "Standard_LRS",
        "exports_prefix": "archive",
        "sftp_enabled": True,
        "hierarchical_namespace": True,
    }


def _extended_base_config(base: str, account: dict[str, Any]) -> dict[str, Any]:
    """`account` under a base, with a stack export prefix, and apps, a job and an app's own
    role assignment for app_workload."""
    config: dict[str, Any] = {"storage_accounts": [account], "exports_prefix": "rootprefix"}
    if base == "app_zone":
        config["containerapp_env"] = {
            "storage": [
                {
                    "name": "long_data",
                    "file_shares": [
                        {"name": "share"},
                        {"name": "backup", "access_mode": "ReadOnly"},
                    ],
                }
            ]
        }
    if base == "app_workload":
        config["storage_accounts"] = [{**account, "app_permissions": ALL_PERMISSIONS}]
        config["apps"] = [
            {
                **_app("api", env_secrets={"BLOB": "blob-endpoint"}),
                "azure_permissions": [
                    {
                        "name_prefix": "external",
                        "role": "Reader",
                        "scope": "/subscriptions/00000000-0000-0000-0000-000000000000",
                    }
                ],
            },
            _app("frontend"),
        ]
        config["jobs"] = [
            {
                **_app("worker", env_secrets={"QUEUE": "queue-endpoint"}),
                "trigger": {"trigger_type": "Manual", "replica_timeout_seconds": 60},
            }
        ]
    return config


DEPLOYS: dict[str, Callable[[], None]] = {
    "app_zone": app_zone_base.deploy,
    "datazone": datazone_base.deploy,
    "app_workload": app_workload_base.deploy,
}


def _extended_cases() -> dict[str, Callable | tuple[Callable, dict[str, Any]]]:
    cases: dict[str, Callable | tuple[Callable, dict[str, Any]]] = {}
    for name in (None, "alpha"):
        named = "named" if name else "unnamed"
        for secure in (True, False):
            account = _extended_account(name, secure)
            suffix = f"{named}-smb-{'on' if secure else 'off'}"
            config = StorageAccountConfig.model_validate(account)
            cases[f"extended-storage_account-{suffix}"] = _storage_account(config)
            cases[f"extended-create_storage_accounts-{suffix}"] = _create_storage_accounts(config)
        for base, deploy in DEPLOYS.items():
            cases[f"extended-{base}-{named}"] = (
                deploy,
                _extended_base_config(base, _extended_account(name, True)),
            )
    return cases


def _app_workload_two_apps() -> dict[str, Any]:
    """Apps `api` and `app-api`: with account `app`, the role assignments of `api` scoped by
    the account would get the names `app-api` has."""
    config = _app_workload_config({"name": "app"})
    config["apps"].append(_app("app-api"))
    return config


# Each case: a program to run, or (a base's deploy function, its stack config).
CASES: dict[str, Callable | tuple[Callable, dict[str, Any]]] = {
    "storage_account-unnamed-premium": _storage_account(_account()),
    "storage_account-named-standard": _storage_account(_account(name="alpha", sku="Standard_LRS")),
    "storage_account-named-no-smb-defaults": _storage_account(
        _account(name="alpha", smb_secure_defaults=False)
    ),
    "create_storage_accounts-unnamed-standard": _create_storage_accounts(
        _account(sku="Standard_LRS")
    ),
    "create_storage_accounts-named-premium": _create_storage_accounts(_account(name="alpha")),
    "container_app_env-one-storage-two-shares": _container_app_env,
    "app_zone-unnamed": (app_zone_base.deploy, _app_zone_config({})),
    "app_zone-named": (app_zone_base.deploy, _app_zone_config({"name": "alpha"})),
    "datazone-unnamed": (datazone_base.deploy, {"storage_accounts": [CHILDREN]}),
    "datazone-named": (datazone_base.deploy, {"storage_accounts": [{**CHILDREN, "name": "alpha"}]}),
    "app_workload-unnamed": (app_workload_base.deploy, _app_workload_config({})),
    "app_workload-named": (app_workload_base.deploy, _app_workload_config({"name": "alpha"})),
    "app_workload-account-app-apps-api-and-app-api": (
        app_workload_base.deploy,
        _app_workload_two_apps(),
    ),
    **_extended_cases(),
}


@pytest.fixture(autouse=True)
def _isolated_runtime(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    with base_deployment(monkeypatch, tmp_path):
        yield


def _run(case: str, monkeypatch: pytest.MonkeyPatch) -> Recording:
    program = CASES[case]
    if isinstance(program, tuple):
        deploy, config = program
        return record_deploy(deploy, config, monkeypatch)
    return record(program)


def _account_names(case: dict[str, Any]) -> set[str]:
    """The Azure names of the case's storage accounts, which scoped names are built from."""
    return {
        resource["inputs"]["accountName"]
        for resource in case["resources"]
        if resource["urn"].split("::")[0].endswith("$azure-native:storage:StorageAccount")
        and resource.get("inputs", {}).get("accountName")
    }


def _scoped_variant(alias: str, name: str, accounts: set[str]) -> bool:
    """Whether `alias` is the name `name` gets when its account uses scoped names: the
    account name and a dot inserted (`stctr-alpha.data-...`, `iam-alpha.app-api-...`)."""
    return alias != name and any(
        alias.replace(f"{account}.", "", 1) == name for account in accounts
    )


def _names_in(snapshot: dict[str, Any]) -> set[str]:
    names: set[str] = set()
    for case in snapshot.values():
        for resource in case["resources"]:
            names.add(resource["urn"].rsplit("::", 1)[1])
            names.update(resource.get("aliases", []))
    return names


@pytest.fixture(scope="module")
def recorded() -> Iterator[dict[str, dict[str, Any]]]:
    results: dict[str, dict[str, Any]] = {}
    yield results
    if WRITE_SNAPSHOT and len(results) == len(CASES):
        SNAPSHOT.write_text(json.dumps(results, indent=2, sort_keys=True) + "\n")


@pytest.mark.parametrize("case", list(CASES))
def test_single_account_registrations_match_snapshot(
    case: str, monkeypatch: pytest.MonkeyPatch, recorded: dict[str, dict[str, Any]]
) -> None:
    recording = _run(case, monkeypatch)
    assert recording.duplicate_urns() == []
    assert recording.aliases_claiming_registered_urns() == []

    actual = recording.snapshot()
    recorded[case] = actual
    if WRITE_SNAPSHOT:
        return

    snapshot = json.loads(SNAPSHOT.read_text())
    expected = snapshot[case]
    assert actual["exports"] == expected["exports"]
    assert actual["export_values"] == expected["export_values"]

    actual_resources = {r["urn"]: r for r in actual["resources"]}
    expected_resources = {r["urn"]: r for r in expected["resources"]}
    assert sorted(actual_resources) == sorted(expected_resources)

    known_names = _names_in(snapshot)
    accounts = _account_names(expected)
    for urn, want in expected_resources.items():
        got = actual_resources[urn]
        assert got["parent"] == want["parent"], urn
        assert got.get("secrets") == want.get("secrets"), urn
        assert got.get("secret_refs") == want.get("secret_refs"), urn
        assert got.get("inputs") == want.get("inputs"), urn
        assert got.get("options") == want.get("options"), urn

        name = urn.rsplit("::", 1)[1]
        got_aliases, want_aliases = set(got.get("aliases", [])), set(want.get("aliases", []))
        assert want_aliases <= got_aliases, urn
        added = got_aliases - want_aliases
        assert len(added) <= 1, (urn, added)
        for alias in added:
            assert _scoped_variant(alias, name, accounts), (urn, alias)
            assert alias not in known_names, (urn, alias)
