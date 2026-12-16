"""Several storage accounts under one parent: child names, aliases and outputs per account."""

from collections.abc import Iterator
from typing import Any
from uuid import UUID

import pulumi
import pytest
from pydantic import TypeAdapter, ValidationError

from orbitcloud_graviton.pulumi_mocks import set_mocks

set_mocks()

from orbitcloud_graviton.az_storage import (  # noqa: E402
    StorageAccount,
    StorageAccountConfig,
    UniqueStorageAccountConfigs,
    create_storage_accounts,
    endpoint_secret_names,
)
from orbitcloud_graviton.pulumi_lib import AzureStack  # noqa: E402
from test.resource_recorder import Recording, record  # noqa: E402

PARENT = "test:index:Parent"
COMPONENT = f"{PARENT}$Graviton:az_storage:StorageAccount"
ACCOUNT = f"{COMPONENT}$azure-native:storage:StorageAccount"
FSP = f"{COMPONENT}$azure-native:storage:FileServiceProperties"
CONTAINER = f"{ACCOUNT}$azure-native:storage:BlobContainer"
SHARE = f"{ACCOUNT}$azure-native:storage:FileShare"
LOCAL_USER = f"{ACCOUNT}$azure-native:storage:LocalUser"

SHARED_CHILDREN: dict[str, Any] = {
    "storage_containers": ["data"],
    "file_shares": [{"name": "s"}],
    "sftp_users": [
        {"username": "bob", "containers": [{"container_name": "data", "permissions": ["r"]}]}
    ],
}


@pytest.fixture(autouse=True)
def _restore_default_mocks() -> Iterator[None]:
    yield
    set_mocks()


def _stack() -> AzureStack:
    return AzureStack(
        subscription_id=UUID("00000000-0000-0000-0000-000000000000"),
        tenant_id=UUID("00000000-0000-0000-0000-000000000000"),
        location="northeurope",
        workload_name="workload",
        env="test",
    )


def _config(**kwargs: Any) -> StorageAccountConfig:
    return StorageAccountConfig.model_validate(kwargs)


def _create(*configs: StorageAccountConfig) -> Recording:
    def program() -> None:
        parent = pulumi.ComponentResource(PARENT, "parent")
        create_storage_accounts(
            stack=_stack(), configs=configs, opts=pulumi.ResourceOptions(parent=parent)
        )

    return record(program)


def _aliases(recording: Recording) -> dict[str, list[str]]:
    return {r.urn: sorted(r.alias_urns) for r in recording.registrations if r.alias_urns}


