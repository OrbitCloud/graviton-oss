"""Tests for the Microsoft Fabric capacity component."""

from typing import Any
from unittest.mock import patch
from uuid import UUID

import pulumi
import pytest
from pulumi_azure_native import fabric

from orbitcloud_graviton.pulumi_mocks import set_mocks

set_mocks()

from orbitcloud_graviton.az_fabric import (  # noqa: E402
    FabricCapacity,
    FabricCapacityConfig,
    FabricCapacityOverageConfig,
    FabricCapacitySku,
)
from orbitcloud_graviton.pulumi_lib import AzureStack  # noqa: E402

ADMINS = ["admin@contoso.com"]


def _make_stack(**overrides) -> AzureStack:
    defaults = {
        "subscription_id": UUID("00000000-0000-0000-0000-000000000000"),
        "tenant_id": UUID("00000000-0000-0000-0000-000000000000"),
        "location": "northeurope",
        "workload_name": "testworkload",
        "env": "test",
        "skip_exports": True,
    }
    defaults.update(overrides)
    return AzureStack(**defaults)


def _config(**overrides) -> FabricCapacityConfig:
    defaults: dict[str, Any] = {"administrators": ADMINS}
    defaults.update(overrides)
    return FabricCapacityConfig(**defaults)


# --- Config ---


def test_config_defaults() -> None:
    config = _config()

    assert config.sku is FabricCapacitySku.F2
    assert config.name is None
    assert config.location is None
    assert config.tags is None
    assert config.overage is None


def test_config_forbids_extra() -> None:
    with pytest.raises(ValueError):
        FabricCapacityConfig.model_validate({"administrators": ADMINS, "unknown": "value"})


@pytest.mark.parametrize(
    "sku",
    [
        "F0",
        "F2",
        "F4",
        "F8",
        "F16",
        "F32",
        "F64",
        "F128",
        "F256",
        "F512",
        "F1024",
        "F2048",
        "F4096",
        "F8192",
    ],
)
def test_sku_accepts_fabric_sizes(sku: str) -> None:
    assert _config(sku=sku).sku == sku


@pytest.mark.parametrize("sku", ["F1", "F3", "F100", "f64", "P1", "A1", "Trial", ""])
def test_sku_rejects_unknown_values(sku: str) -> None:
    with pytest.raises(ValueError):
        _config(sku=sku)


def test_administrators_are_required() -> None:
    with pytest.raises(ValueError, match="administrators"):
        FabricCapacityConfig.model_validate({})


def test_administrators_must_not_be_empty() -> None:
    with pytest.raises(ValueError, match="administrators"):
        _config(administrators=[])


@pytest.mark.parametrize("member", ["", "   "])
def test_administrators_reject_blank_members(member: str) -> None:
    with pytest.raises(ValueError, match="blank"):
        _config(administrators=["admin@contoso.com", member])


def test_administrators_accept_outputs() -> None:
    principal_id = pulumi.Output.from_input("00000000-0000-0000-0000-000000000001")

    config = _config(administrators=["admin@contoso.com", principal_id])

    assert config.administrators[1] is principal_id


@pytest.mark.parametrize("name", ["sales", "Sales", "sales2", "sales-analytics"])
def test_name_accepts_letters_digits_and_inner_hyphens(name: str) -> None:
    assert _config(name=name).name == name


@pytest.mark.parametrize(
    "name", ["", "sales_analytics", "sales.analytics", "sales analytics", "-sales", "sales-"]
)
def test_name_rejects_characters_azure_does_not_allow(name: str) -> None:
    with pytest.raises(ValueError):
        _config(name=name)


def test_overage_accepts_enabled_with_threshold() -> None:
    config = _config(overage={"enabled": True, "threshold_capacity_unit_hours": 12})

    assert config.overage == FabricCapacityOverageConfig(
        enabled=True, threshold_capacity_unit_hours=12
    )


