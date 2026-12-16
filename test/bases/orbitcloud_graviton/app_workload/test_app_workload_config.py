import pytest
from pydantic import ValidationError

from orbitcloud_graviton.pulumi_mocks import set_mocks

set_mocks()

from orbitcloud_graviton.app_workload.app_workload_base import AppWorkloadConfig  # noqa: E402
from orbitcloud_graviton.az_app import ContainerAppConfig, ContainerAppJobConfig  # noqa: E402
from orbitcloud_graviton.az_storage import StorageAccountConfig  # noqa: E402

# `model_construct` skips the stack reference lookup on `environment_output_ref`.
_APP = ContainerAppConfig.model_construct(
    name="api", environment_output_ref={}, workload_profile_name="Consumption", containers=[]
)
_JOB = ContainerAppJobConfig.model_construct(
    name="worker", environment_output_ref={}, workload_profile_name="Consumption", containers=[]
)


class TestAppWorkloadConfigStorageAccounts:
    """Storage accounts in one app workload must get distinct Pulumi resource names."""

    def test_unique_names_are_valid(self) -> None:
        config = AppWorkloadConfig(
            storage_accounts=[StorageAccountConfig(name="alpha"), StorageAccountConfig(name="beta")]
        )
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

    @pytest.mark.parametrize(
        "workloads", [{"apps": [_APP]}, {"jobs": [_JOB]}], ids=["apps", "jobs"]
    )
    def test_several_accounts_with_apps_or_jobs_rejected(self, workloads: dict) -> None:
        """Every account adds the same endpoint secret names to each app and job, and two
        accounts granting the same role create role assignments with the same name."""
        with pytest.raises(ValidationError, match="Only one storage account"):
            AppWorkloadConfig(
                storage_accounts=[
                    StorageAccountConfig(name="alpha"),
                    StorageAccountConfig(name="beta"),
                ],
                **workloads,
            )
