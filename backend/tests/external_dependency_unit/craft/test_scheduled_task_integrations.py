"""The integrations of a scheduled task: the write checks the access of the
owner and the action keys, and the read gives the stored settings."""

from collections.abc import Generator
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from onyx.configs.constants import NotificationType
from onyx.db.enums import (
    IntegrationAuthMethod,
    IntegrationAuthMode,
    PluginInstallationPolicy,
    ScheduledTaskRunStatus,
    ScheduledTaskSkipReason,
    ScheduledTaskTriggerSource,
)
from onyx.db.integration import delete_integration__no_commit
from onyx.db.models import Integration, Notification, ScheduledTask, User
from onyx.db.scheduled_task import (
    create_scheduled_task,
    fail_queued_run__no_commit,
    get_run,
    get_scheduled_task,
    insert_run,
    record_removed_task_integration__no_commit,
    update_scheduled_task,
)
from onyx.error_handling.exceptions import OnyxError
from onyx.integrations.craft import (
    list_task_integration_views,
    task_integration_problems,
)
from onyx.integrations.models import ActionSettings, LinkValue
from onyx.scheduled_tasks.executor import run_scheduled_task_logic
from onyx.scheduled_tasks.operations import remove_deleted_integration
from onyx.server.features.scheduled_tasks.models import (
    TaskIntegrationProblemKind,
    TaskIntegrationView,
)
from onyx.tools.models import IntegrationLinkConfiguration
from tests.external_dependency_unit.conftest import MakeTestUser
from tests.external_dependency_unit.integration_helpers import (
    delete_integrations,
    give_access,
    make_mcp_integration,
)


@pytest.fixture
def owner(make_test_user: MakeTestUser) -> User:
    return make_test_user("task_integrations_owner")


@pytest.fixture
def created(
    db_session: Session,
    tenant_context: None,  # noqa: ARG001
    owner: User,
) -> Generator[list[int], None, None]:
    integration_ids: list[int] = []
    try:
        yield integration_ids
    finally:
        db_session.rollback()
        db_session.execute(
            delete(ScheduledTask).where(ScheduledTask.user_id == owner.id)
        )
        db_session.commit()
        delete_integrations(db_session, integration_ids)


def _mcp(
    db_session: Session,
    created: list[int],
    *,
    published: bool,
    needs_sign_in: bool = False,
    shared: bool = False,
) -> Integration:
    integration, _ = make_mcp_integration(
        db_session,
        server_url=f"https://api-{uuid4().hex[:8]}.example.com/mcp",
        name=f"task-mcp-{uuid4().hex[:8]}",
        tools=("search", "send_report"),
        # A personal key that the owner did not save.
        auth_mode=(
            (IntegrationAuthMode.SHARED if shared else IntegrationAuthMode.INDIVIDUAL)
            if needs_sign_in
            else IntegrationAuthMode.NONE
        ),
        auth_method=IntegrationAuthMethod.API_KEY if needs_sign_in else None,
        header_template={"X-Api-Key": "{api_key}"} if needs_sign_in else None,
    )
    created.append(integration.id)
    give_access(
        db_session,
        [integration],
        published=published,
        installation_policy=PluginInstallationPolicy.DEFAULT,
    )
    return integration


def _link(
    integration: Integration, actions: dict[str, LinkValue]
) -> IntegrationLinkConfiguration:
    return IntegrationLinkConfiguration(
        integration_id=integration.id, action_settings=ActionSettings(actions=actions)
    )


def _views(
    db_session: Session, owner: User, task_id: UUID
) -> dict[int, TaskIntegrationView]:
    return {
        view.id: view
        for view in list_task_integration_views(db_session, owner, task_id)
    }


def _create(
    db_session: Session, owner: User, links: list[IntegrationLinkConfiguration]
) -> UUID:
    task = create_scheduled_task(
        db_session=db_session,
        user_id=owner.id,
        name="Report",
        prompt="Create a report",
        rrule="DTSTART:20260101T000000\nRRULE:FREQ=DAILY;BYHOUR=9;BYMINUTE=0",
        timezone="UTC",
        editor_mode="advanced",
        integrations=links,
    )
    db_session.commit()
    return task.id


