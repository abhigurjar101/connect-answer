import type { Meta, StoryObj } from "@storybook/react-vite";
import { Ellipsis, Info } from "lucide-react";
import { useState } from "react";

import { Button } from "./Button";
import { Checkbox } from "./FormControls";
import { Menu, Popover, Tooltip } from "./Overlays";
import { useToast } from "./Toaster";

const meta = { title: "Kit/Overlays" } satisfies Meta;
export default meta;
type Story = StoryObj<typeof meta>;

export const TooltipOnIcon: Story = {
  render: () => (
    <Tooltip label="Opens the record in a new view">
      <button type="button" className="kit-icon-button" aria-label="About this record">
        <Info size={16} aria-hidden />
      </button>
    </Tooltip>
  ),
};

function RowMenu() {
  const toast = useToast();
  return (
    <Menu
      trigger={
        <button type="button" className="kit-icon-button" aria-label="More actions">
          <Ellipsis size={16} aria-hidden />
        </button>
      }
      items={[
        { label: "Open", onSelect: () => toast.success("Open chosen") },
        { label: "Assign to me", onSelect: () => toast.success("Assigned") },
        { label: "Archive", disabled: true, onSelect: () => undefined },
        { label: "Delete", danger: true, onSelect: () => toast.error("Delete chosen") },
      ]}
    />
  );
}
export const RowActions: Story = { render: () => <RowMenu /> };

function Filters() {
  const [mine, setMine] = useState(true);
  return (
    <Popover trigger={<Button tone="secondary">Filters</Button>} title="Filter faxes">
      <Checkbox label="Only mine" checked={mine} onCheckedChange={setMine} />
    </Popover>
  );
}
export const FilterPopover: Story = { render: () => <Filters /> };
