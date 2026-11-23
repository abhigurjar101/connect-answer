/**
 * A message for the login page, such as "Your password is changed", that has to outlive the
 * trip through the BFF and Hydra, which drops the router state. It waits in session storage
 * for the page that answers the login challenge. Blocked storage only loses the message.
 */
const KEY = "connect.login.notice";

export function keepNotice(notice: string): void {
  try {
    window.sessionStorage.setItem(KEY, notice);
  } catch {
    // Nothing kept.
  }
}

export function keptNotice(): string {
  try {
    return window.sessionStorage.getItem(KEY) ?? "";
  } catch {
    return "";
  }
}

export function dropNotice(): void {
  try {
    window.sessionStorage.removeItem(KEY);
  } catch {
    // Nothing kept.
  }
}