def test_overage_accepts_zero_threshold() -> None:
    config = _config(overage={"enabled": True, "threshold_capacity_unit_hours": 0})

    assert config.overage is not None
    assert config.overage.threshold_capacity_unit_hours == 0


def test_overage_rejects_negative_threshold() -> None:
    with pytest.raises(ValueError, match="threshold_capacity_unit_hours"):
        _config(overage={"enabled": True, "threshold_capacity_unit_hours": -1})


def test_overage_enabled_requires_threshold() -> None:
    with pytest.raises(ValueError, match="threshold_capacity_unit_hours"):
        _config(overage={"enabled": True})


def test_overage_disabled_needs_no_threshold() -> None:
    config = _config(overage={"enabled": False})

    assert config.overage == FabricCapacityOverageConfig(enabled=False)


def test_overage_forbids_extra() -> None:
    with pytest.raises(ValueError):
        _config(overage={"enabled": False, "unknown": "value"})


@pytest.mark.parametrize(
    "overage",
    [{"enabled": True, "threshold_capacity_unit_hours": 12}, {"enabled": False}],
)
def test_overage_is_rejected_on_f0(overage: dict[str, Any]) -> None:
    # Microsoft: "Capacity overage works only with provisioned capacity. It
    # doesn't apply to F0 capacities." (enable-capacity-overage.md)
    with pytest.raises(ValueError, match="overage doesn't apply to F0"):
        _config(sku="F0", overage=overage)


# --- Name validation ---


def test_capacity_name_longer_than_63_characters_is_rejected() -> None:
    stack = _make_stack(workload_name="a" * 60)

    with pytest.raises(ValueError, match="3-63"):
        FabricCapacity(stack=stack, config=_config())


def test_capacity_name_with_invalid_stack_env_is_rejected() -> None:
    stack = _make_stack(env="dev+1")

    with pytest.raises(ValueError, match="lowercase letters and digits"):
        FabricCapacity(stack=stack, config=_config())


# --- Resources ---


@pulumi.runtime.test
def test_capacity_created() -> None:
    component = FabricCapacity(stack=_make_stack(), config=_config())

    assert isinstance(component.capacity, fabric.FabricCapacity)


@pulumi.runtime.test
def test_capacity_name_follows_naming_convention() -> None:
    component = FabricCapacity(stack=_make_stack(), config=_config())

    assert component.capacity._name == "fctestworkloadtestneu01"


@pulumi.runtime.test
def test_capacity_name_drops_hyphens_from_config_name() -> None:
    component = FabricCapacity(stack=_make_stack(), config=_config(name="sales-analytics"))

    assert component.capacity._name == "fcsalesanalyticstestneu01"


@pytest.mark.parametrize("env", ["dev-1", "dev_1", "dev.1"])
@pulumi.runtime.test
def test_capacity_name_drops_separators_from_stack_env(env: str) -> None:
    component = FabricCapacity(stack=_make_stack(env=env), config=_config())

    assert component.capacity._name == "fctestworkloaddev1neu01"


# Workloads whose names were valid before separators were dropped: title-casing in
# resource_namer turns "ß" into "ss", "ı" into "i", "ſ" into "s" and "ﬁ" into "fi".
@pytest.mark.parametrize(
    "workload_name", ["sales-ß", "data-ı", "log-ſ", "app-ﬁle", "sales-analytics", "SalesTeam"]
)
@pulumi.runtime.test
def test_capacity_name_is_unchanged_for_names_that_were_valid(workload_name: str) -> None:
    stack = _make_stack(workload_name=workload_name, env="dev")
    previous_name = stack.name_for(resource_type=fabric.FabricCapacity)

    component = FabricCapacity(stack=stack, config=_config())

    assert component.capacity._name == previous_name


@pulumi.runtime.test
def test_capacity_name_drops_separators_from_stack_workload_name() -> None:
    stack = _make_stack(workload_name="sales_analytics")

    component = FabricCapacity(stack=stack, config=_config())

    assert component.capacity._name == "fcsalesanalyticstestneu01"


