import type { ButtonHTMLAttributes, ReactNode } from "react";

type ButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & {
  children: ReactNode;
  tone?: "primary" | "secondary";
};

export function Button({ children, tone = "primary", className, type = "button", ...props }: ButtonProps) {
  const classes = ["button", tone === "secondary" ? "button-secondary" : "", className]
    .filter(Boolean)
    .join(" ");
  return (
    <button className={classes} type={type} {...props}>
      {children}
    </button>
  );
}