class TestLegacyAndScopedAccounts:
    """The account deployed first keeps its names; the account added next gets scoped ones."""

    @pytest.fixture(scope="class")
    @classmethod
    def recording(cls) -> Recording:
        recording = _create(
            _config(name="alpha", legacy_names=True, **SHARED_CHILDREN),
            _config(name="beta", legacy_names=False, storage_queues=["q"], **SHARED_CHILDREN),
        )
        set_mocks()
        return recording

    def test_urns_are_unique(self, recording: Recording) -> None:
        assert recording.duplicate_urns() == []
        assert recording.aliases_claiming_registered_urns() == []

    def test_legacy_account_keeps_its_names(self, recording: Recording) -> None:
        urns = {r.urn for r in recording.registrations}
        assert {
            f"{FSP}::stfsp-workload-test-neu-01",
            f"{CONTAINER}::stctr-data-test-neu-01",
            f"{SHARE}::stfs-s-test-neu-01",
            f"{LOCAL_USER}::sftp-data-bob",
        } <= urns

    def test_scoped_account_gets_names_with_its_name(self, recording: Recording) -> None:
        urns = {r.urn for r in recording.registrations}
        assert {
            f"{FSP}::stfsp-beta.workload-test-neu-01",
            f"{CONTAINER}::stctr-beta.data-test-neu-01",
            f"{SHARE}::stfs-beta.s-test-neu-01",
            f"{LOCAL_USER}::sftp-beta.data-bob",
            f"{ACCOUNT}$azure-native:storage:Queue::stq-beta.q-test-neu-01",
        } <= urns

    def test_one_file_service_properties_per_account(self, recording: Recording) -> None:
        names = sorted(
            r.name for r in recording.of_type("azure-native:storage:FileServiceProperties")
        )
        assert names == ["stfsp-beta.workload-test-neu-01", "stfsp-workload-test-neu-01"]

    def test_aliases_follow_the_plan(self, recording: Recording) -> None:
        """The legacy account claims the old component name and aliases its scoped names. The
        scoped account aliases only legacy names the legacy account does not use: its queue."""
        assert _aliases(recording) == {
            f"{PARENT}$Graviton:az_storage:StorageAccount::st-alpha": [
                f"{PARENT}$Graviton:az_storage:StorageAccount::st-workload"
            ],
            f"{FSP}::stfsp-workload-test-neu-01": [f"{FSP}::stfsp-alpha.workload-test-neu-01"],
            f"{CONTAINER}::stctr-data-test-neu-01": [f"{CONTAINER}::stctr-alpha.data-test-neu-01"],
            f"{SHARE}::stfs-s-test-neu-01": [f"{SHARE}::stfs-alpha.s-test-neu-01"],
            f"{LOCAL_USER}::sftp-data-bob": [f"{LOCAL_USER}::sftp-alpha.data-bob"],
            f"{ACCOUNT}$azure-native:storage:Queue::stq-beta.q-test-neu-01": [
                f"{ACCOUNT}$azure-native:storage:Queue::stq-q-test-neu-01"
            ],
        }

    def test_exports_per_account(self, recording: Recording) -> None:
        assert sorted(recording.exports) == ["beta_storage_account", "storage_account"]


class TestScopedAccountsOnly:
    @pytest.fixture(scope="class")
    @classmethod
    def recording(cls) -> Recording:
        recording = _create(
            _config(name="alpha", legacy_names=False, **SHARED_CHILDREN),
            _config(name="beta", legacy_names=False, **SHARED_CHILDREN),
        )
        set_mocks()
        return recording

    def test_urns_are_unique(self, recording: Recording) -> None:
        assert recording.duplicate_urns() == []
        assert recording.aliases_claiming_registered_urns() == []

    def test_one_file_service_properties_per_account(self, recording: Recording) -> None:
        names = sorted(
            r.name for r in recording.of_type("azure-native:storage:FileServiceProperties")
        )
        assert names == ["stfsp-alpha.workload-test-neu-01", "stfsp-beta.workload-test-neu-01"]

    def test_both_accounts_alias_the_shared_legacy_names(self, recording: Recording) -> None:
        """Nothing in a state of new accounts has those names, so the aliases do nothing. If one
        account did own one (flags set wrong), the engine refuses both claims in the preview
        instead of resetting the file service properties."""
        aliases = _aliases(recording)
        for account in ("alpha", "beta"):
            assert aliases[f"{FSP}::stfsp-{account}.workload-test-neu-01"] == [
                f"{FSP}::stfsp-workload-test-neu-01"
            ]
            assert aliases[f"{CONTAINER}::stctr-{account}.data-test-neu-01"] == [
                f"{CONTAINER}::stctr-data-test-neu-01"
            ]
        assert f"{PARENT}$Graviton:az_storage:StorageAccount::st-alpha" not in aliases

    def test_exports_per_account(self, recording: Recording) -> None:
        assert sorted(recording.exports) == ["alpha_storage_account", "beta_storage_account"]


