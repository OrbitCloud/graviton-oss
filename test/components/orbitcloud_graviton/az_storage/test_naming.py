"""The naming plan: which accounts of a list keep their legacy names, and what they alias."""

import pytest

from orbitcloud_graviton.pulumi_mocks import set_mocks

set_mocks()

from pulumi_azure_native import storage  # noqa: E402

from orbitcloud_graviton.az_storage import StorageAccountConfig  # noqa: E402
from orbitcloud_graviton.az_storage.naming import (  # noqa: E402
    StorageAccountNaming,
    legacy_keys,
    plan_storage_naming,
    resolve_legacy_names,
)
from orbitcloud_graviton.pulumi_lib import AzureStack  # noqa: E402


def _config(**kwargs) -> StorageAccountConfig:
    return StorageAccountConfig.model_validate(kwargs)


# ---------------------------------------------------------------------------
# Resolution of legacy_names (section 1, V1-V3)
# ---------------------------------------------------------------------------


class TestResolveLegacyNames:
    @pytest.mark.parametrize("flag", [None, True])
    @pytest.mark.parametrize("name", [None, "alpha"])
    def test_lone_account_keeps_legacy_names(self, name: str | None, flag: bool | None) -> None:
        assert resolve_legacy_names([(name, flag)]) == [True]

    def test_lone_named_account_can_opt_out(self) -> None:
        assert resolve_legacy_names([("alpha", False)]) == [False]

    def test_lone_unnamed_account_cannot_opt_out(self) -> None:
        with pytest.raises(ValueError, match="without a name cannot set legacy_names: false"):
            resolve_legacy_names([(None, False)])

    def test_empty_list(self) -> None:
        assert resolve_legacy_names([]) == []

    def test_several_accounts_must_all_set_the_flag(self) -> None:
        accounts = [("alpha", None), ("beta", False), (None, None)]
        with pytest.raises(
            ValueError,
            match=(
                r"Several storage accounts share this parent, so set legacy_names on each, "
                r"true on at most one\..*Missing on: alpha, the account without a name\.$"
            ),
        ):
            resolve_legacy_names(accounts)

    def test_at_most_one_account_keeps_legacy_names(self) -> None:
        with pytest.raises(ValueError, match="Only one storage account may set legacy_names: true"):
            resolve_legacy_names([("alpha", True), ("beta", True)])

    @pytest.mark.parametrize(
        "accounts",
        [[("alpha", None), ("beta", None)], [("alpha", True), ("beta", True)]],
        ids=["flags-missing", "two-true"],
    )
    def test_messages_tell_which_account_keeps_legacy_names(
        self, accounts: list[tuple[str, bool | None]]
    ) -> None:
        """Adding to a stack with one account: that account. A stack that already has several:
        the account that wrote `storage_account` (the last one, without exports_prefix), or
        another account would take over that output."""
        with pytest.raises(ValueError) as error:
            resolve_legacy_names(accounts)
        message = str(error.value)
        assert (
            "If the stack has deployed one of these accounts, set true on it and false on the "
            "accounts you add." in message
        )
        assert (
            "If the stack already has several of these accounts (deployed with 0.100.1 to "
            "0.101.0), the accounts set to false keep their resources, renamed through aliases, "
            "but the storage_account output moves to the account set to true: set it on the "
            "account whose storage_account output other stacks read, which without "
            "exports_prefix is the last account in the list, or give the accounts "
            "exports_prefix and update those stacks." in message
        )

    def test_managed_storage_messages_leave_out_the_storage_account_output(self) -> None:
        """Every managed storage exports `cae_storage_{name}`, so any one may keep legacy
        names."""
        storages = [("data", None), ("logs", None)]
        with pytest.raises(ValueError) as error:
            resolve_legacy_names(
                storages, noun="managed storage", several_deployed="Any one of them."
            )
        message = str(error.value)
        assert "set true on it and false on the storages you add. Any one of them." in message
        assert "storage_account output" not in message

    def test_unnamed_account_in_a_list_must_keep_legacy_names(self) -> None:
        with pytest.raises(
            ValueError,
            match=(
                "without a name must set legacy_names: true.*if another account in the list is "
                "the one already deployed, give this account a name instead"
            ),
        ):
            resolve_legacy_names([(None, False), ("alpha", False)])

    def test_flags_decide_with_several_accounts(self) -> None:
        assert resolve_legacy_names([("alpha", False), ("beta", True), ("gamma", False)]) == [
            False,
            True,
            False,
        ]

    def test_several_accounts_may_all_use_scoped_names(self) -> None:
        assert resolve_legacy_names([("alpha", False), ("beta", False)]) == [False, False]

    def test_unnamed_legacy_account_next_to_scoped_ones(self) -> None:
        assert resolve_legacy_names([(None, True), ("alpha", False)]) == [True, False]

    def test_noun_names_the_list(self) -> None:
        with pytest.raises(ValueError, match="Several managed storages share this parent"):
            resolve_legacy_names([("data", None), ("logs", None)], noun="managed storage")


