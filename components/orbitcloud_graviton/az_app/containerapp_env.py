from collections import Counter
from typing import Any, Literal

import pulumi
from pulumi_azure_native import app, dns, monitor, storage
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    model_validator,
)

from orbitcloud_graviton.az_lib.types import AzureIdRef, DictRef, StrRef
from orbitcloud_graviton.az_monitor import diagnostic_setting
from orbitcloud_graviton.az_network import DnsZone, DnsZoneConfig
from orbitcloud_graviton.az_network.types import ARecord, TxtRecord
from orbitcloud_graviton.az_storage import (
    StorageAccount,
    StorageAccountConfig,
    StorageAccountFileShareConfig,
    create_storage_accounts,
)
from orbitcloud_graviton.az_storage.naming import resolve_legacy_names
from orbitcloud_graviton.pulumi_lib import AzureStack, DomainName, fmt_name

from ._env_schema import ConsumptionProfile, DedicatedProfile, WorkloadProfile
from .certificate import CertificateConfig, certificate

SEVERAL_DEPLOYED_MANAGED_STORAGES = (
    "If the environment already has several of these storages, the storages set to false keep "
    "their resources, renamed through aliases, and every storage keeps its own "
    "cae_storage_{name} output, so set true on any one of them."
)
"""What the `legacy_names` messages say about an environment with several managed storages."""


class ManagedStorageFileShare(BaseModel):
    name: str
    nfs_v3: bool | None = None
    access_mode: Literal["ReadOnly", "ReadWrite"] | None = None

    model_config = ConfigDict(extra="forbid")


class ManagedStorage(BaseModel):
    name: str
    file_shares: list[ManagedStorageFileShare]
    type: Literal["SMB", "NFS"] | None = None
    sku: storage.SkuName = storage.SkuName.STANDARD_ZRS
    allowed_private_subnets: list[AzureIdRef] | None = None
    legacy_names: bool | None = Field(
        default=None,
        description=(
            "Keep the resource names this storage's account had before names were scoped per "
            "account. A single managed storage keeps them unless this is false. With several, "
            "set it on each and true on at most one. Adding storages to an environment that "
            "has one: true on that storage, false on the storages you add. An environment "
            "that already has several: any one of them."
        ),
    )
    account_name: str | None = Field(
        default=None,
        pattern=r"^[a-z0-9]{3,24}$",
        description=(
            "Storage account name: 3-24 lowercase letters and digits, globally unique. "
            "Defaults to stcae{first 8 letters and digits of name}{env}001."
        ),
    )

    model_config = ConfigDict(arbitrary_types_allowed=True, extra="forbid")

    @property
    def account_name_prefix(self) -> str:
        """The part of the derived account name that comes from `name`."""
        return "".join(c for c in self.name if c.isalnum()).lower()[:8]

    def account_name_for(self, env: str) -> str:
        return self.account_name or f"stcae{self.account_name_prefix}{env}001"

    def environment_storage_name(self, share: ManagedStorageFileShare) -> str:
        """`{name}-{share}`, lowercase, underscores to hyphens, at most 50 characters."""
        return f"{self.name}-{share.name}".lower().replace("_", "-")[:50]


def _same_account_names(groups: dict[str, list[str]]) -> str | None:
    clashes = [
        f"{', '.join(storages)} get the same storage account name {account}"
        for account, storages in groups.items()
        if len(storages) > 1
    ]
    if not clashes:
        return None
    return f"Managed storages {'; '.join(clashes)}; set account_name on all but one of them."


class CustomDomainConfig(BaseModel):
    name: DomainName
    create_dns_suffix: bool | None = False
    dns_zone_id: AzureIdRef | None = None
    dns_zone_stack: DictRef | None = None

    cert_value: StrRef | str
    cert_pass: StrRef | str

    model_config = ConfigDict(arbitrary_types_allowed=True, extra="forbid")


