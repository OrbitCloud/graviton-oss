"""An app workload with several storage accounts next to an app and a job."""

from collections.abc import Iterator
from pathlib import Path

import pytest

from orbitcloud_graviton.pulumi_mocks import set_mocks

set_mocks()

from orbitcloud_graviton.app_workload import app_workload_base  # noqa: E402
from test.resource_recorder import (  # noqa: E402
    ENVIRONMENT_REF,
    Recording,
    base_deployment,
    record_deploy,
)

CONFIG = {
    "storage_accounts": [
        {
            "name": "alpha",
            "legacy_names": True,
            "sku": "Standard_LRS",
            "app_permissions": {"blobs": {"contributor": True}, "tables": {"contributor": True}},
        },
        {
            "name": "beta",
            "legacy_names": False,
            "sku": "Standard_LRS",
            "app_permissions": {"blobs": {"contributor": True}, "queues": {"contributor": True}},
        },
    ],
    "apps": [
        {
            "name": "api",
            "environment_output_ref": ENVIRONMENT_REF,
            "workload_profile_name": "Consumption",
            "containers": [
                {
                    "name": "api",
                    "image": "nginx",
                    "env_secrets": {"BLOB": "blob-endpoint", "BETA_BLOB": "beta-blob-endpoint"},
                }
            ],
        }
    ],
    "jobs": [
        {
            "name": "worker",
            "environment_output_ref": ENVIRONMENT_REF,
            "workload_profile_name": "Consumption",
            "containers": [{"name": "worker", "image": "nginx"}],
            "trigger": {"trigger_type": "Manual", "replica_timeout_seconds": 60},
        }
    ],
}

SECRETS = (
    "beta-blob-endpoint",
    "beta-file-endpoint",
    "beta-queue-endpoint",
    "beta-tables-endpoint",
    "blob-endpoint",
    "file-endpoint",
    "queue-endpoint",
    "tables-endpoint",
)


def _assignment(app: str, role: str, prefix: str | None = None) -> str:
    return f"iam-{prefix + '-' if prefix else ''}app-{app}-test-neu-01-{role}-test-neu-01"


@pytest.fixture(scope="module")
def recording(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Recording]:
    with pytest.MonkeyPatch.context() as monkeypatch:
        tmp_path: Path = tmp_path_factory.mktemp("app_workload")
        with base_deployment(monkeypatch, tmp_path):
            yield record_deploy(app_workload_base.deploy, CONFIG, monkeypatch)


def test_urns_are_unique(recording: Recording) -> None:
    assert recording.duplicate_urns() == []
    assert recording.aliases_claiming_registered_urns() == []


@pytest.mark.parametrize("app", ["azure-native:app:ContainerApp", "azure-native:app:Job"])
def test_apps_get_both_accounts_endpoint_secrets(recording: Recording, app: str) -> None:
    (registration,) = recording.of_type(app)
    assert tuple(sorted(registration.secrets or ())) == SECRETS


@pytest.mark.parametrize("app", ["api", "worker"])
def test_role_assignments_per_account(recording: Recording, app: str) -> None:
    """The legacy account keeps its names (and aliases its scoped ones); the scoped account's
    assignments are prefixed and alias the unprefixed name unless the legacy account has it."""
    assignments = {
        r.name: r.aliases
        for r in recording.of_type("azure-native:authorization:RoleAssignment")
        if f"app-{app}-" in r.name
    }
    blob, table, queue = (
        "storage-blob-data-contributor",
        "storage-table-data-contributor",
        "storage-queue-data-contributor",
    )
    assert assignments == {
        _assignment(app, blob): (_assignment(app, blob, "alpha"),),
        _assignment(app, table): (_assignment(app, table, "alpha"),),
        _assignment(app, blob, "beta"): (),
        _assignment(app, queue, "beta"): (_assignment(app, queue),),
    }


def test_exports_per_account(recording: Recording) -> None:
    assert sorted(e for e in recording.exports if "storage" in e) == [
        "alpha_storage_account",
        "beta_storage_account",
    ]
