from collections.abc import Iterator
from unittest.mock import patch

import pulumi
import pytest
from pydantic import TypeAdapter, ValidationError

from orbitcloud_graviton.pulumi_mocks import set_mocks

set_mocks()

from orbitcloud_graviton.az_storage import (  # noqa: E402
    StorageAccount,
    StorageAccountConfig,
    StorageAccountFileShareConfig,
    UniqueStorageAccountConfigs,
    create_storage_accounts,
)
from orbitcloud_graviton.pulumi_lib import AzureStack  # noqa: E402

COMPONENT_TYPE = "Graviton:az_storage:StorageAccount"


@pytest.fixture(autouse=True)
def _mocks_without_outputs() -> Iterator[None]:
    """Use the default mocks and skip `_outputs()`.

    The default mocks return no `primary_endpoints`, which `_outputs()` reads. These tests
    only look at resource names, URNs and aliases.
    """
    set_mocks()
    with patch.object(StorageAccount, "_outputs"):
        yield


# ---------------------------------------------------------------------------
# StorageAccountConfig.name
# ---------------------------------------------------------------------------


class TestStorageAccountConfigName:
    """`name` is the Azure storage account name and stays optional."""

    def test_name_is_optional(self) -> None:
        assert StorageAccountConfig().name is None

    @pytest.mark.parametrize("name", ["abc", "mystorage01", "a" * 24])
    def test_valid_azure_name_accepted(self, name: str) -> None:
        assert StorageAccountConfig(name=name).name == name

    @pytest.mark.parametrize(
        "name",
        ["ab", "a" * 25, "MyStorage", "my-storage", "my_storage", ""],
        ids=["too-short", "too-long", "uppercase", "hyphen", "underscore", "empty"],
    )
    def test_invalid_azure_name_rejected(self, name: str) -> None:
        with pytest.raises(ValidationError, match="name"):
            StorageAccountConfig(name=name)


# ---------------------------------------------------------------------------
# UniqueStorageAccountConfigs
# ---------------------------------------------------------------------------

_unique_accounts = TypeAdapter(UniqueStorageAccountConfigs | None)


class TestUniqueStorageAccountConfigs:
    """Lists of storage accounts must not produce colliding Pulumi resource names."""

    def test_none_is_valid(self) -> None:
        assert _unique_accounts.validate_python(None) is None

    def test_empty_list_is_valid(self) -> None:
        assert _unique_accounts.validate_python([]) == []

    def test_single_unnamed_account_is_valid(self) -> None:
        accounts = _unique_accounts.validate_python([{}])
        assert accounts is not None
        assert accounts[0].name is None

    def test_unique_names_are_valid(self) -> None:
        accounts = _unique_accounts.validate_python(
            [{"name": "alpha", "legacy_names": True}, {"name": "beta", "legacy_names": False}]
        )
        assert accounts is not None
        assert [account.name for account in accounts] == ["alpha", "beta"]

    def test_one_unnamed_account_next_to_named_ones_is_valid(self) -> None:
        accounts = _unique_accounts.validate_python(
            [{"legacy_names": True}, {"name": "alpha", "legacy_names": False}]
        )
        assert accounts is not None
        assert len(accounts) == 2

    def test_duplicate_names_rejected(self) -> None:
        with pytest.raises(ValidationError, match="must be unique.*alpha"):
            _unique_accounts.validate_python(
                [{"name": "alpha"}, {"name": "beta"}, {"name": "alpha"}]
            )

    def test_two_unnamed_accounts_rejected(self) -> None:
        with pytest.raises(ValidationError, match="Only one storage account may omit"):
            _unique_accounts.validate_python([{}, {}])


# ---------------------------------------------------------------------------
# Pulumi resource names and aliases
# ---------------------------------------------------------------------------


def _resolve_aliases(sa: StorageAccount) -> pulumi.Output[list[str]]:
    return pulumi.Output.all(*sa._aliases)