@pulumi.runtime.test
def test_capacity_name_is_set_explicitly() -> None:
    with patch.object(fabric, "FabricCapacityArgs", wraps=fabric.FabricCapacityArgs) as spy:
        FabricCapacity(stack=_make_stack(), config=_config(name="sales"))

    assert spy.call_args.kwargs["capacity_name"] == "fcsalestestneu01"


@pulumi.runtime.test
def test_sku_maps_to_fabric_tier() -> None:
    component = FabricCapacity(stack=_make_stack(), config=_config(sku=FabricCapacitySku.F64))

    def check(sku) -> None:
        assert sku.name == "F64"
        assert sku.tier == fabric.RpSkuTier.FABRIC

    return component.capacity.sku.apply(check)  # type: ignore[return-value]


@pulumi.runtime.test
def test_f0_sku_maps_to_fabric_tier() -> None:
    component = FabricCapacity(stack=_make_stack(), config=_config(sku=FabricCapacitySku.F0))

    def check(sku) -> None:
        assert sku.name == "F0"
        assert sku.tier == fabric.RpSkuTier.FABRIC

    return component.capacity.sku.apply(check)  # type: ignore[return-value]


# --- Overage ---


@pulumi.runtime.test
def test_omitted_overage_keeps_the_stable_api_version_and_sends_nothing() -> None:
    with patch.object(fabric, "FabricCapacityArgs", wraps=fabric.FabricCapacityArgs) as spy:
        component = FabricCapacity(stack=_make_stack(), config=_config())

    assert isinstance(component.capacity, fabric.FabricCapacity)
    assert "overage" not in spy.call_args.kwargs
    assert not hasattr(component.capacity, "overage")


@pulumi.runtime.test
def test_overage_uses_an_api_version_that_has_it() -> None:
    component = FabricCapacity(
        stack=_make_stack(),
        config=_config(overage={"enabled": True, "threshold_capacity_unit_hours": 12}),
    )

    assert component.capacity._type == "azure-native:fabric/v20260801preview:FabricCapacity"


@pulumi.runtime.test
def test_overage_capacity_keeps_the_resource_name() -> None:
    component = FabricCapacity(
        stack=_make_stack(),
        config=_config(overage={"enabled": False}),
    )

    assert component.capacity._name == "fctestworkloadtestneu01"


@pulumi.runtime.test
def test_overage_capacity_aliases_the_stable_type() -> None:
    # Turning overage on for an existing capacity must update it, not replace it.
    component = FabricCapacity(
        stack=_make_stack(),
        config=_config(overage={"enabled": False}),
    )

    def check(urns: list[str]) -> None:
        assert any(
            urn.endswith("$azure-native:fabric:FabricCapacity::fctestworkloadtestneu01")
            for urn in urns
        )

    return pulumi.Output.all(*component.capacity._aliases).apply(check)  # type: ignore[return-value]


@pytest.mark.parametrize(
    ("overage", "expected"),
    [
        (
            {"enabled": True, "threshold_capacity_unit_hours": 12},
            {"state": "Enabled", "thresholdCapacityUnitHours": 12},
        ),
        (
            {"enabled": False, "threshold_capacity_unit_hours": 0},
            {"state": "Disabled", "thresholdCapacityUnitHours": 0},
        ),
        ({"enabled": False}, {"state": "Disabled"}),
    ],
)
@pulumi.runtime.test
def test_overage_maps_to_state_and_threshold(
    overage: dict[str, Any], expected: dict[str, Any]
) -> None:
    component = FabricCapacity(stack=_make_stack(), config=_config(overage=overage))

    def check(value) -> None:
        assert value == expected

    return component.capacity.overage.apply(check)  # type: ignore[return-value]