class TestUnnamedLegacyAccount:
    @pytest.fixture(scope="class")
    @classmethod
    def recording(cls) -> Recording:
        recording = _create(
            _config(legacy_names=True, **SHARED_CHILDREN),
            _config(name="beta", legacy_names=False, **SHARED_CHILDREN),
        )
        set_mocks()
        return recording

    def test_urns_are_unique(self, recording: Recording) -> None:
        assert recording.duplicate_urns() == []
        assert recording.aliases_claiming_registered_urns() == []

    def test_legacy_account_owns_the_shared_names(self, recording: Recording) -> None:
        """The unnamed account cannot alias scoped names and the scoped account must not
        claim the legacy names, so no child declares an alias."""
        assert _aliases(recording) == {}


class TestAccountNamedLikeTheWorkload:
    """An account named `workload` has the component name every account had before #245,
    `st-workload`, which the legacy account would otherwise alias."""

    @pytest.fixture
    def recording(self) -> Recording:
        return _create(
            _config(name="alpha", legacy_names=True, storage_containers=["data"]),
            _config(name="workload", legacy_names=False, storage_containers=["logs"]),
        )

    def test_no_alias_claims_the_other_component(self, recording: Recording) -> None:
        assert recording.duplicate_urns() == []
        assert recording.aliases_claiming_registered_urns() == []

    def test_legacy_account_does_not_alias_the_old_component_name(
        self, recording: Recording
    ) -> None:
        components = {
            r.name: r.aliases for r in recording.of_type("Graviton:az_storage:StorageAccount")
        }
        assert components == {"st-alpha": (), "st-workload": ()}

    def test_legacy_account_still_aliases_its_scoped_names(self, recording: Recording) -> None:
        assert _aliases(recording) == {
            f"{CONTAINER}::stctr-data-test-neu-01": [f"{CONTAINER}::stctr-alpha.data-test-neu-01"],
            f"{CONTAINER}::stctr-workload.logs-test-neu-01": [
                f"{CONTAINER}::stctr-logs-test-neu-01"
            ],
        }

    def test_other_names_keep_the_component_alias(self) -> None:
        recording = _create(
            _config(name="alpha", legacy_names=True),
            _config(name="beta", legacy_names=False),
        )
        components = {
            r.name: r.aliases for r in recording.of_type("Graviton:az_storage:StorageAccount")
        }
        assert components == {"st-alpha": ("st-workload",), "st-beta": ()}


class TestExportsPrefix:
    def test_explicit_prefix_wins_for_a_scoped_account(self) -> None:
        recording = _create(
            _config(name="alpha", legacy_names=True),
            _config(name="beta", legacy_names=False, exports_prefix="archive"),
        )
        assert sorted(recording.exports) == ["archive_storage_account", "storage_account"]

    def test_explicit_prefix_for_the_legacy_account(self) -> None:
        recording = _create(
            _config(name="alpha", legacy_names=True, exports_prefix="main"),
            _config(name="beta", legacy_names=False),
        )
        assert sorted(recording.exports) == ["beta_storage_account", "main_storage_account"]


class TestDirectStorageAccount:
    """`StorageAccount` without a naming plan is a lone account."""

    def test_lone_scoped_account(self) -> None:
        def program() -> None:
            StorageAccount(
                stack=_stack(),
                config=_config(name="alpha", legacy_names=False, storage_containers=["data"]),
            )

        recording = record(program)
        container = recording.of_type("azure-native:storage:BlobContainer")[0]
        assert container.name == "stctr-alpha.data-test-neu-01"
        assert container.aliases == ("stctr-data-test-neu-01",)
        assert recording.named("st-alpha").aliases == ()
        assert recording.exports == ["alpha_storage_account"]

    def test_lone_unnamed_account_cannot_use_scoped_names(self) -> None:
        stack, config = _stack(), _config(legacy_names=False)
        with pytest.raises(ValueError, match="without a name cannot set legacy_names: false"):
            StorageAccount(stack=stack, config=config)