class TestStorageAccountResourceNames:
    """Each account gets its own component name; existing single-account stacks keep their state."""

    @pulumi.runtime.test
    def test_unnamed_account_keeps_workload_component_name(
        self, stack: AzureStack
    ) -> pulumi.Output[None]:
        sa = StorageAccount(stack=stack, config=StorageAccountConfig())

        def check(args: list) -> None:
            urn, aliases = args
            assert urn.endswith(f"{COMPONENT_TYPE}::st-workload"), urn
            assert aliases == []

        return pulumi.Output.all(sa.urn, _resolve_aliases(sa)).apply(check)

    @pulumi.runtime.test
    def test_named_account_component_named_after_account(
        self, stack: AzureStack
    ) -> pulumi.Output[None]:
        sa = StorageAccount(stack=stack, config=StorageAccountConfig(name="alpha"))

        def check(urn: str) -> None:
            assert urn.endswith(f"{COMPONENT_TYPE}::st-alpha"), urn

        return sa.urn.apply(check)

    @pulumi.runtime.test
    def test_named_account_aliases_previous_component_name(
        self, stack: AzureStack
    ) -> pulumi.Output[None]:
        """A stack deployed when the component was `st-{workload_name}` keeps its state."""
        sa = StorageAccount(stack=stack, config=StorageAccountConfig(name="alpha"))

        def check(aliases: list[str]) -> None:
            assert len(aliases) == 1, aliases
            assert aliases[0].endswith(f"{COMPONENT_TYPE}::st-workload"), aliases[0]

        return _resolve_aliases(sa).apply(check)

    @pulumi.runtime.test
    def test_previous_name_alias_keeps_parent(self, stack: AzureStack) -> pulumi.Output[None]:
        parent = pulumi.ComponentResource("test:index:Parent", "parent")
        sa = StorageAccount(
            stack=stack,
            config=StorageAccountConfig(name="alpha"),
            opts=pulumi.ResourceOptions(parent=parent),
        )

        def check(aliases: list[str]) -> None:
            assert len(aliases) == 1, aliases
            assert aliases[0].endswith(f"test:index:Parent${COMPONENT_TYPE}::st-workload")

        return _resolve_aliases(sa).apply(check)

    @pulumi.runtime.test
    def test_previous_name_alias_can_be_disabled(self, stack: AzureStack) -> pulumi.Output[None]:
        sa = StorageAccount(
            stack=stack, config=StorageAccountConfig(name="alpha"), legacy_alias=False
        )

        def check(aliases: list[str]) -> None:
            assert aliases == []

        return _resolve_aliases(sa).apply(check)

    @pulumi.runtime.test
    def test_accounts_get_distinct_component_urns(self, stack: AzureStack) -> pulumi.Output[None]:
        sa1 = StorageAccount(
            stack=stack, config=StorageAccountConfig(name="alpha"), legacy_alias=False
        )
        sa2 = StorageAccount(
            stack=stack, config=StorageAccountConfig(name="beta"), legacy_alias=False
        )

        def check(urns: list[str]) -> None:
            urn1, urn2 = urns
            assert urn1.endswith("::st-alpha"), urn1
            assert urn2.endswith("::st-beta"), urn2

        return pulumi.Output.all(sa1.urn, sa2.urn).apply(check)

    @pulumi.runtime.test
    def test_child_resource_names_do_not_depend_on_component_name(
        self, stack: AzureStack
    ) -> pulumi.Output[None]:
        """Child URNs carry the parent's type, not its name, and child names come from
        `config.name` and the stack, so renaming the component leaves the URNs of the Azure
        resources unchanged."""
        sa = StorageAccount(
            stack=stack,
            config=StorageAccountConfig(
                name="alpha",
                storage_containers=["data"],
                file_shares=[StorageAccountFileShareConfig(name="share")],
            ),
        )

        def check(urns: list[str]) -> None:
            assert all("st-alpha" not in urn for urn in urns), urns
            account, container, share = urns
            assert account.endswith("azure-native:storage:StorageAccount::stalphatestneu01")
            assert container.endswith("azure-native:storage:BlobContainer::stctr-data-test-neu-01")
            assert share.endswith("azure-native:storage:FileShare::stfs-share-test-neu-01")

        return pulumi.Output.all(
            sa.storage_account.urn,
            sa.storage_container[0].urn,
            sa.storage_shares["share"].urn,
        ).apply(check)


