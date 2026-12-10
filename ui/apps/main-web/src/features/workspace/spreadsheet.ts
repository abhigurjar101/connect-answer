/** Reading a spreadsheet saved as CSV for inviting people, in the browser. */

export interface RoleOption {
  value: string;
  label: string;
}

export interface InviteRow {
  /** The line in the file, counting the header as line 1. */
  line: number;
  email: string;
  /** The role code to send, or "" when the row cannot be read. */
  role: string;
  roleLabel: string;
  /** Why the row will not be sent, or "" when it is fine. */
  problem: string;
}

/** Splits CSV text into rows of cells. Handles quoted cells, doubled quotes and CRLF. */
export function readCsv(text: string): string[][] {
  const rows: string[][] = [];
  let row: string[] = [];
  let cell = "";
  let quoted = false;
  const source = text.charCodeAt(0) === 0xfeff ? text.slice(1) : text;
  for (let index = 0; index < source.length; index += 1) {
    const char = source[index];
    if (quoted) {
      if (char === '"') {
        if (source[index + 1] === '"') {
          cell += '"';
          index += 1;
        } else {
          quoted = false;
        }
      } else {
        cell += char;
      }
    } else if (char === '"') {
      quoted = true;
    } else if (char === ",") {
      row.push(cell);
      cell = "";
    } else if (char === "\n" || char === "\r") {
      if (char === "\r" && source[index + 1] === "\n") index += 1;
      row.push(cell);
      rows.push(row);
      row = [];
      cell = "";
    } else {
      cell += char;
    }
  }
  if (cell !== "" || row.length > 0) {
    row.push(cell);
    rows.push(row);
  }
  return rows.filter((cells) => cells.some((value) => value.trim() !== ""));
}

const looksLikeEmail = (value: string) => /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(value);

/**
 * The invitations a file asks for. The first row is the header: it needs an `email` column
 * and may have a `role` column, matched by role name or code, ignoring case. A blank role is
 * Member. Returns an error instead when the file cannot be used at all.
 */
export function readInvitations(
  text: string,
  roles: RoleOption[],
): { rows: InviteRow[]; error: string } {
  const table = readCsv(text);
  if (table.length === 0) return { rows: [], error: "The file is empty." };
  const header = (table[0] ?? []).map((cell) => cell.trim().toLowerCase());
  const emailColumn = header.indexOf("email");
  const roleColumn = header.indexOf("role");
  if (emailColumn < 0) {
    return { rows: [], error: 'The first row must name the columns, with one called "email".' };
  }
  if (table.length === 1) return { rows: [], error: "The file has a header row but nobody to invite." };
  const member = roles.find((item) => item.value === "member") ?? { value: "member", label: "Member" };
  const seen = new Set<string>();
  const rows = table.slice(1).map((cells, index): InviteRow => {
    const line = index + 2;
    const email = (cells[emailColumn] ?? "").trim();
    const wanted = roleColumn >= 0 ? (cells[roleColumn] ?? "").trim() : "";
    const role = wanted
      ? roles.find(
          (item) =>
            item.value.toLowerCase() === wanted.toLowerCase() ||
            item.label.toLowerCase() === wanted.toLowerCase(),
        )
      : member;
    let problem = "";
    if (!email) problem = "No email address.";
    else if (!looksLikeEmail(email)) problem = "This is not an email address.";
    else if (seen.has(email.toLowerCase())) problem = "Listed twice in the file.";
    else if (!role) problem = `There is no role called "${wanted}".`;
    if (email) seen.add(email.toLowerCase());
    return {
      line,
      email,
      role: problem ? "" : (role?.value ?? ""),
      roleLabel: role?.label ?? wanted,
      problem,
    };
  });
  return { rows, error: "" };
}
