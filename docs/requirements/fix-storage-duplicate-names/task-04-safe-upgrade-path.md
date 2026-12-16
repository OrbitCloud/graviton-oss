# Task 04: Upgrade existing stacks without replacements

> Status: done

## Goal
Address [review-02](review-02.md): keep existing single-account stacks unchanged on upgrade, let several accounts coexist, and validate every caller.

## Acceptance Criteria
- [x] `StorageAccountConfig.name` is optional again and validated as an Azure account name (3-24 lowercase letters and digits)
- [x] Component name is `st-{config.name or workload_name}`; unnamed accounts keep their URN
- [x] `StorageAccount(..., legacy_alias=True)` aliases a named account's component to `st-{workload_name}`; `False` skips it
- [x] `app_zone`, `datazone`, `app_workload` and `ContainerAppEnv` pass `legacy_alias` only when they create a single account
- [x] `UniqueStorageAccountConfigs` rejects duplicate names and more than one unnamed account; used by all three base configs
- [x] Tests: alias and its parent, opt-out, unchanged child URNs, CAE wiring, base config validation
- [x] Test assertions inside `Output.apply` are awaited (tests return their `Output`)
- [x] `az_iam` stub removed from the app_zone test

## Notes
Child resources (`FileServiceProperties`, containers, tables, queues, file shares, SFTP users) are still named without the account. Scoping them is a separate change that needs a migration plan; see the known limitations in review-02.
