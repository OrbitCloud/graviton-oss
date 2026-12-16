# Task 05: Support several accounts only where they deploy

> Status: done

## Goal
Address [review-03](review-03.md): reject the multi-account configurations that still collide, document them, and test the `legacy_alias` rule in one place.

## Acceptance Criteria
- [x] `create_storage_accounts()` in `az_storage` creates one `StorageAccount` per config and aliases the legacy component name only for a lone account
- [x] `app_zone`, `datazone`, `app_workload` and `ContainerAppEnv` create their accounts through it
- [x] Tests: one account is aliased; several get distinct, unaliased components under the same parent; `stack_for` picks each account's stack
- [x] `ContainerAppEnvConfig` rejects more than one managed storage with file shares (their `FileServiceProperties` share a Pulumi name)
- [x] `AppWorkloadConfig` rejects more than one storage account when apps or jobs are defined (duplicate endpoint secret names and role assignment names)
- [x] The CAE test with `file_shares=[]` on every storage replaced by realistic configurations
- [x] README, SUMMARY and PR body list only the setups that work, and the new limits

## Notes
- Per-account names for `FileServiceProperties`, endpoint secrets and role assignments were not introduced; each renames something on existing stacks (see review-03). Rejecting is safe: before this change none of these setups could deploy.
- Mutation check: with the helper always aliasing, or never aliasing, two tests fail in each case.
