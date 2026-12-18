from collections import Counter
from inspect import cleandoc

import pulumi
from pulumi_azure_native.resources import ResourceGroup
from pydantic import model_validator

from orbitcloud_graviton.az_ai import SearchService, SearchServiceConfig
from orbitcloud_graviton.az_app import (
    ContainerApp,
    ContainerAppConfig,
    ContainerAppJobConfig,
    HttpRouteConfigModel,
    build_http_route_config,
)
from orbitcloud_graviton.az_app.container_app import role_assignment_names
from orbitcloud_graviton.az_app.outputs import ContainerAppEnvOutput
from orbitcloud_graviton.az_app.secrets import InlineSecret, Secret
from orbitcloud_graviton.az_appconfig import AppConfiguration, AppConfigurationConfig
from orbitcloud_graviton.az_iam import IamAssignmentConfig
from orbitcloud_graviton.az_storage import (
    UniqueStorageAccountConfigs,
    create_storage_accounts,
    endpoint_secret_names,
    plan_storage_naming,
)
from orbitcloud_graviton.entra import EntraApp, EntraAppConfig
from orbitcloud_graviton.pulumi_lib import (
    AzureStack,
    EntraStack,
    PulumiConfig,
    fmt_name,
    generate_stack_schema,
    get_azure_stack,
    get_entra_stack,
)


class AppWorkloadConfig(PulumiConfig):
    apps: list[ContainerAppConfig] | None = None
    jobs: list[ContainerAppJobConfig] | None = None
    app_config: AppConfigurationConfig | None = None
    storage_accounts: UniqueStorageAccountConfigs | None = None
    search_service: SearchServiceConfig | None = None
    oauth_app: EntraAppConfig | None = None
    http_routes: list[HttpRouteConfigModel] | None = None

    @model_validator(mode="after")
    def validate_apps(m: "AppWorkloadConfig") -> "AppWorkloadConfig":
        # If more than one app, ensure unique names
        # names are either derived from the workload_name or explicitly set

        if m.apps and len(m.apps) > 1:
            app_names: list[str | None] = [app.name for app in m.apps]
            if len(app_names) != len(set(app_names)):
                raise ValueError(
                    cleandoc(
                        doc="""
                        When more than one app is defined, app names must be unique.
                        Only one app can be defined without a name and other apps need to have
                        unique names.
                        """
                    )
                )

        return m

    @model_validator(mode="after")
    def validate_http_routes(m: "AppWorkloadConfig") -> "AppWorkloadConfig":
        if m.http_routes and len(m.http_routes) > 1:
            route_names = [route.name for route in m.http_routes]
            if len(route_names) != len(set(route_names)):
                raise ValueError("HTTP route config names must be unique.")
        return m

    @model_validator(mode="after")
    def validate_storage_names(self) -> "AppWorkloadConfig":
        """Storage endpoint secrets and role assignments must not take the names of secrets
        and role assignments an app or job defines itself.

        Only the legacy account's role assignments can: they are named like an app's own
        assignment without `name_prefix` (`iam-{app}-{role}-...`). The others are named in the
        account's namespace (`iam-{account}.{app}-{role}-...`), which no other name has.
        `deploy()` checks the complete names of all apps and jobs."""
        workloads = [*(self.apps or []), *(self.jobs or [])]
        if not self.storage_accounts or not workloads:
            return self

        own_secrets = {secret.key for w in workloads for secret in w.secrets or []}
        own_unprefixed_roles = {
            fmt_name(perm.role.lower())
            for w in workloads
            for perm in w.azure_permissions or []
            if not perm.name_prefix and not perm.name_namespace
        }
        secret_clashes: list[str] = []
        role_clashes: list[str] = []
        for account, naming in zip(
            self.storage_accounts, plan_storage_naming(self.storage_accounts), strict=True
        ):
            label = f"storage account {account.name or 'without a name'}"
            secret_clashes += [
                f"{name} ({label})"
                for name in endpoint_secret_names(account, naming)
                if name in own_secrets
            ]
            roles = account.app_permissions.roles() if account.app_permissions else []
            role_clashes += [
                f"{role} ({label})"
                for role in roles
                if naming.role_assignment_namespace is None
                and fmt_name(role.lower()) in own_unprefixed_roles
            ]

        if secret_clashes:
            raise ValueError(
                "Apps or jobs define secrets with the names of storage endpoint secrets: "
                f"{', '.join(secret_clashes)}. Rename those secrets."
            )
        if role_clashes:
            raise ValueError(
                "Apps or jobs define azure_permissions whose role assignments get the names of "
                f"storage role assignments: {', '.join(role_clashes)}. Give those permissions "
                "a name_prefix."
            )
        return self


def _role_assignment_names(
    stack: AzureStack,
    workloads: list[ContainerAppConfig] | list[ContainerAppJobConfig],
    shared: list[IamAssignmentConfig],
) -> list[str]:
    """The names of the role assignments of every app (or every job): its own
    `azure_permissions` and the `shared` ones every app and job gets.

    Apps' assignments share a parent type chain, and so do jobs', so within each group no two
    may have the same name, and no assignment may alias another's name.

    Raises:
        ValueError: two assignments get the same name.
    """
    names = [
        name
        for workload in workloads
        for name in role_assignment_names(
            stack,
            workload.model_copy(
                update={"azure_permissions": [*(workload.azure_permissions or []), *shared]}
            ),
        )
    ]
    duplicates = sorted(name for name, count in Counter(names).items() if count > 1)
    if duplicates:
        raise ValueError(
            "Role assignments of the apps or jobs get the same name: "
            f"{', '.join(duplicates)}. Give one of the azure_permissions another name_prefix."
        )
    return names


