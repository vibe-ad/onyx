import { useState, type ReactElement } from "react";
import {
  act,
  render,
  screen,
  setupUser,
  waitFor,
  within,
} from "@tests/setup/test-utils";
import TaskActionPolicies, {
  type RestoredIntegrations,
} from "@/sections/scheduledTasks/TaskActionPolicies";
import { SWR_KEYS } from "@/lib/swr-keys";
import type {
  TaskIntegrationLink,
  TaskIntegrationProblem,
  TaskIntegrationView,
} from "@/lib/scheduledTasks/taskTypes";
import type { MemberIntegration } from "@/lib/integrations/types";
import {
  makeAccess,
  makeMemberIntegration,
} from "@tests/setup/memberIntegrationTestUtils";

jest.mock("next/navigation", () => ({
  ...jest.requireActual<typeof import("@tests/setup/mocks/nextNavigation")>(
    "@tests/setup/mocks/nextNavigation"
  ).nextNavigationMock,
  useRouter: () => ({ push: jest.fn() }),
  usePathname: () => "/app/scheduled-tasks",
}));

const LINEAR_MCP: TaskIntegrationView = {
  id: 7,
  name: "Linear",
  kind: "mcp",
  app_type: null,
  status: { state: "connected", reason: null },
  actions: [
    {
      key: "search",
      display_name: "Search issues",
      description: "Find issues",
      read_only: true,
      integration_policy: "allow",
      locked: false,
    },
    {
      key: "create",
      display_name: "Create issue",
      description: null,
      read_only: false,
      integration_policy: "ask",
      locked: false,
    },
  ],
  enabled: true,
  action_settings: { default: "inherit", actions: {} },
  runnable: true,
};

function integrationView(
  overrides: Partial<TaskIntegrationView> = {}
): TaskIntegrationView {
  return { ...LINEAR_MCP, ...overrides };
}

let mockData: TaskIntegrationView[] = [integrationView()];
let mockMembers: MemberIntegration[] = [];
const mockSave = jest.fn();
let fetchSpy: jest.SpyInstance;

function Form({
  taskId = null,
  problems,
  restored,
}: {
  taskId?: string | null;
  problems?: TaskIntegrationProblem[];
  restored?: RestoredIntegrations;
}) {
  const [value, setValue] = useState<TaskIntegrationLink[] | null>(null);
  return (
    <>
      <TaskActionPolicies
        taskId={taskId}
        value={value}
        onChange={setValue}
        url={
          taskId
            ? SWR_KEYS.chatScheduledTaskActionPolicies(taskId)
            : SWR_KEYS.chatScheduledTaskCatalog
        }
        problems={problems}
        restored={restored}
      />
      <button disabled={value === null} onClick={() => mockSave(value)}>
        Save task
      </button>
    </>
  );
}

function blockedButton(action: string) {
  return within(
    screen.getByRole("group", { name: `Setting for ${action}` })
  ).getByRole("button", { name: "Blocked" });
}

async function renderLoaded(ui: ReactElement) {
  render(ui);
  await screen.findByRole("switch", { name: "Enable Linear for this task" });
}

beforeEach(() => {
  mockData = [integrationView()];
  mockMembers = [];
  mockSave.mockClear();
  fetchSpy = jest.spyOn(global, "fetch").mockImplementation(async (input) => {
    const url = String(input);
    if (url === "/api/integrations")
      return new Response(JSON.stringify(mockMembers));
    if (url.startsWith("/api/integrations/")) {
      const turnedOn = mockMembers.map((member) => ({
        ...member,
        access: { ...member.access, state: "on" as const },
      }));
      mockMembers = turnedOn;
      return new Response(JSON.stringify(turnedOn[0]));
    }
    return new Response(JSON.stringify(mockData));
  });
});

afterEach(() => {
  jest.restoreAllMocks();
});

