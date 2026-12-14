import type { Meta, StoryObj } from "@storybook/react-vite";

import { Button } from "./Button";
import { Accordion, EmptyState, PageHeader, Skeleton, Tabs } from "./Layout";

const meta = { title: "Kit/Layout" } satisfies Meta;
export default meta;
type Story = StoryObj<typeof meta>;

export const Header: Story = {
  render: () => (
    <PageHeader
      title="Intake"
      subtitle="Faxes waiting for review"
      actions={
        <>
          <Button tone="secondary">Upload</Button>
          <Button>New case</Button>
        </>
      }
    />
  ),
};

export const Loading: Story = {
  render: () => (
    <div style={{ display: "grid", gap: 8, maxWidth: 480 }}>
      <Skeleton width="60%" />
      <Skeleton width="40%" />
      <Skeleton height={48} />
    </div>
  ),
};

export const Empty: Story = {
  render: () => (
    <EmptyState
      title="No faxes waiting"
      message="New faxes appear here as soon as they arrive."
      action={<Button tone="secondary">Upload a document</Button>}
    />
  ),
};

export const TabSet: Story = {
  render: () => (
    <Tabs
      items={[
        { value: "patient", label: "Patient", content: <p>Patient details go here.</p> },
        { value: "order", label: "Order", content: <p>Order lines go here.</p> },
        { value: "policy", label: "Policy", content: <p>Coverage goes here.</p> },
      ]}
    />
  ),
};

export const Sections: Story = {
  render: () => (
    <>
      <h1>Order</h1>
      <h2>Documents</h2>
      <Accordion
        defaultOpen={["rx"]}
        items={[
          { value: "rx", title: "Prescription", content: <p>Signed, dated, within 12 months.</p> },
          { value: "f2f", title: "Face-to-face visit", content: <p>Within six months before the order.</p> },
        ]}
      />
    </>
  ),
};
