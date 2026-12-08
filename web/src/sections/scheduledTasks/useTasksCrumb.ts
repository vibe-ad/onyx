"use client";

import { useTranslations } from "next-intl";
import type { SettingsTrailItem } from "@opal/layouts";
import { SCHEDULED_TASKS_PATH } from "@/lib/scheduledTasks/paths";

/** The first page in a task page's trail: the Scheduled Tasks list. */
export function useTasksCrumb(): SettingsTrailItem {
  const t = useTranslations("scheduledTasks.detail");
  return { label: t("back"), href: SCHEDULED_TASKS_PATH };
}
