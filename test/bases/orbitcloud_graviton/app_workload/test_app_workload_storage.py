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


def _assignment(app: str, role: str, namespace: str | None = None) -> str:
    return f"iam-{namespace + '.' if namespace else ''}app-{app}-test-neu-01-{role}-test-neu-01"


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
    assignments are named in its namespace and alias the name without it unless the legacy
    account has that name."""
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


ALL_PERMISSIONS = {
    "blobs": {"contributor": True},
    "queues": {"contributor": True},
    "tables": {"contributor": True},
}


def _app(name: str, **extra: object) -> dict:
    return {
        "name": name,
        "environment_output_ref": ENVIRONMENT_REF,
        "workload_profile_name": "Consumption",
        "containers": [{"name": name, "image": "nginx"}],
        **extra,
    }


def _job(name: str) -> dict:
    return {**_app(name), "trigger": {"trigger_type": "Manual", "replica_timeout_seconds": 60}}


def _blob_permission(name_prefix: str) -> dict:
    return {
        "name_prefix": name_prefix,
        "role": "Storage Blob Data Contributor",
        "scope": "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg",
    }


SIBLING_CASES = {
    # One account named `app`, apps `app-api` and `api`: the scoped name of an assignment of
    # `api` used to be the name `app-api` has.
    "legacy-account-app-with-apps-api-and-app-api": {
        "storage_accounts": [{"name": "app", "app_permissions": ALL_PERMISSIONS}],
        "apps": [_app("app-api"), _app("api")],
        "jobs": [_job("app-worker"), _job("worker")],
    },
    # A scoped account `app` next to a legacy one: its assignment of `api` used to get the name
    # of the legacy assignment of `app-api`.
    "scoped-account-app-next-to-legacy-alpha": {
        "storage_accounts": [
            {"name": "alpha", "legacy_names": True, "app_permissions": ALL_PERMISSIONS},
            {"name": "app", "legacy_names": False, "app_permissions": ALL_PERMISSIONS},
        ],
        "apps": [_app("api"), _app("app-api")],
    },
    # `api` grants itself a role with name_prefix `app`, which names the assignment like the
    # one an account without namespace gives `app-api`: the scoped account's assignment of
    # `app-api` must not alias it.
    "scoped-account-next-to-an-own-permission-of-a-sibling": {
        "storage_accounts": [
            {
                "name": "beta",
                "legacy_names": False,
                "app_permissions": {"blobs": {"contributor": True}},
            }
        ],
        "apps": [_app("app-api"), _app("api", azure_permissions=[_blob_permission("app")])],
    },
}


@pytest.mark.parametrize("case", list(SIBLING_CASES))
def test_no_role_assignment_name_or_alias_meets_another_apps(
    case: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Across all apps (and all jobs), no two role assignments get the same name and no alias
    is the name another assignment of the same parent type chain has."""
    with base_deployment(monkeypatch, tmp_path):
        recording = record_deploy(app_workload_base.deploy, SIBLING_CASES[case], monkeypatch)
    assert recording.of_type("azure-native:authorization:RoleAssignment")
    assert recording.duplicate_urns() == []
    assert recording.aliases_claiming_registered_urns() == []


def test_role_assignments_of_two_apps_with_the_same_name_are_rejected(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """`api` with name_prefix `app` and the account's assignment of `app-api` get one name."""
    config = {
        "storage_accounts": [
            {"name": "alpha", "app_permissions": {"blobs": {"contributor": True}}}
        ],
        "apps": [_app("app-api"), _app("api", azure_permissions=[_blob_permission("app")])],
    }
    duplicate = "iam-app-app-api-test-neu-01-storage-blob-data-contributor-test-neu-01"
    with base_deployment(monkeypatch, tmp_path):
        deploy = app_workload_base.deploy
        with pytest.raises(ValueError, match=f"get the same name: {duplicate}"):
            record_deploy(deploy, config, monkeypatch)