class ContainerAppEnvConfig(BaseModel):
    workload_profiles: list[WorkloadProfile] = Field(
        default_factory=lambda: [ConsumptionProfile()],
        title="Workload Profiles",
        description="List of workload profiles for instances behind the Container App Environment.",
    )

    subnet_id: AzureIdRef | None = Field(
        default=None,
        title="Subnet to run in",
        description="The subnet to run the Container App Environment in. Required for Zone Redundancy.",
        examples=[
            "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-name/providers/Microsoft.Network/virtualNetworks/vnet-name/subnets/subnet-name"
            "stack://project/stack-name/output-name",
            "stack://project/stack-name/output-name.subnet_id",
            "stack://project/stack-name/output-name.subnets.subnet_id",
        ],
    )
    zone_redundant: bool | None = False
    public_network_access: bool | None = False

    certificates: list[CertificateConfig] | None = None

    custom_domain: CustomDomainConfig | None = None

    dapr_appi_connstring: str | pulumi.Output | None = None
    dapr_appi_instrumentation_key: str | pulumi.Output | None = None

    log_workspace_id: AzureIdRef | None = None

    storage: list[ManagedStorage] | None = None
    tags: dict[str, StrRef | str] | None = None

    @model_validator(mode="after")
    def zone_redundancy_requires_subnet(m: "ContainerAppEnvConfig") -> "ContainerAppEnvConfig":
        if m.zone_redundant and not m.subnet_id:
            raise ValueError(
                "subnet_id config required for Zone Redundancy. Please provide a subnet."
            )
        return m

    @model_validator(mode="after")
    def unique_storage_names(self) -> "ContainerAppEnvConfig":
        storages = self.storage or []
        duplicates = sorted(n for n, c in Counter(ms.name for ms in storages).items() if c > 1)
        if duplicates:
            raise ValueError(f"Managed storage names must be unique, duplicated: {duplicates}")

        resolve_legacy_names(
            [(ms.name, ms.legacy_names) for ms in storages],
            noun="managed storage",
            several_deployed=SEVERAL_DEPLOYED_MANAGED_STORAGES,
        )

        # Derived account names share `env`, so equal prefixes mean equal names. The full
        # names, overrides against derived ones, are checked when the accounts are created.
        accounts: dict[str, list[str]] = {}
        for ms in storages:
            account = ms.account_name or f"stcae{ms.account_name_prefix}{{env}}001"
            accounts.setdefault(account, []).append(ms.name)
        if message := _same_account_names(accounts):
            raise ValueError(message)

        env_storages = Counter(
            ms.environment_storage_name(share) for ms in storages for share in ms.file_shares
        )
        duplicates = sorted(n for n, c in env_storages.items() if c > 1)
        if duplicates:
            raise ValueError(
                "Container App environment storage names must be unique, duplicated: "
                f"{duplicates}. They are built from the managed storage and file share names."
            )
        return self

    model_config = ConfigDict(arbitrary_types_allowed=True, extra="forbid")


