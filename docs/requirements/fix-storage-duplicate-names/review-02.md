# Review 02

> Status: addressed
> Date: 2026-12-16
> Reviewer: Code Review Agent
> Verdict: REQUEST CHANGES

Re-review against current `main` (the branch was ~10 months behind and has been brought up to date by merging `main`).

## Previous Review Status

- [x] Review 01 suggestions -- addressed, see the Developer Response in [review-01](review-01.md).

## New Findings

### Critical (Must Fix)

- **[components/orbitcloud_graviton/az_storage/storage_account.py] Making `name` required forces data loss on stacks that omitted it.** `name` is passed straight to `account_name`. When it is omitted, Azure Native generates the account name, and the account's Pulumi name comes from `name_for(StorageAccount, workload_name)`. A consumer forced to add `name` changes both the `account_name` input (replace) and the logical name of the `azure-native:storage:StorageAccount` child (new URN, so create plus delete). Either path deletes the existing account and its data. There is no safe migration short of hand-written aliases.

  **Response:** `name` is optional again (`str | None = None`). An unnamed account keeps the component name `st-{workload_name}`, so its URNs are identical to before. Only lists of several accounts need names, and those are validated (see below).

- **[components/orbitcloud_graviton/az_storage/storage_account.py] The unconditional legacy alias breaks the main use case.** Every account aliased `st-{workload_name}`. Pulumi's step generator rejects a second resource that claims an alias another resource already claimed, and one whose own URN was already claimed as an alias ("Duplicate resource alias"; see `getOldResource` in `pkg/resource/deploy/step_generator.go`). So a stack with one deployed account that adds a second account in the same update fails. The same happens when an unnamed account sits next to a named one, regardless of order.

  **Response:** the alias is controlled by a new keyword argument `legacy_alias` (default `True`). Callers that create several accounts under one parent pass `legacy_alias=len(accounts) == 1` (`app_zone`, `datazone`, `app_workload`, `ContainerAppEnv` managed storage). An unnamed account needs no alias since its name is unchanged. Tests cover the alias, its parent, the opt-out and the CAE wiring.

### Important (Should Fix)

- **[components/orbitcloud_graviton/az_storage/storage_account.py] The comment on the alias was wrong about child resources.** It claimed the component rename "cascades to every child resource and triggers replace". Child URNs contain the parent's *type* chain, not its name (`Deployment.generateURN`), and child names are built from `config.name`/the stack, not from the component name. Renaming the component changes only the component's own URN. Without an alias Pulumi would create the new component and delete the old one, and re-parent the children: their URNs are unchanged, and a parent-only change is written to state (`sameSnapshotMutation.mustWrite`). The Python SDK also derives inherited child aliases from a parent alias, but those only differ from the child's URN when the child name starts with the parent name. Here it never does (`stctr-`, `stfs-`, `stfsp-`, ... vs `st-`).

  **Response:** comment corrected; `test_child_resource_names_do_not_depend_on_component_name` pins the child names.

- **[bases/orbitcloud_graviton/datazone, bases/orbitcloud_graviton/app_workload, components/orbitcloud_graviton/az_app/containerapp_env.py] Same bug, other callers.** `DataZoneBaseConfig`, `AppWorkloadConfig` and CAE managed storage also loop over storage accounts and hit the same duplicate component name. Only `AppZoneBaseConfig` was validated.

  **Response:** the check now lives in `az_storage` as the annotated list type `UniqueStorageAccountConfigs`, used by all three base configs. It rejects duplicate names and more than one unnamed account. CAE passes `legacy_alias` for its managed storage accounts.

- **[test/bases/orbitcloud_graviton/app_zone/test_app_zone_config.py] The test replaced `orbitcloud_graviton.az_iam` in `sys.modules` for the whole session.** The stub was installed at collection, before any component test ran, so every later import of `az_iam` got the stub. On `main`, `az_iam` no longer needs a running event loop at import, so the stub is unnecessary.

  **Response:** removed; the base config tests import the real modules after `set_mocks()`.

- **[test/components/orbitcloud_graviton/az_storage/test_storage_account.py] URN assertions could not fail.** The `@pulumi.runtime.test` functions did not return their `Output`, so a failing assertion inside `apply` was not awaited by the test.

  **Response:** every Pulumi test returns its `Output`. Mutating the component (no alias by default, or the old fixed name) makes the tests fail.

### Suggestions (Consider)

- **`name` is the Azure account name, but was not validated.** Azure requires 3-24 lowercase letters and digits.

  **Response:** added `pattern=r"^[a-z0-9]{3,24}$"` and a field description, which also appears in the generated stack schema. Every name Azure accepts still validates.

- **`development/09-app-workload-job-event/Pulumi.dev.yaml` misstates the account name.** It said the deployed name differs from `name`; it is `name` itself.

  **Response:** comment and `accountName` corrected.

### Known limitations (not fixed here)

- **Child resources are not scoped per account.** `FileServiceProperties` is named from the workload name, and blob containers, tables, queues, file shares and SFTP users from their own names. Two accounts under one parent still collide when both define file shares (with `smb_secure_defaults`, the default), or when they reuse such a name. Fixing this renames data-bearing resources. Aliases cannot tell which account owned the old resource when a second account is added. Azure Native "deletes" the singleton `FileServiceProperties` by resetting it to defaults *after* the replacement was created. A wrong or missing alias can therefore delete containers/shares, or silently reset SMB hardening and share soft-delete. This needs a maintainer decision on a migration path.
- **Exports.** `app_zone` and `datazone` export each account under `storage_account` unless `exports_prefix` is set per account, so with several accounts only the last one's outputs survive.
- **CAE name truncation.** `ContainerAppEnv` derives account names from the first 8 alphanumeric characters of `ManagedStorage.name`, so two managed storages sharing that prefix still collide.

## Summary

- **Overall assessment:** REQUEST CHANGES (addressed in this revision)
- **Key concerns:** forced data loss from a required `name`; the alias breaking the multi-account upgrade; the fix covered only `app_zone`
- **Result:** backwards compatible, no breaking change; single-account stacks upgrade with no diff
