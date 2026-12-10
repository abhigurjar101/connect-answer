import { fetchAccounts, fetchPeople, type Member, type Role } from "./api";
import type { RoleOption } from "./spreadsheet";

/** Helpers shared by the Users, Teams and Roles screens. */

const BUILT_IN_CHOICES: RoleOption[] = [
  { value: "member", label: "Member" },
  { value: "admin", label: "Tenant Administrator" },
];

/** The roles a person can be given: Member, Tenant Administrator and the organization's own. */
export function roleChoices(roles: Role[]): RoleOption[] {
  return [
    ...BUILT_IN_CHOICES,
    ...roles.filter((role) => !role.built_in).map((role) => ({ value: role.code, label: role.name })),
  ];
}

/** The members who can lead or join a team: everyone whose account is not deactivated. */
export async function activeMembers(tenantId: string): Promise<Member[]> {
  const [people, accounts] = await Promise.all([
    fetchPeople(tenantId),
    fetchAccounts(tenantId).catch(() => []),
  ]);
  const off = new Set(accounts.filter((item) => item.status === "deactivated").map((item) => item.user_id));
  return people.members
    .filter((member) => !off.has(member.user_id))
    .sort((a, b) => (a.full_name || a.email).localeCompare(b.full_name || b.email));
}

export const TEAMS_HELP =
  "A person may be in several teams. When a person's role does not let them see every CRM account, they see only the accounts of their own teams. Tasks can be given to a team.";
