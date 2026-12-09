"use client";

import { useTranslations } from "next-intl";
import type {
  TaskIntegrationProblem,
  TaskIntegrationView,
} from "@/lib/scheduledTasks/taskTypes";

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

/** Why a run cannot use a listed integration, or null when it can. */
export function useIntegrationViewProblem(): (
  integration: TaskIntegrationView
) => string | null {
  const t = useTranslations("actionPolicies");
  return (integration) =>
    integration.status.state !== "connected"
      ? (integration.status.reason ??
        t("needsSignIn", { name: integration.name }))
      : integration.runnable
        ? null
        : t("notRunnable", { name: integration.name });
}
