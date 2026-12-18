# Scope Storage Child Resource Names per Account

> Status: implemented (issue #326, follow-up to #245). Where the implementation differs from the first draft of this design, the text below describes the implementation and "Changes during implementation" lists what changed and why.

## Overview
#245 gave every `StorageAccount` component its own Pulumi name (`st-{name}`). The resources inside the component still get the same names in every account: `FileServiceProperties` is `stfsp-{workload}-...`, blob containers are `stctr-{container}-...`, and tables, queues, file shares and SFTP users follow the same pattern. A child URN holds its parent's type chain but not the parent's name. So two accounts under one parent collide when both have file shares, or when they reuse a child name. #245 rejected the setups that always collide (`ContainerAppEnv` with several managed storages that define file shares, and `app_workload` with several accounts next to apps or jobs) and documented the rest as limitations.

This design gives the child resources of newly added accounts names that include the account name. The account a stack already has keeps all of its names. Whenever a list holds more than one account, the config must say which account that is.

## Goals
- Zero diff for every existing single-account stack whose config is unchanged: the same URNs, parents, inputs, endpoint secrets, role assignments and stack outputs. No replace and no alias renames beyond #245.
- Several accounts under one parent deploy:
  - child names are unique per account
  - each account has its own `FileServiceProperties`
  - CAE account names and storage names are unique
  - `app_workload` endpoint secrets and role assignments are named per account
- A stack that has one account and adds more leaves the first account's resources untouched. The config names that account explicitly.
- The library never decides from list position or list length which account owns an existing resource.

## User Stories
As a platform engineer, I want to add a second storage account with file shares to an app zone that already has one, without the first account's file shares, SMB hardening or outputs changing.

As an application developer, I want several storage accounts in one app workload, with each account's endpoint and role assignments reaching my apps under names I can tell apart.

## Background

### What still collides (origin/main, 0.101.0)
| Resource | Pulumi name today | Parent | Collides when |
|---|---|---|---|
| `FileServiceProperties` | `stfsp-{workload}-{env}-{loc}-01` | component | two accounts with `file_shares` (and `smb_secure_defaults`, the default) |
| `BlobContainer`, `Table`, `Queue`, `FileShare` | `stctr-` / `sttbl-` / `stq-` / `stfs-{child}-{env}-{loc}-01` | account resource | two accounts reuse a child name |
| `LocalUser` (SFTP) | `sftp-{container}-{user}` | account resource | two accounts reuse a container and user name |
| `app_workload` endpoint secrets | `blob-endpoint`, `tables-endpoint`, `file-endpoint`, `queue-endpoint` | ContainerApp/Job input | always, with two accounts and an app or job |
| `app_workload` role assignments | `iam-{app}-{role}-{env}-{loc}-01` | app | two accounts grant the same role |
| `app_zone`/`datazone` stack output | `storage_account` | stack | two accounts without `exports_prefix` (the last one wins) |
| CAE account name | `stcae{first 8 alnum of ManagedStorage.name}{env}001` | environment | two managed storages share that prefix |

The component and the `azure-native:storage:StorageAccount` resource are already named per account.

### Pulumi behaviour this design relies on
Each fact was checked in the locked SDK (pulumi 3.281.0, `.venv/.../pulumi/resource.py`, `runtime/resource.py`), in the engine (`pkg/resource/deploy/step_generator.go`; `getOldResource`, `generateAliases` and `inheritedChildAlias` are identical at tag v3.281.0 and on master), and in a local-backend experiment. The experiment used Pulumi CLI v3.280.0 and SDK 3.281.0 with component resources only.

1. **A child URN does not contain the parent's name.** The URN is `urn:pulumi:{stack}::{project}::{parent qualified type}${type}::{name}`. When the parent is renamed through an alias, its children keep their URNs. In the experiment, a parent renamed from `p` to `p2` with `Alias(name="p")` showed "4 unchanged".
2. **`Alias(name=X)` without `parent` means "under the current parent".** This is what renaming a child in place needs. This design never moves a child to another parent.
3. **An alias binds only if its URN exists in the previous state, and the resource's own URN is looked up first.** The new state records only an alias that matched (`aliasUrns = []resource.URN{alias}`). In the experiment, adding aliases to names that do not exist showed "4 unchanged", and the exported state was identical except for resource order, timestamps and source positions. Such an alias does nothing.
4. **Two registrations may not claim the same existing URN.** That covers two aliases, or one alias plus the resource's own URN. The engine raises "Duplicate resource alias ..." while the preview is generated. In the experiment, both the "double claim" and the "own URN plus alias" variants failed the preview. With `--skip-preview`, the first claim was applied before the second registration failed.
5. **Two registrations may alias the same URN when it is not in the state.** In the experiment, nothing happened.
6. **Inherited child aliases only come from a parent alias that matched.** The engine creates one alias per child from the parent alias that matched. When the child's name starts with the parent's name, it also swaps that prefix. Here the parent alias only changes the component name (`st-...`). No child name starts with it: `stctr-`, `stfsp-`, `sftp-` and `st{alnum}` all differ from `st-{name}`. So inherited aliases equal the child's own URN.
7. The SDK sends alias specs to the engine (feature `aliasSpecs`). Older CLIs instead get URNs that the SDK computes with the same logic (`all_aliases`).
8. SDK 3.281 has an experimental `ResourceOptions.state_migrations` that receives a resource's previous state. It needs CLI support and "may change" (see Alternatives).
9. **azure-native fails to create a resource that already exists** ("cannot create already existing resource"). The exception is singleton "default" resources such as `FileServiceProperties`. Those are written with PUT without that check, and deleting them resets the service to Azure defaults. So a container or share renamed without an alias fails loudly. A `FileServiceProperties` renamed without an alias silently loses its SMB hardening and share soft delete when the old one is deleted at the end of the update.
10. The Pulumi mock monitor builds URNs from the parent's last type only (`MockMonitor.make_urn`), and it never rejects duplicate URNs. Tests must record `request.parent` and check uniqueness themselves.

## Design

### 1. `legacy_names` per account
New field on `StorageAccountConfig`, and on CAE's `ManagedStorage`, which passes it through:

```python
legacy_names: bool | None = Field(
    default=None,
    description=(
        "Keep the resource names this account had before names were scoped per account. "
        "An account alone in its list keeps them unless this is false. With several "
        "accounts, set it on each: true on the account that was deployed before the others "
        "were added, false on the accounts you add."
    ),
)
```

| Accounts in the list | `legacy_names` | The account uses |
|---|---|---|
| one | unset or `true` | legacy names (exactly as today) |
| one | `false` (needs `name`) | scoped names |
| several | must be set on every account | `true`: legacy names (at most one account); `false`: scoped names |

An account without `name` has no name to scope by. It may only use legacy names, so in a list of several it must set `true`. A list has at most one unnamed account (#245), and at most one account with legacy names.

What an account uses depends only on its own flag, plus, when the flag is unset, on whether the account is alone. With several accounts the flag is always set, so the account keeps its setting when other accounts are added or removed.

### 2. Names
Legacy names are today's names. Scoped names put `{name}.` where the legacy name has the child (or workload) name:

| Resource | Legacy | Scoped (`name: alpha`) |
|---|---|---|
| `FileServiceProperties` | `stfsp-{workload}-test-neu-01` | `stfsp-alpha.{workload}-test-neu-01` |
| `BlobContainer` `data` | `stctr-data-test-neu-01` | `stctr-alpha.data-test-neu-01` |
| `Table` `events` | `sttbl-events-test-neu-01` | `sttbl-alpha.events-test-neu-01` |
| `Queue` `tasks` | `stq-tasks-test-neu-01` | `stq-alpha.tasks-test-neu-01` |
| `FileShare` `share` | `stfs-share-test-neu-01` | `stfs-alpha.share-test-neu-01` |
| `LocalUser` | `sftp-{container}-{user}` | `sftp-alpha.{container}-{user}` |
| endpoint secrets (`app_workload`) | `blob-endpoint`, ... | `alpha-blob-endpoint`, ... |
| role assignment (`app_workload`) | `iam-app-api-test-neu-01-storage-blob-data-contributor-test-neu-01` | `iam-alpha.app-api-test-neu-01-storage-blob-data-contributor-test-neu-01` (`name_namespace=alpha`) |
| stack output (`app_zone`, `datazone`) | `storage_account` | `alpha_storage_account` (`exports_prefix` still wins) |

These are not changed: the component (`st-{name}` / `st-{workload}`), the account resource (`name_for(StorageAccount, name)`), and the CAE environment storages (`caest-{storage}-{share}`, already per managed storage). (Example values were computed with `resource_namer`.)

**Why a dot.** Azure allows only lowercase letters, digits and single hyphens in container, share and queue names, and only letters and digits in table names. So a deployed legacy name never contains `{account}.` where a scoped name does, and the two can never be equal. For `FileServiceProperties`, the scoped part `{name}.{workload}` is always longer than the legacy `{workload}`. Two scoped names are equal only if both the account and the child are the same. A hyphen would not be safe: account `alpha` with container `data` would get `stctr-alpha-data-...`, which is the legacy name of a container called `alpha-data`, so an own URN or an alias could match someone else's resource. The same holds for role assignments, whose names are `iam-{app}-{role}-...` built by `fmt_name`, which turns every dot into a hyphen: with a hyphen, account `app` and app `api` give `iam-app-app-api-...`, the name of an app called `app-api` (the first draft did this; see "Changes during implementation"). With `{account}.` in front, and an account name of letters and digits only, a scoped role assignment name never equals one without a namespace or one in another account's namespace. Every one of these resources passes its Azure name explicitly (`container_name`, `table_name`, `queue_name`, `share_name`, `file_services_name="default"`, `username`), and role assignments get a generated GUID. So the dot only appears in Pulumi logical names, where it is allowed.

### 3. Aliases
1. **Legacy account with `name`:**
   - The component aliases `st-{workload}` (the #245 alias). This now also applies in a list of several, since only one account can be legacy. A stack upgraded straight from before 0.100.1 then keeps its component as well. The exception is a list with another account named like the workload: its own component is `st-{workload}`, so `create_storage_accounts` passes `legacy_alias=False` (two claims on one URN fail the update). On state from before 0.100.1 that account then takes over the old component's state entry and the legacy account gets a new component; its resources keep their URNs (fact 1) and are re-parented. A local engine replay kept every id, in both list orders.
   - Each child aliases its own scoped name. That alias does nothing unless the account used scoped names before: its flag was switched to `true`, or `false` was removed from the last account left in a list. The name contains `{name}.`, so it can only belong to this account.
   - Its `app_workload` role assignments alias their names in its namespace (`iam-{name}.{app}-...`) for the same reason (section 6).
2. **Scoped account:** each child that can be aliased declares an alias to its legacy name. These children are `FileServiceProperties`, containers, tables, queues, shares, SFTP users and `app_workload` role assignments. The alias is skipped when the list's legacy account produces the same legacy name. Effects:
   - An account deployed with legacy names moves to its scoped names by alias, with no replace. Examples: accounts from a 0.100.1–0.101.0 stack with several accounts, and a lone account switched to `false`.
   - For an account that never had legacy names, the alias matches nothing (fact 3).
   - The legacy account owns the names it shares with other accounts, so no scoped account claims them. Otherwise every update would fail (fact 4).
3. **Legacy names shared by scoped accounts:** when no legacy account produces a shared name, every account that has it declares the alias.
   - If none of them owned the resource, which is the normal case for accounts added with `false`, nothing happens (fact 5).
   - If one of them did (the flags are wrong: a deployed account set to `false` next to a new account with the same file shares or container name), Pulumi stops the preview with "Duplicate resource alias ... stfsp-{workload}-...". The user then sets `true` on the owner. Without these aliases, the `FileServiceProperties` of the deployed account would be reset silently (fact 9).
   - The check is order-independent in a preview. With `--skip-preview`, the first claim is applied before the error (fact 4). The guide says to preview.

Endpoint secrets and stack outputs are not resources and cannot be aliased. Only a legacy account keeps them, which is why the config must say which account that is (section 1).

### 4. Validation
Checks run when the config loads (`UniqueStorageAccountConfigs`, `ContainerAppEnvConfig`, `AppWorkloadConfig`). `create_storage_accounts` repeats the list checks before it registers anything, for library callers.

Kept from #245: unique `name`, at most one unnamed account, `name` matches `^[a-z0-9]{3,24}$`.

New:
- **V1** Several accounts: every account sets `legacy_names`. The message tells both upgrade paths apart: "Several storage accounts share this parent, so set legacy_names on each, true on at most one. If the stack has deployed one of these accounts, set true on it and false on the accounts you add. If the stack already has several of these accounts (deployed with 0.100.1 to 0.101.0), the accounts set to false keep their resources, renamed through aliases, but the storage_account output moves to the account set to true: set it on the account whose storage_account output other stacks read, which without exports_prefix is the last account in the list, or give the accounts exports_prefix and update those stacks. A stack that has none of them yet may set false on all. Missing on: alpha, beta." For managed storages the second part says that every storage keeps its own `cae_storage_{name}` output, so any one may be set to `true`.
- **V2** At most one account sets `true`, with the same guidance.
- **V3** An account without `name` cannot set `false`. In a list of several it must set `true`. The message adds: "if another account in the list is the one already deployed, give this account a name instead."
- **V4** (`app_workload`) Storage endpoint secret names must not equal a secret key defined on an app or job. The legacy account's role assignments must not get the name of one from an app's or job's `azure_permissions` (same role, no `name_prefix`). Scoped accounts' assignments cannot: their names are in the account's namespace. `deploy()` also checks the complete names of all apps' (and all jobs') role assignments, storage and own, before it creates any app: two equal names fail with a message naming them. Such configs cannot deploy today either.
- **V5** (`ContainerAppEnvConfig`):
  - `ManagedStorage.name` values are unique.
  - Account names are unique. Each is the new `ManagedStorage.account_name` (validated like `StorageAccountConfig.name`) or the derived `stcae{first 8}{env}001`. The message suggests `account_name`. The config check compares overrides and 8-character prefixes. `ContainerAppEnv` validates the full names (which need `env`) before it creates any account.
  - Environment storage names are unique after normalisation (`{storage}-{share}`, lowercased, `_` to `-`, at most 50 characters).
  - V1–V3 apply to managed storages.

Removed, since names no longer collide:
- `AppWorkloadConfig.validate_storage_accounts`, which rejected several accounts with apps or jobs.
- `ContainerAppEnvConfig.one_storage_with_file_shares`.

Not checkable: whether the account set to `true` really is the deployed one. If the wrong account is flagged, its legacy names match the other account's resources, and the preview shows a replace of containers, shares, `FileServiceProperties` or role assignments. The upgrade guide says to stop at that point. The same happens when `true` moves from one deployed account to another in one update: the new legacy account's names are the old one's in the state. A local engine replay of that swap (alpha `true` and beta `false`, both with one child of each kind) planned 6 creates, 6 deletes and 6 replaces. The guide therefore moves it in two updates (section "Upgrade guide").

### 5. Stack outputs
- A legacy account exports as today: under `storage_account`, or `{exports_prefix}_storage_account`.
- A scoped account defaults `exports_prefix` to its `name`, which gives `alpha_storage_account`. An explicit `exports_prefix` still wins.
- `app_workload` already exports every named account as `{name}_storage_account` (`stack_for`), and that stays the same.
- CAE storages keep their explicit `cae_storage_{name}` prefix.

### 6. app_workload
- Endpoint secrets: the legacy account keeps `blob-endpoint`, `tables-endpoint`, `file-endpoint` and `queue-endpoint`. Scoped accounts produce `{name}-blob-endpoint` and so on (via `StorageAccount.endpoint_secrets()`). Apps read them through `env_secrets`.
- Role assignments: scoped accounts set `IamAssignmentConfig.name_namespace={name}`, which `role_assignment_name()` puts in front with a dot (`iam-{name}.{app}-{role}-...`, section 2). Both namespace fields are internal and hidden from the stack schema (`SkipJsonSchema`), and accept lowercase letters and digits only. `previous_name_namespaces: list[str | None]` holds the namespaces the assignment had with the other kind of names (`None` for none): a scoped account passes `[None]`, a named legacy account `[name]`, an unnamed one nothing. `ContainerApp._azure_permissions` turns each into `pulumi.Alias(name=...)`, built with `role_assignment_name()` (shared with `iam_assignment`). It skips every alias that equals a name an assignment has now: one of the same app, or one of the other apps (jobs) under the same parent, whose assignments have the same parent type chain. `deploy()` computes those names with `role_assignment_names(stack, config)` and passes them as `sibling_role_assignment_names`. That covers the legacy account granting the same role, an app that defines the same assignment itself, and another app's own assignment with that name, all of which would otherwise fail the preview (fact 4) or claim another app's assignment. With the alias, a deployed account switched to `false` (or back) keeps its assignments. Without it, Azure would reject the new assignment with `RoleAssignmentExists`.
- V4 compares the legacy account's roles, normalised like `fmt_name`, with the roles of app and job `azure_permissions` that have no `name_prefix`. Scoped accounts' names cannot clash (section 2); `deploy()` checks the complete names of all assignments. Endpoint secret names come from `endpoint_secret_names(config, naming)`, which follows the SKU and kind rules of `StorageAccount.get_endpoints` (a test keeps the two in step).

### 7. ContainerAppEnv
- `ManagedStorage` gains two fields:
  - `legacy_names`, passed to the account config.
  - `account_name`, an override for the derived `stcae{8}{env}001`. It also helps when `env` is longer than 8 characters and the derived name breaks the 24-character limit.
- Accounts are still created through `create_storage_accounts` under the environment. A single managed storage stays legacy and unchanged.
- The config check (V5) cannot know `env`, so it compares derived names by their 8-character prefix and reports them as `stcae{prefix}{env}001`. `ContainerAppEnv` checks the full names, overrides against derived ones, before it creates any account, with the same message: "Managed storages data, logs get the same storage account name stcaedatatest001; set account_name on all but one of them."
- Each account with file shares gets its own `FileServiceProperties`, so several managed storages with shares work.

### 8. API sketch
As implemented:

```python
# az_storage/naming.py (new; StorageAccountNaming and plan_storage_naming exported from az_storage)
@dataclass(frozen=True)
class StorageAccountNaming:
    legacy: bool
    account: str | None                       # config.name; required when not legacy
    legacy_account_keys: frozenset[LegacyKey] = frozenset()  # scoped accounts do not alias these
    component_alias: bool                     # property: legacy and named -> alias st-{workload}
    def part(self, part) -> str               # "data" or "alpha.data"
    def alias_parts(self, key, part) -> list[str]
    def endpoint_secret(self, key) -> str     # "blob-endpoint" or "alpha-blob-endpoint"
    role_assignment_namespace: str | None     # property
    previous_role_assignment_namespaces: tuple[str | None, ...]  # property
    def exports_prefix(self, explicit) -> str | None

def resolve_legacy_names(accounts: Sequence[tuple[str | None, bool | None]], *, noun="storage account",
                         several_deployed=SEVERAL_DEPLOYED_ACCOUNTS) -> list[bool]:
    """Section 1 for (name, legacy_names) pairs; ValueError for V1-V3. Also used for managed storages."""

def legacy_keys(config: StorageAccountConfig) -> frozenset[LegacyKey]
def plan_storage_naming(configs: Sequence[StorageAccountConfig]) -> list[StorageAccountNaming]

# LegacyKey identifies a legacy name without the stack: ("FileServiceProperties",),
# ("BlobContainer", "data"), ("LocalUser", "data-bob"), ... All accounts of a list share
# the stack, so equal keys mean equal names.

# az_storage/storage_account.py
StorageAccount(stack, config, opts=None, *, legacy_alias=True, naming=None)
# naming=None plans [config] as a lone account (direct use). legacy_alias keeps its #245
# meaning and only applies to a named legacy account.
create_storage_accounts(stack, configs, opts=None, *, stack_for=None)  # checks and plans the list;
# legacy_alias=False when another account is named like the workload
StorageAccount.endpoint_secrets() -> dict[str, pulumi.Output[Any]]
StorageAccount.role_assignment_namespace -> str | None
StorageAccount.previous_role_assignment_namespaces -> tuple[str | None, ...]
endpoint_secret_names(config, naming) -> list[str]   # V4, without creating the account

# az_iam/assignment.py
IamAssignmentConfig.name_namespace: SkipJsonSchema[NameNamespace | None] = None  # ^[a-z0-9]+$
IamAssignmentConfig.previous_name_namespaces: SkipJsonSchema[list[NameNamespace | None]] = []
role_assignment_name(stack, role, name_prefix=None, namespace=None) -> str

# az_app/container_app.py
role_assignment_names(stack, config) -> list[str]   # what ContainerApp names config.azure_permissions
ContainerApp(stack, config, opts=None, *, sibling_role_assignment_names=())

# az_app/containerapp_env.py
ManagedStorage.legacy_names: bool | None
ManagedStorage.account_name: str | None   # ^[a-z0-9]{3,24}$
```

## Alternatives considered
- **Scope every account's child names and alias the legacy names, single-account stacks included.** Rejected. Every existing stack would rename all of its children in the state, which breaks the zero-diff goal. The alias to a legacy name still has to go to one account per list (fact 4), so a flag is needed anyway.
- **Keep legacy names as the default everywhere and scope only the accounts that opt in.** This is stable and changes nothing until someone opts in. It was still rejected:
  - It makes the colliding scheme the default for new stacks with several accounts.
  - The decision moves from the moment an account is added (when nothing depends on its names yet) to the moment a later change first collides, for example file shares added to a second account. At that point the account has to switch, and its endpoint secrets and outputs change under the apps and stacks that read them.
  - It also allows several legacy accounts, so the account the stack already had is never named explicitly.
- **Default by list length (one account legacy, several scoped, no flag), moving unshared legacy names by alias.** Rejected:
  - When the flag is forgotten, the secrets and outputs that cannot be aliased change silently.
  - With a shared `FileServiceProperties` name, there is no safe choice for the program.
  - Removing accounts would flip names back.
  - In practice almost every list with several accounts would still need a flag (every account produces `storage_account` and, with apps, `blob-endpoint`).
- **Three values instead of a boolean (`legacy` / `migrate` / `new`).** The first draft used this to tell "deployed with legacy names" from "added scoped". Engine fact 4 does the same job for resources: two scoped accounts both declare the shared alias, and the engine refuses if one of them owns it. The boolean is enough, and it matches the issue.
- **Read ownership from state.** `state_migrations` is experimental, needs a recent CLI, and would make every user's CLI version a hard requirement. A self-`StackReference` to the previous outputs breaks on the first deploy, with `skip_exports` and without permissions, and its values arrive too late to choose resource names. Both were rejected. Revisit `state_migrations` once it is stable.
- **Documented two-step upgrade, with no flag.** Step one moves the lone account to scoped names while it is still alone; step two adds the others. Rejected as the main mechanism:
  - The program still has to be told to do step one, which means a flag.
  - Skipping step one cannot be detected.
  - Every growing stack would change the first account's secrets and outputs.

  It stays available: `legacy_names: false` on a lone account moves it by alias.
- **Hyphenated scoped names (`stctr-alpha-data`).** They read better, but they can equal another container's legacy name (section 2). Rejected.
- **Name by list position or add a collision suffix (`-2`).** Rejected: reordering the list renames resources.
- **A separate component type for scoped accounts.** Rejected: scoped accounts still need unique names among themselves, and moving to the new type needs type aliases. Nothing is gained.
- **`retain_on_delete` on `FileServiceProperties` to make the reset harmless.** Rejected: it cannot be added to the existing resource without changing the state of every stack, and it does nothing for the other resources.
- **Keep the #245 rejections.** Rejected: it does not resolve the issue.

## Upgrade guide
| Starting point | Config change | Expected preview |
|---|---|---|
| One account (any version) | none | no changes |
| One account, adding more | existing account `legacy_names: true`, new accounts `false` | creates for the new accounts only. For state from before 0.100.1, also the component renamed through the alias, or created anew when a new account is named like the workload (section 3.1). |
| Several accounts deployed with 0.100.1–0.101.0 | `true` on the account whose `storage_account` output other stacks read: without `exports_prefix` that is the last account in the list, since every account exported `storage_account` and the last export won. `false` on the others. Or give the accounts `exports_prefix` and update the stacks that read `storage_account`. Taking "the account deployed first" instead would silently point `storage_account` at another account. | no creates or deletes. The `false` accounts' children are renamed through aliases, and they get new `{name}_storage_account` outputs. Any choice keeps the resources (their legacy names were disjoint, or the stack could not deploy); only the output follows the flag. |
| Move a legacy account to scoped names | `false` (alone, or next to accounts that do not share its legacy names) | renames only. Its endpoint secrets and output key change: update `env_secrets` and stack references. |
| Move legacy names from alpha to beta | two updates: first `false` on every account, then `true` on beta. Never both flags in one update (section 4, "Not checkable"). | renames only in both. Between them no account has `blob-endpoint`, ... or `storage_account`: point `env_secrets` and stack references at `alpha-…`/`beta-…` and `{name}_storage_account` before the first update. After the second, beta has the legacy secrets and `storage_account`, and loses `beta-blob-endpoint`, ... and (in `app_zone`/`datazone`) `beta_storage_account`. A local engine replay kept all 12 child ids, and all 14 with an app's and a job's role assignments. |
| Several accounts down to one | keep the remaining account's flag | deletes of the removed accounts only |
| Preview shows a replace of a container, share, table, queue, `FileServiceProperties` or role assignment | `true` is on the wrong account | stop and move `true` |
| Preview fails with "Duplicate resource alias" | two `false` accounts claim a resource from before | set `true` on the account that owns it |

## Functional Requirements

### Must Have (P0)
- [x] `legacy_names` on `StorageAccountConfig` and `ManagedStorage`, resolved as in section 1 by one tested pure function used by validators and `create_storage_accounts`
- [x] Scoped names as in section 2. Legacy names are byte-for-byte unchanged.
- [x] Aliases as in section 3: the component alias goes to the legacy account, legacy accounts alias their scoped names, and scoped accounts alias legacy names the legacy account does not have
- [x] One `FileServiceProperties` per account with file shares, under its own name
- [x] V1–V3, and removal of the two #245 rejections
- [x] `app_workload`: per-account endpoint secrets and role-assignment prefixes, plus the role-assignment alias plumbing
- [x] `ContainerAppEnv`: several managed storages with file shares, `account_name`, V5
- [x] Stack outputs as in section 5
- [x] Regression snapshot proving zero diff for single-account configs (Test Plan, T0)

### Should Have (P1)
- [x] V4 (`app_workload` secret and role-assignment clashes with app-defined entries)
- [x] `az_storage` README "Naming and multiple storage accounts" rewritten around the upgrade guide, with a two-account example.
- [ ] Base examples show two accounts. Not done: the `development/` stacks are deployed examples, and changing their account lists would change those stacks.

## Non-Functional Requirements
- **Backwards compatibility:** single-account configs (unset flag): zero diff. Proven by T0 together with facts 3 and 6. The only change to what is registered is one alias per child of a named account, and per `app_workload` storage role assignment of a named account, pointing to a scoped name that no such stack has.
- **Breaking:** a config with several accounts, valid in 0.100.1–0.101.0, must add `legacy_names`. Until it does, it fails validation; nothing is deployed differently. Commit with `!` and a `BREAKING CHANGE` footer.
- **Security:** every account keeps its own SMB hardening and share soft delete. Wrong flags fail the preview instead of silently resetting them.
- **Performance:** none.

## Edge Cases & Error Handling
| Scenario | Expected Behavior |
|---|---|
| One account, flag unset | legacy names, identical registrations except the scoped-name aliases on children (and on `app_workload` role assignments) of a named account (they do nothing) |
| One unnamed account with `false` | validation error (V3) |
| Two accounts, a flag missing | validation error naming the accounts (V1) |
| Two accounts with `true` | validation error (V2) |
| Unnamed account next to a named one | the unnamed account must be `true` (V3) |
| Legacy and scoped accounts both with file shares and container `data` | `stfsp-{w}` / `stfsp-beta.{w}`, `stctr-data` / `stctr-beta.data`. The scoped account does not alias the shared legacy names. |
| Two scoped accounts with file shares, no legacy owner in state | both alias `stfsp-{w}`, which does nothing; each gets its own `FileServiceProperties` |
| Two scoped accounts, one owned `stfsp-{w}` (wrong flags) | the preview fails with "Duplicate resource alias"; no Azure change |
| `true` on the account that was added (wrong flags) | the preview shows a replace of the other account's resources. Not detectable by the program; documented. |
| Pre-0.100.1 state, adding a second account with flags | the legacy account's component claims `st-{workload}`; no component replace (better than #245) |
| Pre-0.100.1 state, adding an account named like the workload | the legacy account does not alias `st-{workload}`, which is the new account's own component name; the legacy account gets a new component and keeps every resource |
| `true` moved from alpha to beta in one update | creates, deletes and replaces of both accounts' children; documented, not detectable. Two updates rename only |
| `app_workload`, account `app`, apps `api` and `app-api` | the assignments of `api` in namespace `app` are `iam-app.app-api-...`, distinct from `app-api`'s `iam-app-app-api-...`; no alias names another app's assignment |
| An app's own permission with `name_prefix` naming it like another app's storage assignment | `deploy()` rejects the equal names; an alias to such a name is skipped |
| `app_workload`, two accounts, apps reading `blob-endpoint` | the legacy account keeps `blob-endpoint`; the other gets `beta-blob-endpoint` |
| App defines a secret `beta-blob-endpoint` | validation error (V4) |
| CAE storages `datastore1` and `datastore2` | validation error suggesting `account_name` (V5) |
| CAE storages `a-b` + share `c` and `a` + share `b-c` | validation error: both make the environment storage `a-b-c` (V5) |

## Affected Components
- `components/orbitcloud_graviton/az_storage/storage_account.py`: `legacy_names` field, names, aliases, `endpoint_secrets()`, export prefix, `create_storage_accounts` planning and checks
- `components/orbitcloud_graviton/az_storage/naming.py` (new): `plan_storage_naming`, legacy keys
- `components/orbitcloud_graviton/az_storage/__init__.py`, `README.md`
- `components/orbitcloud_graviton/az_app/containerapp_env.py`: `ManagedStorage.legacy_names` / `account_name`, V5, removal of `one_storage_with_file_shares`
- `components/orbitcloud_graviton/az_app/container_app.py`, `components/orbitcloud_graviton/az_iam/assignment.py`: role-assignment alias plumbing, `role_assignment_name()`
- `bases/orbitcloud_graviton/app_workload/app_workload_base.py`: per-account secrets and prefixes, V4, removal of `validate_storage_accounts`
- `bases/orbitcloud_graviton/{app_zone,datazone}`: nothing beyond the list type; outputs come from the component
- Tests under `test/components/orbitcloud_graviton/{az_storage,az_app,az_iam}` and `test/bases/orbitcloud_graviton/{app_zone,datazone,app_workload}`; the recorder in `test/resource_recorder.py`; T0 in `test/bases/orbitcloud_graviton/test_storage_resource_names.py` with its snapshot `storage_resource_names.json`

## Test Plan

### T0 Regression snapshot (first commit, recorded on origin/main)
Goal: prove that single-account configs register exactly what they register today.

- **Recorder** (`test/resource_recorder.py`): wraps `pulumi.runtime.mocks.MockMonitor.RegisterResource` and records, per registration:
  - the URN and the parent's URN as the engine computes them (the parent's full type chain), and the alias spec names that carry a `name`, with the URNs they would claim. azure-native's own version-type aliases are dropped. The mock's own URNs keep only the parent's last type, which reports false duplicates: in `app_zone`, the resource-group account and the managed-storage account both have `stfsp-workload-...` under different type chains.
  - Every input as the engine receives it, secrets marked (`{"<secret>": value}`): the Azure names, `accountName`, `resourceGroupName`, role `scope`, `principalId` and `roleDefinitionId`, app secrets with their values, environment storage account keys, ...
  - The options that decide replaces and deletes (`deleteBeforeReplace`, `protect`, `ignoreChanges`, ...).
  - For `azure-native:app:ContainerApp`/`Job`: `configuration.secrets[].name` and every container's `env[].secretRef`.
  - Export keys and resolved export values (with secret marking; a key exported twice keeps the last value, as Pulumi does), by monkeypatching `pulumi.export`.
- **Mocks:**
  - `StorageAccount` returns its account name as `name` and endpoints built from it (`https://{account}.blob...`, `microsoftEndpoints` and `internetEndpoints` with their routing suffixes), so a child or secret built from the wrong account shows. Resource groups, apps, jobs and environments return their Azure name.
  - `listStorageAccountKeys` returns a key per account.
  - Apps return `identity.principalId`.
  - `pulumi:pulumi:StackReference` returns a `containerapp_env` output.
  - `orbitcloud_graviton.az_iam.assignment.get_role_id_by_name` is patched to a role-specific id; it otherwise calls Azure.
  - `set_mocks(..., organization=...)`, `chdir(tmp_path)` (because `deploy()` writes `.stack_schema.json`), and cleared `get_azure_stack`/`get_entra_stack`/`known_stacks` caches.

  A probe of `app_workload.deploy()` under this setup recorded the resource group, component and alias, account, `FileServiceProperties`, container, share, ContainerApp, its secrets and its role assignment.
- **Matrix:**
  - `StorageAccount` and `create_storage_accounts` under a parent component, each with an unnamed and a named account. Children: two containers, table, queue, two shares, an SFTP user on two containers, `smb_secure_defaults` true and false, Standard and Premium SKUs.
  - `app_zone.deploy()` and `datazone.deploy()`, each with an unnamed and a named account with those children; `app_zone` also with one managed storage with two shares.
  - `ContainerAppEnv` with one managed storage with two shares.
  - `app_workload.deploy()` with one Standard account (blob, queue and table permissions), one app and one job, unnamed and named.
  - Since the review: 15 more cases, with an explicit account and stack `exports_prefix`, SFTP enabled, hierarchical namespace, SMB defaults on and off, two apps (one with its own `azure_permissions`) and a job, and account `app` with apps `api` and `app-api`. 27 cases in all.
- **Golden file:** a JSON snapshot generated on origin/main (behind an opt-in environment variable), reviewed, and committed with the test. The test passes on main. It was regenerated on origin/main when the recorder started recording inputs, options and export values.
- **After the change:** type, name, parent, every input, the replace and delete options, component aliases, secret names and references, export keys and export values stay identical. A resource may gain exactly one alias, which must be its own scoped name (`{name}.` inserted, for role assignments too), and must not occur anywhere in the golden file. All recorded URNs are unique, and no alias claims another registration's URN. A mutation that changes every container's Azure name (`container_name`) fails 26 of the 27 cases; the recorder before inputs were recorded let it pass.

### T1 Naming plan (pure unit tests)
- Resolution: lone unset, `true` and `false`; several accounts require every flag (V1); at most one `true` (V2); unnamed accounts (V3).
- Name formats for every row of the section 2 table. Legacy names equal today's names.
- Disjointness, parametrized:
  - no scoped name equals a legacy name, including `alpha` + `data` against a container `alpha-data`;
  - two scoped names are equal only for the same account and child.
- Alias plans:
  - a legacy account claims the component alias and aliases its scoped names;
  - a scoped account aliases legacy names except those the legacy account also produces;
  - shared names without a legacy owner are aliased by every account that has them.

### T2 Components (recorder)
- Legacy + scoped and scoped + scoped accounts under one parent, both with share `s`, container `data` and file shares: every URN is unique, there is one `FileServiceProperties` per account, and aliases follow the plan.
- Exports: `storage_account` and `beta_storage_account`, or the explicit prefix.
- `StorageAccount` used directly (no `naming`) behaves as a lone account.

### T3 Bases
- `app_zone`/`datazone`/`app_workload`: errors for V1–V3 with their messages. Several accounts next to apps and jobs are accepted with flags (the old rejection test becomes an acceptance test).
- `app_workload`: secrets `blob-endpoint` and `beta-blob-endpoint`; role assignments per account with the alias on the scoped one; V4.

### T4 ContainerAppEnv
- Two managed storages with shares are accepted with flags (this replaces `test_two_managed_storages_with_file_shares_rejected`): separate `FileServiceProperties`, environment storages and exports.
- V5: duplicate names, the 8-character prefix collision with an `account_name` fix, normalised storage-name collisions. `account_name` is used as the account name.

### T5 Engine check (no Azure)
`test/bases/orbitcloud_graviton/test_storage_upgrades_engine.py` replays recorded registrations in a real Pulumi engine with a local file backend (`test/pulumi_engine.py`): components keep their types, the data-bearing leaves become dynamic resources with random ids that are replaced when their recorded inputs change, so no provider plugin is needed. It runs when the `pulumi` and `uv` executables are on PATH and is skipped otherwise (as in CI). It checks:
- the direct move of `true` from alpha to beta plans 6 creates, 6 deletes and 6 replaces, and the two-update move renames only and keeps every id;
- a stack from before 0.100.1 that adds an account named like the workload keeps every id of the existing account;
- adding app `api` next to app `app-api` (account `app`) only creates the new app's assignments.

The original component-only experiment for the facts above:
1. Write a component-only Python program.
2. Set `PULUMI_BACKEND_URL=file://...` and `PULUMI_CONFIG_PASSPHRASE`, and use a pip-seeded venv with pulumi 3.281.
3. Check these variants:
   - base
   - inert aliases: unchanged, identical state
   - move: rename only
   - double claim, and own URN plus alias: "Duplicate resource alias"
   - double alias to a missing URN: no effect
   - parent rename: unchanged

Repeat it when the CLI or SDK is upgraded across a minor version that touches aliases.

## Implementation Commits
1. `test(az_storage): pin resource names of single-account storage stacks` (T0, the recorder and the golden file; passes on main)
2. `feat(az_iam): alias role assignments to the names of earlier name prefixes`: `role_assignment_name()`, `IamAssignmentConfig.previous_name_prefixes`, `ContainerApp` aliases (later reworked into name namespaces; see "Changes during implementation")
3. `feat(az_storage)!: name storage child resources per account`: naming plan, component, V1–V5, outputs, `app_workload` secrets and role-assignment prefixes, `ManagedStorage` fields, T1–T4, README. The `BREAKING CHANGE` footer says that lists of several accounts must set `legacy_names`.

The draft planned separate commits for `app_workload` and `ContainerAppEnv`. Once a list of several accounts needs flags, the #245 tests of those two setups fail until their callers pass the flags, so they ship with the storage change.

## Changes during implementation
- **Role assignments of a named legacy account alias their scoped names**, like its other children (section 3.1). The plumbing field is a list of earlier namespaces (`previous_name_namespaces: list[str | None]`) instead of `alias_without_name_prefix: bool`, so it carries both directions.
- **The alias skip rule for role assignments covers all apps**, not the list: an alias is skipped when an assignment of the same app, or of another app (job) under the same parent, has that name now. The first implementation only looked at the same app.
- **Scoped role assignments are named in a namespace, `iam-{name}.{app}-...`** (`IamAssignmentConfig.name_namespace` and `previous_name_namespaces`), not with `name_prefix` (`iam-{name}-{app}-...`). A review found that the hyphen made the names ambiguous: with account `app`, adding app `api` next to app `app-api` gave the new assignments the alias `iam-app-app-api-...`, the existing assignment of `app-api`, so Pulumi failed the update with "Duplicate resource URN ... conflicting with alias" (and `delete_before_replace` makes a partial update unsafe). A scoped account `app` next to a legacy one also gave app `api` the legacy names of app `app-api`. With the dot the names are disjoint by construction, and V4 no longer compares `(name_prefix, role)` pairs of scoped accounts.
- **The component alias is skipped when another account is named like the workload** (section 3.1). The review found that a stack from before 0.100.1 adding an account named like the workload failed with "Duplicate resource URN ... conflicting with alias". Rejecting that config was considered, but it would also reject the second step of the two-step route (upgrade the existing account alone, then add the new one), which has the same config and works.
- **The upgrade guidance tells the two upgrades apart**: adding accounts to a stack with one (that account keeps legacy names) and a stack that already has several (the account whose `storage_account` output other stacks read, the last one without `exports_prefix`). The first wording, "the account deployed first", would have moved `storage_account` to another account for the second kind of stack.
- **T0 records inputs, options and export values**, with mocks that return each account's own name and endpoints. A review showed that changing every container's Azure name left the first snapshot passing.
- **`resolve_legacy_names` takes `(name, flag)` pairs**, so `ContainerAppEnvConfig` applies V1–V3 to managed storages with the same code and messages ("Several managed storages share this parent...").
- **`endpoint_secret_names(config, naming)`** gives V4 the secret names without creating the account.
- **T0 records engine URNs** and runs the real `app_zone`/`datazone` `deploy()` (section T0).

## Out of Scope
Unrelated problems found while studying this; each needs its own issue:
- **Storage private endpoints cannot deploy.** `StorageAccount._private_endpoints` passes resource *classes* as `target_resource`, so `PrivateEndpoint` fails with `AttributeError: type object 'BlobContainer' has no attribute '_name'` (verified with a probe). A fix should name endpoints from the account resource name (already per account) plus the sub-type, because every sub-type currently gets the same `pep-` name.
- **SFTP users with several containers.** One `LocalUser` resource is created per (container, user), so a user with two containers is two resources writing the same Azure local user. Scoped names keep this structure.
- **Other issues:**
  - In `app_workload.deploy()`, `app_secrets` accumulates across apps (the second app also gets the first app's secrets), and `perms.extend` changes the config's lists in place.
  - `app_zone`/`datazone` call `model_copy(update={"log_workspace_id": ...})` on `StorageAccountConfig`, which has no such field (the call has no effect).
- **Pattern elsewhere:** auditing other components for the same naming pattern.

## Dependencies
- None new. Pulumi CLI support for alias specs is already required by #245.

## Open Questions
1. Field shape: implemented as `legacy_names: bool | None`, as proposed.
2. Scoped-name aliases on unset lone accounts: implemented as proposed (every named legacy account declares them). T0 shows they are the only registration change; by fact 3 they leave the state unchanged. Not verified against a real Azure preview in this change.
3. Role-assignment alias plumbing: implemented as a schema-hidden `IamAssignmentConfig` field, as proposed.
4. Should a later major release also accept `legacy_names` unset in lists of several accounts that have no shared names? The rule would be easier to relax than to tighten. Still open.

## Acceptance Criteria
- The T0 snapshot passes unchanged before and after the change
- `app_zone` and `datazone` with two accounts that both have file shares and container `data`, with flags set: unique URNs, one `FileServiceProperties` per account, outputs `storage_account` and `{name}_storage_account`
- `app_workload` with two accounts, an app and a job: the legacy account's secrets and role assignments are unchanged, and the other account's are prefixed
- `ContainerAppEnv` with two managed storages with file shares deploys under mocks; colliding account or storage names are rejected
- Missing or conflicting flags produce the V1–V3 messages
- `uv run ruff check`, `uv run ruff format --check`, `uv run pyright` and `uv run pytest` pass
