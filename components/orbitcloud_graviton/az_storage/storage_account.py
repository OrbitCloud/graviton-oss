from collections import Counter
from collections.abc import Callable, Sequence
from ipaddress import IPv4Address
from typing import Annotated, Any, Literal

import pulumi
from pulumi_azure_native import storage
from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from orbitcloud_graviton.az_lib.types import AzureIdRef
from orbitcloud_graviton.az_network import PrivateEndpoint
from orbitcloud_graviton.az_network.private_endpoint import PrivateEndpointConfig
from orbitcloud_graviton.az_storage.iam_roles import StorageAccountAppPermissions
from orbitcloud_graviton.az_storage.naming import (
    LegacyKey,
    StorageAccountNaming,
    plan_storage_naming,
    sftp_user_part,
)
from orbitcloud_graviton.pulumi_lib import AzureStack


class StorageAccountRoutingConfig(BaseModel):
    routing_preference: storage.RoutingChoice | None = storage.RoutingChoice.MICROSOFT_ROUTING
    publish_microsoft_endpoints: bool | None = True
    publish_internet_endpoints: bool | None = False

    model_config = ConfigDict(arbitrary_types_allowed=True, extra="forbid")


class StorageAccountPrivateEndpointConfig(BaseModel):
    sub_types: list[Literal["blob", "file", "queue", "table"]]
    subnet_id: AzureIdRef
    private_dns_zone_id: AzureIdRef

    model_config = ConfigDict(arbitrary_types_allowed=True, extra="forbid")


class StorageAccountFileShareConfig(BaseModel):
    name: str
    share_quota: int | None = 102400
    model_config = ConfigDict(arbitrary_types_allowed=True, extra="forbid")


class StorageAccountCustomDomainConfig(BaseModel):
    name: str
    use_subdomain: bool | None = False
    model_config = ConfigDict(arbitrary_types_allowed=True, extra="forbid")


class SftpSshKeyConfig(BaseModel):
    description: str | None
    key: str


class SftpContainerPermissions(BaseModel):
    container_name: str
    permissions: list[Literal["l", "r", "w", "d", "c"]]


class SftpUserConfig(BaseModel):
    username: str
    password_auth: bool = True
    home_directory: str = "/"
    containers: list[SftpContainerPermissions]
    ssh_keys: list[SftpSshKeyConfig] | None = None


class StorageAccountConfig(BaseModel):
    name: str | None = Field(
        default=None,
        pattern=r"^[a-z0-9]{3,24}$",
        description=(
            "Azure storage account name: 3-24 lowercase letters and digits, globally unique. "
            "Also names the account's Pulumi resources. Omit it to let Azure Native generate "
            "the account name; only one account per list may do so."
        ),
    )
    legacy_names: bool | None = Field(
        default=None,
        description=(
            "Keep the resource names this account had before names were scoped per account. "
            "An account alone in its list keeps them unless this is false. With several "
            "accounts, set it on each and true on at most one. Adding accounts to a stack that "
            "has one: true on that account, false on the accounts you add. A stack that "
            "already has several (0.100.1 to 0.101.0): true on the account whose "
            "storage_account output other stacks read, which without exports_prefix is the "
            "last account in the list."
        ),
    )
    kind: storage.Kind = storage.Kind.STORAGE_V2
    sku: storage.SkuName = storage.SkuName.PREMIUM_LRS
    tier: storage.AccessTier = storage.AccessTier.HOT

    allow_blob_public_access: bool | None = False
    allow_shared_key_access: bool | None = False
    public_network_access: storage.PublicNetworkAccess | None = storage.PublicNetworkAccess.DISABLED
    azure_portal_use_oauth: bool | None = True

    # File share options
    smb_secure_defaults: bool | None = True
    nfs_v3: bool | None = False
    large_file_shares: storage.LargeFileSharesState | None = storage.LargeFileSharesState.ENABLED
    hierarchical_namespace: bool | None = None

    # SFTP options
    sftp_enabled: bool | None = None
    sftp_users: list[SftpUserConfig] | None = None

    # Networking
    allowed_private_subnets: list[AzureIdRef] | None = None
    allowed_public_ips: list[IPv4Address] | None = None
    routing: StorageAccountRoutingConfig = StorageAccountRoutingConfig()
    private_endpoints: list[StorageAccountPrivateEndpointConfig] | None = None
    custom_domain: StorageAccountCustomDomainConfig | None = None

    storage_containers: list[str] | None = None
    storage_tables: list[str] | None = None
    storage_queues: list[str] | None = None
    file_shares: list[StorageAccountFileShareConfig] | None = None

    app_permissions: StorageAccountAppPermissions | None = None

    exports_prefix: str | None = None
    model_config = ConfigDict(arbitrary_types_allowed=True, extra="forbid")


