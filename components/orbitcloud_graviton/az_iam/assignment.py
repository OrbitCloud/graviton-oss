import pulumi
from pulumi_azure_native import authorization
from pydantic import BaseModel, ConfigDict, Field
from pydantic.json_schema import SkipJsonSchema

from orbitcloud_graviton.az_lib.types import AzureIdRef
from orbitcloud_graviton.pulumi_lib.azure_base import AzureStack
from orbitcloud_graviton.pulumi_lib.helpers import fmt_name

from ._roles import get_role_id_by_name


class IamAssignmentConfig(BaseModel):
    name_prefix: str | None = None
    role: str
    scope: AzureIdRef
    description: str | None = None
    previous_name_prefixes: SkipJsonSchema[list[str | None]] = Field(
        default_factory=list,
        description=(
            "Name prefixes the assignment had before (None: no prefix). ContainerApp aliases "
            "the names they give, so changing the prefix does not replace the assignment. Set "
            "by the bases, not in stack config."
        ),
    )

    model_config = ConfigDict(arbitrary_types_allowed=True, extra="forbid")


def role_assignment_name(stack: AzureStack, role: str, name_prefix: str | None = None) -> str:
    """The Pulumi name of a role assignment: `iam-{name_prefix or workload}-{role}-...`."""
    workload_name: str = fmt_name([name_prefix or stack.workload_name, role.lower()])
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
        resource_name=role_assignment_name(stack, config.role, config.name_prefix),
        principal_id=principal_id,
        principal_type=principal_type,
        role_definition_id=role_definition_id,
        scope=config.scope,
        description=config.description,
        opts=opts,
    )
