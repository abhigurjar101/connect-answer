import { Checkbox as BaseCheckbox } from "@base-ui/react/checkbox";
import { Combobox as BaseCombobox } from "@base-ui/react/combobox";
import { Select as BaseSelect } from "@base-ui/react/select";
import { Switch as BaseSwitch } from "@base-ui/react/switch";
import { Check, ChevronDown, X } from "lucide-react";
import { useId, type ReactNode } from "react";

export interface Option {
  value: string;
  label: string;
}

interface FieldChrome {
  label: string;
  hint?: string;
  /** Shown under the control and announced; marks it invalid. */
  error?: string;
  disabled?: boolean;
}

function FieldFrame({ id, hint, error, children }: { id: string; hint?: string; error?: string; children: ReactNode }) {
  return (
    <div className="ws-field kit-field">
      {children}
      {hint ? (
        <p className="ws-hint" id={`${id}-hint`}>
          {hint}
        </p>
      ) : null}
      {error ? (
        <p className="ws-hint error" id={`${id}-error`} role="alert">
          {error}
        </p>
      ) : null}
    </div>
  );
}

function describedBy(id: string, hint?: string, error?: string) {
  return [hint && `${id}-hint`, error && `${id}-error`].filter(Boolean).join(" ") || undefined;
}

const byLabel = (option: Option) => option.label;
const sameValue = (a: Option, b: Option) => a.value === b.value;

export interface SelectFieldProps extends FieldChrome {
  options: Option[];
  value: string | null;
  onValueChange: (value: string | null) => void;
  placeholder?: string;
}

/** Pick one from a short, fixed list. For long or searchable lists use `ComboboxField`. */
export function SelectField({ label, hint, error, disabled, options, value, onValueChange, placeholder = "Select" }: SelectFieldProps) {
  const id = useId();
  return (
    <FieldFrame id={id} hint={hint} error={error}>
      <BaseSelect.Root items={options} value={value} onValueChange={(next) => onValueChange(next)} disabled={disabled}>
        <BaseSelect.Label className="kit-label">{label}</BaseSelect.Label>
        <BaseSelect.Trigger
          className="kit-input kit-select-trigger"
          aria-invalid={error ? true : undefined}
          aria-describedby={describedBy(id, hint, error)}
        >
          <BaseSelect.Value placeholder={placeholder} />
          <BaseSelect.Icon className="kit-select-icon">
            <ChevronDown size={16} aria-hidden />
          </BaseSelect.Icon>
        </BaseSelect.Trigger>
        <BaseSelect.Portal>
          <BaseSelect.Positioner sideOffset={4} alignItemWithTrigger={false}>
            <BaseSelect.Popup className="kit-menu kit-listbox">
              <BaseSelect.List>
                {options.map((option) => (
                  <BaseSelect.Item key={option.value} value={option.value} className="kit-menu-item">
                    <BaseSelect.ItemIndicator className="kit-item-check">
                      <Check size={14} aria-hidden />
                    </BaseSelect.ItemIndicator>
                    <BaseSelect.ItemText>{option.label}</BaseSelect.ItemText>
                  </BaseSelect.Item>
                ))}
              </BaseSelect.List>
            </BaseSelect.Popup>
          </BaseSelect.Positioner>
        </BaseSelect.Portal>
      </BaseSelect.Root>
    </FieldFrame>
  );
}

interface ComboboxBase extends FieldChrome {
  options: Option[];
  placeholder?: string;
  /** Shown when typing matches nothing. */
  empty?: string;
}

export type ComboboxFieldProps = ComboboxBase &
  (
    | { multiple?: false; value: Option | null; onValueChange: (value: Option | null) => void }
    | { multiple: true; value: Option[]; onValueChange: (value: Option[]) => void }
  );

