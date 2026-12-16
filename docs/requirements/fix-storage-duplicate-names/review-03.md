# Review 03

> Status: addressed
> Date: 2026-12-16
> Reviewer: Independent review of PR #245
> Verdict: REQUEST CHANGES

## Previous Review Status

- [x] Review 02 findings -- addressed, see the responses in [review-02](review-02.md).

## New Findings

### Important (Should Fix)

- **[components/orbitcloud_graviton/az_app/containerapp_env.py] Several CAE managed storages still fail to deploy.** Every CAE storage account gets file shares, so each one creates `FileServiceProperties` with the same workload-based name (`stfsp-{workload}-...`) and Pulumi rejects the duplicate URN. The PR body and README listed CAE managed storage as fixed, and the new test only passed because it used `file_shares=[]`.

  **Verified:** a scratch test recording every registered URN in the mock monitor showed `...StorageAccount$azure-native:storage:FileServiceProperties::stfsp-workload-test-neu-01` twice for two managed storages with one share each.

  **Response:** narrowed the claim and made it enforceable. `ContainerAppEnvConfig` now rejects more than one managed storage that defines file shares, with a message naming them. Before this PR such a config could not deploy either (every account had the same component name), so no deployed stack is affected. Naming `FileServiceProperties` per account was not done: when a second storage is added, the existing account's resource would be renamed, and Azure Native resets the file service settings when it deletes the old one, after the new one was written. That would drop the SMB hardening and share soft delete. Tests: two storages with file shares are rejected; one with file shares next to one without is accepted; the multi-storage wiring tests use that legal, realistic setup instead of `file_shares=[]` everywhere. README, SUMMARY and PR body list CAE as supporting one managed storage with file shares.

- **[bases/orbitcloud_graviton/app_workload/app_workload_base.py] In app_workload, several accounts still collide on endpoint secrets and role assignments.** Every account adds `blob-endpoint` (plus `file-`, `queue-`, `tables-endpoint` on Standard SKUs) to `app_secrets`, so each app and job gets duplicate secret names. `RoleAssignment` names leave out the scope, so two accounts granting the same role produce a duplicate URN under the same container app.

  **Verified:** `get_endpoints(suffix="endpoint")` returns the same four keys for two Standard_LRS accounts; `name_for(RoleAssignment, ...)` returns `iam-myapp-storage-blob-data-contributor-test-neu-01` for both scopes.

  **Response:** `AppWorkloadConfig` now rejects more than one storage account when apps or jobs are defined; several accounts without apps or jobs still work. The suggested per-account names were not applied: endpoint secret names are read by apps (`env_secrets`), so renaming them is a user-facing change, and a renamed role assignment is created before the old one is deleted, which Azure refuses for the same principal, role and scope (`RoleAssignmentExists`). Adding a second account, or going back to one, would then fail halfway through the update. Before this PR such a config could not deploy, so no deployed stack is affected. README, SUMMARY and PR body list the limitation.

- **[bases/orbitcloud_graviton/app_zone/app_zone_base.py] No test covered `legacy_alias=len(storage_accounts) == 1` in the bases.** Changing the bases back to aliasing every account kept the suite green.

  **Response:** the loop moved into `create_storage_accounts(stack, configs, opts, *, stack_for=None)` in `az_storage`, which sets `legacy_alias=len(configs) == 1`. `app_zone`, `datazone`, `app_workload` and `ContainerAppEnv` create their accounts through it. Tests: no configs; one account aliased to `st-workload`; two accounts (named and unnamed) under a parent get distinct, unaliased components; `stack_for` picks each account's stack. Changing the helper to always alias fails two tests, and never aliasing fails two others.

## Summary

- **Overall assessment:** REQUEST CHANGES (addressed in this revision)
- **Key concerns:** CAE and app_workload were listed as fixed but still collide; the alias rule had no test in the bases
- **Result:** setups that cannot deploy are rejected at config load and documented as limitations; the alias rule lives in one tested helper
