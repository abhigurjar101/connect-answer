import type { Tenant } from "@connect/shared-types";
import { ApiClient, ApiError } from "@connect/api-client";
import { devHeaders } from "@connect/authentication";
import { Button, TextField } from "@connect/shared-ui";
import { useEffect, useState, type FormEvent } from "react";

import { useAuth } from "../../app/providers";

const apiBase = import.meta.env.VITE_API_BASE_URL ?? "http://localhost:8000";

export function TenantsPage({ mode }: { mode: "staff" | "client" }) {
  const { principal } = useAuth();
  const [tenants, setTenants] = useState<Tenant[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [slug, setSlug] = useState("");
  const [healthcareEnabled, setHealthcareEnabled] = useState(false);
  const [saving, setSaving] = useState(false);

  async function load(): Promise<void> {
    const client = new ApiClient(apiBase, () => devHeaders(principal));
    try {
      const page = await client.listTenants();
      setTenants(page.items);
      setError(null);
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : "The tenant list is unavailable.");
    }
  }

  useEffect(() => {
    void load();
  }, [principal]);

  async function onCreate(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    setSaving(true);
    const client = new ApiClient(apiBase, () => devHeaders(principal));
    try {
      await client.createTenant({
        name,
        slug,
        healthcare_enabled: healthcareEnabled,
      });
      setName("");
      setSlug("");
      setHealthcareEnabled(false);
      await load();
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : "The tenant could not be created.");
    } finally {
      setSaving(false);
    }
  }

  return (
    <section className="panel">
      <h1>Tenants</h1>
      <p className="lede">
        {mode === "staff"
          ? "Create a tenant and choose whether healthcare duties are on."
          : "Tenants you belong to. Local client sign-in uses the example tenant until you replace it."}
      </p>
      {error ? <p className="error">{error}</p> : null}
      {mode === "staff" && principal.kind === "staff" ? (
        <form className="create-tenant" onSubmit={(event) => void onCreate(event)}>
          <TextField
            id="tenant-name"
            label="Name"
            value={name}
            onChange={(event) => setName(event.target.value)}
            required
          />
          <TextField
            id="tenant-slug"
            label="Slug"
            value={slug}
            onChange={(event) => setSlug(event.target.value)}
            required
          />
          <label className="check">
            <input
              type="checkbox"
              checked={healthcareEnabled}
              onChange={(event) => setHealthcareEnabled(event.target.checked)}
            />
            Healthcare industry on
          </label>
          <Button type="submit" disabled={saving}>
            {saving ? "Saving" : "Create tenant"}
          </Button>
        </form>
      ) : null}
      <ul className="tenant-list">
        {tenants.length === 0 ? <li>No tenants yet.</li> : null}
        {tenants.map((tenant) => (
          <li key={tenant.id}>
            <strong>{tenant.name}</strong>
            <span>{tenant.slug}</span>
            <span>{tenant.healthcare_enabled ? "Healthcare on" : "Healthcare off"}</span>
          </li>
        ))}
      </ul>
    </section>
  );
}