def test_a_task_stores_and_replaces_its_integrations(
    db_session: Session, created: list[int], owner: User
) -> None:
    first = _mcp(db_session, created, published=True)
    second = _mcp(db_session, created, published=True)
    allow = {"send_report": LinkValue.ALLOW}
    task_id = _create(db_session, owner, [_link(first, allow)])

    views = _views(db_session, owner, task_id)
    assert views[first.id].enabled is True
    assert views[first.id].action_settings == ActionSettings(actions=allow)
    assert views[second.id].enabled is False
    assert views[second.id].action_settings is None

    update_scheduled_task(
        db_session=db_session,
        task=get_scheduled_task(
            db_session=db_session, task_id=task_id, user_id=owner.id, lock=True
        ),
        integrations=[_link(second, {})],
    )
    db_session.commit()
    views = _views(db_session, owner, task_id)
    assert views[first.id].action_settings is None
    assert views[second.id].action_settings == ActionSettings()


def test_a_task_refuses_an_integration_with_no_access_and_an_unknown_action(
    db_session: Session, created: list[int], owner: User
) -> None:
    usable = _mcp(db_session, created, published=True)
    private = _mcp(db_session, created, published=False)

    for links, status in (
        ([_link(private, {})], 404),
        ([_link(usable, {"not_an_action": LinkValue.ALLOW})], 400),
        ([_link(usable, {}), _link(usable, {})], 400),
    ):
        with pytest.raises(OnyxError) as error:
            _create(db_session, owner, links)
        assert error.value.status_code == status
        db_session.rollback()


def test_a_task_loses_an_integration_when_its_owner_loses_access(
    db_session: Session, created: list[int], owner: User
) -> None:
    integration = _mcp(db_session, created, published=True)
    task_id = _create(db_session, owner, [_link(integration, {})])
    assert _views(db_session, owner, task_id)[integration.id].enabled is True

    integration.installation_policy = PluginInstallationPolicy.NOT_AVAILABLE
    db_session.commit()

    assert integration.id not in _views(db_session, owner, task_id)


def test_a_save_keeps_a_link_the_owner_lost_access_to(
    db_session: Session, created: list[int], owner: User
) -> None:
    integration = _mcp(db_session, created, published=True)
    allow = {"send_report": LinkValue.ALLOW}
    task_id = _create(db_session, owner, [_link(integration, allow)])

    integration.installation_policy = PluginInstallationPolicy.NOT_AVAILABLE
    db_session.commit()
    # The catalog leaves the link out, so the editor saves without it.
    assert integration.id not in _views(db_session, owner, task_id)
    update_scheduled_task(
        db_session=db_session,
        task=get_scheduled_task(
            db_session=db_session, task_id=task_id, user_id=owner.id, lock=True
        ),
        integrations=[],
    )
    db_session.commit()

    integration.installation_policy = PluginInstallationPolicy.DEFAULT
    db_session.commit()
    assert _views(db_session, owner, task_id)[
        integration.id
    ].action_settings == ActionSettings(actions=allow)


def test_the_catalog_lists_only_connected_integrations_and_keeps_task_links(
    db_session: Session, created: list[int], owner: User
) -> None:
    connected = _mcp(db_session, created, published=True)
    signed_out = _mcp(db_session, created, published=True, needs_sign_in=True)

    catalog = {
        view.id: view for view in list_task_integration_views(db_session, owner, None)
    }
    assert connected.id in catalog
    assert signed_out.id not in catalog

    # A task that already uses it shows it, so the owner can connect it or
    # turn it off.
    task_id = _create(db_session, owner, [_link(signed_out, {})])
    view = _views(db_session, owner, task_id)[signed_out.id]
    assert view.enabled is True
    assert view.status.state == "not_connected"


def _kinds(
    db_session: Session, owner: User, task_id: UUID
) -> dict[str, TaskIntegrationProblemKind]:
    task = get_scheduled_task(db_session=db_session, task_id=task_id, user_id=owner.id)
    return {
        problem.name: problem.kind
        for problem in task_integration_problems(db_session, owner, [task])[task_id]
    }


