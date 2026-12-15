import type { Meta, StoryObj } from "@storybook/react-vite";
import { useState } from "react";

import { Checkbox, ComboboxField, SelectField, Switch, type Option } from "./FormControls";
import { Field } from "./Field";
import { TextField } from "./TextField";

const meta = { title: "Kit/Form controls" } satisfies Meta;
export default meta;
type Story = StoryObj<typeof meta>;

/* Synthetic values only. */
const payers: Option[] = ["Example Health Plan", "Sample Medicare", "Test Medicaid"].map((label, index) => ({
  value: `p${index}`,
  label,
}));
const codes: Option[] = ["E0601 CPAP", "E1390 Oxygen concentrator", "K0001 Wheelchair", "E0570 Nebulizer"].map((label) => ({
  value: label.split(" ")[0]!,
  label,
}));

function Select({ error }: { error?: string }) {
  const [value, setValue] = useState<string | null>(null);
  return (
    <div style={{ maxWidth: 360 }}>
      <SelectField label="Payer" options={payers} value={value} onValueChange={setValue} hint="Short fixed lists" error={error} />
    </div>
  );
}
export const SelectOne: Story = { render: () => <Select /> };
export const SelectWithError: Story = { render: () => <Select error="Pick a payer" /> };

function Search() {
  const [value, setValue] = useState<Option | null>(null);
  return (
    <div style={{ maxWidth: 360 }}>
      <ComboboxField label="Ordering physician" options={payers} value={value} onValueChange={setValue} placeholder="Type to search" />
    </div>
  );
}
export const ComboboxOne: Story = { render: () => <Search /> };

function Many() {
  const [value, setValue] = useState<Option[]>([codes[0]!]);
  return (
    <div style={{ maxWidth: 360 }}>
      <ComboboxField multiple label="HCPCS codes" options={codes} value={value} onValueChange={setValue} placeholder="Add codes" />
    </div>
  );
}
export const ComboboxMany: Story = { render: () => <Many /> };

function Toggles() {
  const [rx, setRx] = useState(true);
  const [notify, setNotify] = useState(false);
  return (
    <div style={{ display: "grid", gap: 12 }}>
      <Checkbox label="Prescription received" checked={rx} onCheckedChange={setRx} />
      <Switch label="Notify me when eligibility returns" checked={notify} onCheckedChange={setNotify} />
    </div>
  );
}
export const CheckboxAndSwitch: Story = { render: () => <Toggles /> };

export const Text: Story = {
  render: () => (
    <div style={{ maxWidth: 360 }}>
      <TextField id="member" label="Member ID" placeholder="e.g. SYN-0001" />
    </div>
  ),
};

export const PlainField: Story = {
  render: () => (
    <div style={{ maxWidth: 360 }}>
      <Field id="npi" label="NPI" hint="Ten digits" defaultValue="1234567893" />
      <Field id="fax" label="Fax number" error="Enter a 10-digit number" defaultValue="555" />
    </div>
  ),
};
