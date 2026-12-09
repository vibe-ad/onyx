"use client";

import { useTranslations } from "next-intl";
import { Button, InputSwitch, Text } from "@opal/components";
import { Section } from "@opal/layouts";
import { SvgShield } from "@opal/icons";
import { useReturnPath } from "@/sections/scheduledTasks/useReturnPath";
import type { MemberIntegration, PolicyValue } from "@/lib/integrations/types";
import type {
  TaskActionSettings,
  TaskIntegrationView,
} from "@/lib/scheduledTasks/taskTypes";
import { taskActionPolicy } from "@/lib/scheduledTasks/utils";
import { taskIntegrationLogo } from "@/sections/scheduledTasks/taskIntegrationLogo";
import IntegrationConnectButton from "@/sections/plugins/IntegrationConnectButton";

interface TaskIntegrationRowProps {
  integration: TaskIntegrationView;
  /** The same integration in Customize, for its logo and its sign-in. */
  member: MemberIntegration | undefined;
  enabled: boolean;
  settings: TaskActionSettings;
  onEdit: () => void;
  onToggle: (enabled: boolean) => void;
  onConnected: () => void;
  /** Called before a blocked sign-in tab moves the sign-in to this page. */
  onRedirect?: () => boolean | void;
}

export default function TaskIntegrationRow({
  integration,
  member,
  enabled,
  settings,
  onEdit,
  onToggle,
  onConnected,
  onRedirect,
}: TaskIntegrationRowProps) {
  const t = useTranslations("actionPolicies");
  const returnPath = useReturnPath();
  const counts: Record<PolicyValue, number> = { allow: 0, ask: 0, blocked: 0 };
  for (const action of integration.actions)
    counts[taskActionPolicy(settings, action)]++;
  const signInProblem = integration.status.state !== "connected";
  const Logo = taskIntegrationLogo(integration, member && [member]);
  const problem = signInProblem
    ? (integration.status.reason ??
      t("needsSignIn", { name: integration.name }))
    : !integration.runnable
      ? t("notRunnable", { name: integration.name })
      : null;

  return (
    <Section
      flexDirection="row"
      justifyContent="between"
      alignItems="center"
      height="auto"
      gap={3}
      padding={2}
      role="group"
      aria-label={integration.name}
    >
      <Section
        flexDirection="row"
        alignItems="center"
        height="auto"
        gap={0.75}
        grow={1}
        basis={0}
        className="min-w-0"
      >
        <div className="shrink-0">
          <Logo size={20} />
        </div>
        <Section alignItems="start" height="auto" gap={0} className="min-w-0">
          <Text
            font="main-ui-action"
            color="text-04"
            maxLines={1}
            overflowTooltip
          >
            {integration.name}
          </Text>
          <Text
            font="secondary-body"
            color={problem ? "status-warning-05" : "text-03"}
            maxLines={2}
            overflowTooltip
          >
            {problem ??
              (enabled
                ? member?.access.state === "turn_on"
                  ? t("taskPolicyCountsOffInChats", counts)
                  : t("taskPolicyCounts", counts)
                : t("disabledForTask"))}
          </Text>
        </Section>
      </Section>
      <Section
        flexDirection="row"
        alignItems="center"
        width="auto"
        height="auto"
        gap={1}
        className="shrink-0"
      >
        {/* An integration that needs a sign-in offers only that; the task
            keeps its link, so it works once connected. */}
        {member && signInProblem ? (
          <IntegrationConnectButton
            integration={member}
            returnPath={returnPath}
            onConnected={onConnected}
            onRedirect={onRedirect}
          />
        ) : (
          <>
            <Button
              icon={SvgShield}
              size="sm"
              prominence="tertiary"
              aria-label={t("appTitle", { name: integration.name })}
              tooltip={t("title")}
              onClick={onEdit}
            />
            <InputSwitch
              checked={enabled}
              aria-label={t("enableAppForTask", { app: integration.name })}
              onCheckedChange={onToggle}
            />
          </>
        )}
      </Section>
    </Section>
  );
}
