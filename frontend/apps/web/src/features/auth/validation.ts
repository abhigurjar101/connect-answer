/** Form checks shared by the account pages. The API checks the same rules again. */

export const MIN_PASSWORD_LENGTH = 12;

const emailPattern = /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/;

export function emailError(value: string): string | undefined {
  const email = value.trim();
  if (!email) return "Enter your business email.";
  if (!emailPattern.test(email)) return "Enter an email address like name@company.com.";
  return undefined;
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

export interface PasswordCheck {
  id: string;
  label: string;
  met: boolean;
}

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

export function newPasswordError(password: string): string | undefined {
  if (!password) return "Choose a password.";
  if (passwordChecks(password).some((check) => !check.met)) {
    return "Your password doesn't meet every requirement yet.";
  }
  return undefined;
}

export function requiredError(value: string, message: string): string | undefined {
  return value.trim() ? undefined : message;
}
