import type { Meta, StoryObj } from "@storybook/react-vite";
import { FilePlus, House } from "lucide-react";
import { useState } from "react";

import { Button } from "./Button";
import { CommandPalette, useCommandPaletteShortcut } from "./CommandPalette";
import { useToast } from "./Toaster";

const meta = { title: "Kit/Command palette" } satisfies Meta;
export default meta;
type Story = StoryObj<typeof meta>;

function Palette() {
  const [open, setOpen] = useState(true);
  const toast = useToast();
  useCommandPaletteShortcut(setOpen);
  return (
    <>
      <Button tone="secondary" onClick={() => setOpen(true)}>
        Command palette (Ctrl+K)
      </Button>
      <CommandPalette
        open={open}
        onOpenChange={setOpen}
        commands={[
          { id: "home", label: "Go to overview", group: "Go to", icon: <House size={16} aria-hidden />, run: () => toast.success("Overview") },
          { id: "intake", label: "Go to intake", group: "Go to", keywords: ["fax"], run: () => toast.success("Intake") },
          { id: "new", label: "New intake case", group: "Create", icon: <FilePlus size={16} aria-hidden />, shortcut: "N", run: () => toast.success("New case") },
        ]}
      />
    </>
  );
}
export const Open: Story = { render: () => <Palette /> };
