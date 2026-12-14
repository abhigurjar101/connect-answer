import type { ButtonHTMLAttributes, ReactNode } from "react";

import { cn } from "./cn";

type ButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & {
  children: ReactNode;
  tone?: "primary" | "secondary" | "danger";
  /** While true the button is disabled and announced as busy, so a save cannot run twice. */
  pending?: boolean;
};

export function Button({
  children,
  tone = "primary",
  pending = false,
  className,
  disabled,
  type = "button",
  ...props
}: ButtonProps) {
  return (
    <button
      className={cn("button", tone !== "primary" && `button-${tone}`, className)}
      type={type}
      disabled={disabled || pending}
      aria-busy={pending || undefined}
      {...props}
    >
      {children}
    </button>
  );
}
