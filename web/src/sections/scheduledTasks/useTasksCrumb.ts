"use client";

import { useTranslations } from "next-intl";
import { SvgClock } from "@opal/icons";
import { SCHEDULED_TASKS_PATH } from "@/lib/scheduledTasks/paths";
import type { Crumb } from "@/sections/customize/CustomizePanel";

/** The first breadcrumb of a task page: the Scheduled Tasks list. */
export function useTasksCrumb(): Crumb {
  const t = useTranslations("scheduledTasks.detail");
  return { label: t("back"), icon: SvgClock, href: SCHEDULED_TASKS_PATH };
}
