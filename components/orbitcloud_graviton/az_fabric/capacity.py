"""Microsoft Fabric capacity component."""

import re
from enum import StrEnum

import pulumi
from pulumi_azure_native import fabric
from pydantic import BaseModel, ConfigDict, Field, field_validator

from orbitcloud_graviton.az_lib import resource_namer
from orbitcloud_graviton.pulumi_lib import AzureStack

# Azure's rule for Microsoft.Fabric/capacities names: 3-63 lowercase letters and
# digits, starting with a letter. Hyphens are not allowed.
CAPACITY_NAME_PATTERN: re.Pattern[str] = re.compile(r"^[a-z][a-z0-9]{2,62}$")


class FabricCapacitySku(StrEnum):
    """Fabric capacity sizes (F SKUs); the number is the capacity units (CUs)."""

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

    model_config = ConfigDict(arbitrary_types_allowed=True, extra="forbid")

    @field_validator("administrators")
    @classmethod
    def _reject_blank_administrators(
        cls, members: list[str | pulumi.Output[str]]
    ) -> list[str | pulumi.Output[str]]:
        if any(isinstance(member, str) and not member.strip() for member in members):
            raise ValueError("administrators must not contain blank members")
        return members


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

        self.capacity: fabric.FabricCapacity = self._capacity()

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

    def _capacity(self) -> fabric.FabricCapacity:
        capacity_name: str = self._capacity_name()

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