@pulumi.runtime.test
def test_overage_capacity_sends_the_same_properties() -> None:
    stack = _make_stack(tags={"env": "test"})
    component = FabricCapacity(
        stack=stack,
        config=_config(
            sku=FabricCapacitySku.F64,
            overage={"enabled": True, "threshold_capacity_unit_hours": 12},
        ),
    )

    def check(args: list[Any]) -> None:
        capacity_name, sku, administration, location, tags = args
        assert capacity_name == "fctestworkloadtestneu01"
        assert sku == {"name": "F64", "tier": "Fabric"}
        assert administration == {"members": ADMINS}
        assert location == "northeurope"
        assert tags == {"env": "test"}

    capacity = component.capacity
    return pulumi.Output.all(  # type: ignore[return-value]
        capacity.capacityName,  # type: ignore[attr-defined]
        capacity.sku,
        capacity.administration,
        capacity.location,
        capacity.tags,
    ).apply(check)


@pulumi.runtime.test
def test_administrators_map_to_administration_members() -> None:
    admins = ["admin@contoso.com", "ops@contoso.com"]
    component = FabricCapacity(stack=_make_stack(), config=_config(administrators=admins))

    def check(administration) -> None:
        assert administration.members == admins

    return component.capacity.administration.apply(check)  # type: ignore[return-value]


@pulumi.runtime.test
def test_location_defaults_to_resource_group_location() -> None:
    component = FabricCapacity(stack=_make_stack(), config=_config())

    def check(location: str) -> None:
        assert location == "northeurope"

    return component.capacity.location.apply(check)  # type: ignore[return-value]


@pulumi.runtime.test
def test_location_can_be_overridden() -> None:
    component = FabricCapacity(stack=_make_stack(), config=_config(location="westeurope"))

    def check(location: str) -> None:
        assert location == "westeurope"

    return component.capacity.location.apply(check)  # type: ignore[return-value]


@pulumi.runtime.test
def test_location_override_keeps_stack_region_in_name() -> None:
    component = FabricCapacity(stack=_make_stack(), config=_config(location="westeurope"))

    assert component.capacity._name == "fctestworkloadtestneu01"


@pulumi.runtime.test
def test_location_override_accepts_regions_az_lib_has_no_abbreviation_for() -> None:
    # Fabric isn't offered everywhere, so the override must not be limited to
    # the regions in az_lib's regions.yaml.
    component = FabricCapacity(stack=_make_stack(), config=_config(location="uksouth"))

    def check(location: str) -> None:
        assert location == "uksouth"
        assert component.capacity._name == "fctestworkloadtestneu01"

    return component.capacity.location.apply(check)  # type: ignore[return-value]


@pulumi.runtime.test
def test_tags_merge_stack_and_config_tags() -> None:
    stack = _make_stack(tags={"env": "test", "owner": "platform"})
    component = FabricCapacity(
        stack=stack, config=_config(tags={"owner": "data", "cost-center": "1234"})
    )

    def check(tags: dict[str, str]) -> None:
        assert tags == {"env": "test", "owner": "data", "cost-center": "1234"}

    return component.capacity.tags.apply(check)  # type: ignore[return-value]


@pulumi.runtime.test
def test_no_tags_when_neither_stack_nor_config_has_tags() -> None:
    component = FabricCapacity(stack=_make_stack(), config=_config())

    def check(tags) -> None:
        assert tags is None

    return component.capacity.tags.apply(check)  # type: ignore[return-value]


# --- Outputs ---


@pulumi.runtime.test
def test_id_and_name_properties_expose_capacity_outputs() -> None:
    component = FabricCapacity(stack=_make_stack(), config=_config())

    assert component.id is component.capacity.id
    assert component.name is component.capacity.name


@pulumi.runtime.test
def test_capacity_exported_on_stack() -> None:
    with patch("pulumi.export") as export:
        component = FabricCapacity(stack=_make_stack(skip_exports=False), config=_config())

    export.assert_called_once_with(
        name="fabric_capacity",
        value={"id": component.capacity.id, "name": component.capacity.name},
    )


@pulumi.runtime.test
def test_capacity_not_exported_when_exports_skipped() -> None:
    with patch("pulumi.export") as export:
        FabricCapacity(stack=_make_stack(), config=_config())

    export.assert_not_called()
