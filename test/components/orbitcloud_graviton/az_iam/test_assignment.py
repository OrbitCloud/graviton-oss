"""Role assignment names, their namespaces, and the earlier namespaces an assignment aliases."""

import itertools
import json

import pytest
from pydantic import TypeAdapter, ValidationError

from orbitcloud_graviton.pulumi_mocks import set_mocks

set_mocks()

from orbitcloud_graviton.az_iam import IamAssignmentConfig  # noqa: E402
from orbitcloud_graviton.az_iam.assignment import role_assignment_name  # noqa: E402
from orbitcloud_graviton.pulumi_lib import AzureStack  # noqa: E402

SCOPE = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg"


class TestRoleAssignmentName:
    def test_without_prefix_uses_the_workload(self, stack: AzureStack) -> None:
        assert (
            role_assignment_name(stack, "Storage Blob Data Contributor")
            == "iam-workload-storage-blob-data-contributor-test-neu-01"
        )

    def test_with_prefix(self, stack: AzureStack) -> None:
        assert (
            role_assignment_name(stack, "Reader", name_prefix="app-api-test-neu-01")
            == "iam-app-api-test-neu-01-reader-test-neu-01"
        )

    @pytest.mark.parametrize("prefix", [None, ""])
    def test_empty_prefix_is_no_prefix(self, stack: AzureStack, prefix: str | None) -> None:
        assert role_assignment_name(stack, "Reader", name_prefix=prefix) == (
            "iam-workload-reader-test-neu-01"
        )

    def test_in_a_namespace(self, stack: AzureStack) -> None:
        assert (
            role_assignment_name(
                stack, "Reader", name_prefix="app-api-test-neu-01", namespace="alpha"
            )
            == "iam-alpha.app-api-test-neu-01-reader-test-neu-01"
        )

    def test_a_namespace_does_not_read_as_a_prefix(self, stack: AzureStack) -> None:
        """Namespace `app` with app `api` against an app named `app-api`: joined with a hyphen
        the two names would be equal."""
        scoped = role_assignment_name(
            stack, "Reader", name_prefix="app-api-test-neu-01", namespace="app"
        )
        legacy = role_assignment_name(stack, "Reader", name_prefix="app-app-api-test-neu-01")
        assert scoped == "iam-app.app-api-test-neu-01-reader-test-neu-01"
        assert legacy == "iam-app-app-api-test-neu-01-reader-test-neu-01"

    def test_names_in_different_namespaces_never_match(self, stack: AzureStack) -> None:
        """Two names can only be equal in the same namespace, whatever the prefixes and roles
        (`NameNamespace`). Without a namespace, prefix and role stay ambiguous, as before."""
        namespaces = [None, "a", "ab", "app", "app1", "b"]
        prefixes = ["a", "b", "ab", "a-b", "a.b", "app", "api", "app-api", "app.api", "1"]
        roles = ["Reader", "b Reader", "Storage Blob Data Contributor", "Data Contributor"]
        names: dict[str, set[str | None]] = {}
        for namespace, prefix, role in itertools.product(namespaces, prefixes, roles):
            name = role_assignment_name(stack, role, name_prefix=prefix, namespace=namespace)
            names.setdefault(name, set()).add(namespace)
        assert {name: found for name, found in names.items() if len(found) > 1} == {}


class TestNameNamespaces:
    def test_default_to_none(self) -> None:
        config = IamAssignmentConfig(role="Reader", scope=SCOPE)
        assert config.name_namespace is None
        assert config.previous_name_namespaces == []

    def test_accept_no_namespace_and_namespaces(self) -> None:
        config = IamAssignmentConfig(
            role="Reader",
            scope=SCOPE,
            name_namespace="beta",
            previous_name_namespaces=[None, "alpha"],
        )
        assert (config.name_namespace, config.previous_name_namespaces) == (
            "beta",
            [None, "alpha"],
        )

    @pytest.mark.parametrize("namespace", ["a-b", "a.b", "Alpha", ""])
    def test_only_lowercase_letters_and_digits(self, namespace: str) -> None:
        """A hyphen or a dot would let a namespaced name equal another name."""
        fields = {"role": "Reader", "scope": SCOPE, "name_namespace": namespace}
        with pytest.raises(ValidationError, match="name_namespace"):
            IamAssignmentConfig.model_validate(fields)

    def test_hidden_from_the_stack_schema(self) -> None:
        """They are set by the bases, not in stack config."""
        schema = json.dumps(TypeAdapter(IamAssignmentConfig).json_schema())
        assert "name_namespace" not in schema
