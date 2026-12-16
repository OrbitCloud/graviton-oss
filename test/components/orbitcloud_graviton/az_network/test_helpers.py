from collections.abc import Iterator
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from azure.mgmt.network.models import AzureFirewallFqdnTag, ServiceTagsListResult

from orbitcloud_graviton.az_network import helpers


def _clear_caches() -> None:
    helpers.fetch_service_tags.cache_clear()
    helpers.fetch_fqdn_tags.cache_clear()


@pytest.fixture
def network_client(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    """Patch auth and the NetworkManagementClient, returning the client mock."""
    monkeypatch.setattr(
        helpers.authorization,
        "get_client_config",
        lambda: SimpleNamespace(subscription_id="00000000-0000-0000-0000-000000000000"),
    )
    monkeypatch.setattr(
        helpers.authorization, "get_client_token", lambda: SimpleNamespace(token="token")
    )
    client = MagicMock()
    monkeypatch.setattr(helpers, "NetworkManagementClient", lambda **_: client)
    _clear_caches()
    yield client
    _clear_caches()


def test_fetch_service_tags_reads_names_from_sdk_model(network_client: MagicMock) -> None:
    network_client.service_tags.list.return_value = ServiceTagsListResult(
        {"values": [{"name": "AzureCloud"}, {"name": "Storage.NorthEurope"}]}
    )

    assert helpers.fetch_service_tags(location="northeurope") == [
        "AzureCloud",
        "Storage.NorthEurope",
    ]
    network_client.service_tags.list.assert_called_once_with(location="northeurope")


def test_fetch_service_tags_raises_when_empty(network_client: MagicMock) -> None:
    network_client.service_tags.list.return_value = ServiceTagsListResult({"values": []})

    with pytest.raises(RuntimeError, match="Failed to fetch service tags"):
        helpers.fetch_service_tags(location="northeurope")


def test_fetch_fqdn_tags_reads_names_from_sdk_model(network_client: MagicMock) -> None:
    network_client.azure_firewall_fqdn_tags.list_all.return_value = [
        AzureFirewallFqdnTag({"properties": {"fqdnTagName": "WindowsUpdate"}}),
        AzureFirewallFqdnTag({"properties": {"fqdnTagName": "AzureBackup"}}),
    ]

    assert helpers.fetch_fqdn_tags() == ["WindowsUpdate", "AzureBackup"]