# ---------------------------------------------------------------------------
# Child names (section 2)
# ---------------------------------------------------------------------------

LEGACY = StorageAccountNaming(legacy=True, account=None)
LEGACY_NAMED = StorageAccountNaming(legacy=True, account="alpha")
SCOPED = StorageAccountNaming(legacy=False, account="alpha")


class TestChildNames:
    @pytest.mark.parametrize("naming", [LEGACY, LEGACY_NAMED], ids=["unnamed", "named"])
    def test_legacy_part_is_unchanged(self, naming: StorageAccountNaming) -> None:
        assert naming.part("data") == "data"

    def test_scoped_part_puts_account_and_dot_first(self) -> None:
        assert SCOPED.part("data") == "alpha.data"

    def test_scoped_account_needs_a_name(self) -> None:
        with pytest.raises(ValueError, match="needs a name"):
            StorageAccountNaming(legacy=False, account=None)

    @pytest.mark.parametrize(
        ("resource_type", "part", "legacy", "scoped"),
        [
            (
                storage.FileServiceProperties,
                "workload",
                "stfsp-workload-test-neu-01",
                "stfsp-alpha.workload-test-neu-01",
            ),
            (
                storage.BlobContainer,
                "data",
                "stctr-data-test-neu-01",
                "stctr-alpha.data-test-neu-01",
            ),
            (storage.Table, "events", "sttbl-events-test-neu-01", "sttbl-alpha.events-test-neu-01"),
            (storage.Queue, "tasks", "stq-tasks-test-neu-01", "stq-alpha.tasks-test-neu-01"),
            (storage.FileShare, "share", "stfs-share-test-neu-01", "stfs-alpha.share-test-neu-01"),
        ],
    )
    def test_resource_names(
        self, stack: AzureStack, resource_type: type, part: str, legacy: str, scoped: str
    ) -> None:
        assert stack.name_for(resource_type, LEGACY.part(part)) == legacy
        assert stack.name_for(resource_type, SCOPED.part(part)) == scoped

    def test_endpoint_secret_names(self) -> None:
        assert LEGACY_NAMED.endpoint_secret("blob-endpoint") == "blob-endpoint"
        assert SCOPED.endpoint_secret("blob-endpoint") == "alpha-blob-endpoint"

    def test_role_assignment_namespaces(self) -> None:
        assert LEGACY.role_assignment_namespace is None
        assert LEGACY_NAMED.role_assignment_namespace is None
        assert SCOPED.role_assignment_namespace == "alpha"

    def test_previous_role_assignment_namespaces(self) -> None:
        """A scoped account's assignments alias their names without a namespace; a named
        legacy account's alias their names in its namespace (it may have used scoped names
        before)."""
        assert LEGACY.previous_role_assignment_namespaces == ()
        assert LEGACY_NAMED.previous_role_assignment_namespaces == ("alpha",)
        assert SCOPED.previous_role_assignment_namespaces == (None,)

    @pytest.mark.parametrize(
        ("naming", "explicit", "prefix"),
        [
            (LEGACY, None, None),
            (LEGACY_NAMED, None, None),
            (SCOPED, None, "alpha"),
            (LEGACY_NAMED, "data", "data"),
            (SCOPED, "data", "data"),
        ],
    )
    def test_exports_prefix(
        self, naming: StorageAccountNaming, explicit: str | None, prefix: str | None
    ) -> None:
        assert naming.exports_prefix(explicit) == prefix


class TestNamesAreDisjoint:
    """Scoped names contain `{account}.`, which no deployed (legacy) name can contain: Azure
    container, share and queue names allow only lowercase letters, digits and hyphens, table
    names only letters and digits, and account names only lowercase letters and digits."""

    @pytest.mark.parametrize(
        ("account", "child", "other_legacy_child"),
        [
            ("alpha", "data", "alpha-data"),
            ("alpha", "data", "alphadata"),
            ("alpha", "data-x", "alpha-data-x"),
            ("ab1", "c", "ab1-c"),
        ],
    )
    def test_scoped_name_never_equals_a_legacy_name(
        self, stack: AzureStack, account: str, child: str, other_legacy_child: str
    ) -> None:
        scoped = StorageAccountNaming(legacy=False, account=account)
        assert stack.name_for(storage.BlobContainer, scoped.part(child)) != stack.name_for(
            storage.BlobContainer, LEGACY.part(other_legacy_child)
        )

    def test_scoped_file_service_name_never_equals_the_legacy_one(self, stack: AzureStack) -> None:
        scoped = StorageAccountNaming(legacy=False, account="alpha")
        workload = stack.workload_name
        assert stack.name_for(storage.FileServiceProperties, scoped.part(workload)) != (
            stack.name_for(storage.FileServiceProperties, LEGACY.part(workload))
        )

    @pytest.mark.parametrize(
        ("first", "second"),
        [
            (("alpha", "data"), ("alpha", "logs")),
            (("alpha", "data"), ("beta", "data")),
            (("alpha", "b-data"), ("alphab", "data")),
            (("ab", "c-d"), ("abc", "d")),
        ],
    )
    def test_scoped_names_differ_unless_account_and_child_match(
        self, first: tuple[str, str], second: tuple[str, str]
    ) -> None:
        def part(account: str, child: str) -> str:
            return StorageAccountNaming(legacy=False, account=account).part(child)

        assert part(*first) != part(*second)
        assert part(*first) == ".".join(first)


