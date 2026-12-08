import { render, screen } from "@tests/setup/test-utils";
import TaskIntegrationAlert from "@/sections/scheduledTasks/TaskIntegrationAlert";
import type { ScheduledTaskDetail } from "@/lib/scheduledTasks/types";
import type { TaskIntegrationProblem } from "@/lib/scheduledTasks/taskTypes";

function task(problems: TaskIntegrationProblem[]): ScheduledTaskDetail {
  return {
    id: "task-1",
    name: "Digest",
    prompt: "Summarize",
    rrule: "DTSTART:20260101T000000\nRRULE:FREQ=HOURLY",
    timezone: "UTC",
    cron_expression: null,
    editor_mode: "interval",
    editor_state: null,
    status: "ACTIVE",
    next_run_at: null,
    next_runs: [],
    last_run: null,
    integrations: [],
    integration_problems: problems,
    human_readable_schedule: "Every hour",
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
  };
}

it("says runs are skipped and links to the editor for a sign-in problem", () => {
  render(
    <TaskIntegrationAlert
      task={task([
        { integration_id: 4, name: "Linear", kind: "needs_sign_in" },
      ])}
    />
  );
  expect(
    screen.getByText("Runs are skipped until these integrations work")
  ).toBeVisible();
  expect(screen.getByText("Linear needs sign-in.")).toBeVisible();
  expect(screen.getByRole("link", { name: "Fix in editor" })).toHaveAttribute(
    "href",
    "/app/scheduled-tasks/task-1/edit"
  );
});

it("sends a removed integration to the editor too", () => {
  render(
    <TaskIntegrationAlert
      task={task([
        { integration_id: null, name: "Asana", kind: "removed", removed_id: 3 },
      ])}
    />
  );
  expect(
    screen.getByText("Runs go on without these integrations")
  ).toBeVisible();
  expect(screen.getByText("Asana was removed by an admin.")).toBeVisible();
  expect(screen.getByRole("link", { name: "Fix in editor" })).toBeVisible();
});

it("shows nothing for a task whose integrations work", () => {
  const { container } = render(<TaskIntegrationAlert task={task([])} />);
  expect(container).toBeEmptyDOMElement();
});