class ContainerAppEnv(pulumi.ComponentResource):
    def __init__(
        self,
        stack: AzureStack,
        config: ContainerAppEnvConfig,
        opts: pulumi.ResourceOptions | None = None,
    ) -> None:
        self.stack: AzureStack = stack
        self.config: ContainerAppEnvConfig = config

        super().__init__(
            "Graviton:az_app:ContainerAppEnv",
            name=f"cae-{self.stack.workload_name}",
            props=None,
            opts=opts,
        )
        self._opts: pulumi.ResourceOptions = pulumi.ResourceOptions.merge(
            opts1=opts, opts2=pulumi.ResourceOptions(parent=self)
        )

        self.environment: app.ManagedEnvironment = self._environment()
        self.dns_records: list[dns.RecordSet] | None = self._dns_records()
        self.certificates: dict[str, app.Certificate] = self._certificates()
        self.storage_accounts: list[StorageAccount] | None = self._storage_accounts()
        self.environment_storages: list[app.ManagedEnvironmentsStorage] | None = (
            self._environment_storage()
        )
        self._diagnostic_settings()

        self._outputs()

    def _environment(self) -> app.ManagedEnvironment:
        environment = app.ManagedEnvironment(
            resource_name=self.stack.name_for(resource_type=app.ManagedEnvironment),
            environment_name=self.stack.name_for(resource_type=app.ManagedEnvironment),
            resource_group_name=self.stack.resource_group.name,
            location=self.stack.location,
            # Workload config
            workload_profiles=self._workload_profiles(),
            zone_redundant=self.config.zone_redundant,
            # Logging
            app_logs_configuration=app.AppLogsConfigurationArgs(destination="azure-monitor"),
            dapr_ai_connection_string=self.config.dapr_appi_connstring,
            dapr_ai_instrumentation_key=self.config.dapr_appi_instrumentation_key,
            # Custom domain config
            custom_domain_configuration=self._custom_domain(),
            # VNET config
            vnet_configuration=self._vnet_config(),
            infrastructure_resource_group=(
                self.stack.resource_group.name.apply(lambda name: f"{name}-CAE_INFRA")
                if self.config.subnet_id
                else None
            ),  # When VNET integrated, a separate resource group is automatically created for the LB
            tags=self.config.tags,
            opts=self._opts,
        )

        return environment

    def _dns_records(self) -> list[dns.RecordSet] | None:
        if self.config.custom_domain and self.config.custom_domain.dns_zone_id:
            stack: AzureStack | None = None
            if self.config.custom_domain.dns_zone_stack and isinstance(
                self.config.custom_domain.dns_zone_stack, dict
            ):
                stack_args: dict[str, Any] = self.config.custom_domain.dns_zone_stack
                stack_args["skip_exports"] = True
                stack = AzureStack.model_validate(obj=stack_args)

            zone = DnsZone(
                dns_zone_id=self.config.custom_domain.dns_zone_id,
                config=DnsZoneConfig(
                    name=self.config.custom_domain.name,
                    records=[
                        ARecord(
                            relative_name="*",
                            ip_addresses=[self.environment.static_ip],
                        ),
                        TxtRecord(
                            relative_name="asuid",
                            values=[
                                self.environment.custom_domain_configuration.custom_domain_verification_id
                            ],
                        ),
                        TxtRecord(
                            relative_name="*",
                            values=[
                                self.environment.custom_domain_configuration.custom_domain_verification_id
                            ],
                        ),
                    ],
                ),
                stack=stack or self.stack,
                opts=self._opts,
            )
            return zone.records

    def _workload_profiles(self) -> list[app.WorkloadProfileArgs]:
        return [
            app.WorkloadProfileArgs(
                workload_profile_type=profile.workload_type,
                name=profile.name,
                minimum_count=(
                    profile.minimum_count if isinstance(profile, DedicatedProfile) else None
                ),
                maximum_count=(
                    profile.maximum_count if isinstance(profile, DedicatedProfile) else None
                ),
            )
            for profile in self.config.workload_profiles
        ]

    def _vnet_config(self) -> app.VnetConfigurationArgs | None:
        return (
            app.VnetConfigurationArgs(
                infrastructure_subnet_id=self.config.subnet_id,
                internal=(not self.config.public_network_access),
            )
            if self.config.subnet_id
            else None
        )

    def _custom_domain(self) -> app.CustomDomainConfigurationArgs | None:
        if not self.config.custom_domain:
            return None

        if self.config.custom_domain.create_dns_suffix:
            return app.CustomDomainConfigurationArgs(
                certificate_password=str(self.config.custom_domain.cert_pass),
                certificate_value=str(self.config.custom_domain.cert_value),
                dns_suffix=self.config.custom_domain.name,
            )

    def _diagnostic_settings(self) -> monitor.DiagnosticSetting | None:
        if self.config.log_workspace_id:
            return diagnostic_setting(
                resource=self.environment,
                log_workspace_id=self.config.log_workspace_id,
                metric_categories=["AllMetrics"],
                log_categories=[
                    "ContainerAppConsoleLogs",
                    "ContainerAppSystemLogs",
                    "AppEnvSpringAppConsoleLogs",
                ],
                opts=pulumi.ResourceOptions(parent=self.environment),
            )

    def _certificates(self) -> dict[str, app.Certificate]:
        # Also add the custom domain certificate as a certificate resource if it doesn't exist
        self.config.certificates = self.config.certificates or []
        if self.config.custom_domain and not any(
            cert.name == self.config.custom_domain.name for cert in self.config.certificates
        ):
            self.config.certificates.append(
                CertificateConfig(
                    name=self.config.custom_domain.name,
                    cert_value=SecretStr(str(self.config.custom_domain.cert_value)),
                    cert_pass=SecretStr(str(self.config.custom_domain.cert_pass)),
                ),
            )

        return (
            {
                cert.name: certificate(
                    stack=self.stack,
                    environment=self.environment,
                    cert=cert,
                    opts=self._opts,
                )
                for cert in self.config.certificates
            }
            if self.config.certificates
            else {}
        )

    def _storage_accounts(self) -> list[StorageAccount] | None:
        if not self.config.storage:
            return None

        accounts: dict[str, list[str]] = {}
        for managed in self.config.storage:
            accounts.setdefault(managed.account_name_for(self.stack.env), []).append(managed.name)
        if message := _same_account_names(accounts):
            raise ValueError(message)

        return create_storage_accounts(
            stack=self.stack,
            configs=[self._storage_account_config(managed) for managed in self.config.storage],
            opts=pulumi.ResourceOptions(parent=self.environment),
        )

    def _storage_account_config(self, managed: ManagedStorage) -> StorageAccountConfig:
        # Combine CAE subnet with any additional storage subnets, deduplicating
        subnets: list[AzureIdRef] | None = None
        if self.config.subnet_id or managed.allowed_private_subnets:
            seen: set[str] = set()
            subnets = []
            for sid in [
                *(([self.config.subnet_id]) if self.config.subnet_id else []),
                *(managed.allowed_private_subnets or []),
            ]:
                if isinstance(sid, str):
                    if sid not in seen:
                        seen.add(sid)
                        subnets.append(sid)
                else:
                    subnets.append(sid)  # Output[str] can't be deduped at plan time

        return StorageAccountConfig(
            name=managed.account_name_for(self.stack.env),
            legacy_names=managed.legacy_names,
            kind=storage.Kind.STORAGE_V2,
            sku=managed.sku,
            hierarchical_namespace=True,
            allow_shared_key_access=True,
            public_network_access=storage.PublicNetworkAccess.ENABLED,
            allowed_private_subnets=subnets,
            file_shares=[
                StorageAccountFileShareConfig(name=share.name) for share in managed.file_shares
            ],
            exports_prefix=f"cae_storage_{managed.name}",
        )

    def _environment_storage(self) -> list[app.ManagedEnvironmentsStorage] | None:
        if not self.config.storage or not self.storage_accounts:
            return None

        env_storages: list[app.ManagedEnvironmentsStorage] = []

        for managed, sa in zip(self.config.storage, self.storage_accounts, strict=True):
            for share in managed.file_shares:
                storage_name = managed.environment_storage_name(share)

                # Retrieve storage account keys as a secret (use _output variant for Output[str] args)
                account_key = storage.list_storage_account_keys_output(
                    account_name=sa.storage_account.name,
                    resource_group_name=self.stack.resource_group.name,
                ).apply(lambda keys: pulumi.Output.secret(keys.keys[0].value))

                env_storage = app.ManagedEnvironmentsStorage(
                    resource_name=f"caest-{storage_name}",
                    environment_name=self.environment.name,
                    storage_name=storage_name,
                    resource_group_name=self.stack.resource_group.name,
                    properties=app.ManagedEnvironmentStoragePropertiesArgs(
                        azure_file=app.AzureFilePropertiesArgs(
                            account_name=sa.storage_account.name,
                            account_key=account_key,
                            share_name=share.name,
                            access_mode=share.access_mode,
                        ),
                    ),
                    opts=pulumi.ResourceOptions(
                        parent=self.environment,
                        depends_on=[sa],
                    ),
                )
                env_storages.append(env_storage)

        return env_storages

    def _outputs(self) -> None:
        self.register_outputs(
            outputs={
                "environment": self.environment,
                "certificates": self.certificates,
            }
        )

        def _cert_exports() -> dict[str, dict[str, Any]]:
            _certs: dict[Any, Any] = {}
            for key, val in self.certificates.items():
                _certs[fmt_name(key)] = {
                    "id": val.id,
                    "name": val.name,
                    "subject_name": val.properties.subject_name,
                    "issue_date": val.properties.issue_date,
                    "expiration_date": val.properties.expiration_date,
                    "thumbprint": val.properties.thumbprint,
                    "valid": val.properties.valid,
                }
            return _certs

        self.stack.export(
            exports={
                "containerapp_env": {
                    "id": self.environment.id,
                    "name": self.environment.name,
                    "static_ip": self.environment.static_ip,
                    "custom_domain_verification_id": self.environment.custom_domain_configuration.custom_domain_verification_id,
                    "dns_suffix": self.environment.custom_domain_configuration.dns_suffix,
                    "certificates": _cert_exports(),
                }
            }
        )
