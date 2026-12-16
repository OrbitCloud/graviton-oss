import pytest
from pydantic import ValidationError

from orbitcloud_graviton.pulumi_mocks import set_mocks

set_mocks()

from orbitcloud_graviton.app_zone.app_zone_base import AppZoneBaseConfig  # noqa: E402
from orbitcloud_graviton.az_storage import StorageAccountConfig  # noqa: E402


class TestAppZoneBaseConfigStorageAccounts:
    """Storage accounts in one app zone must get distinct Pulumi resource names."""

    def test_no_storage_accounts_is_valid(self) -> None:
        assert AppZoneBaseConfig().storage_accounts is None

    def test_unique_names_are_valid(self) -> None:
        config = AppZoneBaseConfig(
            storage_accounts=[StorageAccountConfig(name="alpha"), StorageAccountConfig(name="beta")]
        )
        assert config.storage_accounts is not None
        assert len(config.storage_accounts) == 2

    def test_duplicate_names_rejected(self) -> None:
        with pytest.raises(ValidationError, match="storage_accounts"):
            AppZoneBaseConfig(
                storage_accounts=[
                    StorageAccountConfig(name="alpha"),
                    StorageAccountConfig(name="alpha"),
                ]
            )

    def test_two_unnamed_accounts_rejected(self) -> None:
        with pytest.raises(ValidationError, match="Only one storage account may omit"):
            AppZoneBaseConfig(storage_accounts=[StorageAccountConfig(), StorageAccountConfig()])
