/**
 * Form checks shared by the account pages. The rules live in `@connect/forms/schemas`
 * (shared with mobile); these helpers keep the field-by-field messages the pages use.
 * The API checks the same rules again.
 */
import { emailSchema, newPasswordSchema, passwordChecks } from "@connect/forms/schemas";

export { MIN_PASSWORD_LENGTH, passwordChecks, type PasswordCheck } from "@connect/forms/schemas";

export function emailError(value: string): string | undefined {
  return emailSchema.safeParse(value).error?.issues[0]?.message;
}

export function phoneError(value: string): string | undefined {
  const phone = value.trim();
  if (!phone) return "Enter a contact phone number.";
  const digits = phone.replace(/[\s().+-]/g, "");
  if (!/^\d{10,15}$/.test(digits)) return "Enter a phone number like (555) 123-4567.";
  return undefined;
}

export function fullNameError(value: string): string | undefined {
  return value.trim().length < 2 ? "Enter your full name." : undefined;
}

export function newPasswordError(password: string): string | undefined {
  if (passwordChecks(password).every((check) => check.met)) return undefined;
  return newPasswordSchema.safeParse(password).error?.issues[0]?.message;
}

export function requiredError(value: string, message: string): string | undefined {
  return value.trim() ? undefined : message;
}
