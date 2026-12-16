"""Upgrades of deployed storage stacks, replayed in a real Pulumi engine (`test.pulumi_engine`).

Each test deploys what a program registers, then applies the next configuration and checks
which data-bearing resources (containers, tables, queues, shares, file service properties,
SFTP users, role assignments) the engine keeps, renames, replaces, creates or deletes. A
resource is the same Azure resource when its recorded inputs are the same (account and child
name, role scope and principal, ...), and the engine kept it when its id did not change.

Skipped without the `pulumi` and `uv` executables.
"""

import dataclasses
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from uuid import UUID

import pulumi
import pytest

from orbitcloud_graviton.pulumi_mocks import set_mocks

set_mocks()

from orbitcloud_graviton.app_workload import app_workload_base  # noqa: E402
from orbitcloud_graviton.az_storage import (  # noqa: E402
    StorageAccountConfig,
    create_storage_accounts,
)
from orbitcloud_graviton.pulumi_lib import AzureStack  # noqa: E402
from test import pulumi_engine  # noqa: E402
from test.pulumi_engine import LocalEngine  # noqa: E402
from test.resource_recorder import (  # noqa: E402
    ENVIRONMENT_REF,
    Recording,
    base_deployment,
    record,
    record_deploy,
)

pytestmark = pytest.mark.skipif(
    not pulumi_engine.available(), reason="needs the pulumi and uv executables"
)

COMPONENT = "Graviton:az_storage:StorageAccount"


@pytest.fixture(autouse=True)
def _restore_default_mocks() -> Iterator[None]:
    yield
    set_mocks()


@pytest.fixture
def engine(tmp_path: Path) -> LocalEngine:
    return LocalEngine(tmp_path / "engine")


def _stack() -> AzureStack:
    return AzureStack(
        subscription_id=UUID("00000000-0000-0000-0000-000000000000"),
        tenant_id=UUID("00000000-0000-0000-0000-000000000000"),
        location="northeurope",
        workload_name="workload",
        env="test",
    )


def _account(name: str, legacy_names: bool | None, suffix: str = "") -> dict[str, Any]:
    """An account with one child of each kind: `data{suffix}`, `Events{suffix}`, ..."""
    account: dict[str, Any] = {
        "name": name,
        "sku": "Standard_LRS",
        "storage_containers": [f"data{suffix}"],
        "storage_tables": [f"Events{suffix}"],
        "storage_queues": [f"tasks{suffix}"],
        "file_shares": [{"name": f"share{suffix}"}],
        "sftp_users": [
            {
                "username": "bob",
                "containers": [{"container_name": f"data{suffix}", "permissions": ["r"]}],
            }
        ],
    }
    if legacy_names is not None:
        account["legacy_names"] = legacy_names
    return account


def _accounts(*accounts: dict[str, Any]) -> Recording:
    """What `create_storage_accounts` registers for `accounts` under a parent component."""

    def program() -> None:
        parent = pulumi.ComponentResource("test:index:Parent", "parent")
        create_storage_accounts(
            stack=_stack(),
            configs=[StorageAccountConfig.model_validate(account) for account in accounts],
            opts=pulumi.ResourceOptions(parent=parent),
        )

    return record(program)


def _before_245(recording: Recording) -> Recording:
    """`recording` as a release before #245 registered it: one account, its component named
    `st-{workload}` and without aliases."""
    renamed: dict[str, str] = {}
    registrations = []
    for registration in recording.registrations:
        if registration.type == COMPONENT:
            urn = f"{registration.urn.rsplit('::', 1)[0]}::st-workload"
            renamed[registration.urn] = urn
            registration = dataclasses.replace(
                registration, name="st-workload", urn=urn, aliases=(), alias_urns=()
            )
        registrations.append(registration)
    return Recording(
        registrations=[
            dataclasses.replace(r, parent=renamed.get(r.parent, r.parent)) for r in registrations
        ]
    )


def _deployed(engine: LocalEngine, recording: Recording) -> dict[tuple[str, str], str]:
    update = engine.up(recording)
    assert update.ok, update.output
    return engine.leaf_ids()


def _kept(before: dict[tuple[str, str], str], after: dict[tuple[str, str], str]) -> bool:
    """Every resource of `before` is still there, with the same id."""
    return all(after.get(key) == leaf_id for key, leaf_id in before.items())


class TestHandOverLegacyNames:
    """Moving `legacy_names: true` from alpha to beta, which share their child names."""

    def test_in_one_update_the_accounts_swap_resources(self, engine: LocalEngine) -> None:
        """Beta's legacy names are alpha's names in the state, and alpha's scoped names are
        new, so the engine moves alpha's resources to beta (a replace, with the account name
        changing) and deletes beta's. The README says never to do this in one update."""
        _deployed(engine, _accounts(_account("alpha", True), _account("beta", False)))

        preview = engine.preview(_accounts(_account("alpha", False), _account("beta", True)))

        assert preview.ok, preview.output
        assert (preview.count("create"), preview.count("delete"), preview.count("replace")) == (
            6,
            6,
            6,
        )

    def test_in_two_updates_every_resource_is_renamed(self, engine: LocalEngine) -> None:
        """First both accounts to false, then beta to true: only renames through aliases."""
        before = _deployed(engine, _accounts(_account("alpha", True), _account("beta", False)))

        for alpha, beta in ((False, False), (False, True)):
            update = engine.up(_accounts(_account("alpha", alpha), _account("beta", beta)))
            assert update.ok, update.output
            assert update.changed() == {}
            assert engine.leaf_ids() == before


def test_stack_from_before_245_adds_an_account_named_like_the_workload(
    engine: LocalEngine,
) -> None:
    """Before #245 alpha's component was `st-workload`, the name the new account `workload`
    has itself. Alpha's resources keep their ids; only the new account's are created."""
    before = _deployed(engine, _before_245(_accounts(_account("alpha", None))))

    update = engine.up(_accounts(_account("alpha", True), _account("workload", False, "2")))

    assert update.ok, update.output
    assert set(update.changed().values()) == {"create"}
    assert len(update.changed()) == len(before)
    assert _kept(before, engine.leaf_ids())


def _app_workload(apps: list[str]) -> dict[str, Any]:
    return {
        "storage_accounts": [
            {
                "name": "app",
                "sku": "Standard_LRS",
                "app_permissions": {
                    "blobs": {"contributor": True},
                    "queues": {"contributor": True},
                    "tables": {"contributor": True},
                },
            }
        ],
        "apps": [
            {
                "name": name,
                "environment_output_ref": ENVIRONMENT_REF,
                "workload_profile_name": "Consumption",
                "containers": [{"name": name, "image": "nginx"}],
            }
            for name in apps
        ],
    }


def test_adding_an_app_keeps_the_role_assignments_of_the_others(
    engine: LocalEngine, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Account `app` with app `app-api`, then app `api` added: the new app's assignments
    must not claim those of `app-api`."""

    def deploy(apps: list[str]) -> Recording:
        # A fresh stack each time: the cached one holds the last run's resource group.
        with base_deployment(monkeypatch, tmp_path):
            return record_deploy(app_workload_base.deploy, _app_workload(apps), monkeypatch)

    before = _deployed(engine, deploy(["app-api"]))

    update = engine.up(deploy(["app-api", "api"]))

    assert update.ok, update.output
    assert set(update.changed().values()) == {"create"}
    assert len(update.changed()) == 3
    assert _kept(before, engine.leaf_ids())
