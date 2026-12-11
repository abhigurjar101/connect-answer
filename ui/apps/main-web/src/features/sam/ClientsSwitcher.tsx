import { useEffect, useState } from "react";
import { Link } from "react-router";

import {
  addOrganizationUrl,
  fetchHeldOrganizations,
  switchOrganization,
  type HeldOrganization,
} from "./scaleApi";

const ADD = "__add__";

/** The Clients switcher, for people who work for several organizations (an agency). It
 *  lists the organizations this browser is signed in to; another one needs its own sign-in.
 *  Shown only once there is more than one. */
export function ClientsSwitcher() {
  const [items, setItems] = useState<HeldOrganization[]>([]);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let current = true;
    fetchHeldOrganizations()
      .then((found) => {
        if (current) setItems(found.items);
      })
      .catch(() => undefined);
    return () => {
      current = false;
    };
  }, []);

  if (items.length < 2) return null;
  const active = items.find((item) => item.active)?.code ?? "";

  const choose = async (code: string) => {
    if (code === ADD) {
      window.location.assign(addOrganizationUrl("/app/agency"));
      return;
    }
    if (code === active) return;
    setBusy(true);
    try {
      await switchOrganization(code);
      // Everything on the page belonged to the other organization: start fresh.
      window.location.assign("/app");
    } catch {
      setBusy(false);
    }
  };

  return (
    <div className="sam-clients">
      <label htmlFor="clients-switcher" className="visually-hidden">
        Clients
      </label>
      <select
        id="clients-switcher"
        aria-label="Clients"
        value={active}
        disabled={busy}
        onChange={(event) => void choose(event.target.value)}
      >
        {items.map((item) => (
          <option key={item.code} value={item.code}>
            {item.name}
          </option>
        ))}
        <option value={ADD}>Sign in to another client...</option>
      </select>
      <Link to="/app/agency">Agency overview</Link>
    </div>
  );
}