# ---------------------------------------------------------------------------
# create_storage_accounts
# ---------------------------------------------------------------------------


class TestCreateStorageAccounts:
    """The bases and `ContainerAppEnv` create their accounts here, so the alias rule lives in
    one place: only the account with legacy names keeps its old component's state."""

    def test_no_configs_creates_nothing(self, stack: AzureStack) -> None:
        assert create_storage_accounts(stack=stack, configs=[]) == []

    @pulumi.runtime.test
    def test_single_account_aliases_previous_component_name(
        self, stack: AzureStack
    ) -> pulumi.Output[None]:
        (sa,) = create_storage_accounts(stack=stack, configs=[StorageAccountConfig(name="alpha")])

        def check(args: list) -> None:
            urn, aliases = args
            assert urn.endswith(f"{COMPONENT_TYPE}::st-alpha"), urn
            assert len(aliases) == 1, aliases
            assert aliases[0].endswith(f"{COMPONENT_TYPE}::st-workload"), aliases[0]

        return pulumi.Output.all(sa.urn, _resolve_aliases(sa)).apply(check)

    @pulumi.runtime.test
    def test_several_accounts_get_distinct_unaliased_components(
        self, stack: AzureStack
    ) -> pulumi.Output[None]:
        """An unnamed legacy account is `st-{workload_name}` itself, so no account claims it."""
        parent = pulumi.ComponentResource("test:index:Parent", "parent")
        accounts = create_storage_accounts(
            stack=stack,
            configs=[
                StorageAccountConfig(name="alpha", legacy_names=False),
                StorageAccountConfig(legacy_names=True),
            ],
            opts=pulumi.ResourceOptions(parent=parent),
        )

        def check(args: list) -> None:
            urns, aliases = args
            assert urns[0].endswith(f"test:index:Parent${COMPONENT_TYPE}::st-alpha"), urns[0]
            assert urns[1].endswith(f"test:index:Parent${COMPONENT_TYPE}::st-workload"), urns[1]
            assert aliases == [[], []], aliases

        return pulumi.Output.all(
            pulumi.Output.all(*(sa.urn for sa in accounts)),
            pulumi.Output.all(*(_resolve_aliases(sa) for sa in accounts)),
        ).apply(check)

    @pulumi.runtime.test
    def test_only_the_named_legacy_account_aliases_the_previous_component_name(
        self, stack: AzureStack
    ) -> pulumi.Output[None]:
        """Pulumi fails an update when two resources claim the same existing alias; only one
        account of a list has legacy names, so only it claims `st-{workload_name}`."""
        accounts = create_storage_accounts(
            stack=stack,
            configs=[
                StorageAccountConfig(name="alpha", legacy_names=False),
                StorageAccountConfig(name="beta", legacy_names=True),
            ],
        )

        def check(aliases: list[list[str]]) -> None:
            assert aliases[0] == [], aliases
            assert len(aliases[1]) == 1, aliases
            assert aliases[1][0].endswith(f"{COMPONENT_TYPE}::st-workload"), aliases

        return pulumi.Output.all(*(_resolve_aliases(sa) for sa in accounts)).apply(check)

    @pulumi.runtime.test
    def test_stack_for_picks_each_accounts_stack(self, stack: AzureStack) -> None:
        accounts = create_storage_accounts(
            stack=stack,
            configs=[
                StorageAccountConfig(name="alpha", legacy_names=True),
                StorageAccountConfig(name="beta", legacy_names=False),
            ],
            stack_for=lambda config: stack.model_copy(update={"exports_prefix": config.name}),
        )

        assert [sa.stack.exports_prefix for sa in accounts] == ["alpha", "beta"]
