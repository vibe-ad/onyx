from enum import Enum

from pydantic import BaseModel

from onyx.db.enums import ExternalAppType, IntegrationKind
from onyx.integrations.connection_models import IntegrationStatus
from onyx.integrations.models import ActionSettings, EffectivePolicy


class TaskActionView(BaseModel):
    key: str
    display_name: str
    description: str | None
    # None: the integration does not say.
    read_only: bool | None
    integration_policy: EffectivePolicy
    # A task Allow keeps the integration policy.
    locked: bool


class TaskIntegrationView(BaseModel):
    id: int
    name: str
    kind: IntegrationKind
    app_type: ExternalAppType | None
    status: IntegrationStatus
    actions: list[TaskActionView]
    enabled: bool
    # The stored settings of the task for the integration; None when not
    # enabled.
    action_settings: ActionSettings | None
    # False: a run does not use the integration now (an admin turned it off,
    # or Craft cannot run it). The task keeps its settings.
    runnable: bool


class TaskIntegrationProblemKind(str, Enum):
    # The owner can sign in; runs are skipped until they do.
    NEEDS_SIGN_IN = "needs_sign_in"
    # Only an admin can fix the sign-in; runs are skipped until then.
    NEEDS_ADMIN = "needs_admin"
    # An admin turned the integration off; runs go on without it.
    DISABLED = "disabled"
    # The owner lost access; runs go on without it, and the link is kept.
    NO_ACCESS = "no_access"
    # An admin deleted the integration; runs go on without it.
    REMOVED = "removed"


class TaskIntegrationProblem(BaseModel):
    """An integration of a task that a run cannot use now."""

    # None for an integration that was deleted.
    integration_id: int | None
    name: str
    kind: TaskIntegrationProblemKind
    # The record of a deleted integration, which the owner removes from the
    # task; None for the other kinds.
    removed_id: int | None = None

    @property
    def blocks_runs(self) -> bool:
        return self.kind in (
            TaskIntegrationProblemKind.NEEDS_SIGN_IN,
            TaskIntegrationProblemKind.NEEDS_ADMIN,
        )