def _ensure_unique_names(accounts: list[StorageAccountConfig]) -> list[StorageAccountConfig]:
    """Reject storage accounts whose Pulumi resource names would collide.

    An account's Pulumi names come from its `name`, or from the stack's workload name when
    `name` is omitted, so names must be unique and only one account may omit `name`.
    """
    counts = Counter(account.name for account in accounts)
    if counts[None] > 1:
        raise ValueError("Only one storage account may omit `name`; give the others unique names.")
    duplicates = sorted(name for name, count in counts.items() if name and count > 1)
    if duplicates:
        raise ValueError(f"Storage account names must be unique, duplicated: {duplicates}")
    return accounts


def _validate_storage_accounts(accounts: list[StorageAccountConfig]) -> list[StorageAccountConfig]:
    """Reject a list of accounts under one parent whose names would collide, or whose
    `legacy_names` flags are missing or conflict."""
    _ensure_unique_names(accounts)
    plan_storage_naming(accounts)
    return accounts


UniqueStorageAccountConfigs = Annotated[
    list[StorageAccountConfig], AfterValidator(_validate_storage_accounts)
]
"""A list of storage account configs whose Pulumi resource names cannot collide."""


class StorageAccount(pulumi.ComponentResource):
    """Azure storage account with opinionated defaults.

    The component is named `st-{config.name}`, or `st-{workload_name}` when `config.name` is
    omitted. Its children use legacy names (`stctr-data-...`) or names scoped by the account
    name (`stctr-alpha.data-...`), as `naming` says; see `orbitcloud_graviton.az_storage.naming`.
    Create accounts that share a parent with `create_storage_accounts`, which plans their names
    together.

    Args:
        legacy_alias: Earlier versions named every component `st-{workload_name}`. When true, a
            named account with legacy names aliases that name so a stack deployed with a single
            account keeps its state. Pulumi lets only one resource claim an alias, and only one
            account of a list has legacy names. Pass false when another account under the same
            parent has that name itself (`create_storage_accounts` does).
        naming: The account's part of a naming plan (`plan_storage_naming`). Defaults to the
            plan of a lone account.
    """

    def __init__(
        self,
        stack: AzureStack,
        config: StorageAccountConfig,
        opts: pulumi.ResourceOptions | None = None,
        *,
        legacy_alias: bool = True,
        naming: StorageAccountNaming | None = None,
    ) -> None:
        self.config: StorageAccountConfig = config
        self.stack: AzureStack = stack
        self.naming: StorageAccountNaming = naming or plan_storage_naming([config])[0]

        # Only the component's own URN depends on this name: child URNs carry the parent's
        # type, not its name, and child names are built from `config.name` and the stack.
        component_name = _component_name(stack, config)
        previous_name = _component_name(stack, None)
        component_opts = opts
        if legacy_alias and self.naming.component_alias and component_name != previous_name:
            component_opts = pulumi.ResourceOptions.merge(
                opts, pulumi.ResourceOptions(aliases=[pulumi.Alias(name=previous_name)])
            )

        super().__init__(
            "Graviton:az_storage:StorageAccount",
            name=component_name,
            props=None,
            opts=component_opts,
        )
        self._opts: pulumi.ResourceOptions = pulumi.ResourceOptions.merge(
            opts1=opts, opts2=pulumi.ResourceOptions(parent=self)
        )

        self.name: str = self.stack.name_for(
            resource_type=storage.StorageAccount, workload_name=self.config.name
        )

        self.storage_account: storage.StorageAccount = self._storage_account()
        self.storage_container: list[storage.BlobContainer] = self._storage_containers()
        self.storage_tables: list[storage.Table] = self._storage_tables()
        self.storage_queues: list[storage.Queue] = self._storage_queues()
        self.storage_shares: dict[str, storage.FileShare] = self._storage_file_shares()

        self.sftp_users: list[storage.LocalUser] = self._sftp_users()

        self.private_endpoints: list[PrivateEndpoint] = self._private_endpoints()

        self._outputs()

    def _child_name(self, part: str, name_of: Callable[[str], str]) -> str:
        """The child's name, from the part that identifies it (`data` for container `data`)."""
        return name_of(self.naming.part(part))

    def _child_opts(
        self,
        key: LegacyKey,
        part: str,
        name_of: Callable[[str], str],
        opts: pulumi.ResourceOptions | None = None,
    ) -> pulumi.ResourceOptions:
        """Options for a child, with aliases to the names it had with the other naming."""
        aliases = [pulumi.Alias(name=name_of(p)) for p in self.naming.alias_parts(key, part)]
        return pulumi.ResourceOptions.merge(
            opts1=self._opts,
            opts2=pulumi.ResourceOptions.merge(
                opts1=opts, opts2=pulumi.ResourceOptions(aliases=aliases or None)
            ),
        )

    def _name_of_container(self, part: str) -> str:
        return self.stack.name_for(resource_type=storage.BlobContainer, workload_name=part)

    def _name_of_table(self, part: str) -> str:
        return self.stack.name_for(resource_type=storage.Table, workload_name=part)

    def _name_of_queue(self, part: str) -> str:
        return self.stack.name_for(resource_type=storage.Queue, workload_name=part)

    def _name_of_share(self, part: str) -> str:
        return self.stack.name_for(resource_type=storage.FileShare, workload_name=part)

    def _name_of_file_service(self, part: str) -> str:
        return self.stack.name_for(resource_type=storage.FileServiceProperties, workload_name=part)

    def _name_of_local_user(self, part: str) -> str:
        return f"sftp-{part}"

    def _storage_account(self) -> storage.StorageAccount:
        return storage.StorageAccount(
            resource_name=self.name,
            args=storage.StorageAccountArgs(
                account_name=self.config.name,
                location=self.stack.location,
                resource_group_name=self.stack.resource_group.name,
                # Storage Account type
                kind=self.config.kind,
                sku=storage.SkuArgs(name=str(self.config.sku.value)),
                access_tier=self.config.tier,
                # Access management
                allow_shared_key_access=self.config.allow_shared_key_access,
                default_to_o_auth_authentication=self.config.azure_portal_use_oauth,
                # Network Access
                public_network_access=self.config.public_network_access,
                allow_blob_public_access=self.config.allow_blob_public_access,
                network_rule_set=self._network_rules(),
                routing_preference=storage.RoutingPreferenceArgs(
                    routing_choice=self.config.routing.routing_preference,
                    publish_microsoft_endpoints=self.config.routing.publish_microsoft_endpoints,
                    publish_internet_endpoints=self.config.routing.publish_internet_endpoints,
                ),
                custom_domain=storage.CustomDomainArgs(
                    name=self.config.custom_domain.name,
                    use_sub_domain_name=self.config.custom_domain.use_subdomain,
                )
                if self.config.custom_domain
                else None,
                # Protocols
                minimum_tls_version=storage.MinimumTlsVersion.TLS1_2,
                enable_nfs_v3=self.config.nfs_v3,
                large_file_shares_state=self.config.large_file_shares,
                is_sftp_enabled=self.config.sftp_enabled,
                is_hns_enabled=self.config.hierarchical_namespace,
            ),
            opts=self._opts,
        )

    def _network_rules(self) -> storage.NetworkRuleSetArgs | None:
        ip_rules = []
        vnet_rules = []

        if (self.config.public_network_access == storage.PublicNetworkAccess.DISABLED) and (
            self.config.allowed_public_ips or self.config.allowed_private_subnets
        ):
            pulumi.warn(
                msg="Public / private network ACL cannot be configured when Public Network Access is disabled."
            )
            return None

        if self.config.allowed_public_ips:
            ip_rules: list[storage.IPRuleArgs] = [
                storage.IPRuleArgs(i_p_address_or_range=str(object=public_ip))
                for public_ip in self.config.allowed_public_ips
            ]

        if self.config.allowed_private_subnets:
            vnet_rules: list[storage.VirtualNetworkRuleArgs] = []

            for subnet_id in self.config.allowed_private_subnets:
                vnet_rules.append(
                    storage.VirtualNetworkRuleArgs(virtual_network_resource_id=subnet_id)
                )

        return storage.NetworkRuleSetArgs(
            bypass="None",
            default_action=storage.DefaultAction.DENY,
            ip_rules=ip_rules,
            virtual_network_rules=vnet_rules,
        )

    def _private_endpoints(self) -> list[PrivateEndpoint]:
        sub_type_resources = {
            "blob": storage.BlobContainer,
            "file": storage.FileShare,
            "queue": storage.Queue,
            "table": storage.Table,
        }
        endpoints: list[PrivateEndpoint] = []
        if self.config.private_endpoints:
            for endpoint in self.config.private_endpoints:
                for sub_type in endpoint.sub_types:
                    endpoints.append(
                        PrivateEndpoint(
                            stack=self.stack,
                            target_resource=sub_type_resources[sub_type],
                            target_resource_name=self.name,
                            config=PrivateEndpointConfig(
                                subnet_id=endpoint.subnet_id,
                                private_dns_zone_id=endpoint.private_dns_zone_id,
                            ),
                            opts=self._opts,
                        )
                    )
        return endpoints

    def _storage_containers(self) -> list[storage.BlobContainer]:
        return (
            (
                [
                    storage.BlobContainer(
                        resource_name=self._child_name(container, self._name_of_container),
                        args=storage.BlobContainerArgs(
                            container_name=container,
                            account_name=self.storage_account.name,
                            resource_group_name=self.stack.resource_group.name,
                        ),
                        opts=self._child_opts(
                            ("BlobContainer", container),
                            container,
                            self._name_of_container,
                            pulumi.ResourceOptions(parent=self.storage_account),
                        ),
                    )
                    for container in self.config.storage_containers
                ]
            )
            if self.config.storage_containers
            else []
        )

    def _storage_tables(self) -> list[storage.Table]:
        return (
            (
                [
                    storage.Table(
                        resource_name=self._child_name(table, self._name_of_table),
                        table_name=table,
                        account_name=self.storage_account.name,
                        resource_group_name=self.stack.resource_group.name,
                        signed_identifiers=[],
                        opts=self._child_opts(
                            ("Table", table),
                            table,
                            self._name_of_table,
                            pulumi.ResourceOptions(parent=self.storage_account),
                        ),
                    )
                    for table in self.config.storage_tables
                ]
            )
            if self.config.storage_tables
            else []
        )

    def _storage_queues(self) -> list[storage.Queue]:
        return (
            [
                (
                    storage.Queue(
                        resource_name=self._child_name(queue, self._name_of_queue),
                        queue_name=queue,
                        account_name=self.storage_account.name,
                        resource_group_name=self.stack.resource_group.name,
                        opts=self._child_opts(
                            ("Queue", queue),
                            queue,
                            self._name_of_queue,
                            pulumi.ResourceOptions(parent=self.storage_account),
                        ),
                    )
                )
                for queue in self.config.storage_queues
            ]
            if self.config.storage_queues
            else []
        )

    def _storage_file_shares(self) -> dict[str, storage.FileShare]:
        if self.config.file_shares and self.config.smb_secure_defaults:
            self._storage_file_share_security()

        _shares: dict[str, storage.FileShare] = {}

        for share in self.config.file_shares or []:
            _shares[share.name] = storage.FileShare(
                resource_name=self._child_name(share.name, self._name_of_share),
                args=storage.FileShareArgs(
                    share_name=share.name,
                    account_name=self.storage_account.name,
                    resource_group_name=self.stack.resource_group.name,
                    share_quota=share.share_quota,
                ),
                opts=self._child_opts(
                    ("FileShare", share.name),
                    share.name,
                    self._name_of_share,
                    pulumi.ResourceOptions(parent=self.storage_account),
                ),
            )
        return _shares

    def _storage_file_share_security(self) -> storage.FileServiceProperties | None:
        key: LegacyKey = ("FileServiceProperties",)
        workload = self.stack.workload_name
        return storage.FileServiceProperties(
            resource_name=self._child_name(workload, self._name_of_file_service),
            args=storage.FileServicePropertiesArgs(
                resource_group_name=self.stack.resource_group.name,
                account_name=self.storage_account.name,
                file_services_name="default",
                protocol_settings=storage.ProtocolSettingsArgs(
                    smb=storage.SmbSettingArgs(
                        # Note: Currently Azure doesn't support Kerberos AD authentication for SMB mounts
                        authentication_methods="NTLMv2;Kerberos;",
                        # cifs-utils version installed by most Linux distros don't support AES-256-GCM yet
                        # so also enable AES-128-GCM
                        channel_encryption="AES-256-GCM;AES-128-GCM;",
                        kerberos_ticket_encryption="AES-256;",
                        # Enforce the use of SMB3.1.1
                        # Encryption is enabled by default in SMB3.1.1
                        versions="SMB3.1.1;",
                    ),
                ),
                share_delete_retention_policy=storage.DeleteRetentionPolicyArgs(
                    days=30, enabled=True
                ),
            ),
            opts=self._child_opts(key, workload, self._name_of_file_service),
        )

    def _sftp_users(self) -> list[storage.LocalUser]:
        users = []
        existing_containers: set[str] = set(self.config.storage_containers or [])

        if self.config.sftp_users:
            for user in self.config.sftp_users:
                for container_permission in user.containers:
                    container_name = container_permission.container_name

                    # Check if the container exists
                    if container_name not in existing_containers:
                        raise ValueError(
                            f"Container '{container_name}' does not exist for user '{user.username}'. Container name must be speficied in 'storage_containers' config."
                        )

                    permission_scopes = [
                        storage.PermissionScopeArgs(
                            permissions="".join(container_permission.permissions),
                            service="blob",
                            resource_name=container_name,
                        )
                    ]

                    part = sftp_user_part(container_name, user.username)
                    sftp_user = storage.LocalUser(
                        resource_name=self._child_name(part, self._name_of_local_user),
                        args=storage.LocalUserArgs(
                            account_name=self.storage_account.name,
                            username=user.username,
                            resource_group_name=self.stack.resource_group.name,
                            home_directory=user.home_directory,
                            has_ssh_password=user.password_auth,
                            permission_scopes=permission_scopes,
                            ssh_authorized_keys=[
                                storage.SshPublicKeyArgs(key=key.key, description=key.description)
                                for key in user.ssh_keys or []
                            ],
                        ),
                        opts=self._child_opts(
                            ("LocalUser", part),
                            part,
                            self._name_of_local_user,
                            pulumi.ResourceOptions(
                                parent=self.storage_account, depends_on=self.storage_container
                            ),
                        ),
                    )
                    users.append(sftp_user)
        return users

    def get_endpoints(self, suffix: str | None = None) -> dict[str, pulumi.Output[Any]]:
        if (
            self.config.routing.routing_preference is storage.RoutingChoice.MICROSOFT_ROUTING
            and self.config.routing.publish_microsoft_endpoints
        ):
            endpoints: pulumi.Output[Any] = (
                self.storage_account.primary_endpoints.microsoft_endpoints
            )
        else:
            endpoints = self.storage_account.primary_endpoints

        # Endpoint availability depends on the SKU
        # see: https://learn.microsoft.com/en-us/azure/storage/common/storage-account-overview#types-of-storage-accounts

        active_endpoints = {}
        if endpoints.blob:
            active_endpoints.update({f"blob{'-' + suffix if suffix else ''}": endpoints.blob})

        if self.config.sku.value.startswith("Standard") and endpoints.table:
            active_endpoints.update({f"tables{'-' + suffix if suffix else ''}": endpoints.table})

        if (
            self.config.sku.value.startswith("Standard")
            or self.config.kind == storage.Kind.FILE_STORAGE
        ) and endpoints.file:
            active_endpoints.update({f"file{'-' + suffix if suffix else ''}": endpoints.file})

        if self.config.sku.value.startswith("Standard") and endpoints.queue:
            active_endpoints.update({f"queue{'-' + suffix if suffix else ''}": endpoints.queue})

        return active_endpoints

    def endpoint_secrets(self) -> dict[str, pulumi.Output[Any]]:
        """The account's endpoints as app secrets: `blob-endpoint`, ... with legacy names, and
        `{name}-blob-endpoint`, ... with scoped names."""
        return {
            self.naming.endpoint_secret(key): endpoint
            for key, endpoint in self.get_endpoints(suffix="endpoint").items()
        }

    @property
    def role_assignment_namespace(self) -> str | None:
        """`IamAssignmentConfig.name_namespace` for role assignments that grant apps access."""
        return self.naming.role_assignment_namespace

    @property
    def previous_role_assignment_namespaces(self) -> tuple[str | None, ...]:
        """Namespaces those role assignments had with the other naming, to alias them."""
        return self.naming.previous_role_assignment_namespaces

    def get_private_endpoints(self) -> dict[pulumi.Output[str], dict[str, Any]] | None:
        if self.private_endpoints:
            return {
                endpoint.private_endpoint.type: {
                    "name": endpoint.name,
                    "fqdn": endpoint.private_endpoint.custom_dns_configs.fqdn,
                    "ip": endpoint.private_endpoint.custom_dns_configs.ip_addresses,
                }
                for endpoint in self.private_endpoints
            }

    def _outputs(self) -> None:
        self.register_outputs(
            outputs={
                "storage_account": self.storage_account,
                "private_endpoints": self.private_endpoints,
            }
        )

        self.stack.export(
            exports={
                "storage_account": {
                    "name": self.storage_account.name,
                    "id": self.storage_account.id,
                    "endpoints": self.get_endpoints(),
                    "private_endpoints": self.get_private_endpoints(),
                },
            },
            prefix=self.naming.exports_prefix(self.config.exports_prefix),
        )


