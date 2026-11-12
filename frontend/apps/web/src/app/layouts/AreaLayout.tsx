import { NavLink, Outlet } from "react-router-dom";

import { useAuth, useDevPrincipals } from "../providers";

export function AreaLayout({ area }: { area: "client" | "staff" }) {
  const { principal, setPrincipal } = useAuth();
  const presets = useDevPrincipals();
  const title = area === "staff" ? "Staff" : "Client workspace";
  return (
    <div className="shell">
      <a className="skip" href="#content">
        Skip to content
      </a>
      <header className="topbar">
        <NavLink to="/" className="brand">
          Connect Answer
        </NavLink>
        <nav className="nav" aria-label="Areas">
          <NavLink to="/app" className={({ isActive }) => (isActive ? "active" : undefined)}>
            Client workspace
          </NavLink>
          <NavLink to="/admin" className={({ isActive }) => (isActive ? "active" : undefined)}>
            Staff
          </NavLink>
        </nav>
        <label className="principal">
          Local sign-in
          <select
            value={principal.kind}
            onChange={(event) => {
              setPrincipal(event.target.value === "staff" ? presets.staff : presets.client);
            }}
          >
            <option value="staff">Staff</option>
            <option value="client">Client</option>
          </select>
        </label>
      </header>
      <main id="content" className="content">
        <p className="eyebrow">{title}</p>
        <Outlet />
      </main>
    </div>
  );
}
