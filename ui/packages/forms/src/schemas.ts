/**
 * Zod schemas shared by the web apps and mobile (blueprint 12 §4, 12 §7). No React and
 * no DOM here, so React Native imports the same rules. The API checks them again.
 */
import { z } from "zod";

export const MIN_PASSWORD_LENGTH = 12;

const emailPattern = /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/;

/** A business email, trimmed. */
export const emailSchema = z
  .string()
  .trim()
  .min(1, "Enter your business email.")
  .regex(emailPattern, "Enter an email address like name@company.com.");

export interface PasswordCheck {
  id: string;
  label: string;
  met: boolean;
}

/** The live checklist shown under a new-password field. */
export function passwordChecks(password: string): PasswordCheck[] {
  return [
    {
      id: "length",
      label: `At least ${MIN_PASSWORD_LENGTH} characters`,
      met: password.length >= MIN_PASSWORD_LENGTH,
    },
    {
      id: "case",
      label: "Upper and lower case letters",
      met: /[a-z]/.test(password) && /[A-Z]/.test(password),
    },
    { id: "number", label: "A number", met: /\d/.test(password) },
  ];
}

/** A password someone is choosing: it must meet every check. */
export const newPasswordSchema = z
  .string()
  .min(1, "Choose a password.")
  .refine((value) => passwordChecks(value).every((check) => check.met), {
    message: "Your password doesn't meet every requirement yet.",
  });

/** Sign-in: the password is only required, never re-validated against the rules. */
export const signInSchema = z.object({
  email: emailSchema,
  password: z.string().min(1, "Enter your password."),
});

export type SignInValues = z.infer<typeof signInSchema>;
