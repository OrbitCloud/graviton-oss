from ipaddress import IPv4Address, IPv4Network

import pytest
from pydantic import BaseModel, ValidationError

from orbitcloud_graviton.az_network.types import PrivateIPv4Network, PublicIPv4Network


class DemoModel(BaseModel):
    public_network: PublicIPv4Network | None = None
    private_network: PrivateIPv4Network | None = None
    any_network: PrivateIPv4Network | PublicIPv4Network | None = None


def test_public_ipv4_network_validation() -> None:
    model = DemoModel.model_validate({"public_network": "8.8.8.0/24"})

    assert isinstance(model.public_network, IPv4Network)
    assert model.public_network == IPv4Network("8.8.8.0/24")


def test_public_network_without_netmask_exception() -> None:
    with pytest.raises(ValueError):
        DemoModel.model_validate({"public_network": "8.8.8.0"})


def test_public_network_private_cidr_exception() -> None:
    with pytest.raises(ValueError):
        DemoModel.model_validate({"public_network": "10.0.0.0/16"})


def test_private_network_validation() -> None:
    model = DemoModel.model_validate({"private_network": "10.0.0.0/16"})
    assert isinstance(model.private_network, IPv4Network)
    assert model.private_network == IPv4Network("10.0.0.0/16")


def test_private_network_without_netmask_exception() -> None:
    with pytest.raises(ValueError):
        DemoModel.model_validate({"private_network": "10.0.0.0"})


def test_private_network_public_cidr_exception() -> None:
    with pytest.raises(ValueError):
        DemoModel.model_validate({"private_network": "8.8.8.0/24"})


def test_public_network_accepts_network_instance() -> None:
    model = DemoModel(public_network=IPv4Network("8.8.8.0/24"))

    assert model.public_network == IPv4Network("8.8.8.0/24")


def test_private_network_accepts_network_instance() -> None:
    model = DemoModel(private_network=IPv4Network("10.0.0.0/16"))

    assert model.private_network == IPv4Network("10.0.0.0/16")


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("public_network", IPv4Network("10.0.0.0/16"), "must be a public network"),
        ("private_network", IPv4Network("8.8.8.0/24"), "must be a private network"),
        ("public_network", "8.8.8.0", "must be in CIDR format"),
        ("private_network", "10.0.0.0", "must be in CIDR format"),
        ("public_network", IPv4Address("8.8.8.8"), "must be in CIDR format"),
        ("private_network", IPv4Address("10.0.0.1"), "must be in CIDR format"),
        ("public_network", 134744064, "must be in CIDR format"),
        ("private_network", 167772160, "must be in CIDR format"),
    ],
)
def test_network_types_reject_with_validation_error(
    field: str, value: object, message: str
) -> None:
    with pytest.raises(ValidationError, match=message):
        DemoModel.model_validate({field: value})


@pytest.mark.parametrize("network", [IPv4Network("10.0.0.0/16"), IPv4Network("8.8.8.0/24")])
def test_private_or_public_network_union_accepts_network_instances(network: IPv4Network) -> None:
    model = DemoModel(any_network=network)

    assert model.any_network == network
