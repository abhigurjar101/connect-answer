import { useId, type InputHTMLAttributes, type ReactNode, type SelectHTMLAttributes, type TextareaHTMLAttributes } from "react";

/**
 * Classic form fields: a small grey label over an underlined input, the old Material look.
 * Every field takes `label`, `error`, `hint`, `required` and `soon`. `soon` is for a field
 * the old screen had and the new API does not give yet: it is shown disabled with a
 * "Coming soon" tag, so the screen keeps the old layout.
 */

interface Common {
  label: string;
  error?: string;
  hint?: string;
  required?: boolean;
  /** Shown disabled with a "Coming soon" tag: the new API does not provide it yet. */
  soon?: boolean;
  className?: string;
}

export function ComingSoon() {
  return <span className="cc-soon">Coming soon</span>;
}

function Frame({
  id,
  label,
  error,
  hint,
  required,
  soon,
  className,
  children,
}: Common & { id: string; children: ReactNode }) {
  return (
    <div className={["cc-field", error ? "cc-invalid" : "", className ?? ""].filter(Boolean).join(" ")}>
      <label className="cc-field-label" htmlFor={id}>
        {label}
        {required ? <span className="cc-required"> *</span> : null}
        {soon ? <ComingSoon /> : null}
      </label>
      {children}
      {error ? (
        <span className="cc-field-error" id={`${id}-error`} role="alert">
          {error}
        </span>
      ) : hint ? (
        <span className="cc-field-hint" id={`${id}-hint`}>
          {hint}
        </span>
      ) : null}
    </div>
  );
}

function describedBy(id: string, error?: string, hint?: string) {
  if (error) return `${id}-error`;
  if (hint) return `${id}-hint`;
  return undefined;
}

type InputProps = Common & Omit<InputHTMLAttributes<HTMLInputElement>, "id" | "className">;

export function TextField({ label, error, hint, required, soon, className, disabled, ...rest }: InputProps) {
  const id = useId();
  return (
    <Frame id={id} label={label} error={error} hint={hint} required={required} soon={soon} className={className}>
      <input
        id={id}
        required={required}
        disabled={disabled || soon}
        aria-invalid={error ? true : undefined}
        aria-describedby={describedBy(id, error, hint)}
        {...rest}
      />
    </Frame>
  );
}

/** A date picker. Values are ISO dates (`2026-12-03`), as the API takes them. */
export function DateField(props: Omit<InputProps, "type">) {
  return <TextField type="date" {...props} />;
}

export interface Option {
  value: string;
  label: string;
}

type SelectProps = Common &
  Omit<SelectHTMLAttributes<HTMLSelectElement>, "id" | "className"> & {
    options: Option[];
    /** The empty first choice, e.g. "Select". Omit for none. */
    placeholder?: string;
  };

/** A dropdown. */
export function SelectField({
  label,
  error,
  hint,
  required,
  soon,
  className,
  disabled,
  options,
  placeholder,
  ...rest
}: SelectProps) {
  const id = useId();
  return (
    <Frame id={id} label={label} error={error} hint={hint} required={required} soon={soon} className={className}>
      <select
        id={id}
        required={required}
        disabled={disabled || soon}
        aria-invalid={error ? true : undefined}
        aria-describedby={describedBy(id, error, hint)}
        {...rest}
      >
        {placeholder !== undefined ? <option value="">{placeholder}</option> : null}
        {options.map((option) => (
          <option key={option.value} value={option.value}>
            {option.label}
          </option>
        ))}
      </select>
    </Frame>
  );
}

type AreaProps = Common & Omit<TextareaHTMLAttributes<HTMLTextAreaElement>, "id" | "className">;

export function TextArea({ label, error, hint, required, soon, className, disabled, ...rest }: AreaProps) {
  const id = useId();
  return (
    <Frame id={id} label={label} error={error} hint={hint} required={required} soon={soon} className={className}>
      <textarea
        id={id}
        required={required}
        disabled={disabled || soon}
        aria-invalid={error ? true : undefined}
        aria-describedby={describedBy(id, error, hint)}
        {...rest}
      />
    </Frame>
  );
}

export function Checkbox({
  label,
  soon,
  disabled,
  ...rest
}: { label: string; soon?: boolean } & Omit<InputHTMLAttributes<HTMLInputElement>, "type">) {
  return (
    <label className="cc-check">
      <input type="checkbox" disabled={disabled || soon} {...rest} />
      <span>
        {label}
        {soon ? <ComingSoon /> : null}
      </span>
    </label>
  );
}

/** Lays fields out in the old form grid (as many columns as fit). */
export function FormGrid({ children }: { children: ReactNode }) {
  return <div className="cc-form">{children}</div>;
}
