import pytest
from pydantic import ValidationError

from orbitcloud_graviton.pulumi_mocks import set_mocks

set_mocks()

from orbitcloud_graviton.app_workload.app_workload_base import AppWorkloadConfig  # noqa: E402
from orbitcloud_graviton.az_storage import StorageAccountConfig  # noqa: E402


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