def _component_name(stack: AzureStack, config: StorageAccountConfig | None) -> str:
    """`st-{name}`, or `st-{workload_name}` for an account without a name. Before #245 every
    component had the latter (`config` None)."""
    return f"st-{(config.name if config else None) or stack.workload_name}"


def endpoint_secret_names(config: StorageAccountConfig, naming: StorageAccountNaming) -> list[str]:
    """The names `StorageAccount.endpoint_secrets()` gives, without creating the account.

    Endpoint availability depends on the SKU and kind, as in `StorageAccount.get_endpoints`.
    """
    standard = config.sku.value.startswith("Standard")
    services = ["blob"]
    if standard:
        services.append("tables")
    if standard or config.kind == storage.Kind.FILE_STORAGE:
        services.append("file")
    if standard:
        services.append("queue")
    return [naming.endpoint_secret(f"{service}-endpoint") for service in services]


def create_storage_accounts(
    stack: AzureStack,
    configs: Sequence[StorageAccountConfig],
    opts: pulumi.ResourceOptions | None = None,
    *,
    stack_for: Callable[[StorageAccountConfig], AzureStack] | None = None,
) -> list[StorageAccount]:
    """Create one `StorageAccount` per config under the same parent.

    The accounts' names are planned together (`plan_storage_naming`): the account with legacy
    names keeps the names a stack deployed with it alone has, including the component alias
    `st-{workload_name}`, and the others get names scoped by their account name. The list is
    checked like `UniqueStorageAccountConfigs` before anything is registered.

    When another account is named like the workload, its own component is `st-{workload_name}`,
    and the legacy account does not alias that name: two claims on one URN fail the update.
    For a stack deployed before #245 that account then takes over the old component's state
    entry and the legacy account gets a new component. Nothing inside moves: child URNs hold
    the parent's type, not its name, so the legacy account's resources keep their URNs and
    are only re-parented.

    Args:
        stack_for: Returns the stack for an account, e.g. to give each one its own
            `exports_prefix`. Defaults to `stack`. The accounts must share the workload name,
            environment and location, which their legacy names are built from.

    Raises:
        ValueError: names collide, or the `legacy_names` flags are missing or conflict.
    """
    configs = _validate_storage_accounts(list(configs))
    stacks = [stack_for(config) if stack_for else stack for config in configs]
    own_names = {_component_name(st, config) for st, config in zip(stacks, configs, strict=True)}
    return [
        StorageAccount(
            stack=st,
            config=config,
            opts=opts,
            legacy_alias=_component_name(st, None) not in own_names,
            naming=naming,
        )
        for st, config, naming in zip(stacks, configs, plan_storage_naming(configs), strict=True)
    ]