def test_task_integration_problems_name_each_case(
    db_session: Session, created: list[int], owner: User
) -> None:
    ok = _mcp(db_session, created, published=True)
    signed_out = _mcp(db_session, created, published=True, needs_sign_in=True)
    org_key = _mcp(db_session, created, published=True, needs_sign_in=True, shared=True)
    disabled = _mcp(db_session, created, published=True)
    lost = _mcp(db_session, created, published=True)
    removed = _mcp(db_session, created, published=True)
    task_id = _create(
        db_session,
        owner,
        [_link(i, {}) for i in (ok, signed_out, org_key, disabled, lost, removed)],
    )
    disabled.enabled = False
    lost.installation_policy = PluginInstallationPolicy.NOT_AVAILABLE
    record_removed_task_integration__no_commit(db_session, removed.id, removed.name)
    delete_integration__no_commit(removed, db_session)
    db_session.commit()
    created.remove(removed.id)

    assert _kinds(db_session, owner, task_id) == {
        signed_out.name: TaskIntegrationProblemKind.NEEDS_SIGN_IN,
        org_key.name: TaskIntegrationProblemKind.NEEDS_ADMIN,
        disabled.name: TaskIntegrationProblemKind.DISABLED,
        lost.name: TaskIntegrationProblemKind.NO_ACCESS,
        removed.name: TaskIntegrationProblemKind.REMOVED,
    }
    notices = db_session.scalars(
        select(Notification).where(
            Notification.user_id == owner.id,
            Notification.notif_type
            == NotificationType.SCHEDULED_TASK_INTEGRATION_REMOVED,
        )
    ).all()
    assert [(notice.additional_data or {}).get("task_id") for notice in notices] == [
        str(task_id)
    ]

    # Reading the notification does not clear the record; removing it does.
    notices[0].dismissed = True
    db_session.commit()
    task = get_scheduled_task(db_session=db_session, task_id=task_id, user_id=owner.id)
    record = next(
        problem
        for problem in task_integration_problems(db_session, owner, [task])[task_id]
        if problem.kind is TaskIntegrationProblemKind.REMOVED
    )
    assert record.name == removed.name
    assert record.removed_id is not None
    remove_deleted_integration(db_session, owner, task_id, record.removed_id)
    assert removed.name not in _kinds(db_session, owner, task_id)


def test_a_run_skips_while_an_integration_needs_sign_in_and_notifies_once(
    db_session: Session, created: list[int], owner: User
) -> None:
    signed_out = _mcp(db_session, created, published=True, needs_sign_in=True)
    task_id = _create(db_session, owner, [_link(signed_out, {})])

    def run_once() -> UUID:
        run = insert_run(
            db_session=db_session,
            task_id=task_id,
            trigger_source=ScheduledTaskTriggerSource.MANUAL_RUN_NOW,
        )
        db_session.commit()
        run_scheduled_task_logic(run.id)
        db_session.expire_all()
        return run.id

    def sign_in_notices() -> int:
        return len(
            db_session.scalars(
                select(Notification).where(
                    Notification.user_id == owner.id,
                    Notification.notif_type
                    == NotificationType.SCHEDULED_TASK_NEEDS_SIGN_IN,
                )
            ).all()
        )

    first = get_run(db_session=db_session, run_id=run_once())
    assert first.status == ScheduledTaskRunStatus.SKIPPED
    assert first.skip_reason == ScheduledTaskSkipReason.NEEDS_SIGN_IN
    assert first.chat_session_id is None
    assert first.error_detail == f"Sign in to {signed_out.name}."
    assert sign_in_notices() == 1

    second = get_run(db_session=db_session, run_id=run_once())
    assert second.status == ScheduledTaskRunStatus.SKIPPED
    assert sign_in_notices() == 1

    # A fire missed while a run was in flight did not check the sign-in.
    insert_run(
        db_session=db_session,
        task_id=task_id,
        trigger_source=ScheduledTaskTriggerSource.SCHEDULED,
        status=ScheduledTaskRunStatus.SKIPPED,
        skip_reason=ScheduledTaskSkipReason.PRIOR_IN_FLIGHT,
    )
    # A fire that failed to dispatch did not check the sign-in either.
    failed = insert_run(
        db_session=db_session,
        task_id=task_id,
        trigger_source=ScheduledTaskTriggerSource.SCHEDULED,
    )
    fail_queued_run__no_commit(
        db_session=db_session,
        run_id=failed.id,
        error_detail="The scheduled run could not be started",
    )
    db_session.commit()
    run_once()
    assert sign_in_notices() == 1


def test_a_run_skips_while_a_shared_sign_in_needs_an_admin(
    db_session: Session, created: list[int], owner: User
) -> None:
    org_key = _mcp(db_session, created, published=True, needs_sign_in=True, shared=True)
    task_id = _create(db_session, owner, [_link(org_key, {})])
    run = insert_run(
        db_session=db_session,
        task_id=task_id,
        trigger_source=ScheduledTaskTriggerSource.MANUAL_RUN_NOW,
    )
    db_session.commit()
    run_scheduled_task_logic(run.id)
    db_session.expire_all()

    skipped = get_run(db_session=db_session, run_id=run.id)
    assert skipped.status == ScheduledTaskRunStatus.SKIPPED
    assert skipped.skip_reason == ScheduledTaskSkipReason.NEEDS_SIGN_IN
    assert skipped.error_detail == f"Ask an admin to reconnect {org_key.name}."
