"use client";

import { useId, useState } from "react";
import useSWR from "swr";
import { useTranslations } from "next-intl";
import {
  Card,
  EmptyMessageCard,
  Text,
  TextButton,
  useCreateModal,
} from "@opal/components";
import { Section } from "@opal/layouts";
import { SvgPlug } from "@opal/icons";
import { errorHandlingFetcher } from "@/lib/fetcher";
import { customizeTabHref } from "@/lib/customize/paths";
import { useMemberIntegrations } from "@/lib/integrations/hooks";
import type {
  TaskActionSettings,
  TaskIntegrationLink,
  TaskIntegrationView,
} from "@/lib/scheduledTasks/taskTypes";
import { INHERIT_ALL } from "@/lib/scheduledTasks/utils";
import TaskIntegrationRow from "@/sections/scheduledTasks/TaskIntegrationRow";
import TaskAppActionsModal from "@/sections/scheduledTasks/TaskAppActionsModal";
import ActionPoliciesLoadError from "@/sections/scheduledTasks/ActionPoliciesLoadError";

interface TaskActionPoliciesProps {
  taskId: string | null;
  value: TaskIntegrationLink[] | null;
  onChange: (value: TaskIntegrationLink[]) => void;
  /** The task's integrations, or the catalog for a new task. */
  url: string;
}

export default function TaskActionPolicies({
  taskId,
  value,
  onChange,
  url,
}: TaskActionPoliciesProps) {
  const t = useTranslations("actionPolicies");
  const openingId = useId();
  const [seeded, setSeeded] = useState(false);
  // Refetched on focus, so an integration that the user connects in
  // Customize in another tab shows here.
  const { data, error, mutate } = useSWR<TaskIntegrationView[], Error>(
    [url, openingId],
    ([url]: [string, string]) => errorHandlingFetcher(url),
    {
      revalidateOnMount: true,
      onSuccess: (catalog) => {
        if (seeded) {
          // A save must not send an integration that left the list.
          const listed = new Set(catalog.map((integration) => integration.id));
          const kept = (value ?? []).filter((link) =>
            listed.has(link.integration_id)
          );
          if (kept.length !== (value ?? []).length) onChange(kept);
          return;
        }
        setSeeded(true);
        onChange(
          catalog
            .filter((integration) => integration.enabled)
            .map((integration) => ({
              integration_id: integration.id,
              action_settings: integration.action_settings ?? INHERIT_ALL,
            }))
        );
      },
    }
  );
  if (!data && error)
    return <ActionPoliciesLoadError retry={() => void mutate()} />;
  return (
    <Section height="auto" alignItems="stretch" gap={3}>
      <Section height="auto" alignItems="stretch" gap={1}>
        <Text as="p" font="main-content-emphasis">
          {t("taskAppsTitle")}
        </Text>
        <Text as="p" font="secondary-body" color="text-03">
          {t(taskId ? "taskDescription" : "newTaskIntegrationsDescription")}
        </Text>
      </Section>
      <IntegrationList
        integrations={data ?? null}
        value={value ?? []}
        onChange={onChange}
        onConnected={() => void mutate()}
      />
      <Section
        flexDirection="row"
        justifyContent="start"
        alignItems="center"
        height="auto"
        gap={1}
        wrap
      >
        <Text font="secondary-body" color="text-03">
          {t("moreIntegrations.prompt")}
        </Text>
        <TextButton
          font="secondary-action"
          href={customizeTabHref("integrations")}
          target="_blank"
        >
          {t("moreIntegrations.link")}
        </TextButton>
      </Section>
    </Section>
  );
}

interface IntegrationListProps {
  integrations: TaskIntegrationView[] | null;
  value: TaskIntegrationLink[];
  onChange: (value: TaskIntegrationLink[]) => void;
  onConnected: () => void;
}
function IntegrationList({
  integrations,
  value,
  onChange,
  onConnected,
}: IntegrationListProps) {
  const t = useTranslations("actionPolicies");
  const members = useMemberIntegrations();
  const [editingId, setEditingId] = useState<number | null>(null);
  // The settings of an integration the user turned off, so turning it on
  // again restores them.
  const [turnedOff, setTurnedOff] = useState<
    Record<number, TaskActionSettings>
  >({});
  const actionsModal = useCreateModal();
  if (!integrations)
    return (
      <Text as="p" font="secondary-body" color="text-03">
        {t("loading")}
      </Text>
    );
  if (integrations.length === 0)
    return <EmptyMessageCard icon={SvgPlug} title={t("emptyIntegrations")} />;
  const linkFor = (integrationId: number) =>
    value.find((link) => link.integration_id === integrationId);
  const editing = integrations.find(
    (integration) => integration.id === editingId
  );
  function save(integrationId: number, settings: TaskActionSettings) {
    onChange([
      ...value.filter((link) => link.integration_id !== integrationId),
      { integration_id: integrationId, action_settings: settings },
    ]);
  }
  return (
    <>
      <Card padding={1} rounding={4} border="solid" color="background-tint-01">
        {integrations.map((integration) => {
          const link = linkFor(integration.id);
          return (
            <TaskIntegrationRow
              key={integration.id}
              integration={integration}
              member={members.data?.find((item) => item.id === integration.id)}
              enabled={link !== undefined}
              settings={link?.action_settings ?? INHERIT_ALL}
              onConnected={onConnected}
              onEdit={() => {
                setEditingId(integration.id);
                actionsModal.toggle(true);
              }}
              onToggle={(enabled) => {
                if (enabled) {
                  save(
                    integration.id,
                    link?.action_settings ??
                      turnedOff[integration.id] ??
                      INHERIT_ALL
                  );
                  return;
                }
                if (link)
                  setTurnedOff((prev) => ({
                    ...prev,
                    [integration.id]: link.action_settings,
                  }));
                onChange(
                  value.filter((item) => item.integration_id !== integration.id)
                );
              }}
            />
          );
        })}
      </Card>
      <actionsModal.Provider>
        {editing && (
          <TaskAppActionsModal
            key={editing.id}
            integration={editing}
            settings={
              linkFor(editing.id)?.action_settings ??
              turnedOff[editing.id] ??
              INHERIT_ALL
            }
            onClose={() => actionsModal.toggle(false)}
            onSave={(settings) => {
              save(editing.id, settings);
              actionsModal.toggle(false);
            }}
          />
        )}
      </actionsModal.Provider>
    </>
  );
}
