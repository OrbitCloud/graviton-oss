# Azure Storage Account Module
This module provisions an Azure Storage Account with configurable parameters for advanced networking features like IP filtering, access tiers, and private endpoint creation.

## Quickstart

To use this module in its simplest form, you only need to provide a name for the storage account.

```yaml
config:
  azure-native:location: northeurope
  storageaccount:workload_name: myStorageAccount
  storageaccount:env: dev
```

## Naming and multiple storage accounts

`name` is the Azure storage account name: 3-24 lowercase letters and digits, unique across Azure. It also names the account's Pulumi resources: the component is `st-{name}`. If you omit `name`, Azure Native generates the account name and the component is `st-{workload_name}`.

Several storage accounts can share a parent: `storage_accounts` in `app_zone`, `datazone` and `app_workload`, and `containerapp_env.storage` (managed storages). Their names must be unique, and at most one account may omit `name`.

### Legacy and scoped names

The resources inside an account (file service properties, blob containers, tables, queues, file shares, SFTP users) have one of two kinds of names:

| Resource | Legacy name | Scoped name (`name: alpha`) |
|---|---|---|
| File service properties | `stfsp-{workload}-{env}-{loc}-01` | `stfsp-alpha.{workload}-{env}-{loc}-01` |
| Blob container `data` | `stctr-data-{env}-{loc}-01` | `stctr-alpha.data-{env}-{loc}-01` |
| Table, queue, file share | `sttbl-` / `stq-` / `stfs-{child}-...` | `sttbl-` / `stq-` / `stfs-alpha.{child}-...` |
| SFTP user `bob` on `data` | `sftp-data-bob` | `sftp-alpha.data-bob` |
| `app_workload` endpoint secrets | `blob-endpoint`, `tables-endpoint`, `file-endpoint`, `queue-endpoint` | `alpha-blob-endpoint`, ... |
| `app_workload` role assignments | `iam-{app}-{role}-...` | `iam-alpha.{app}-{role}-...` |
| Stack output | `storage_account` (or `{exports_prefix}_storage_account`) | `alpha_storage_account` (an explicit `exports_prefix` still wins) |

Legacy names are the names every account had before they were scoped per account; two accounts with legacy names collide when both have file shares or reuse a child name. Scoped names put the account name and a dot in front of the rest, which never contains a dot (Azure child names cannot, and role assignment names turn dots into hyphens), so they never collide with each other or with a legacy name. A hyphen would not do: account `app` with app `api` would get the role assignment names of an app named `app-api` (`iam-app-app-api-...`). The dot appears only in Pulumi names: the Azure names of containers, shares and so on are unchanged, and role assignments get a generated GUID.

`legacy_names` chooses per account:

| Accounts in the list | `legacy_names` | The account uses |
|---|---|---|
| one | unset or `true` | legacy names, exactly as before |
| one | `false` (needs `name`) | scoped names |
| several | must be set on every account | `true`: legacy names (at most one account); `false`: scoped names |

An account without `name` can only use legacy names. Only the account with legacy names keeps the old component alias `st-{workload_name}`, the endpoint secret names and the `storage_account` output. It drops the component alias when another account in the list is named like the workload, since that account's own component is `st-{workload_name}`.

```yaml
config:
  storage_accounts:
    - name: alpha          # deployed before beta was added
      legacy_names: true
      storage_containers: [data]
      file_shares: [{name: share}]
    - name: beta           # added now
      legacy_names: false
      storage_containers: [data]
      file_shares: [{name: share}]
```

Managed storages of a Container App environment take the same `legacy_names` field. Their account name is `stcae{first 8 letters and digits of name}{env}001`; set `account_name` when two managed storages would get the same one.

### Upgrading

Every child aliases the name it has with the other kind of names, so an account that switches between legacy and scoped names keeps its resources: the update renames them in the Pulumi state and changes nothing in Azure. That only holds while no other account takes over those legacy names in the same update (see "Moving legacy names to another account"). Endpoint secrets and stack outputs are not resources and cannot be aliased; that is why one account keeps the legacy ones, and why the config has to say which.

