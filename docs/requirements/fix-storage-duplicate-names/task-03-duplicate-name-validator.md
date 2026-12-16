# Task 03: Add duplicate name validator to AppZoneBaseConfig

> Status: done

## Goal
Add a Pydantic validator on `AppZoneBaseConfig.storage_accounts` that rejects duplicate `name` values within the list.

## Acceptance Criteria
- [x] Duplicate `name` values in `storage_accounts` raise `ValidationError`
- [x] Unique names pass validation
- [x] `None` (no storage accounts) passes validation
- [x] Tests verify all cases

## Notes
Moved to the shared annotated list type `UniqueStorageAccountConfigs` in `az_storage` and applied to `DataZoneBaseConfig` and `AppWorkloadConfig` as well; see [task-04](task-04-safe-upgrade-path.md).
