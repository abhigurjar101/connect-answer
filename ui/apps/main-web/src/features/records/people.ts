import { useWorkspace } from "../../app/WorkspaceContext";
import { fetchBranches, fetchPeople, type Branch } from "../workspace/api";
import { useLoad } from "./hooks";

/**
 * Names for the ids a record carries: the organization's members (who made a change) and
 * its branches. Both lists need their own permissions (`organization.people`,
 * `organization.setup`); without them the screens say "A team member" and leave the
 * branch filter out, and nothing else changes.
 */

/** Who did something: a member's name, an AI employee or module, or "A team member". */
export function useWho() {
  const { tenant } = useWorkspace();
  const people = useLoad(() => fetchPeople(tenant.id).catch(() => ({ members: [], invitations: [] })), [tenant.id]);
  const names = new Map((people.data?.members ?? []).map((member) => [member.user_id, member.full_name || member.email]));
  return (userId: string | null | undefined, other?: string | null): string => {
    if (userId) return names.get(userId) ?? "A team member";
    if (other) return other.charAt(0).toUpperCase() + other.slice(1);
    return "";
  };
}

/** The organization's members to choose from (an assignee), or none when the person may
 *  not list them. */
export function useMembers(): { value: string; label: string }[] {
  const { tenant } = useWorkspace();
  const people = useLoad(() => fetchPeople(tenant.id).catch(() => ({ members: [], invitations: [] })), [tenant.id]);
  return (people.data?.members ?? []).map((member) => ({ value: member.user_id, label: member.full_name || member.email }));
}

/** The organization's branches, or none when the person may not list them. */
export function useBranches(): Branch[] {
  const { tenant } = useWorkspace();
  const branches = useLoad(() => fetchBranches(tenant.id).catch(() => [] as Branch[]), [tenant.id]);
  return branches.data ?? [];
}

export function branchName(branches: Branch[], id: string | null | undefined): string {
  if (!id) return "";
  return branches.find((branch) => branch.id === id)?.name ?? "";
}
