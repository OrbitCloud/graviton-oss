"""Role assignment names, and the names of earlier prefixes an assignment can alias."""

import json

import pytest
from pydantic import TypeAdapter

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


class TestPreviousNamePrefixes:
    def test_defaults_to_none(self) -> None:
        assert IamAssignmentConfig(role="Reader", scope=SCOPE).previous_name_prefixes == []

    def test_accepts_no_prefix_and_prefixes(self) -> None:
        config = IamAssignmentConfig(
            role="Reader", scope=SCOPE, previous_name_prefixes=[None, "alpha"]
        )
        assert config.previous_name_prefixes == [None, "alpha"]

    def test_hidden_from_the_stack_schema(self) -> None:
        """It is set by the bases, not in stack config."""
        schema = json.dumps(TypeAdapter(IamAssignmentConfig).json_schema())
        assert "previous_name_prefixes" not in schema
