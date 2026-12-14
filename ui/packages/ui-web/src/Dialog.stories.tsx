import type { Meta, StoryObj } from "@storybook/react-vite";
import { useState } from "react";

import { Button } from "./Button";
import { ConfirmDialog, Dialog } from "./Dialog";
import { SelectField } from "./FormControls";

const meta = { title: "Kit/Dialog" } satisfies Meta;
export default meta;
type Story = StoryObj<typeof meta>;

function EditPatient() {
  const [open, setOpen] = useState(true);
  const [payer, setPayer] = useState<string | null>(null);
  return (
    <>
      <Button onClick={() => setOpen(true)}>Edit patient</Button>
      <Dialog
        open={open}
        onOpenChange={setOpen}
        title="Edit patient"
        description="Changes are saved to the patient record."
        footer={
          <>
            <Button tone="secondary" onClick={() => setOpen(false)}>
              Cancel
            </Button>
            <Button onClick={() => setOpen(false)}>Save</Button>
          </>
        }
      >
        <SelectField
          label="Payer"
          options={[
            { value: "a", label: "Example Health Plan" },
            { value: "b", label: "Sample Medicare" },
          ]}
          value={payer}
          onValueChange={setPayer}
        />
      </Dialog>
    </>
  );
}

function ConfirmDelete({ fails }: { fails?: boolean }) {
  const [open, setOpen] = useState(true);
  return (
    <>
      <Button tone="danger" onClick={() => setOpen(true)}>
        Delete fax
      </Button>
      <ConfirmDialog
        open={open}
        onOpenChange={setOpen}
        title="Delete this fax?"
        message="The fax and its pages are removed. This cannot be undone."
        confirmLabel="Delete"
        tone="danger"
        onConfirm={() => new Promise((done, fail) => setTimeout(fails ? () => fail(new Error("busy")) : done, 600))}
      />
    </>
  );
}

export const Form: Story = { render: () => <EditPatient /> };
export const Confirm: Story = { render: () => <ConfirmDelete /> };
export const ConfirmThatFails: Story = { render: () => <ConfirmDelete fails /> };