| Starting point | Config change | Expected preview |
|---|---|---|
| One account | none | no changes |
| One account, adding more | `legacy_names: true` on the existing account, `false` on the new ones | creates for the new accounts only. For state from before 0.100.1, also the existing account's component: renamed through its alias, or created anew when a new account is named like the workload (that account takes over the old component; the resources inside keep their names) |
| Several accounts deployed with 0.100.1-0.101.0 | `true` on the account whose `storage_account` output other stacks read: without `exports_prefix` that is the last account in the list, since every account exported `storage_account` and the last one won. `false` on the others. Or give the accounts `exports_prefix` and update the stacks that read `storage_account` | no creates or deletes: the `false` accounts' children are renamed through aliases, and they get new `{name}_storage_account` outputs. `true` on another account keeps the resources as well, but `storage_account` then points at that account |
| Move one account to scoped names | `false` on it (alone, or next to accounts that do not share its legacy names) | renames only. Its endpoint secrets and output key change: update `env_secrets` and stack references |
| Move legacy names to another account | two updates, see below | renames only |
| Several accounts down to one | keep the remaining account's flag | deletes of the removed accounts only |

In `app_workload` every named account exports `{name}_storage_account` whatever its flag, so there only the endpoint secrets depend on it. Managed storages export `cae_storage_{name}` each, so in an environment that already has several, any one of them can keep legacy names.

#### Moving legacy names to another account

Never move `true` from one account to another in a single update. With alpha `true` and beta `false`, swapping the two flags gives beta the legacy names that alpha's resources have in the state: Pulumi hands alpha's containers, tables, queues, shares, file service properties, SFTP users and role assignments to beta (a replace, since the account name, scope or principal changes), creates alpha's anew under scoped names, and deletes beta's. Replayed in a local Pulumi engine, one child of each kind per account gave 6 creates, 6 deletes and 6 replaces, and 7 of each with an app's and a job's role assignments.

Use two updates instead; each one only renames. To move legacy names from alpha to beta:

1. Set `false` on every account and update. The account that had `true` renames its children to scoped names through aliases. Until the second update no account has the legacy endpoint secrets or output: apps get `alpha-blob-endpoint`, `beta-blob-endpoint`, ... but no `blob-endpoint`, ..., and `app_zone`/`datazone` export `alpha_storage_account` and `beta_storage_account` but no `storage_account`. Point the apps' `env_secrets` and the other stacks' references at the scoped names first, or they break.
2. Set `true` on the account that takes over and update. Its children are renamed back to legacy names through aliases; it gets `blob-endpoint`, ... and the `storage_account` output, and loses `beta-blob-endpoint`, ... and (in `app_zone`/`datazone`) `beta_storage_account`. Point consumers at the legacy names again if they should follow it.

Always run a preview first:

- A replace of a container, share, table, queue, file service properties or role assignment means `true` is on the wrong account. Stop and move it.
- "Duplicate resource alias" means two `false` accounts claim a resource that exists: set `true` on the account that owns it. Without this check, the file service properties of that account (SMB hardening, share soft delete) would be reset when the old resource is deleted.
- With `--skip-preview`, the first claim is applied before the second one fails.

### Creating accounts in code

Create accounts that share a parent with `create_storage_accounts(stack, configs, opts)`. It checks the list (unique names, the `legacy_names` rules) and plans the names of all accounts together (`plan_storage_naming`). A `StorageAccount` created directly is planned as a lone account: legacy names unless `legacy_names` is false. `legacy_alias=False` keeps a named legacy account from aliasing `st-{workload_name}`; `create_storage_accounts` passes it when another account in the list is named like the workload.

## Configuration Options

#### Networking

##### IP Filtering
To be used to allow traffic from *public IP addresses*
> [!NOTE]
> network_rules will only be effective if public_network_access is set to Enabled.
> Private IPs will be ignored.

```yaml
config:
  storageaccount:public_network_access: Enabled
  storageaccount:network_rules:
    - "93.94.10.0/24"
    - "157.97.5.193"
```

