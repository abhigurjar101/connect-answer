import { SelectField, TextField } from "./Fields";

/**
 * The classic address block: Address 1, Address 2, City, State, Zip Code (and Timezone
 * when asked), in the old field order. The value is the shape the new API's addresses use
 * (`line1`, `line2`, `city`, `state`, `postal_code`, and `timezone`: the code the API keeps,
 * an IANA name such as America/New_York); map other shapes at the call.
 */
export interface AddressValue {
  line1: string;
  line2: string;
  city: string;
  state: string;
  postal_code: string;
  timezone?: string;
}

export const EMPTY_ADDRESS: AddressValue = { line1: "", line2: "", city: "", state: "", postal_code: "" };

export const US_STATES: [string, string][] = [
  ["AL", "Alabama"], ["AK", "Alaska"], ["AZ", "Arizona"], ["AR", "Arkansas"], ["CA", "California"],
  ["CO", "Colorado"], ["CT", "Connecticut"], ["DE", "Delaware"], ["DC", "District of Columbia"],
  ["FL", "Florida"], ["GA", "Georgia"], ["HI", "Hawaii"], ["ID", "Idaho"], ["IL", "Illinois"],
  ["IN", "Indiana"], ["IA", "Iowa"], ["KS", "Kansas"], ["KY", "Kentucky"], ["LA", "Louisiana"],
  ["ME", "Maine"], ["MD", "Maryland"], ["MA", "Massachusetts"], ["MI", "Michigan"], ["MN", "Minnesota"],
  ["MS", "Mississippi"], ["MO", "Missouri"], ["MT", "Montana"], ["NE", "Nebraska"], ["NV", "Nevada"],
  ["NH", "New Hampshire"], ["NJ", "New Jersey"], ["NM", "New Mexico"], ["NY", "New York"],
  ["NC", "North Carolina"], ["ND", "North Dakota"], ["OH", "Ohio"], ["OK", "Oklahoma"], ["OR", "Oregon"],
  ["PA", "Pennsylvania"], ["PR", "Puerto Rico"], ["RI", "Rhode Island"], ["SC", "South Carolina"],
  ["SD", "South Dakota"], ["TN", "Tennessee"], ["TX", "Texas"], ["UT", "Utah"], ["VT", "Vermont"],
  ["VA", "Virginia"], ["WA", "Washington"], ["WV", "West Virginia"], ["WI", "Wisconsin"], ["WY", "Wyoming"],
];

/** The old screens' timezone names over the IANA names the API keeps; a caller with the
 *  organization's `time_zone` list passes its own choices. */
export const TIMEZONE_OPTIONS: { value: string; label: string }[] = [
  { value: "America/New_York", label: "Eastern" },
  { value: "America/Chicago", label: "Central" },
  { value: "America/Denver", label: "Mountain" },
  { value: "America/Phoenix", label: "Arizona" },
  { value: "America/Los_Angeles", label: "Pacific" },
  { value: "America/Anchorage", label: "Alaska" },
  { value: "Pacific/Honolulu", label: "Hawaii" },
];

/** Five digits, or five, a dash and four. */
export function zipError(zip: string): string | undefined {
  if (!zip) return undefined;
  return /^\d{5}(-\d{4})?$/.test(zip) ? undefined : "Enter a zip code like 12345 or 12345-6789.";
}

export function AddressBlock({
  value,
  onChange,
  disabled,
  required,
  showTimezone,
  timezoneOptions,
}: {
  value: AddressValue;
  onChange: (next: AddressValue) => void;
  disabled?: boolean;
  required?: boolean;
  showTimezone?: boolean;
  /** The time zone choices (the `time_zone` list's codes); `TIMEZONE_OPTIONS` when none. */
  timezoneOptions?: { value: string; label: string }[];
}) {
  const set = (key: keyof AddressValue) => (next: string) => onChange({ ...value, [key]: next });
  const zones = timezoneOptions?.length ? timezoneOptions : TIMEZONE_OPTIONS;
  // A saved zone that is not among the choices still shows.
  const zoneChoices = value.timezone && !zones.some((zone) => zone.value === value.timezone) ? [...zones, { value: value.timezone, label: value.timezone }] : zones;
  return (
    <div className="cc-address">
      <TextField
        label="Address 1"
        required={required}
        value={value.line1}
        disabled={disabled}
        autoComplete="address-line1"
        onChange={(event) => set("line1")(event.target.value)}
      />
      <TextField
        label="Address 2"
        value={value.line2}
        disabled={disabled}
        autoComplete="address-line2"
        onChange={(event) => set("line2")(event.target.value)}
      />
      <TextField
        label="City"
        required={required}
        value={value.city}
        disabled={disabled}
        autoComplete="address-level2"
        onChange={(event) => set("city")(event.target.value)}
      />
      <SelectField
        label="State"
        required={required}
        value={value.state}
        disabled={disabled}
        placeholder="Select"
        options={US_STATES.map(([code, name]) => ({ value: code, label: name }))}
        onChange={(event) => set("state")(event.target.value)}
      />
      <TextField
        label="Zip Code"
        required={required}
        placeholder="xxxxx-xxxx"
        inputMode="numeric"
        value={value.postal_code}
        disabled={disabled}
        error={zipError(value.postal_code)}
        autoComplete="postal-code"
        onChange={(event) => set("postal_code")(event.target.value)}
      />
      {showTimezone ? (
        <SelectField
          label="Timezone"
          value={value.timezone ?? ""}
          disabled={disabled}
          placeholder="Select"
          options={zoneChoices}
          onChange={(event) => set("timezone")(event.target.value)}
        />
      ) : null}
    </div>
  );
}

/** An address on one or two lines, for read-only places. */
export function formatAddress(value: Partial<AddressValue>): string {
  const street = [value.line1, value.line2].filter(Boolean).join(", ");
  const place = [value.city, [value.state, value.postal_code].filter(Boolean).join(" ")].filter(Boolean).join(", ");
  return [street, place].filter(Boolean).join(", ");
}
