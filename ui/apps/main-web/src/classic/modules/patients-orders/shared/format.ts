/**
 * How the old dashboard screens wrote values: dates as MM/DD/YYYY, date-times with a
 * 12-hour clock, money with two decimals, names "Last, First".
 */

const pad = (part: number) => String(part).padStart(2, "0");

/** "12/03/2026" from an ISO date or date-time; "" for nothing. A plain date stays that day. */
export function mdy(value: string | null | undefined): string {
  if (!value) return "";
  const plain = /^\d{4}-\d{2}-\d{2}$/.test(value);
  const date = plain ? new Date(`${value}T00:00:00`) : new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return `${pad(date.getMonth() + 1)}/${pad(date.getDate())}/${date.getFullYear()}`;
}

/** "12/03/2026 02:15 PM". */
export function mdyTime(value: string | null | undefined): string {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  const hours = date.getHours() % 12 || 12;
  const half = date.getHours() < 12 ? "AM" : "PM";
  return `${mdy(value)} ${pad(hours)}:${pad(date.getMinutes())} ${half}`;
}

/** "$12.50" from cents. */
export function money(cents: number | null | undefined): string {
  if (cents === null || cents === undefined) return "";
  return `$${(cents / 100).toFixed(2).replace(/\B(?=(\d{3})+(?!\d))/g, ",")}`;
}

/** "(555) 010-0142" from ten digits; anything else as it is. */
export function phone(value: string | null | undefined): string {
  const digits = (value ?? "").replace(/\D/g, "");
  if (digits.length !== 10) return value ?? "";
  return `(${digits.slice(0, 3)}) ${digits.slice(3, 6)}-${digits.slice(6)}`;
}

/** "Exampleson, Pat" as the old grids show patients. */
export function lastFirst(person: { first_name?: string; last_name?: string } | null | undefined): string {
  if (!person) return "";
  return [person.last_name, person.first_name].filter(Boolean).join(", ");
}

/** "Pat Exampleson". */
export function firstLast(person: { first_name?: string; middle_name?: string; last_name?: string } | null | undefined): string {
  if (!person) return "";
  return [person.first_name, person.middle_name, person.last_name].filter(Boolean).join(" ");
}

/** "In progress" from "in_progress". */
export function words(code: string | null | undefined): string {
  if (!code) return "";
  const text = code.replace(/[_-]+/g, " ").trim();
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** Today as YYYY-MM-DD in the person's time zone. */
export function todayIso(): string {
  const now = new Date();
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
}

/** Whole days from today to an ISO date (negative when past). */
export function daysFromToday(value: string | null | undefined): number | null {
  if (!value) return null;
  const day = new Date(`${value.slice(0, 10)}T00:00:00`);
  if (Number.isNaN(day.getTime())) return null;
  const today = new Date(`${todayIso()}T00:00:00`);
  return Math.round((day.getTime() - today.getTime()) / 86_400_000);
}
