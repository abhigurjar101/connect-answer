import type { ContactInput } from "../../../../features/contacts/api";
import { AddressBlock, Checkbox, DateField, FormGrid, SelectField, TextField, type AddressValue } from "../../../components";
import { digits, usePatientLists } from "./common";

/**
 * The patient fields the old Add Patient and Patient Information forms share, in their
 * order: name, birth date, gender and status, then the contact details and the address.
 */

type Set = (change: Partial<ContactInput>) => void;

export function NameFields({ form, set, errors, middleLabel = "Middle Name", disabled }: { form: ContactInput; set: Set; errors: Record<string, string>; middleLabel?: string; disabled?: boolean }) {
  const lists = usePatientLists();
  return (
    <>
      <TextField label="First Name" required disabled={disabled} value={form.first_name} error={errors.first_name} onChange={(event) => set({ first_name: event.target.value })} />
      <TextField label={middleLabel} disabled={disabled} maxLength={middleLabel === "MI" ? 1 : undefined} value={form.middle_name ?? ""} onChange={(event) => set({ middle_name: event.target.value })} />
      <TextField label="Last Name" required disabled={disabled} value={form.last_name} error={errors.last_name} onChange={(event) => set({ last_name: event.target.value })} />
      <SelectField label="Prefix" placeholder="Select" disabled={disabled} options={lists.optionsOf("title")} value={form.title ?? ""} onChange={(event) => set({ title: event.target.value })} />
      <SelectField label="Suffix" placeholder="Select" disabled={disabled} options={lists.optionsOf("suffix")} value={form.suffix ?? ""} onChange={(event) => set({ suffix: event.target.value })} />
      <DateField label="Date of Birth" required disabled={disabled} value={form.dob ?? ""} error={errors.dob} onChange={(event) => set({ dob: event.target.value })} />
      <SelectField label="Gender" placeholder="Select" disabled={disabled} options={lists.optionsOf("gender")} value={form.gender ?? ""} onChange={(event) => set({ gender: event.target.value })} />
    </>
  );
}

export function ContactDetailFields({ form, set, errors, disabled }: { form: ContactInput; set: Set; errors: Record<string, string>; disabled?: boolean }) {
  const lists = usePatientLists();
  const methods = form.contact_methods ?? [];
  return (
    <>
      <FormGrid>
        <SelectField label="Preferred Language" placeholder="Select" disabled={disabled} options={lists.optionsOf("language")} value={form.language ?? ""} onChange={(event) => set({ language: event.target.value })} />
        <TextField label="Mobile" inputMode="tel" disabled={disabled} value={form.mobile ?? ""} error={errors.mobile} onChange={(event) => set({ mobile: digits(event.target.value) })} />
        <TextField label="Home Phone" inputMode="tel" disabled={disabled} value={form.phone ?? ""} error={errors.phone} onChange={(event) => set({ phone: digits(event.target.value) })} />
        <TextField label="Work Phone" inputMode="tel" disabled={disabled} value={form.work_phone ?? ""} error={errors.work_phone} onChange={(event) => set({ work_phone: digits(event.target.value) })} />
        <TextField label="Email" type="email" disabled={disabled} value={form.email ?? ""} error={errors.email} onChange={(event) => set({ email: event.target.value })} />
      </FormGrid>
      <fieldset className="pt-methods" disabled={disabled} style={{ border: 0, padding: 0, margin: "4px 0" }}>
        <legend className="cc-field-label">Preferred Contact Method</legend>
        {lists.optionsOf("contact_method").map((method) => (
          <Checkbox
            key={method.value}
            label={method.label}
            checked={methods.includes(method.value)}
            onChange={(event) => set({ contact_methods: event.target.checked ? [...methods, method.value] : methods.filter((code) => code !== method.value) })}
          />
        ))}
        <Checkbox label="Activate DND" checked={Boolean(form.do_not_contact)} onChange={(event) => set({ do_not_contact: event.target.checked })} />
      </fieldset>
    </>
  );
}

/** The contact's main address, as the old address form (Address 1, Address 2, Zip, City, State, Timezone). */
export function MainAddress({ form, set, disabled }: { form: ContactInput; set: Set; disabled?: boolean }) {
  const lists = usePatientLists();
  const value: AddressValue = {
    line1: form.address ?? "",
    line2: form.address2 ?? "",
    city: form.city ?? "",
    state: form.state ?? "",
    postal_code: form.zip ?? "",
    timezone: form.time_zone ?? "",
  };
  return (
    <AddressBlock
      value={value}
      disabled={disabled}
      showTimezone
      timezoneOptions={lists.optionsOf("time_zone")}
      onChange={(next) =>
        set({ address: next.line1, address2: next.line2, city: next.city, state: next.state, zip: next.postal_code, time_zone: next.timezone ?? "" })
      }
    />
  );
}
