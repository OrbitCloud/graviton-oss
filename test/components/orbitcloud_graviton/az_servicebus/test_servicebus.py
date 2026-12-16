"""Tests for the Service Bus component."""

from ipaddress import IPv4Network
from uuid import UUID

import pulumi
from pulumi_azure_native import servicebus as sb

from orbitcloud_graviton.pulumi_mocks import set_mocks

set_mocks()

from orbitcloud_graviton.az_servicebus import (  # noqa: E402
    ServiceBus,
    ServiceBusNamespaceConfig,
)
from orbitcloud_graviton.pulumi_lib import AzureStack  # noqa: E402


def _make_stack() -> AzureStack:
    return AzureStack(
        subscription_id=UUID("00000000-0000-0000-0000-000000000000"),
        tenant_id=UUID("00000000-0000-0000-0000-000000000000"),
        location="northeurope",
        workload_name="testworkload",
        env="test",
        skip_exports=True,
    )


def test_allowed_public_ips_accept_network_instances() -> None:
    config = ServiceBusNamespaceConfig(allowed_public_ips=[IPv4Network("8.8.8.0/24")])

    assert config.allowed_public_ips == [IPv4Network("8.8.8.0/24")]


def test_no_ip_filter_rules_without_allowed_public_ips() -> None:
    component = ServiceBus(stack=_make_stack(), config=ServiceBusNamespaceConfig())

    assert component.ip_filter_rules is None


@pulumi.runtime.test
def test_ip_filter_rules_enable_public_network_access() -> None:
    # The rule set shares publicNetworkAccess with the namespace. pulumi-azure-native
    # >= 3.28 no longer sends "Enabled" by default, so without it the namespace stays
    # closed and allowed_public_ips does nothing.
    config = ServiceBusNamespaceConfig.model_validate({"allowed_public_ips": ["8.8.8.0/24"]})
    component = ServiceBus(stack=_make_stack(), config=config)

    assert component.ip_filter_rules is not None

    def check(value: str | None) -> None:
        assert value == sb.PublicNetworkAccessFlag.ENABLED

    return component.ip_filter_rules.public_network_access.apply(check)  # type: ignore[return-value]
