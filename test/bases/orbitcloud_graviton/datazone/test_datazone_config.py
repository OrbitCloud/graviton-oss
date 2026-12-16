import pytest
from pydantic import ValidationError

from orbitcloud_graviton.pulumi_mocks import set_mocks

set_mocks()

from orbitcloud_graviton.az_storage import StorageAccountConfig  # noqa: E402
from orbitcloud_graviton.datazone.datazone_base import DataZoneBaseConfig  # noqa: E402


class TestDataZoneBaseConfigStorageAccounts:
    """Storage accounts in one data zone must get distinct Pulumi resource names."""

    def test_unique_names_are_valid(self) -> None:
        config = DataZoneBaseConfig(
            storage_accounts=[StorageAccountConfig(name="alpha"), StorageAccountConfig(name="beta")]
        )
        assert config.storage_accounts is not None
        assert len(config.storage_accounts) == 2

    def test_duplicate_names_rejected(self) -> None:
        with pytest.raises(ValidationError, match="storage_accounts"):
            DataZoneBaseConfig(
                storage_accounts=[
                    StorageAccountConfig(name="alpha"),
                    StorageAccountConfig(name="alpha"),
                ]
            )
