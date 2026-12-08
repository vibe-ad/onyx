"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";
import { mutate } from "swr";
import { Button, MessageCard } from "@opal/components";
import { Section, toast } from "@opal/layouts";
import { useNavigation } from "@opal/navigation";
import { editScheduledTaskHref } from "@/lib/scheduledTasks/paths";
import { dismissRemovedIntegrations } from "@/lib/scheduledTasks/svc";
import type { ScheduledTaskDetail } from "@/lib/scheduledTasks/types";
import { SWR_KEYS } from "@/lib/swr-keys";
import {
  blocksRuns,
  useIntegrationProblemText,
} from "@/sections/scheduledTasks/useIntegrationProblems";

interface TaskIntegrationAlertProps {
  task: ScheduledTaskDetail;
}

/** The integrations of the task that a run cannot use, with what to do. */
export default function TaskIntegrationAlert({
  task,
}: TaskIntegrationAlertProps) {
  const t = useTranslations("scheduledTasks.integrationProblems");
  const navigation = useNavigation();
  const text = useIntegrationProblemText();
  const [busy, setBusy] = useState(false);
  const problems = task.integration_problems;
  if (problems.length === 0) return null;
  const removed = problems.some((problem) => problem.kind === "removed");
  const fixable = problems.some((problem) => problem.kind !== "removed");

  async function dismiss() {
    setBusy(true);
    try {
      const saved = await dismissRemovedIntegrations(task.id);
      await Promise.all([
        mutate(SWR_KEYS.chatScheduledTask(task.id), saved, {
          revalidate: false,
        }),
        mutate(SWR_KEYS.chatScheduledTasks),
      ]);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : t("dismissFailed"));
    } finally {
      setBusy(false);
    }
  }

  return (
    <MessageCard
      variant="warning"
      title={t(blocksRuns(problems) ? "title.skipped" : "title.without")}
      description={problems.map(text).join(" ")}
      rightChildren={
        <Section flexDirection="row" width="auto" height="auto" gap={1}>
          {removed && (
            <Button
              prominence="tertiary"
              disabled={busy}
              onClick={() => void dismiss()}
            >
              {t("dismiss")}
            </Button>
          )}
          {fixable && (
            <Button
              prominence="secondary"
              {...navigation.linkTo(editScheduledTaskHref(task.id))}
            >
              {t("fix")}
            </Button>
          )}
        </Section>
      }
    />
  );
}
