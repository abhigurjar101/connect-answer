import { useState } from "react";
import type { InputHTMLAttributes, ReactNode, SelectHTMLAttributes } from "react";

import { passwordChecks } from "./validation";

interface AuthFieldProps extends Omit<InputHTMLAttributes<HTMLInputElement>, "id"> {
  id: string;
  label: string;
  error?: string | undefined;
  hint?: string;
  trailing?: ReactNode;
}

function describedBy(id: string, error?: string, hint?: string): string | undefined {
  return (
    [error ? `${id}-error` : null, hint ? `${id}-hint` : null].filter(Boolean).join(" ") ||
    undefined
  );
}

/** A labelled input with its hint and error wired up for screen readers. */
export function AuthField({ id, label, error, hint, trailing, ...input }: AuthFieldProps) {
  return (
    <div className="auth-field" data-invalid={error ? "true" : undefined}>
      <label htmlFor={id}>{label}</label>
      <div className="auth-input" data-has-trailing={trailing ? "true" : undefined}>
        <input
          id={id}
          aria-invalid={error ? true : undefined}
          aria-describedby={describedBy(id, error, hint)}
          {...input}
        />
        {trailing}
      </div>
      {hint ? (
        <p className="auth-hint" id={`${id}-hint`}>
          {hint}
        </p>
      ) : null}
      {error ? (
        <p className="auth-error" id={`${id}-error`}>
          {error}
        </p>
      ) : null}
    </div>
  );
}

interface AuthSelectProps extends Omit<SelectHTMLAttributes<HTMLSelectElement>, "id"> {
  id: string;
  label: string;
  error?: string | undefined;
  placeholder: string;
  options: { value: string; label: string }[];
}

/** A labelled native select, so it works with a keyboard, a phone, and a screen reader. */
export function AuthSelect({ id, label, error, placeholder, options, ...select }: AuthSelectProps) {
  return (
    <div className="auth-field" data-invalid={error ? "true" : undefined}>
      <label htmlFor={id}>{label}</label>
      <div className="auth-input auth-select">
        <select
          id={id}
          aria-invalid={error ? true : undefined}
          aria-describedby={describedBy(id, error)}
          {...select}
        >
          <option value="" disabled>
            {placeholder}
          </option>
          {options.map((option) => (
            <option key={option.value} value={option.value}>
              {option.label}
            </option>
          ))}
        </select>
      </div>
      {error ? (
        <p className="auth-error" id={`${id}-error`}>
          {error}
        </p>
      ) : null}
    </div>
  );
}

/** A password input with a Show / Hide control. */
export function PasswordField(props: Omit<AuthFieldProps, "type" | "trailing">) {
  const [shown, setShown] = useState(false);
  return (
    <AuthField
      {...props}
      type={shown ? "text" : "password"}
      trailing={
        <button
          type="button"
          className="auth-reveal"
          aria-pressed={shown}
          aria-label={shown ? "Hide password" : "Show password"}
          onClick={() => setShown((value) => !value)}
        >
          {shown ? "Hide" : "Show"}
        </button>
      }
    />
  );
}

/** The live checklist under a new-password field. */
export function PasswordChecklist({ password }: { password: string }) {
  return (
    <ul className="auth-checks" aria-label="Password requirements">
      {passwordChecks(password).map((check) => (
        <li key={check.id} data-met={check.met}>
          <span aria-hidden="true">{check.met ? "✓" : ""}</span>
          {check.label}
          <span className="visually-hidden">{check.met ? " (met)" : " (not met yet)"}</span>
        </li>
      ))}
    </ul>
  );
}
