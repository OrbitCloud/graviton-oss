"""Microsoft Fabric capacity component."""

import re
from enum import StrEnum
from typing import Any

import pulumi
from pulumi_azure_native import fabric
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from orbitcloud_graviton.az_lib import resource_namer
from orbitcloud_graviton.pulumi_lib import AzureStack

# Azure's rule for Microsoft.Fabric/capacities names: 3-63 lowercase letters and
# digits, starting with a letter. Hyphens are not allowed.
CAPACITY_NAME_PATTERN: re.Pattern[str] = re.compile(r"^[a-z][a-z0-9]{2,62}$")

# pulumi-azure-native 3.x builds fabric.FabricCapacity on API version 2023-11-01,
# which has no "overage" property; 2026-08-01-preview is the first that has it.
# The azure-native provider still serves that version under its explicit type
# token, so a capacity with overage set uses it, through the same provider.
# Without overage the capacity stays on fabric.FabricCapacity, so existing
# capacities see no diff. The aliases make switching between the two an update.
OVERAGE_CAPACITY_TYPE: str = "azure-native:fabric/v20260801preview:FabricCapacity"


class FabricCapacitySku(StrEnum):
    """Fabric capacity sizes (F SKUs); the number is the provisioned capacity units (CUs).

    F0 (preview) provisions no CUs and has no fixed cost: every billing category is
    billed on demand, pay per use, within the spend limits set per category in the
    Fabric admin portal.
    """

    F0 = "F0"
    F2 = "F2"
    F4 = "F4"
    F8 = "F8"
    F16 = "F16"
    F32 = "F32"
    F64 = "F64"
    F128 = "F128"
    F256 = "F256"
    F512 = "F512"
    F1024 = "F1024"
    F2048 = "F2048"
    F4096 = "F4096"
    F8192 = "F8192"


class FabricCapacityOverageConfig(BaseModel):
    """Capacity overage: pay (at 3x the pay-as-you-go rate) for usage that would
    otherwise throttle the capacity, up to a rolling 24-hour threshold.

    Not for F0, which has no provisioned CUs to go over.
    """

    enabled: bool
    # Rolling 24-hour threshold in CU hours; reaching it throttles the capacity.
    # Required when enabled. Needs Fabric quota of 1/24th of the value.
    threshold_capacity_unit_hours: int | None = Field(default=None, ge=0)

    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="after")
    def _require_threshold_when_enabled(self) -> "FabricCapacityOverageConfig":
        if self.enabled and self.threshold_capacity_unit_hours is None:
            raise ValueError("threshold_capacity_unit_hours is required when overage is enabled")
        return self

    def to_args(self) -> dict[str, str | int]:
        args: dict[str, str | int] = {"state": "Enabled" if self.enabled else "Disabled"}
        if self.threshold_capacity_unit_hours is not None:
            args["thresholdCapacityUnitHours"] = self.threshold_capacity_unit_hours
        return args


class FabricCapacityConfig(BaseModel):
    # Workload part of the generated name. Hyphens are dropped, because Azure
    # does not allow them in capacity names; so are separators in the stack's
    # workload name and env. Envs that differ only by separators ("dev-1",
    # "dev1") therefore get the same capacity name for the same workload.
    name: str | None = Field(default=None, pattern=r"^[A-Za-z0-9]+(-[A-Za-z0-9]+)*$")
    sku: FabricCapacitySku = FabricCapacitySku.F2

    # Entra identities that administer the capacity, e.g. user principal names
    # (admin@contoso.com). Azure requires at least one.
    administrators: list[str | pulumi.Output[str]] = Field(min_length=1)

    # Region for the capacity; defaults to the stack's resource group location.
    # The generated name keeps the stack region abbreviation either way.
    location: str | None = None
    # Merged over the stack tags; these win on conflicting keys.
    tags: dict[str, str] | None = None

    # Capacity overage. None leaves the property out (the capacity keeps API
    # version 2023-11-01). Removing it later doesn't turn overage off in Azure:
    # set enabled=False for that.
    overage: FabricCapacityOverageConfig | None = None

    model_config = ConfigDict(arbitrary_types_allowed=True, extra="forbid")

    @field_validator("administrators")
    @classmethod
    def _reject_blank_administrators(
        cls, members: list[str | pulumi.Output[str]]
    ) -> list[str | pulumi.Output[str]]:
        if any(isinstance(member, str) and not member.strip() for member in members):
            raise ValueError("administrators must not contain blank members")
        return members

    @model_validator(mode="after")
    def _reject_overage_on_f0(self) -> "FabricCapacityConfig":
        # "Capacity overage works only with provisioned capacity. It doesn't apply
        # to F0 capacities." (Microsoft Fabric docs, enable-capacity-overage.md)
        if self.sku is FabricCapacitySku.F0 and self.overage is not None:
            raise ValueError(
                "overage doesn't apply to F0 capacities, which have no provisioned CUs; "
                "limit F0 spend with the per-category spend limits in the Fabric admin portal"
            )
        return self