it("starts a new task with each integration on and turns one off", async () => {
  const user = setupUser();
  await renderLoaded(<Form />);
  expect(screen.getByText("1 allow · 1 ask · 0 blocked")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Save task" }));
  expect(mockSave).toHaveBeenLastCalledWith([
    {
      integration_id: 7,
      action_settings: { default: "inherit", actions: {} },
    },
  ]);

  await user.click(
    screen.getByRole("switch", { name: "Enable Linear for this task" })
  );
  expect(screen.getByText("Disabled for this task")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Save task" }));
  expect(mockSave).toHaveBeenLastCalledWith([]);
});

it("keeps the stored settings of an existing task", async () => {
  const user = setupUser();
  mockData = [
    integrationView({
      enabled: true,
      action_settings: { default: "ask", actions: { search: "allow" } },
    }),
  ];
  await renderLoaded(<Form taskId="task-1" />);
  expect(fetchSpy).toHaveBeenCalledWith(
    "/api/scheduled-tasks/task-1/action-policies"
  );
  expect(screen.getByText("1 allow · 1 ask · 0 blocked")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Save task" }));
  expect(mockSave).toHaveBeenLastCalledWith([
    {
      integration_id: 7,
      action_settings: { default: "ask", actions: { search: "allow" } },
    },
  ]);
});

it("turning an integration off and on again keeps its action settings", async () => {
  const user = setupUser();
  mockData = [
    integrationView({
      enabled: true,
      action_settings: { default: "ask", actions: { search: "allow" } },
    }),
  ];
  await renderLoaded(<Form taskId="task-1" />);
  const toggle = screen.getByRole("switch", {
    name: "Enable Linear for this task",
  });
  await user.click(toggle);
  await user.click(toggle);
  await user.click(screen.getByRole("button", { name: "Save task" }));
  expect(mockSave).toHaveBeenLastCalledWith([
    {
      integration_id: 7,
      action_settings: { default: "ask", actions: { search: "allow" } },
    },
  ]);
});

it("editing an integration that was turned off keeps its other settings", async () => {
  const user = setupUser();
  mockData = [
    integrationView({
      enabled: true,
      action_settings: { default: "ask", actions: { search: "blocked" } },
    }),
  ];
  await renderLoaded(<Form taskId="task-1" />);
  await user.click(
    screen.getByRole("switch", { name: "Enable Linear for this task" })
  );
  await user.click(
    screen.getByRole("button", { name: "Linear Approval settings" })
  );
  await user.click(blockedButton("Create issue"));
  await user.click(screen.getByRole("button", { name: "Save changes" }));
  await user.click(screen.getByRole("button", { name: "Save task" }));
  expect(mockSave).toHaveBeenLastCalledWith([
    {
      integration_id: 7,
      action_settings: {
        default: "ask",
        actions: { search: "blocked", create: "blocked" },
      },
    },
  ]);
});

it("does not offer Allow for a locked action", async () => {
  const user = setupUser();
  mockData = [
    integrationView({
      actions: LINEAR_MCP.actions.map((action) => ({
        ...action,
        locked: action.key === "create",
      })),
    }),
  ];
  await renderLoaded(<Form />);
  await user.click(
    screen.getByRole("button", { name: "Linear Approval settings" })
  );
  expect(
    within(
      screen.getByRole("group", { name: "Setting for Create issue" })
    ).getByRole("button", { name: "Allow" })
  ).toBeDisabled();
});

it("counts a locked task Allow with the integration policy", async () => {
  mockData = [
    integrationView({
      enabled: true,
      action_settings: { default: "allow", actions: {} },
      actions: LINEAR_MCP.actions.map((action) => ({
        ...action,
        locked: action.key === "create",
      })),
    }),
  ];
  await renderLoaded(<Form taskId="task-1" />);
  expect(screen.getByText("1 allow · 1 ask · 0 blocked")).toBeInTheDocument();
});

it("sets an action, sets all actions and resets to the integration settings", async () => {
  const user = setupUser();
  await renderLoaded(<Form />);
  await user.click(
    screen.getByRole("button", { name: "Linear Approval settings" })
  );
  // Inherited actions show the integration policy.
  expect(
    within(
      screen.getByRole("group", { name: "Setting for Search issues" })
    ).getByRole("button", { name: "Allow" })
  ).toHaveAttribute("aria-pressed", "true");
  expect(screen.getByText("Read")).toBeInTheDocument();
  expect(screen.getByText("Write")).toBeInTheDocument();
  await user.click(blockedButton("Create issue"));
  await user.click(screen.getByRole("button", { name: "Save changes" }));

  expect(screen.getByText("1 allow · 0 ask · 1 blocked")).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Save task" }));
  expect(mockSave).toHaveBeenLastCalledWith([
    {
      integration_id: 7,
      action_settings: { default: "inherit", actions: { create: "blocked" } },
    },
  ]);

  await user.click(
    screen.getByRole("button", { name: "Linear Approval settings" })
  );
  await user.click(
    within(screen.getByRole("group", { name: "Set all" })).getByRole("button", {
      name: "Ask",
    })
  );
  await user.click(screen.getByRole("button", { name: "Save changes" }));
  expect(screen.getByText("0 allow · 2 ask · 0 blocked")).toBeInTheDocument();

  await user.click(
    screen.getByRole("button", { name: "Linear Approval settings" })
  );
  await user.click(
    screen.getByRole("button", { name: "Reset to integration settings" })
  );
  await user.click(screen.getByRole("button", { name: "Save changes" }));
  await user.click(screen.getByRole("button", { name: "Save task" }));
  expect(mockSave).toHaveBeenLastCalledWith([
    {
      integration_id: 7,
      action_settings: { default: "inherit", actions: {} },
    },
  ]);
});

it("turns on an integration from the connect modal and adds it to the task", async () => {
  const user = setupUser();
  const jira = makeMemberIntegration({
    id: 9,
    name: "Jira",
    status: { state: "connected", reason: null },
    access: makeAccess({ state: "turn_on" }),
  });
  mockMembers = [jira];
  await renderLoaded(<Form />);

  await user.click(screen.getByRole("button", { name: "Connect one" }));
  expect(
    screen.getByRole("link", { name: "Browse all in Customize" })
  ).toHaveAttribute("href", "/app/customize/integrations");
  mockData = [integrationView(), integrationView({ id: 9, name: "Jira" })];
  await user.click(screen.getByRole("button", { name: "Turn on Jira" }));

  await waitFor(() =>
    expect(
      screen.queryByRole("button", { name: "Turn on Jira" })
    ).not.toBeInTheDocument()
  );
  await user.click(screen.getByRole("button", { name: "Done" }));
  await screen.findByRole("switch", { name: "Enable Jira for this task" });
  await user.click(screen.getByRole("button", { name: "Save task" }));
  expect(mockSave).toHaveBeenLastCalledWith([
    { integration_id: 7, action_settings: { default: "inherit", actions: {} } },
    { integration_id: 9, action_settings: { default: "inherit", actions: {} } },
  ]);
});

it("offers to connect one when no integration is connected", async () => {
  mockData = [];
  render(<Form />);
  expect(
    await screen.findByText("You have no connected integrations.")
  ).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Connect one" })).toBeVisible();
});

it("shows an integration the owner lost or an admin removed as its own row", async () => {
  render(
    <Form
      taskId="task-1"
      problems={[
        { integration_id: 3, name: "Linear", kind: "no_access" },
        { integration_id: null, name: "Notion", kind: "removed" },
      ]}
    />
  );
  expect(
    await screen.findByText("Linear is no longer available to you.")
  ).toBeVisible();
  expect(screen.getByText("Notion was removed by an admin.")).toBeVisible();
});

it("shows the sign-in reason of an integration that is not connected", async () => {
  mockData = [
    integrationView({
      status: {
        state: "not_connected",
        reason: "Connect your Linear account to use it.",
      },
    }),
  ];
  await renderLoaded(<Form />);
  expect(
    screen.getByText("Connect your Linear account to use it.")
  ).toBeInTheDocument();
});

it("reports a load failure without enabling the parent save", async () => {
  fetchSpy.mockImplementation(
    async () =>
      new Response(JSON.stringify({ detail: "offline" }), { status: 500 })
  );
  render(<Form />);
  expect(
    await screen.findByText("Could not load approval settings.")
  ).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Save task" })).toBeDisabled();
});

it("warns when a linked integration cannot run", async () => {
  mockData = [integrationView({ enabled: true, runnable: false })];
  await renderLoaded(<Form taskId="task-1" />);
  expect(
    screen.getByText("The task skips Linear because it cannot run now.")
  ).toBeVisible();
});

it("drops an integration that leaves the list on a refetch", async () => {
  const user = setupUser();
  const github = integrationView({ id: 8, name: "GitHub" });
  mockData = [integrationView(), github];
  render(<Form />, { swrConfig: { focusThrottleInterval: 0 } });
  await screen.findByRole("switch", { name: "Enable GitHub for this task" });

  mockData = [integrationView()];
  act(() => {
    window.dispatchEvent(new Event("focus"));
  });
  await waitFor(() =>
    expect(
      screen.queryByRole("switch", { name: "Enable GitHub for this task" })
    ).not.toBeInTheDocument()
  );
  await user.click(screen.getByRole("button", { name: "Save task" }));
  expect(mockSave).toHaveBeenLastCalledWith([
    {
      integration_id: 7,
      action_settings: { default: "inherit", actions: {} },
    },
  ]);
});

it("lets a locked action go back to an inherited Allow", async () => {
  const user = setupUser();
  mockData = [
    integrationView({
      actions: LINEAR_MCP.actions.map((action) => ({
        ...action,
        locked: true,
      })),
    }),
  ];
  await renderLoaded(<Form />);
  await user.click(
    screen.getByRole("button", { name: "Linear Approval settings" })
  );
  const search = within(
    screen.getByRole("group", { name: "Setting for Search issues" })
  );
  await user.click(search.getByRole("button", { name: "Ask" }));
  await user.click(search.getByRole("button", { name: "Allow" }));
  expect(search.getByRole("button", { name: "Allow" })).toHaveAttribute(
    "aria-pressed",
    "true"
  );
  await user.click(screen.getByRole("button", { name: "Save changes" }));
  await user.click(screen.getByRole("button", { name: "Save task" }));
  expect(mockSave).toHaveBeenLastCalledWith([
    {
      integration_id: 7,
      action_settings: { default: "inherit", actions: { search: "inherit" } },
    },
  ]);
});

it("restores the links after a sign-in redirect and turns on the one that connected", async () => {
  const user = setupUser();
  mockData = [integrationView(), integrationView({ id: 9, name: "Jira" })];
  await renderLoaded(
    <Form
      restored={{
        links: [
          {
            integration_id: 7,
            action_settings: { default: "ask", actions: {} },
          },
        ],
        connectingId: 9,
      }}
    />
  );
  await user.click(screen.getByRole("button", { name: "Save task" }));
  expect(mockSave).toHaveBeenLastCalledWith([
    { integration_id: 7, action_settings: { default: "ask", actions: {} } },
    { integration_id: 9, action_settings: { default: "inherit", actions: {} } },
  ]);
});

it("brings back a link that a refetch dropped when its integration returns", async () => {
  const user = setupUser();
  const github = integrationView({
    id: 8,
    name: "GitHub",
    action_settings: { default: "ask", actions: {} },
  });
  mockData = [integrationView(), github];
  render(<Form taskId="task-1" />, { swrConfig: { focusThrottleInterval: 0 } });
  await screen.findByRole("switch", { name: "Enable GitHub for this task" });

  mockData = [integrationView()];
  act(() => {
    window.dispatchEvent(new Event("focus"));
  });
  await waitFor(() =>
    expect(
      screen.queryByRole("switch", { name: "Enable GitHub for this task" })
    ).not.toBeInTheDocument()
  );
  mockData = [integrationView(), { ...github, action_settings: null }];
  act(() => {
    window.dispatchEvent(new Event("focus"));
  });
  await screen.findByRole("switch", { name: "Enable GitHub for this task" });

  await user.click(screen.getByRole("button", { name: "Save task" }));
  expect(mockSave).toHaveBeenLastCalledWith([
    { integration_id: 7, action_settings: { default: "inherit", actions: {} } },
    { integration_id: 8, action_settings: { default: "ask", actions: {} } },
  ]);
});

it("offers only Connect on a row whose integration needs sign-in", async () => {
  mockMembers = [
    makeMemberIntegration({
      id: 7,
      name: "Linear",
      auth_mode: "individual",
      status: { state: "not_connected", reason: null },
      access: makeAccess({ state: "sign_in" }),
    }),
  ];
  mockData = [
    integrationView({ status: { state: "not_connected", reason: null } }),
  ];
  render(<Form taskId="task-1" />);

  expect(
    await screen.findByRole("button", { name: "Connect Linear" })
  ).toBeVisible();
  expect(
    screen.queryByRole("switch", { name: "Enable Linear for this task" })
  ).not.toBeInTheDocument();
  expect(
    screen.queryByRole("button", { name: "Linear Approval settings" })
  ).not.toBeInTheDocument();
});

it("removes a deleted integration from the task", async () => {
  const user = setupUser();
  render(
    <Form
      taskId="task-1"
      problems={[
        {
          integration_id: null,
          name: "Notion",
          kind: "removed",
          removed_id: 5,
        },
      ]}
    />
  );
  await user.click(
    await screen.findByRole("button", { name: "Remove Notion from this task" })
  );
  expect(fetchSpy).toHaveBeenCalledWith(
    "/api/scheduled-tasks/task-1/removed-integrations/5",
    expect.objectContaining({ method: "DELETE" })
  );
});

it("restores only links the list still has, without actions it lost", async () => {
  const user = setupUser();
  mockData = [integrationView(), integrationView({ id: 9, name: "Jira" })];
  await renderLoaded(
    <Form
      restored={{
        links: [
          {
            integration_id: 7,
            action_settings: {
              default: "ask",
              actions: { search: "allow", removed: "blocked" },
            },
          },
          {
            integration_id: 99,
            action_settings: { default: "inherit", actions: {} },
          },
        ],
        connectingId: 9,
      }}
    />
  );
  await user.click(screen.getByRole("button", { name: "Save task" }));
  expect(mockSave).toHaveBeenLastCalledWith([
    {
      integration_id: 7,
      action_settings: { default: "ask", actions: { search: "allow" } },
    },
    { integration_id: 9, action_settings: { default: "inherit", actions: {} } },
  ]);
});

it("starts from the list after a redirect that left before it loaded", async () => {
  const user = setupUser();
  mockData = [
    integrationView(),
    integrationView({ id: 9, name: "Jira", enabled: false }),
  ];
  await renderLoaded(<Form restored={{ links: null, connectingId: 9 }} />);
  await user.click(screen.getByRole("button", { name: "Save task" }));
  expect(mockSave).toHaveBeenLastCalledWith([
    { integration_id: 7, action_settings: { default: "inherit", actions: {} } },
    { integration_id: 9, action_settings: { default: "inherit", actions: {} } },
  ]);
});

it("drops actions a returning integration lost from its kept settings", async () => {
  const user = setupUser();
  const github = integrationView({
    id: 8,
    name: "GitHub",
    action_settings: {
      default: "inherit",
      actions: { search: "ask", create: "blocked" },
    },
  });
  mockData = [integrationView(), github];
  render(<Form taskId="task-1" />, { swrConfig: { focusThrottleInterval: 0 } });
  await screen.findByRole("switch", { name: "Enable GitHub for this task" });

  mockData = [integrationView()];
  act(() => {
    window.dispatchEvent(new Event("focus"));
  });
  await waitFor(() =>
    expect(
      screen.queryByRole("switch", { name: "Enable GitHub for this task" })
    ).not.toBeInTheDocument()
  );
  mockData = [
    integrationView(),
    {
      ...github,
      action_settings: null,
      actions: LINEAR_MCP.actions.filter((action) => action.key === "search"),
    },
  ];
  act(() => {
    window.dispatchEvent(new Event("focus"));
  });
  await screen.findByRole("switch", { name: "Enable GitHub for this task" });

  await user.click(screen.getByRole("button", { name: "Save task" }));
  expect(mockSave).toHaveBeenLastCalledWith([
    { integration_id: 7, action_settings: { default: "inherit", actions: {} } },
    {
      integration_id: 8,
      action_settings: { default: "inherit", actions: { search: "ask" } },
    },
  ]);
});