# ---------------------------------------------------------------------------
# Legacy keys and alias plans (section 3)
# ---------------------------------------------------------------------------


class TestLegacyKeys:
    def test_keys_of_every_child(self) -> None:
        config = _config(
            storage_containers=["data", "logs"],
            storage_tables=["events"],
            storage_queues=["tasks"],
            file_shares=[{"name": "share"}],
            sftp_users=[
                {
                    "username": "bob",
                    "containers": [{"container_name": "data", "permissions": ["r"]}],
                }
            ],
        )
        assert legacy_keys(config) == {
            ("FileServiceProperties",),
            ("BlobContainer", "data"),
            ("BlobContainer", "logs"),
            ("Table", "events"),
            ("Queue", "tasks"),
            ("FileShare", "share"),
            ("LocalUser", "data-bob"),
        }

    def test_no_file_service_properties_without_smb_defaults(self) -> None:
        config = _config(file_shares=[{"name": "share"}], smb_secure_defaults=False)
        assert legacy_keys(config) == {("FileShare", "share")}

    def test_no_keys_without_children(self) -> None:
        assert legacy_keys(_config()) == frozenset()


class TestPlanStorageNaming:
    def test_lone_account(self) -> None:
        (naming,) = plan_storage_naming([_config(name="alpha")])
        assert naming == StorageAccountNaming(legacy=True, account="alpha")
        assert naming.component_alias is True

    def test_lone_unnamed_account_claims_no_component_alias(self) -> None:
        (naming,) = plan_storage_naming([_config()])
        assert naming == StorageAccountNaming(legacy=True, account=None)
        assert naming.component_alias is False

    def test_lone_scoped_account(self) -> None:
        (naming,) = plan_storage_naming([_config(name="alpha", legacy_names=False)])
        assert naming == StorageAccountNaming(legacy=False, account="alpha")

    def test_invalid_flags_raise(self) -> None:
        configs = [_config(name="alpha"), _config(name="beta", legacy_names=False)]
        with pytest.raises(ValueError, match="Missing on: alpha"):
            plan_storage_naming(configs)

    def test_legacy_account_claims_the_component_alias_in_a_list(self) -> None:
        alpha, beta = plan_storage_naming(
            [_config(name="alpha", legacy_names=True), _config(name="beta", legacy_names=False)]
        )
        assert alpha.component_alias is True
        assert beta.component_alias is False

    def test_scoped_accounts_do_not_alias_names_of_the_legacy_account(self) -> None:
        shared = {"storage_containers": ["data"], "file_shares": [{"name": "s"}]}
        alpha, beta = plan_storage_naming(
            [
                _config(name="alpha", legacy_names=True, **shared),
                _config(name="beta", legacy_names=False, storage_queues=["q"], **shared),
            ]
        )
        assert beta.alias_parts(("BlobContainer", "data"), "data") == []
        assert beta.alias_parts(("FileServiceProperties",), "workload") == []
        assert beta.alias_parts(("FileShare", "s"), "s") == []
        assert beta.alias_parts(("Queue", "q"), "q") == ["q"]
        assert alpha.alias_parts(("BlobContainer", "data"), "data") == ["alpha.data"]

    def test_shared_names_without_a_legacy_owner_are_aliased_by_every_account(self) -> None:
        shared = {"storage_containers": ["data"], "file_shares": [{"name": "s"}]}
        alpha, beta = plan_storage_naming(
            [
                _config(name="alpha", legacy_names=False, **shared),
                _config(name="beta", legacy_names=False, **shared),
            ]
        )
        for naming in (alpha, beta):
            assert naming.alias_parts(("BlobContainer", "data"), "data") == ["data"]
            assert naming.alias_parts(("FileServiceProperties",), "workload") == ["workload"]

    def test_unnamed_legacy_account_aliases_nothing(self) -> None:
        legacy, _ = plan_storage_naming(
            [_config(legacy_names=True), _config(name="alpha", legacy_names=False)]
        )
        assert legacy.alias_parts(("BlobContainer", "data"), "data") == []
        assert legacy.component_alias is False
