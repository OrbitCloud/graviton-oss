"""`ContainerApp` aliases role assignments to their names in their earlier namespaces.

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
ALPHA = "iam-alpha.app-api-test-neu-01-storage-blob-data-contributor-test-neu-01"
BETA = "iam-beta.app-api-test-neu-01-storage-blob-data-contributor-test-neu-01"


@pytest.fixture(autouse=True)
def _role_lookup() -> Iterator[None]:
    known_stacks.clear()
    with patch("orbitcloud_graviton.az_iam.assignment.get_role_id_by_name", return_value="role-id"):
        yield
    known_stacks.clear()
    set_mocks()


def _record(
    *permissions: IamAssignmentConfig, siblings: tuple[str, ...] = ()
) -> dict[str, tuple[str, ...]]:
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
            sibling_role_assignment_names=siblings,
        )

    recording: Recording = record(program)
    assert recording.duplicate_urns() == []
    assert recording.aliases_claiming_registered_urns() == []
    return {
        r.name: r.aliases for r in recording.of_type("azure-native:authorization:RoleAssignment")
    }


def test_no_previous_namespaces_no_aliases() -> None:
    assert _record(IamAssignmentConfig(role=ROLE, scope=SCOPE_A)) == {UNPREFIXED: ()}


def test_assignment_in_a_namespace_aliases_its_name_without_one() -> None:
    assignments = _record(
        IamAssignmentConfig(
            role=ROLE, scope=SCOPE_A, name_namespace="beta", previous_name_namespaces=[None]
        )
    )
    assert assignments == {BETA: (UNPREFIXED,)}


def test_assignment_without_a_namespace_aliases_its_name_in_one() -> None:
    assignments = _record(
        IamAssignmentConfig(role=ROLE, scope=SCOPE_A, previous_name_namespaces=["alpha"])
    )
    assert assignments == {UNPREFIXED: (ALPHA,)}


def test_no_alias_to_a_name_another_assignment_of_the_app_has() -> None:
    """Pulumi rejects an alias that claims another resource's URN, so the scoped account's
    assignment does not alias the name the legacy account's assignment has."""
    assignments = _record(
        IamAssignmentConfig(role=ROLE, scope=SCOPE_A, previous_name_namespaces=["alpha"]),
        IamAssignmentConfig(
            role=ROLE, scope=SCOPE_B, name_namespace="beta", previous_name_namespaces=[None]
        ),
    )
    assert assignments == {UNPREFIXED: (ALPHA,), BETA: ()}


def test_no_alias_to_a_name_a_sibling_app_has() -> None:
    """Another app's assignment has the same parent type chain, so an alias to its name
    would claim it (and grant this app's role to that app's principal)."""
    assignments = _record(
        IamAssignmentConfig(
            role=ROLE, scope=SCOPE_A, name_namespace="beta", previous_name_namespaces=[None]
        ),
        siblings=(UNPREFIXED,),
    )
    assert assignments == {BETA: ()}


def test_sibling_names_that_are_no_alias_change_nothing() -> None:
    assignments = _record(
        IamAssignmentConfig(role=ROLE, scope=SCOPE_A, previous_name_namespaces=["alpha"]),
        siblings=("iam-app-other-test-neu-01-reader-test-neu-01",),
    )
    assert assignments == {UNPREFIXED: (ALPHA,)}