def deploy() -> None:
    generate_stack_schema(model=AppWorkloadConfig, output_file=".stack_schema.json")
    config: AppWorkloadConfig = AppWorkloadConfig.model_validate({})
    stack: AzureStack = get_azure_stack()
    entra_config: EntraStack = get_entra_stack()

    rg: ResourceGroup = stack.resource_group
    opts = pulumi.ResourceOptions(parent=rg)

    # Secrets from dependencies to register in Container App
    app_secrets: list[Secret] = []
    app_perms: list[IamAssignmentConfig] = []
    app_deps = []

    ##########################################
    # Storage Accounts
    ##########################################
    for _st in create_storage_accounts(
        stack=stack,
        configs=config.storage_accounts or [],
        opts=opts,
        stack_for=lambda st: stack.model_copy(update={"exports_prefix": st.name}),
    ):
        app_secrets.extend(
            [InlineSecret(key=key, value=val) for key, val in _st.endpoint_secrets().items()]
        )

        if _st.config.app_permissions:
            app_perms.extend(
                [
                    IamAssignmentConfig(
                        role=role,
                        scope=_st.storage_account.id,
                        name_namespace=_st.role_assignment_namespace,
                        previous_name_namespaces=list(_st.previous_role_assignment_namespaces),
                    )
                    for role in _st.config.app_permissions.roles()
                ]
            )

        app_deps.append(_st)

    ##########################################
    # Search Service
    ##########################################
    if config.search_service:
        search = SearchService(
            stack=stack,
            config=config.search_service,
            opts=opts,
        )

        app_deps.append(search)

    ##########################################
    # App Configuration Store
    ##########################################
    if config.app_config:
        appcs: AppConfiguration = AppConfiguration(
            stack=stack,
            config=config.app_config,
            opts=pulumi.ResourceOptions.merge(opts, pulumi.ResourceOptions(depends_on=app_deps)),
        )
        app_secrets.append(
            InlineSecret(
                key="appconfig-endpoint",
                value=appcs.app_config.endpoint,
            )
        )

        app_perms.extend(
            [
                IamAssignmentConfig(
                    role="App Configuration Data Reader",
                    scope=appcs.app_config.id,
                ),
                IamAssignmentConfig(
                    role="Reader",
                    scope=appcs.app_config.id,
                ),
            ]
        )
        app_deps.append(appcs)

    ##########################################
    # Container Apps
    ##########################################
    app_role_names = _role_assignment_names(stack, config.apps or [], app_perms)
    job_role_names = _role_assignment_names(stack, config.jobs or [], app_perms)

    container_app_resources: list[ContainerApp] = []
    for container_app in config.apps or []:
        if container_app.secrets:
            app_secrets.extend(container_app.secrets)

        perms: list[IamAssignmentConfig] = container_app.azure_permissions or []
        perms.extend(app_perms)

        ca = ContainerApp(
            stack=stack,
            config=container_app.model_copy(
                update={"secrets": app_secrets, "azure_permissions": perms}
            ),
            opts=pulumi.ResourceOptions.merge(opts, pulumi.ResourceOptions(depends_on=app_deps)),
            sibling_role_assignment_names=app_role_names,
        )
        container_app_resources.append(ca)

    ##########################################
    # Container App Jobs
    ##########################################

    for job in config.jobs or []:
        if job.secrets:
            app_secrets.extend(job.secrets)

        perms: list[IamAssignmentConfig] = job.azure_permissions or []
        perms.extend(app_perms)

        ContainerApp(
            stack=stack,
            config=job.model_copy(update={"secrets": app_secrets, "azure_permissions": perms}),
            opts=pulumi.ResourceOptions.merge(opts, pulumi.ResourceOptions(depends_on=app_deps)),
            sibling_role_assignment_names=job_role_names,
        )

    ##########################################
    # HTTP Route Configs
    ##########################################
    if config.http_routes:
        # Resolve environment name and resource group from the first app's environment ref
        first_app = config.apps[0] if config.apps else None
        if first_app is None:
            raise ValueError(
                "http_routes requires at least one app to be defined "
                "(environment_output_ref is needed for route config)"
            )
        env_output = ContainerAppEnvOutput.model_validate(first_app.environment_output_ref)
        route_opts = pulumi.ResourceOptions.merge(
            opts, pulumi.ResourceOptions(depends_on=container_app_resources)
        )
        for route_config in config.http_routes:
            build_http_route_config(
                stack=stack,
                env_output=env_output,
                config=route_config,
                opts=route_opts,
            )

    if config.oauth_app:
        EntraApp(
            stack=stack.model_copy(update={"exports_prefix": "oauth"}),
            entra=entra_config,
            config=config.oauth_app,
        )
