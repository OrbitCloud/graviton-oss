from typing import Annotated

import pulumi
from pulumi_azure_native import authorization
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from pydantic.json_schema import SkipJsonSchema

from orbitcloud_graviton.az_lib.types import AzureIdRef
from orbitcloud_graviton.pulumi_lib.azure_base import AzureStack
from orbitcloud_graviton.pulumi_lib.helpers import fmt_name

from ._roles import get_role_id_by_name

NameNamespace = Annotated[str, StringConstraints(pattern=r"^[a-z0-9]+$")]
"""A role assignment name namespace: lowercase letters and digits, like a storage account name.

`role_assignment_name` puts it in front of the name with a dot. The rest of the name never
contains a dot (`fmt_name` turns dots into hyphens), and a namespace contains no hyphen, so a
name with a namespace never equals one without, and names in two namespaces never match."""


class IamAssignmentConfig(BaseModel):
    name_prefix: str | None = None
    role: str
    scope: AzureIdRef
    description: str | None = None
    name_namespace: SkipJsonSchema[NameNamespace | None] = Field(
        default=None,
        description=(
            "Put in front of the assignment's Pulumi name with a dot (see "
            "`role_assignment_name`), e.g. the storage account whose role it grants. Set by the "
            "bases, not in stack config."
        ),
    )
    previous_name_namespaces: SkipJsonSchema[list[NameNamespace | None]] = Field(
        default_factory=list,
        description=(
            "Namespaces the assignment had before (None: no namespace). ContainerApp aliases "
            "the names they give, so changing the namespace does not replace the assignment. "
            "Set by the bases, not in stack config."
        ),
    )

    model_config = ConfigDict(arbitrary_types_allowed=True, extra="forbid")


def role_assignment_name(
    stack: AzureStack,
    role: str,
    name_prefix: str | None = None,
    namespace: str | None = None,
) -> str:
    """The Pulumi name of a role assignment: `iam-{name_prefix or workload}-{role}-...`, or
    `iam-{namespace}.{name_prefix or workload}-{role}-...` in a namespace (`NameNamespace`)."""
    workload_name: str = fmt_name([name_prefix or stack.workload_name, role.lower()])
    if namespace:
        workload_name = f"{namespace}.{workload_name}"
    return stack.name_for(resource_type=authorization.RoleAssignment, workload_name=workload_name)


def iam_assignment(
    stack: AzureStack,
    config: IamAssignmentConfig,
    principal_id: str | pulumi.Output[str],
    principal_type: str = "ServicePrincipal",
    opts: pulumi.ResourceOptions | None = None,
) -> authorization.RoleAssignment:
    role_definition_id: pulumi.Output[str] = get_role_id_by_name(role_name=config.role)

    return authorization.RoleAssignment(
        resource_name=role_assignment_name(
            stack, config.role, config.name_prefix, config.name_namespace
        ),
        principal_id=principal_id,
        principal_type=principal_type,
        role_definition_id=role_definition_id,
        scope=config.scope,
        description=config.description,
        opts=opts,
    )
