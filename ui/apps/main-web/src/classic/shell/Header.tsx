import { useQuery } from "@tanstack/react-query";
import { Bell, ChevronDown, CircleHelp, CircleUser, LogOut, MessageSquare } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Link, useNavigate } from "react-router";

import { useSession } from "../../app/session";
import { UiSwitch } from "../../app/uiMode/UiSwitch";
import { useWorkspace } from "../../app/WorkspaceContext";
import { fetchItems } from "../../features/workqueue/api";

export const NOTIFICATIONS_PATH = "/classic/dashboard/user/notification";
export const CHAT_PATH = "/classic/chatDashboard";
export const PROFILE_PATH = "/classic/profile";
export const SUPPORT_PATH = "/classic/support";

/** The organization, as the old header showed the client's own logo. */
function Tenant() {
  const { tenant, tenants, select } = useWorkspace();
  if (tenants.length > 1) {
    return (
      <span className="cc-tenant">
        <select aria-label="Organization" value={tenant.id} onChange={(event) => select(event.target.value)}>
          {tenants.map((item) => (
            <option key={item.id} value={item.id}>
              {item.name}
            </option>
          ))}
        </select>
      </span>
    );
  }
  return <span className="cc-tenant">{tenant.name}</span>;
}

/** The bell: open "Needs you" items for the person. Hidden when they may not see them. */
function Notifications() {
  const { tenant } = useWorkspace();
  const count = useQuery({
    queryKey: ["classic", "notifications", tenant.id],
    staleTime: 60_000,
    retry: false,
    queryFn: async () => {
      try {
        const found = await fetchItems(tenant.id, { view: "mine", limit: 1 });
        return found.total;
      } catch {
        return null;
      }
    },
  });
  if (count.data === null) return null;
  const unread = count.data ?? 0;
  return (
    <Link className="cc-icon-button" to={NOTIFICATIONS_PATH} title="Notifications" aria-label={`Notifications, ${unread} open`}>
      <Bell size={20} aria-hidden />
      {unread ? <span className="cc-badge">{unread > 99 ? "99+" : unread}</span> : null}
    </Link>
  );
}

function UserMenu() {
  const { session, signOut } = useSession();
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const name = session?.user.full_name || session?.user.email || "";

  useEffect(() => {
    if (!open) return;
    const close = (event: MouseEvent) => {
      if (box.current && !box.current.contains(event.target as Node)) setOpen(false);
    };
    const escape = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", close);
    document.addEventListener("keydown", escape);
    return () => {
      document.removeEventListener("mousedown", close);
      document.removeEventListener("keydown", escape);
    };
  }, [open]);

  const logout = async () => {
    setOpen(false);
    try {
      await signOut();
      return;
    } catch {
      // This device stops showing the workspace even if the call failed.
    }
    void navigate("/login", { replace: true });
  };

  return (
    <div className="cc-user" ref={box}>
      <button
        type="button"
        className="cc-user-button"
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={() => setOpen((value) => !value)}
      >
        <span>{name}</span>
        <ChevronDown size={16} aria-hidden />
      </button>
      {open ? (
        <div className="cc-menu" role="menu">
          <Link role="menuitem" className="cc-menu-item" to={PROFILE_PATH} onClick={() => setOpen(false)}>
            <CircleUser size={18} aria-hidden />
            <span>My Profile</span>
          </Link>
          <Link role="menuitem" className="cc-menu-item" to={SUPPORT_PATH} onClick={() => setOpen(false)}>
            <CircleHelp size={18} aria-hidden />
            <span>Support Ticket</span>
          </Link>
          <button role="menuitem" type="button" className="cc-menu-item" onClick={() => void logout()}>
            <LogOut size={18} aria-hidden />
            <span>Logout</span>
          </button>
        </div>
      ) : null}
    </div>
  );
}

/** The classic top bar: the organization on the left; the look switch, notifications,
 *  chat and the person's menu on the right. */
export function Header() {
  return (
    <header className="cc-header">
      <div className="cc-header-left">
        <Tenant />
      </div>
      <div className="cc-header-right">
        <UiSwitch shell="classic" />
        <Notifications />
        <Link className="cc-icon-button" to={CHAT_PATH} title="Chat" aria-label="Chat">
          <MessageSquare size={20} aria-hidden />
        </Link>
        <UserMenu />
      </div>
    </header>
  );
}
