"""`ContainerApp` aliases role assignments to the names of their earlier name prefixes.

These tests live with the bases because the `az_app` component tests replace
`orbitcloud_graviton.az_app` and `az_iam` with stubs in `sys.modules`.
"""

from collections.abc import Iterator
from unittest.mock import patch
from uuid import UUID

import pytest

from orbitcloud_graviton.pulumi_mocks import set_mocks

set_mocks()

from orbitcloud_graviton.az_app import ContainerApp, ContainerAppConfig  # noqa: E402
from orbitcloud_graviton.az_iam import IamAssignmentConfig  # noqa: E402
from orbitcloud_graviton.az_lib.types import known_stacks  # noqa: E402
from orbitcloud_graviton.pulumi_lib import AzureStack  # noqa: E402
from test.resource_recorder import Recording, record  # noqa: E402

ROLE = "Storage Blob Data Contributor"
SCOPE_A = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-a"
SCOPE_B = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/rg-b"
UNPREFIXED = "iam-app-api-test-neu-01-storage-blob-data-contributor-test-neu-01"
ALPHA = "iam-alpha-app-api-test-neu-01-storage-blob-data-contributor-test-neu-01"
BETA = "iam-beta-app-api-test-neu-01-storage-blob-data-contributor-test-neu-01"


@pytest.fixture(autouse=True)
def _role_lookup() -> Iterator[None]:
    known_stacks.clear()
    with patch("orbitcloud_graviton.az_iam.assignment.get_role_id_by_name", return_value="role-id"):
        yield
    known_stacks.clear()
    set_mocks()


def _record(*permissions: IamAssignmentConfig) -> dict[str, tuple[str, ...]]:
    def program() -> None:
        ContainerApp(
            stack=AzureStack(
                subscription_id=UUID("00000000-0000-0000-0000-000000000000"),
                tenant_id=UUID("00000000-0000-0000-0000-000000000000"),
                location="northeurope",
                workload_name="workload",
                env="test",
            ),
            config=ContainerAppConfig.model_validate(
                {
                    "name": "api",
                    "environment_output_ref": "stack://appzone/test/containerapp_env",
                    "workload_profile_name": "Consumption",
                    "containers": [{"name": "api", "image": "nginx"}],
                    "azure_permissions": list(permissions),
                }
            ),
        )

    recording: Recording = record(program)
    assert recording.duplicate_urns() == []
    assert recording.aliases_claiming_registered_urns() == []
    return {
        r.name: r.aliases for r in recording.of_type("azure-native:authorization:RoleAssignment")
    }


def test_no_previous_prefixes_no_aliases() -> None:
    assert _record(IamAssignmentConfig(role=ROLE, scope=SCOPE_A)) == {UNPREFIXED: ()}


def test_prefixed_assignment_aliases_its_unprefixed_name() -> None:
    assignments = _record(
        IamAssignmentConfig(
            role=ROLE, scope=SCOPE_A, name_prefix="beta", previous_name_prefixes=[None]
        )
    )
    assert assignments == {BETA: (UNPREFIXED,)}


def test_unprefixed_assignment_aliases_its_prefixed_name() -> None:
    assignments = _record(
        IamAssignmentConfig(role=ROLE, scope=SCOPE_A, previous_name_prefixes=["alpha"])
    )
    assert assignments == {UNPREFIXED: (ALPHA,)}


def test_no_alias_to_a_name_another_assignment_of_the_app_has() -> None:
    """Pulumi rejects an alias that claims another resource's URN, so the scoped account's
    assignment does not alias the name the legacy account's assignment has."""
    assignments = _record(
        IamAssignmentConfig(role=ROLE, scope=SCOPE_A, previous_name_prefixes=["alpha"]),
        IamAssignmentConfig(
            role=ROLE, scope=SCOPE_B, name_prefix="beta", previous_name_prefixes=[None]
        ),
    )
    assert assignments == {UNPREFIXED: (ALPHA,), BETA: ()}
