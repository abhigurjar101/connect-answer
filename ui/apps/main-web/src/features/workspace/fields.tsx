import { Field } from "@connect/ui-web";

import { emptyAddress, type Address } from "./api";

export { Field };
export { formatAddress } from "@connect/utilities";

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
