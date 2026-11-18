import type { InputHTMLAttributes } from "react";

import { emptyAddress, type Address } from "./api";

interface FieldProps extends Omit<InputHTMLAttributes<HTMLInputElement>, "id"> {
  id: string;
  label: string;
  hint?: string;
}

/** A labelled input for the workspace forms. */
export function Field({ id, label, hint, ...input }: FieldProps) {
  return (
    <div className="ws-field">
      <label htmlFor={id}>{label}</label>
      <input id={id} aria-describedby={hint ? `${id}-hint` : undefined} {...input} />
      {hint ? (
        <p className="ws-hint" id={`${id}-hint`}>
          {hint}
        </p>
      ) : null}
    </div>
  );
}

/** The five address inputs, shared by the profile and branch forms. */
export function AddressFields({
  idPrefix,
  value,
  onChange,
  disabled,
}: {
  idPrefix: string;
  value: Address;
  onChange: (next: Address) => void;
  disabled?: boolean;
}) {
  const set = (part: keyof Address) => (event: { target: { value: string } }) =>
    onChange({ ...emptyAddress, ...value, [part]: event.target.value });
  return (
    <>
      <Field
        id={`${idPrefix}-line1`}
        label="Street address"
        autoComplete="address-line1"
        value={value.line1}
        onChange={set("line1")}
        disabled={disabled}
      />
      <Field
        id={`${idPrefix}-line2`}
        label="Suite or unit (optional)"
        autoComplete="address-line2"
        value={value.line2}
        onChange={set("line2")}
        disabled={disabled}
      />
      <div className="ws-row">
        <Field
          id={`${idPrefix}-city`}
          label="City"
          autoComplete="address-level2"
          value={value.city}
          onChange={set("city")}
          disabled={disabled}
        />
        <Field
          id={`${idPrefix}-state`}
          label="State"
          autoComplete="address-level1"
          placeholder="VA"
          maxLength={2}
          value={value.state}
          onChange={set("state")}
          disabled={disabled}
        />
        <Field
          id={`${idPrefix}-zip`}
          label="ZIP code"
          autoComplete="postal-code"
          inputMode="numeric"
          value={value.postal_code}
          onChange={set("postal_code")}
          disabled={disabled}
        />
      </div>
    </>
  );
}

export function formatAddress(address: Address): string {
  const street = [address.line1, address.line2].filter(Boolean).join(", ");
  const place = [address.city, [address.state, address.postal_code].filter(Boolean).join(" ")]
    .filter(Boolean)
    .join(", ");
  return [street, place].filter(Boolean).join(" · ");
}
