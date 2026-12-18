import pytest
from pydantic import ValidationError

from orbitcloud_graviton.pulumi_mocks import set_mocks

set_mocks()

from orbitcloud_graviton.app_workload.app_workload_base import AppWorkloadConfig  # noqa: E402
from orbitcloud_graviton.az_app import ContainerAppConfig, ContainerAppJobConfig  # noqa: E402
from orbitcloud_graviton.az_app.secrets import InlineSecret  # noqa: E402
from orbitcloud_graviton.az_iam import IamAssignmentConfig  # noqa: E402
from orbitcloud_graviton.az_storage import StorageAccountConfig  # noqa: E402
from orbitcloud_graviton.az_storage.iam_roles import (  # noqa: E402
    BlobRoles,
    StorageAccountAppPermissions,
)

# `model_construct` skips the stack reference lookup on `environment_output_ref`.
_APP = ContainerAppConfig.model_construct(
    name="api", environment_output_ref={}, workload_profile_name="Consumption", containers=[]
)
_JOB = ContainerAppJobConfig.model_construct(
    name="worker", environment_output_ref={}, workload_profile_name="Consumption", containers=[]
)
_SCOPE = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg"
_BLOB_CONTRIBUTOR = StorageAccountAppPermissions(blobs=BlobRoles(contributor=True))


def _accounts() -> list[StorageAccountConfig]:
    return [
        StorageAccountConfig(name="alpha", legacy_names=True),
        StorageAccountConfig(name="beta", legacy_names=False),
    ]


class TestAppWorkloadConfigStorageAccounts:
    """Storage accounts in one app workload must get distinct Pulumi resource names."""

    def test_unique_names_are_valid(self) -> None:
        config = AppWorkloadConfig(storage_accounts=_accounts())
        assert config.storage_accounts is not None
        assert len(config.storage_accounts) == 2

    def test_duplicate_names_rejected(self) -> None:
        with pytest.raises(ValidationError, match="storage_accounts"):
            AppWorkloadConfig(
                storage_accounts=[
                    StorageAccountConfig(name="alpha"),
                    StorageAccountConfig(name="alpha"),
                ]
            )

    def test_single_account_with_apps_and_jobs_is_valid(self) -> None:
        config = AppWorkloadConfig(
            storage_accounts=[StorageAccountConfig(name="alpha")], apps=[_APP], jobs=[_JOB]
        )
        assert config.storage_accounts is not None
        assert len(config.storage_accounts) == 1

    def test_several_accounts_with_apps_and_jobs_are_valid(self) -> None:
        """Accounts with scoped names add their own endpoint secrets and role assignments."""
        config = AppWorkloadConfig(storage_accounts=_accounts(), apps=[_APP], jobs=[_JOB])
        assert config.storage_accounts is not None
        assert len(config.storage_accounts) == 2

    def test_several_accounts_need_legacy_names(self) -> None:
        """Only the account deployed first may keep `blob-endpoint`, ..., which apps read."""
        accounts = [StorageAccountConfig(name="alpha"), StorageAccountConfig(name="beta")]
        with pytest.raises(ValidationError, match="Missing on: alpha, beta"):
            AppWorkloadConfig(storage_accounts=accounts, apps=[_APP])


class TestAppWorkloadConfigStorageClashes:
    """Storage endpoint secrets and role assignments must not clash with an app's own (V4)."""

    @staticmethod
    def _with_secret(key: str, *, job: bool = False) -> dict:
        workload = (_JOB if job else _APP).model_copy(
            update={"secrets": [InlineSecret(key=key, value="x")]}
        )
        return {"jobs" if job else "apps": [workload]}

    @staticmethod
    def _with_permission(role: str, name_prefix: str | None = None) -> dict:
        permission = IamAssignmentConfig(role=role, scope=_SCOPE, name_prefix=name_prefix)
        return {"apps": [_APP.model_copy(update={"azure_permissions": [permission]})]}

    def test_app_secret_named_like_a_legacy_endpoint_secret(self) -> None:
        accounts = [StorageAccountConfig(name="alpha")]
        workloads = self._with_secret("blob-endpoint")
        with pytest.raises(ValidationError, match="blob-endpoint.*storage account alpha"):
            AppWorkloadConfig(storage_accounts=accounts, **workloads)

    def test_job_secret_named_like_a_scoped_endpoint_secret(self) -> None:
        accounts = _accounts()
        workloads = self._with_secret("beta-blob-endpoint", job=True)
        with pytest.raises(ValidationError, match="beta-blob-endpoint.*storage account beta"):
            AppWorkloadConfig(storage_accounts=accounts, **workloads)

    def test_endpoint_secrets_follow_the_sku(self) -> None:
        """A Premium account has no queue endpoint, so `queue-endpoint` is free."""
        config = AppWorkloadConfig(
            storage_accounts=[StorageAccountConfig(name="alpha")],
            **self._with_secret("queue-endpoint"),
        )
        assert config.apps is not None

    def test_app_permission_with_the_name_of_a_legacy_role_assignment(self) -> None:
        accounts = [StorageAccountConfig(name="alpha", app_permissions=_BLOB_CONTRIBUTOR)]
        workloads = self._with_permission("Storage Blob Data Contributor")
        with pytest.raises(
            ValidationError, match="Storage Blob Data Contributor.*storage account alpha"
        ):
            AppWorkloadConfig(storage_accounts=accounts, **workloads)

    def test_app_permission_prefixed_with_a_scoped_account_name_is_valid(self) -> None:
        """A scoped account's assignments are named `iam-beta.{app}-...`: a dot, not the
        hyphen of `name_prefix: beta`, joins the account name, so the names differ."""
        accounts = [
            StorageAccountConfig(name="alpha", legacy_names=True),
            StorageAccountConfig(
                name="beta", legacy_names=False, app_permissions=_BLOB_CONTRIBUTOR
            ),
        ]
        config = AppWorkloadConfig(
            storage_accounts=accounts,
            **self._with_permission("Storage Blob Data Contributor", name_prefix="beta"),
        )
        assert config.apps is not None

    def test_app_permission_with_another_prefix_is_valid(self) -> None:
        config = AppWorkloadConfig(
            storage_accounts=[
                StorageAccountConfig(name="alpha", app_permissions=_BLOB_CONTRIBUTOR)
            ],
            **self._with_permission("Storage Blob Data Contributor", name_prefix="other"),
        )
        assert config.apps is not None
