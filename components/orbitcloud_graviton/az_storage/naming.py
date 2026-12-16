"""Names of the resources inside storage accounts that share a parent.

The children of a storage account (file service properties, containers, tables, queues, file
shares and SFTP users) used to be named after the child alone, so two accounts under one
parent collided. An account now uses either:

- legacy names, exactly as before: `stctr-data-...`. A list has at most one such account, the
  one a stack deployed before the others were added; or
- scoped names, which put `{account}.` in front of the child part: `stctr-alpha.data-...`.

`StorageAccountConfig.legacy_names` picks one per account. An account alone in its list keeps
legacy names unless the flag is `false`; with several accounts every account must set it.

Azure allows no dot in container, share, queue, table, local user or storage account names,
so a scoped name never equals a deployed legacy name, and two scoped names are equal only for
the same account and child.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .storage_account import StorageAccountConfig

LegacyKey = tuple[str, ...]
"""A child's legacy name without the stack: `("BlobContainer", "data")`,
`("FileServiceProperties",)`, `("LocalUser", "data-bob")`. The accounts of a list share the
stack, so equal keys mean equal names."""


@dataclass(frozen=True)
class StorageAccountNaming:
    """How one account of a list names its children, and which earlier names they alias."""

    legacy: bool
    account: str | None
    legacy_account_keys: frozenset[LegacyKey] = field(default_factory=frozenset)
    """Legacy names the list's legacy account uses. A scoped account aliases its own legacy
    names except these: the legacy account owns them, and Pulumi rejects two resources that
    claim the same existing URN."""

    def __post_init__(self) -> None:
        if not self.legacy and not self.account:
            raise ValueError("A storage account with scoped resource names needs a name.")

    @property
    def component_alias(self) -> bool:
        """Whether the component aliases `st-{workload_name}`, its name before #245."""
        return self.legacy and self.account is not None

    def part(self, part: str) -> str:
        """The part of a child's name that identifies it: `data`, or `alpha.data` when scoped."""
        return part if self.legacy else self._scoped(part)

    def alias_parts(self, key: LegacyKey, part: str) -> list[str]:
        """The parts of the earlier names a child aliases, so its account can switch between
        legacy and scoped names without replacing it.

        An alias that matches nothing in the state does nothing.
        """
        if self.legacy:
            return [self._scoped(part)] if self.account else []
        return [] if key in self.legacy_account_keys else [part]

    def endpoint_secret(self, key: str) -> str:
        """The name of an app secret holding one of the account's endpoints."""
        return key if self.legacy else f"{self.account}-{key}"

    @property
    def role_assignment_prefix(self) -> str | None:
        """`IamAssignmentConfig.name_prefix` for the account's app role assignments."""
        return None if self.legacy else self.account

    @property
    def previous_role_assignment_prefixes(self) -> tuple[str | None, ...]:
        """Name prefixes the account's app role assignments had with the other kind of names."""
        if self.legacy:
            return (self.account,) if self.account else ()
        return (None,)

    def exports_prefix(self, explicit: str | None) -> str | None:
        """Stack output prefix: an explicit one, else the account name when scoped."""
        return explicit or (None if self.legacy else self.account)

    def _scoped(self, part: str) -> str:
        return f"{self.account}.{part}"


def _label(name: str | None, noun: str) -> str:
    return name if name is not None else f"the {noun.split()[-1]} without a name"


def resolve_legacy_names(
    accounts: Sequence[tuple[str | None, bool | None]], *, noun: str = "storage account"
) -> list[bool]:
    """Decide, for each `(name, legacy_names)` of one list, whether it keeps legacy names.

    Raises:
        ValueError: several accounts and a flag is missing, more than one account sets
            `true`, or an account without a name sets `false`.
    """
    if len(accounts) == 1:
        ((name, flag),) = accounts
        if flag is False and name is None:
            raise ValueError(
                f"A {noun} without a name cannot set legacy_names: false, because scoped "
                "resource names are built from the name. Give it a name, or remove "
                "legacy_names."
            )
        return [flag is not False]

    missing = [_label(name, noun) for name, flag in accounts if flag is None]
    if missing:
        raise ValueError(
            f"Several {noun}s share this parent, so set legacy_names on each: true on the "
            f"{noun.split()[-1]} that was deployed before the others were added (it keeps its "
            "resource names, endpoint secrets and outputs), false on the "
            f"{noun.split()[-1]}s you add. Missing on: {', '.join(missing)}."
        )

    legacy = [_label(name, noun) for name, flag in accounts if flag]
    if len(legacy) > 1:
        raise ValueError(
            f"Only one {noun} may set legacy_names: true, got: {', '.join(legacy)}. Keep it on "
            f"the {noun.split()[-1]} that was deployed before the others were added, and set "
            "false on the others."
        )

    if any(name is None and flag is False for name, flag in accounts):
        raise ValueError(
            f"A {noun} without a name must set legacy_names: true when several "
            f"{noun}s share a parent, because scoped resource names are built from the name; "
            "if another account in the list is the one already deployed, give this account "
            "a name instead."
        )

    return [bool(flag) for _, flag in accounts]


def legacy_keys(config: "StorageAccountConfig") -> frozenset[LegacyKey]:
    """The legacy names of the children an account config creates."""
    keys: set[LegacyKey] = set()
    if config.file_shares and config.smb_secure_defaults:
        keys.add(("FileServiceProperties",))
    keys.update(("BlobContainer", container) for container in config.storage_containers or [])
    keys.update(("Table", table) for table in config.storage_tables or [])
    keys.update(("Queue", queue) for queue in config.storage_queues or [])
    keys.update(("FileShare", share.name) for share in config.file_shares or [])
    keys.update(
        ("LocalUser", sftp_user_part(permission.container_name, user.username))
        for user in config.sftp_users or []
        for permission in user.containers
    )
    return frozenset(keys)


def sftp_user_part(container: str, username: str) -> str:
    return f"{container}-{username}"


def plan_storage_naming(
    configs: Sequence["StorageAccountConfig"],
) -> list[StorageAccountNaming]:
    """Resolve the names of every account in one list (accounts under one parent).

    Raises:
        ValueError: the `legacy_names` flags are missing or conflict (see
            `resolve_legacy_names`).
    """
    flags = resolve_legacy_names([(config.name, config.legacy_names) for config in configs])
    owned: Iterable[LegacyKey] = (
        key
        for config, legacy in zip(configs, flags, strict=True)
        if legacy
        for key in legacy_keys(config)
    )
    legacy_account_keys = frozenset(owned)
    return [
        StorageAccountNaming(
            legacy=legacy,
            account=config.name,
            legacy_account_keys=frozenset() if legacy else legacy_account_keys,
        )
        for config, legacy in zip(configs, flags, strict=True)
    ]
