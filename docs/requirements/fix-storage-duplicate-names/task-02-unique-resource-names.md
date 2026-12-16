# Task 02: Use config.name in Pulumi ComponentResource name

> Status: done

## Goal
Change the Pulumi `ComponentResource` name in `StorageAccount.__init__` from `f"st-{self.stack.workload_name}"` to `f"st-{self.config.name}"` so multiple storage accounts get unique resource names.

## Acceptance Criteria
- [x] ComponentResource name incorporates `config.name`
- [x] Two storage accounts with different names produce different Pulumi resource names
- [x] Tests verify unique naming

## Notes
Refined in [task-04](task-04-safe-upgrade-path.md): the name is `st-{config.name or workload_name}`, so unnamed accounts keep their URN.
