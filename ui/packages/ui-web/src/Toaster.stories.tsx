import type { Meta, StoryObj } from "@storybook/react-vite";

import { Button } from "./Button";
import { useToast } from "./Toaster";

const meta = { title: "Kit/Toasts" } satisfies Meta;
export default meta;
type Story = StoryObj<typeof meta>;

function Buttons() {
  const toast = useToast();
  return (
    <div style={{ display: "flex", gap: 8 }}>
      <Button onClick={() => toast.success("Patient saved.")}>Success</Button>
      <Button tone="secondary" onClick={() => toast.error("Patient was not saved. The server is busy.")}>
        Failure
      </Button>
      <Button tone="secondary" onClick={() => toast.error("Patient was not saved.", { label: "Try again", run: () => toast.success("Saved.") })}>
        Failure with retry
      </Button>
    </div>
  );
}
export const Notices: Story = { render: () => <Buttons /> };