/** Type to filter, then pick one or several (payers, physicians, HCPCS codes). */
export function ComboboxField(props: ComboboxFieldProps) {
  const { label, hint, error, disabled, options, placeholder, empty = "No matches" } = props;
  const id = useId();
  const input = (
    <BaseCombobox.Input
      id={id}
      className={props.multiple ? "kit-chips-input" : "kit-input"}
      placeholder={placeholder}
      aria-invalid={error ? true : undefined}
      aria-describedby={describedBy(id, hint, error)}
    />
  );
  const popup = (
    <BaseCombobox.Portal>
      <BaseCombobox.Positioner sideOffset={4} align="start">
        <BaseCombobox.Popup className="kit-menu kit-listbox">
          <BaseCombobox.Empty className="kit-empty-line">{empty}</BaseCombobox.Empty>
          <BaseCombobox.List>
            {(option: Option) => (
              <BaseCombobox.Item key={option.value} value={option} className="kit-menu-item">
                <BaseCombobox.ItemIndicator className="kit-item-check">
                  <Check size={14} aria-hidden />
                </BaseCombobox.ItemIndicator>
                {option.label}
              </BaseCombobox.Item>
            )}
          </BaseCombobox.List>
        </BaseCombobox.Popup>
      </BaseCombobox.Positioner>
    </BaseCombobox.Portal>
  );
  return (
    <FieldFrame id={id} hint={hint} error={error}>
      <label className="kit-label" htmlFor={id}>
        {label}
      </label>
      {props.multiple ? (
        <BaseCombobox.Root
          multiple
          items={options}
          value={props.value}
          onValueChange={(next: Option[]) => props.onValueChange(next)}
          itemToStringLabel={byLabel}
          isItemEqualToValue={sameValue}
          disabled={disabled}
        >
          <BaseCombobox.Chips className="kit-input kit-chips">
            <BaseCombobox.Value>
              {(selected: Option[]) =>
                selected.map((option) => (
                  <BaseCombobox.Chip key={option.value} className="kit-chip" aria-label={option.label}>
                    {option.label}
                    <BaseCombobox.ChipRemove className="kit-chip-remove" aria-label={`Remove ${option.label}`}>
                      <X size={12} aria-hidden />
                    </BaseCombobox.ChipRemove>
                  </BaseCombobox.Chip>
                ))
              }
            </BaseCombobox.Value>
            {input}
          </BaseCombobox.Chips>
          {popup}
        </BaseCombobox.Root>
      ) : (
        <BaseCombobox.Root
          items={options}
          value={props.value}
          onValueChange={(next: Option | null) => props.onValueChange(next)}
          itemToStringLabel={byLabel}
          isItemEqualToValue={sameValue}
          disabled={disabled}
        >
          {input}
          {popup}
        </BaseCombobox.Root>
      )}
    </FieldFrame>
  );
}

interface ToggleProps {
  label: string;
  checked: boolean;
  onCheckedChange: (checked: boolean) => void;
  disabled?: boolean;
}

export function Checkbox({ label, checked, onCheckedChange, disabled }: ToggleProps) {
  return (
    <label className="kit-toggle">
      <BaseCheckbox.Root
        className="kit-checkbox"
        checked={checked}
        onCheckedChange={(next) => onCheckedChange(next)}
        disabled={disabled}
      >
        <BaseCheckbox.Indicator className="kit-checkbox-mark">
          <Check size={12} aria-hidden />
        </BaseCheckbox.Indicator>
      </BaseCheckbox.Root>
      {label}
    </label>
  );
}

/** An on/off setting that takes effect at once. In a form that saves later, use `Checkbox`. */
export function Switch({ label, checked, onCheckedChange, disabled }: ToggleProps) {
  return (
    <label className="kit-toggle">
      <BaseSwitch.Root
        className="kit-switch"
        checked={checked}
        onCheckedChange={(next) => onCheckedChange(next)}
        disabled={disabled}
      >
        <BaseSwitch.Thumb className="kit-switch-thumb" />
      </BaseSwitch.Root>
      {label}
    </label>
  );
}