##### Virtual Networks
> [!NOTE]
> virtual_network_subnets will only be effective if public_network_access is set to Enabled

```yaml
config:
  storageaccount:public_network_access: Enabled
  storageaccount:virtual_network_subnets:
    - "/subscriptions/{sub-id}/resourceGroups/{rg-name}/providers/Microsoft.Network/virtualNetworks/{vnet-name}/subnets/{subnet-name}"
    - "/subscriptions/{sub-id}/resourceGroups/{rg-name}/providers/Microsoft.Network/virtualNetworks/{vnet-name}/subnets/{another-subnet-name}"
```

##### Private Endpoints

To configure Private Endpoints, define both the target_resource_type and the corresponding subnet_id. Additionally, if a private_dns_zone_id is provided, the module will automatically create a DNS record within the specified Private DNS Zone

> [!NOTE]
> For Storage Accounts, 1 Private Endpoint per *type* used is required (blob, queue, file, table..)

```yaml
config:
  storageaccount:private_endpoints:
    - target_resource_type: blob
      subnet_id: /subscriptions/{sub-id}/resourceGroups/{rg-name}/providers/Microsoft.Network/virtualNetworks/{vnet-name}/subnets/{subnet-name}
    - target_resource_type: table
      subnet_id: /subscriptions/{sub-id}/resourceGroups/{rg-name}/providers/Microsoft.Network/virtualNetworks/{vnet-name}/subnets/{subnet-name}
      private_dns_zone_id: /subscriptions/{sub-id}/resourceGroups/{rg-name}/providers/Microsoft.Network/privateDnsZones/{private-dns-zone-name}
```

## All settings

Below is a sample YAML configuration for the Pulumi Azure Storage Account module with all parameters specified, including their default values where appropriate:

```yaml
config:
  azure-native:location: northeurope
  storageaccount:workload_name: myStorageAccount # Required
  storageaccount:env: dev # Required
  storageaccount:public_network_access: Enabled # Default is 'Disabled'
  storageaccount:kind: StorageV2 # Default is 'StorageV2'
  storageaccount:sku: Standard_LRS # Default is 'Standard_LRS'
  storageaccount:minimum_tls_version: TLS1_2 # Default is 'TLS1_2'
  storageaccount:allow_blob_public_access: false # Default is `false`
  storageaccount:allow_shared_key_access: false # Default is `false`
  storageaccount:enable_https_traffic_only: true # Default is `true`
  storageaccount:nfs_v3: false # Default is `false`
  storageaccount:use_managed_identity: true # Default is `true`
  storageaccount:is_hns_enabled: false # Default is `false`
  storageaccount:access_tier: Hot # Default is 'Hot'
  storageaccount:network_rules:
    - "93.94.10.0/24"
    - "157.97.5.193"
  storageaccount:virtual_network_subnets:
    - "/subscriptions/{sub-id}/resourceGroups/{rg-name}/providers/Microsoft.Network/virtualNetworks/{vnet-name}/subnets/{subnet-name}"
    - "/subscriptions/{sub-id}/resourceGroups/{rg-name}/providers/Microsoft.Network/virtualNetworks/{vnet-name}/subnets/{another-subnet-name}"
  storageaccount:private_endpoints:
    - target_resource_type: blob
      subnet_id: "/subscriptions/{sub-id}/resourceGroups/{rg-name}/providers/Microsoft.Network/virtualNetworks/{vnet-name}/subnets/{subnet-name}"
    - target_resource_type: table
      subnet_id: "/subscriptions/{sub-id}/resourceGroups/{rg-name}/providers/Microsoft.Network/virtualNetworks/{vnet-name}/subnets/{subnet-name}"
      private_dns_zone_id: "/subscriptions/{sub-id}/resourceGroups/{rg-name}/providers/Microsoft.Network/privateDnsZones/{private-dns-zone-name}"
  storageaccount:tags:
    project: Pulumi Sample
    owner: DevOps Team
```
