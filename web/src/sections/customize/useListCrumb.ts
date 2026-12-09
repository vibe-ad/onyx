"use client";

import { useTranslations } from "next-intl";
import { usePanel } from "@/lib/customize/hooks";
import { customizeTabHref, type CustomizeTab } from "@/lib/customize/paths";
import type { SettingsTrailItem } from "@opal/layouts";

/** The query of each tab's list view as the user last left it (`filter`,
 * `expanded`, `q`), which the list sets and a subpage's list crumb returns to.
 * Empty after a page load. */
export const customizeListQueries = new Map<CustomizeTab, string>();

/** The first page in a subpage's trail: its list, in the panel it sits in.
 * A Customize list opens as the user left it. */
export function useListCrumb(tab: CustomizeTab): SettingsTrailItem {
  const t = useTranslations("customize.tabs");
  const panel = usePanel();
  const query = customizeListQueries.get(tab);
  return {
    label: t(tab),
    href:
      panel === "admin"
        ? `/admin/${tab}`
        : query
          ? `${customizeTabHref(tab)}?${query}`
          : customizeTabHref(tab),
  };
}
