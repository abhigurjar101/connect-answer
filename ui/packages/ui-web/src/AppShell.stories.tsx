import type { Meta, StoryObj } from "@storybook/react-vite";
import { CreditCard, House, Inbox } from "lucide-react";

import { AppShell } from "./AppShell";
import { PageHeader } from "./Layout";
import { AccessDenied } from "./RouteError";

const meta = { title: "Shell/App shell", parameters: { bare: true } } satisfies Meta;
export default meta;
type Story = StoryObj<typeof meta>;

export const Workspace: Story = {
  render: () => (
    <AppShell
      homeHref="/app"
      crumbs={[{ label: "Example Medical Supply", to: "/app" }, { label: "Intake" }]}
      account={<span>owner@example.test</span>}
      side={{
        project: <strong>Example Medical Supply</strong>,
        label: "Workspace",
        current: "intake",
        markOpenRow: true,
        areas: [
          { key: "home", label: "Overview", to: "/app", icon: House },
          { key: "intake", label: "Intake", to: "/app/intake", icon: Inbox },
          { key: "billing", label: "Billing", to: "/app/billing", icon: CreditCard },
        ],
      }}
      mainClassName="ws-main"
    >
      <PageHeader title="Intake" subtitle="Faxes waiting for review" />
    </AppShell>
  ),
};

export const NoAccess: Story = {
  render: () => (
    <AppShell homeHref="/app" mainClassName="ws-main">
      <AccessDenied />
    </AppShell>
  ),
};
