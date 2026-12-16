from collections.abc import Iterator

import pytest
from pydantic import ValidationError

from orbitcloud_graviton.pulumi_mocks import set_mocks

set_mocks()

from orbitcloud_graviton.app_zone import app_zone_base  # noqa: E402
from orbitcloud_graviton.app_zone.app_zone_base import AppZoneBaseConfig  # noqa: E402
from orbitcloud_graviton.az_storage import StorageAccountConfig  # noqa: E402
from test.resource_recorder import Recording, base_deployment, record_deploy  # noqa: E402


class TestAppZoneBaseConfigStorageAccounts:
    """Storage accounts in one app zone must get distinct Pulumi resource names."""

    def test_no_storage_accounts_is_valid(self) -> None:
        assert AppZoneBaseConfig().storage_accounts is None

    def test_unique_names_are_valid(self) -> None:
        config = AppZoneBaseConfig(
            storage_accounts=[
                StorageAccountConfig(name="alpha", legacy_names=True),
                StorageAccountConfig(name="beta", legacy_names=False),
            ]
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

    def test_several_accounts_need_legacy_names(self) -> None:
        """The message says which account keeps legacy names in an upgraded stack: the one
        that wrote `storage_account`, the last one without exports_prefix."""
        accounts = [
            StorageAccountConfig(name="alpha", legacy_names=True),
            StorageAccountConfig(name="beta"),
        ]
        with pytest.raises(
            ValidationError,
            match=(
                r"set legacy_names on each.*account whose storage_account output other stacks "
                r"read, which without exports_prefix is the last account in the list.*"
                r"Missing on: beta"
            ),
        ):
            AppZoneBaseConfig(storage_accounts=accounts)

    def test_one_account_keeps_legacy_names(self) -> None:
        accounts = [
            StorageAccountConfig(name="alpha", legacy_names=True),
            StorageAccountConfig(name="beta", legacy_names=True),
        ]
        with pytest.raises(ValidationError, match="Only one storage account may set"):
            AppZoneBaseConfig(storage_accounts=accounts)

    def test_unnamed_account_must_keep_legacy_names(self) -> None:
        accounts = [
            StorageAccountConfig(legacy_names=False),
            StorageAccountConfig(name="beta", legacy_names=False),
        ]
        with pytest.raises(ValidationError, match="without a name must set legacy_names: true"):
            AppZoneBaseConfig(storage_accounts=accounts)


SHARED_CHILDREN = {"storage_containers": ["data"], "file_shares": [{"name": "share"}]}


class TestAppZoneBaseConfigTwoAccountsDeploy:
    """Two accounts with the same container and file share deploy side by side."""

    @pytest.fixture(scope="class")
    @classmethod
    def recording(cls, tmp_path_factory: pytest.TempPathFactory) -> Iterator[Recording]:
        config = {
            "storage_accounts": [
                {"name": "alpha", "legacy_names": True, **SHARED_CHILDREN},
                {"name": "beta", "legacy_names": False, **SHARED_CHILDREN},
            ],
            "containerapp_env": {
                "storage": [
                    {"name": "data", "file_shares": [{"name": "s"}], "legacy_names": True},
                    {"name": "logs", "file_shares": [{"name": "s"}], "legacy_names": False},
                ]
            },
        }
        with pytest.MonkeyPatch.context() as monkeypatch:
            with base_deployment(monkeypatch, tmp_path_factory.mktemp("app_zone")):
                yield record_deploy(app_zone_base.deploy, config, monkeypatch)

    def test_urns_are_unique(self, recording: Recording) -> None:
        assert recording.duplicate_urns() == []
        assert recording.aliases_claiming_registered_urns() == []

    def test_one_file_service_properties_per_account(self, recording: Recording) -> None:
        names = sorted(
            r.name for r in recording.of_type("azure-native:storage:FileServiceProperties")
        )
        assert names == sorted(
            [
                "stfsp-workload-test-neu-01",
                "stfsp-beta.workload-test-neu-01",
                "stfsp-workload-test-neu-01",
                "stfsp-stcaelogstest001.workload-test-neu-01",
            ]
        )

    def test_exports(self, recording: Recording) -> None:
        exports = sorted(e for e in recording.exports if e.endswith("storage_account"))
        assert exports == [
            "beta_storage_account",
            "cae_storage_data_storage_account",
            "cae_storage_logs_storage_account",
            "storage_account",
        ]