class _FabricCapacityWithOverage(pulumi.CustomResource):
    """Microsoft.Fabric/capacities at API version 2026-08-01-preview, which has overage."""

    capacityName: pulumi.Output[str]
    name: pulumi.Output[str]
    location: pulumi.Output[str]
    tags: pulumi.Output[dict[str, str] | None]
    sku: pulumi.Output[dict[str, Any]]
    administration: pulumi.Output[dict[str, Any]]
    overage: pulumi.Output[dict[str, Any]]

    def __init__(
        self,
        resource_name: str,
        props: dict[str, Any],
        opts: pulumi.ResourceOptions,
    ) -> None:
        aliases = pulumi.ResourceOptions(
            aliases=[
                pulumi.Alias(type_="azure-native:fabric:FabricCapacity"),
                pulumi.Alias(type_="azure-native:fabric/v20231101:FabricCapacity"),
                pulumi.Alias(type_="azure-native:fabric/v20250115preview:FabricCapacity"),
            ]
        )
        super().__init__(
            OVERAGE_CAPACITY_TYPE,
            resource_name,
            {**props, "name": None, "azureApiVersion": None},
            pulumi.ResourceOptions.merge(opts, aliases),
        )


class FabricCapacity(pulumi.ComponentResource):
    """A Microsoft Fabric capacity (F SKU) with its administrators."""

    def __init__(
        self,
        stack: AzureStack,
        config: FabricCapacityConfig,
        opts: pulumi.ResourceOptions | None = None,
    ) -> None:
        self.stack: AzureStack = stack
        self.config: FabricCapacityConfig = config

        self._validate()

        super().__init__(
            "Graviton:FabricCapacity",
            name=f"fc-{config.name or stack.workload_name}-{stack.env}",
            props=None,
            opts=opts,
        )

        self._opts: pulumi.ResourceOptions = pulumi.ResourceOptions.merge(
            opts1=opts, opts2=pulumi.ResourceOptions(parent=self)
        )

        self.capacity: fabric.FabricCapacity | _FabricCapacityWithOverage = self._capacity()

        self._outputs()

    @property
    def name(self) -> pulumi.Output[str]:
        return self.capacity.name

    @property
    def id(self) -> pulumi.Output[str]:
        return self.capacity.id

    def _capacity_name(self) -> str:
        # resource_namer drops hyphens from the workload by title-casing each word
        # (which is also how "ß" becomes "ss"), but passes the env through as is.
        # Turn the workload's other separators into hyphens so they go the same
        # way, and drop the env's. A name without separators goes through exactly
        # what stack.name_for did, so names that were valid before don't change.
        # The region segment stays the stack's, also with a location override.
        workload_name = re.sub(r"[\s._/:]", "-", self.config.name or self.stack.workload_name)
        return resource_namer(
            resource_type=fabric.FabricCapacity,
            workload_name=workload_name,
            env=re.sub(r"[\s\-._/:]", "", self.stack.env),
            location=self.stack.location,
        )

    def _validate(self) -> None:
        capacity_name: str = self._capacity_name()

        if not CAPACITY_NAME_PATTERN.fullmatch(capacity_name):
            raise ValueError(
                f"Fabric capacity name '{capacity_name}' is invalid: Azure requires 3-63 "
                "lowercase letters and digits, starting with a letter"
            )

    def _tags(self) -> dict[str, str] | None:
        tags: dict[str, str] = {**(self.stack.tags or {}), **(self.config.tags or {})}
        return tags or None

    def _capacity(self) -> fabric.FabricCapacity | _FabricCapacityWithOverage:
        capacity_name: str = self._capacity_name()

        if self.config.overage is not None:
            return _FabricCapacityWithOverage(
                resource_name=capacity_name,
                props={
                    "capacityName": capacity_name,
                    "resourceGroupName": self.stack.resource_group.name,
                    "location": self.config.location or self.stack.resource_group.location,
                    "tags": self._tags(),
                    "sku": {"name": self.config.sku.value, "tier": "Fabric"},
                    "administration": {"members": self.config.administrators},
                    "overage": self.config.overage.to_args(),
                },
                opts=self._opts,
            )

        return fabric.FabricCapacity(
            resource_name=capacity_name,
            args=fabric.FabricCapacityArgs(
                capacity_name=capacity_name,
                resource_group_name=self.stack.resource_group.name,
                location=self.config.location or self.stack.resource_group.location,
                tags=self._tags(),
                sku=fabric.RpSkuArgs(name=self.config.sku, tier=fabric.RpSkuTier.FABRIC),
                administration=fabric.CapacityAdministrationArgs(
                    members=self.config.administrators,
                ),
            ),
            opts=self._opts,
        )

    def _outputs(self) -> None:
        self.register_outputs({"capacity": self.capacity})

        self.stack.export(
            exports={
                "fabric_capacity": {
                    "id": self.capacity.id,
                    "name": self.capacity.name,
                }
            }
        )
