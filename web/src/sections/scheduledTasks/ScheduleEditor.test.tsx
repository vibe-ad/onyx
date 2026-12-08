import { useState } from "react";
import { render, screen, setupUser } from "@tests/setup/test-utils";
import ScheduleEditor from "@/sections/scheduledTasks/ScheduleEditor";
import type { EditorMode, EditorPayload } from "@/lib/scheduledTasks/taskTypes";

function Editor({
  mode: startMode,
  payload: startPayload,
}: {
  mode: EditorMode;
  payload: EditorPayload;
}) {
  const [mode, setMode] = useState(startMode);
  const [payload, setPayload] = useState(startPayload);
  return (
    <>
      <ScheduleEditor
        mode={mode}
        payload={payload}
        onChange={(nextMode, next) => {
          setMode(nextMode);
          setPayload(next);
        }}
        allowAdvanced
        timeZone="America/Los_Angeles"
      />
      <output data-testid="schedule">
        {JSON.stringify({ mode, payload })}
      </output>
    </>
  );
}

async function pick(user: ReturnType<typeof setupUser>, option: string) {
  await user.click(screen.getByRole("combobox", { name: "Frequency" }));
  await user.click(await screen.findByRole("option", { name: option }));
}

function schedule() {
  return JSON.parse(screen.getByTestId("schedule").textContent ?? "{}");
}

it("shows the preset of a stored schedule and sums it up with its time zone", () => {
  render(
    <Editor
      mode="daily_weekly"
      payload={{ time_of_day: "09:00", weekdays: [1, 2, 3, 4, 5] }}
    />
  );

  expect(screen.getByRole("combobox", { name: "Frequency" })).toHaveValue(
    "Every weekday"
  );
  expect(screen.queryByRole("group", { name: "Days" })).not.toBeInTheDocument();
  expect(screen.getByTestId("schedule-summary")).toHaveTextContent(
    "(America/Los_Angeles)"
  );
});

it("keeps On chosen days when the chosen days are the weekdays", async () => {
  const user = setupUser();
  render(
    <Editor
      mode="daily_weekly"
      payload={{ time_of_day: "09:00", weekdays: [1] }}
    />
  );
  expect(screen.getByRole("combobox", { name: "Frequency" })).toHaveValue(
    "On chosen days"
  );

  for (const day of [2, 3, 4, 5])
    await user.click(screen.getByTestId(`weekday-${day}`));

  expect(schedule().payload.weekdays).toEqual([1, 2, 3, 4, 5]);
  expect(screen.getByRole("group", { name: "Days" })).toBeInTheDocument();
});

it("fills in the cron of a weekly time", async () => {
  const user = setupUser();
  render(
    <Editor
      mode="daily_weekly"
      payload={{ time_of_day: "09:00", weekdays: [1, 2, 3, 4, 5] }}
    />
  );

  await pick(user, "Cron expression");

  expect(screen.getByRole("textbox", { name: "Cron Expression" })).toHaveValue(
    "0 9 * * 1,2,3,4,5"
  );
  expect(screen.getByTestId("schedule-summary")).toHaveTextContent(
    "(America/Los_Angeles)"
  );
});

it("leaves the cron empty for an interval, which has no cron form", async () => {
  const user = setupUser();
  render(<Editor mode="interval" payload={{ unit: "minutes", every: 45 }} />);

  await pick(user, "Cron expression");

  expect(screen.getByRole("textbox", { name: "Cron Expression" })).toHaveValue(
    ""
  );
});

it("keeps a custom interval and the time when the user switches presets and back", async () => {
  const user = setupUser();
  render(<Editor mode="interval" payload={{ unit: "minutes", every: 15 }} />);
  expect(screen.getByRole("combobox", { name: "Frequency" })).toHaveValue(
    "Custom interval"
  );

  await pick(user, "Every day");
  expect(schedule()).toEqual({
    mode: "daily_weekly",
    payload: { time_of_day: "09:00", weekdays: [0, 1, 2, 3, 4, 5, 6] },
  });
  await pick(user, "Every hour");
  expect(schedule()).toEqual({
    mode: "interval",
    payload: { unit: "hours", every: 1 },
  });
  await pick(user, "Custom interval");

  expect(schedule()).toEqual({
    mode: "interval",
    payload: { unit: "minutes", every: 15 },
  });
});

it("shows an error in the place of the summary", () => {
  render(
    <ScheduleEditor
      mode="advanced"
      payload={{ cron: "0 9" }}
      onChange={() => {}}
      error="Cron must have exactly 5 fields."
      allowAdvanced
      timeZone="UTC"
    />
  );

  expect(screen.getByTestId("schedule-summary")).toHaveTextContent(
    "Cron must have exactly 5 fields."
  );
  expect(screen.getByRole("alert")).toContainElement(
    screen.getByTestId("schedule-summary")
  );
});

it("keeps a cron the user had, and the cron it filled in, across presets", async () => {
  const user = setupUser();
  render(<Editor mode="advanced" payload={{ cron: "0 9 1 * *" }} />);
  await pick(user, "Every day");
  await pick(user, "Cron expression");
  expect(screen.getByRole("textbox", { name: "Cron Expression" })).toHaveValue(
    "0 9 1 * *"
  );
});

it("remembers a cron filled in from a weekly time", async () => {
  const user = setupUser();
  render(
    <Editor
      mode="daily_weekly"
      payload={{ time_of_day: "09:00", weekdays: [1] }}
    />
  );
  await pick(user, "Cron expression");
  await pick(user, "Every hour");
  await pick(user, "Cron expression");
  expect(screen.getByRole("textbox", { name: "Cron Expression" })).toHaveValue(
    "0 9 * * 1"
  );
});
