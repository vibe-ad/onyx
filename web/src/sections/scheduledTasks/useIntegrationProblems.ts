"use client";

import { useTranslations } from "next-intl";
import type { TaskIntegrationProblem } from "@/lib/scheduledTasks/taskTypes";

/** One sentence for each problem of a task's integrations. */
export function useIntegrationProblemText(): (
  problem: TaskIntegrationProblem
) => string {
  const t = useTranslations("scheduledTasks.integrationProblems");
  return (problem) => t(`kind.${problem.kind}`, { name: problem.name });
}

/** Whether the problems skip the task's runs. */
export function blocksRuns(problems: readonly TaskIntegrationProblem[]) {
  return problems.some(
    (problem) =>
      problem.kind === "needs_sign_in" || problem.kind === "needs_admin"
  );
}
