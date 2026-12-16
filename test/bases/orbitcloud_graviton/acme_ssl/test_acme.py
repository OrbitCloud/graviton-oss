"""Tests for the ACME SSL base."""

from typing import Any
from uuid import UUID

import pulumi
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from orbitcloud_graviton.pulumi_mocks import set_mocks

set_mocks()

from orbitcloud_graviton.acme_ssl.acme import AcmeSsl, AcmeSslConfig  # noqa: E402
from orbitcloud_graviton.pulumi_lib import AzureStack  # noqa: E402

# key_type values the ACME provider accepts since pulumiverse-acme 0.17
# (terraform-provider-acme 3.x renamed "2048" to "RSA2048"). Pulumi mocks skip
# provider validation, so check the value here.
PROVIDER_KEY_TYPES = {"EC256", "EC384", "RSA2048", "RSA3072", "RSA4096", "RSA8192"}

# lego v4 issued PKCS#1 keys; AcmeSsl converts them to PKCS#8 for Key Vault.
_KEY_PEM = (
    rsa.generate_private_key(public_exponent=65537, key_size=2048)
    .private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.TraditionalOpenSSL,
        encryption_algorithm=serialization.NoEncryption(),
    )
    .decode()
)


class AcmeMocks(pulumi.runtime.Mocks):
    def new_resource(self, args: pulumi.runtime.MockResourceArgs) -> list[Any]:
        outputs = dict(args.inputs)
        if args.typ in (
            "random:index/randomString:RandomString",
            "random:index/randomPassword:RandomPassword",
        ):
            outputs.setdefault("result", "mockrandom")
        if args.typ == "acme:index/certificate:Certificate":
            outputs.setdefault("certificatePem", "-----BEGIN CERTIFICATE-----\n")
            outputs.setdefault("privateKeyPem", _KEY_PEM)
            outputs.setdefault("issuerPem", "-----BEGIN CERTIFICATE-----\n")
        return [args.name + "_id", outputs]

    def call(self, args: pulumi.runtime.MockCallArgs) -> dict[Any, Any]:
        return {}


@pytest.fixture(autouse=True)
def _acme_mocks() -> None:
    pulumi.runtime.set_mocks(AcmeMocks(), project="mock-project", preview=False)


def _make_component(skip_exports: bool = True) -> AcmeSsl:
    stack = AzureStack(
        subscription_id=UUID("00000000-0000-0000-0000-000000000000"),
        tenant_id=UUID("00000000-0000-0000-0000-000000000000"),
        location="northeurope",
        workload_name="testworkload",
        env="test",
        skip_exports=skip_exports,
    )
    config = AcmeSslConfig.model_validate(
        {"dns_zone_name": "example.com", "acme_account_email": "ops@example.com"}
    )
    return AcmeSsl(stack=stack, config=config)


@pulumi.runtime.test
def test_certificate_key_type_is_accepted_by_the_acme_provider() -> None:
    component = _make_component()

    def check(key_type: str) -> None:
        assert key_type in PROVIDER_KEY_TYPES
        # Still RSA 2048: stacks whose state says "2048" can be migrated in place.
        assert key_type == "RSA2048"

    return component.certificate.key_type.apply(check)  # type: ignore[return-value]


@pulumi.runtime.test
def test_azure_x509_export_is_the_certificate_followed_by_a_pkcs8_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    exports: dict[str, Any] = {}
    monkeypatch.setattr(pulumi, "export", lambda name, value: exports.__setitem__(name, value))
    _make_component(skip_exports=False)

    def check(pem: str) -> None:
        cert = "-----BEGIN CERTIFICATE-----\n"
        assert pem.startswith(cert + "-----BEGIN PRIVATE KEY-----\n")
        key = serialization.load_pem_private_key(pem.removeprefix(cert).encode(), password=None)
        original = serialization.load_pem_private_key(_KEY_PEM.encode(), password=None)
        assert isinstance(key, rsa.RSAPrivateKey)
        assert isinstance(original, rsa.RSAPrivateKey)
        assert key.private_numbers() == original.private_numbers()

    return exports["certificate"]["pem"]["azure_x509_pkcs8"].apply(check)