class TestAppHandles:
    """What app_workload hands to apps: endpoint secrets and role assignment namespaces."""

    @pytest.fixture(scope="class")
    @classmethod
    def handles(cls) -> dict[str, Any]:
        handles: dict[str, Any] = {}

        def program() -> None:
            for sa in create_storage_accounts(
                stack=_stack(),
                configs=[
                    _config(name="alpha", legacy_names=True, sku="Standard_LRS"),
                    _config(name="beta", legacy_names=False),
                ],
            ):
                handles[sa.config.name or ""] = (
                    list(sa.endpoint_secrets()),
                    sa.role_assignment_namespace,
                    sa.previous_role_assignment_namespaces,
                )

        record(program)
        set_mocks()
        return handles

    def test_endpoint_secrets(self, handles: dict[str, Any]) -> None:
        assert handles["alpha"][0] == [
            "blob-endpoint",
            "tables-endpoint",
            "file-endpoint",
            "queue-endpoint",
        ]
        assert handles["beta"][0] == ["beta-blob-endpoint"]

    def test_role_assignment_namespaces(self, handles: dict[str, Any]) -> None:
        assert handles["alpha"][1:] == (None, ("alpha",))
        assert handles["beta"][1:] == ("beta", (None,))


@pytest.mark.parametrize(
    "account",
    [
        {"sku": "Premium_LRS"},
        {"sku": "Standard_LRS"},
        {"sku": "Standard_ZRS", "kind": "BlobStorage"},
        {"sku": "Premium_LRS", "kind": "FileStorage"},
    ],
    ids=["premium", "standard", "standard-blob-storage", "premium-file-storage"],
)
@pytest.mark.parametrize("legacy_names", [True, False], ids=["legacy", "scoped"])
def test_endpoint_secret_names_match_the_component(
    account: dict[str, Any], legacy_names: bool
) -> None:
    """Config checks name the endpoint secrets without creating the account."""
    configs = [
        _config(name="alpha", legacy_names=legacy_names, **account),
        _config(name="other", legacy_names=not legacy_names),
    ]
    secrets: list[str] = []

    def program() -> None:
        sa, _ = create_storage_accounts(stack=_stack(), configs=configs)
        secrets.extend(sa.endpoint_secrets())
        assert endpoint_secret_names(sa.config, sa.naming) == secrets

    record(program)
    assert secrets


class TestListValidation:
    _accounts = TypeAdapter(UniqueStorageAccountConfigs)

    def test_several_accounts_need_flags(self) -> None:
        with pytest.raises(ValidationError, match="Missing on: alpha, beta"):
            self._accounts.validate_python([{"name": "alpha"}, {"name": "beta"}])

    def test_one_legacy_account_per_list(self) -> None:
        with pytest.raises(ValidationError, match="Only one storage account may set"):
            self._accounts.validate_python(
                [{"name": "alpha", "legacy_names": True}, {"name": "beta", "legacy_names": True}]
            )

    def test_lone_unnamed_account_cannot_opt_out(self) -> None:
        with pytest.raises(ValidationError, match="without a name cannot set"):
            self._accounts.validate_python([{"legacy_names": False}])

    def test_flags_set_are_valid(self) -> None:
        accounts = self._accounts.validate_python(
            [{"legacy_names": True}, {"name": "beta", "legacy_names": False}]
        )
        assert [a.legacy_names for a in accounts] == [True, False]

    @pytest.mark.parametrize(
        ("accounts", "message"),
        [
            ([{"name": "alpha"}, {"name": "beta"}], "Missing on: alpha"),
            (
                [{"name": "alpha", "legacy_names": True}, {"name": "alpha", "legacy_names": False}],
                "must be unique",
            ),
        ],
        ids=["flags", "names"],
    )
    def test_create_storage_accounts_repeats_the_checks(
        self, accounts: list[dict[str, Any]], message: str
    ) -> None:
        """Library callers that skip config validation still get the error before anything
        is registered."""
        stack = _stack()
        configs = [_config(**account) for account in accounts]
        with pytest.raises(ValueError, match=message):
            create_storage_accounts(stack=stack, configs=configs)
