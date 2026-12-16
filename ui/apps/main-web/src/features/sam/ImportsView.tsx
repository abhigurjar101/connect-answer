import { useCallback, useEffect, useState } from "react";

import { useToast } from "@connect/ui-web";

import { messageOf } from "../../lib/api";
import { useWorkspace } from "../../app/WorkspaceContext";
import { ImportHistoryPanel } from "../importing/ImportHistoryPanel";
import { UniversalImportWizard } from "../importing/UniversalImportWizard";
import { fileContent } from "./api";
import {
  applyImport,
  fetchBlockedDomains,
  fetchImport,
  fetchImports,
  fetchOrgs,
  previewImport,
  setDomainDoNotContact,
  setOrgDoNotContact,
  type DiffItem,
  type ImportBatch,
  type Org,
} from "./importsApi";
import { Loading, Notice, Problem, when } from "./parts";

const columnLabel: Record<string, string> = {
  "": "Leave out",
  email: "Email",
  first_name: "First name",
  last_name: "Last name",
  full_name: "Full name",
  company: "Organization",
  title: "Job title",
  phone: "Phone",
  website: "Website",
  city: "City",
  industry: "Industry",
  notes: "Notes",
  how_sure: "How sure the address is",
  file_status: "Ready or not",
  audience: "Group",
  backup: "Backup contact",
};

const groupHelp: Record<string, string> = {
  new: "People Sam does not have yet.",
  changed: "Details that differ. An empty cell never erases anything.",
  now_eligible: "People a campaign held, whose reason this file now answers.",
  conflict: "The same person with a different job title or organization, or a new address.",
  stopped: "Unsubscribed, bounced, replying or marked do not contact. They stay as they are.",
  missing: "In the last file from this source but not in this one. Nobody is deleted or stopped.",
};

function plural(count: number, one: string, many: string): string {
  return `${count} ${count === 1 ? one : many}`;
}

/** One batch's comparison, with a checkbox per group and per row. */
function BatchDiff({
  batch,
  fields,
  busy,
  onApply,
  onRemap,
}: {
  batch: ImportBatch;
  fields: string[];
  busy: boolean;
  onApply: (groups: string[], keys: string[]) => void;
  onRemap?: (mapping: string[]) => void;
}) {
  const [groups, setGroups] = useState<Set<string>>(new Set());
  const [keys, setKeys] = useState<Set<string>>(new Set());
  const [mapping, setMapping] = useState<string[]>(batch.mapping);
  const open = batch.state === "preview";

  const toggleGroup = (kind: string) =>
    setGroups((current) => {
      const next = new Set(current);
      if (next.has(kind)) next.delete(kind);
      else next.add(kind);
      return next;
    });
  const toggleKey = (key: string) =>
    setKeys((current) => {
      const next = new Set(current);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  const chosen = (item: DiffItem) => groups.has(item.kind) || keys.has(item.key);
  const count = batch.items.filter((item) => item.can_apply && !item.applied && chosen(item)).length;

  return (
    <div className="sam-imports-diff">
      {batch.structure_note ? <Notice>{batch.structure_note}</Notice> : null}
      {batch.profile_used && !batch.structure_note ? (
        <p className="ws-muted">Read with the saved columns for “{batch.source_name}”.</p>
      ) : null}
      {open && onRemap && batch.headers.length ? (
        <details className="sam-imports-columns">
          <summary>What each column holds</summary>
          <div className="sam-imports-mapping">
            {batch.headers.map((header, index) => (
              <label key={`${header}-${index}`}>
                <span>{header}</span>
                <select
                  value={mapping[index] ?? ""}
                  onChange={(event) =>
                    setMapping((current) => current.map((value, at) => (at === index ? event.target.value : value)))
                  }
                >
                  {["", ...fields].map((name) => (
                    <option key={name} value={name}>
                      {columnLabel[name] ?? name}
                    </option>
                  ))}
                </select>
              </label>
            ))}
          </div>
          <button type="button" className="button button-secondary" disabled={busy} onClick={() => onRemap(mapping)}>
            Compare again with these columns
          </button>
        </details>
      ) : null}
      {batch.groups
        .filter((group) => group.count > 0 && group.kind !== "unchanged")
        .map((group) => {
          const items = batch.items.filter((item) => item.kind === group.kind);
          return (
            <section key={group.kind} className="sam-imports-group" aria-label={group.name}>
              <div className="sam-row-head">
                <h4>
                  {group.name} <span className="ws-chip" data-tone="quiet">{group.count}</span>
                </h4>
                {open && group.can_apply ? (
                  <label className="sam-imports-all">
                    <input type="checkbox" checked={groups.has(group.kind)} onChange={() => toggleGroup(group.kind)} />
                    Apply all {group.count}
                  </label>
                ) : null}
              </div>
              <p className="ws-muted">{groupHelp[group.kind]}</p>
              <table className="ws-table">
                <thead>
                  <tr>
                    {open && group.can_apply ? (
                      <th scope="col" className="sam-check">
                        <span className="visually-hidden">Apply</span>
                      </th>
                    ) : null}
                    <th scope="col">Person</th>
                    <th scope="col">Organization</th>
                    <th scope="col">What the file says</th>
                  </tr>
                </thead>
                <tbody>
                  {items.map((item) => (
                    <tr key={item.key}>
                      {open && group.can_apply ? (
                        <td className="sam-check">
                          {item.can_apply ? (
                            <input
                              type="checkbox"
                              aria-label={`Apply ${item.email}`}
                              checked={chosen(item)}
                              disabled={groups.has(item.kind)}
                              onChange={() => toggleKey(item.key)}
                            />
                          ) : null}
                        </td>
                      ) : null}
                      <td>
                        <strong>{item.name}</strong>
                        {item.moved ? (
                          <span className="ws-chip" data-tone="accent" title={item.moved}>
                            May have moved
                          </span>
                        ) : null}
                        {item.applied ? (
                          <span className="ws-chip" data-tone="good">
                            Applied
                          </span>
                        ) : null}
                        <p className="ws-muted">{item.email}</p>
                      </td>
                      <td>{item.org || <span className="ws-muted">Not known</span>}</td>
                      <td>
                        {item.changes.length ? (
                          <ul className="sam-imports-changes">
                            {item.changes.map((change) => (
                              <li key={change.field}>
                                {change.label}: {change.before ? <s>{change.before}</s> : <span className="ws-muted">empty</span>}{" "}
                                → {change.after || <span className="ws-muted">empty</span>}
                              </li>
                            ))}
                          </ul>
                        ) : null}
                        <p className={item.can_apply ? "ws-muted" : undefined}>{item.reason}</p>
                        {item.moved ? <p className="ws-muted">{item.moved}</p> : null}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </section>
          );
        })}
      {open ? (
        <div className="ws-actions">
          <button
            type="button"
            className="button"
            disabled={busy || count === 0}
            onClick={() => onApply([...groups], [...keys])}
          >
            Apply {plural(count, "chosen row", "chosen rows")}
          </button>
          <span className="ws-muted">Nothing changes until you apply. Running sequences are never restarted.</span>
        </div>
      ) : batch.applied_at ? (
        <p className="ws-muted">Applied {when(batch.applied_at)}.</p>
      ) : null}
    </div>
  );
}

/** Organizations and email domains that Sam must not write to. */
function DoNotContact() {
  const { tenant } = useWorkspace();
  const toast = useToast();
  const [orgs, setOrgs] = useState<Org[] | null>(null);
  const [domains, setDomains] = useState<string[]>([]);
  const [query, setQuery] = useState("");
  const [domain, setDomain] = useState("");
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    const [found, blocked] = await Promise.all([fetchOrgs(tenant.id, query), fetchBlockedDomains(tenant.id)]);
    setOrgs(found.items);
    setDomains(blocked);
  }, [tenant.id, query]);
  useEffect(() => {
    load().catch((caught: unknown) => setError(messageOf(caught)));
  }, [load]);

  const run = async (action: () => Promise<unknown>, done: string) => {
    try {
      await action();
      toast.success(done);
      await load();
    } catch (caught) {
      toast.error(messageOf(caught));
    }
  };

  return (
    <section className="ad-card ad-card-pad sam-card" aria-labelledby="orgs-title">
      <h3 id="orgs-title">Organizations</h3>
      <p className="ws-muted">
        Everyone Sam has, by where they work. Stop an organization or an email domain and Sam writes to nobody there.
      </p>
      <Problem text={error} />
      <form
        className="sam-imports-domain"
        onSubmit={(event) => {
          event.preventDefault();
          if (!domain.trim()) return;
          void run(async () => {
            await setDomainDoNotContact(tenant.id, domain, true);
            setDomain("");
          }, `Sam will not write to anyone at ${domain.trim()}.`);
        }}
      >
        <label>
          <span>Stop a whole email domain</span>
          <input value={domain} placeholder="example.org" onChange={(event) => setDomain(event.target.value)} />
        </label>
        <button type="submit" className="button button-secondary">
          Stop this domain
        </button>
      </form>
      {domains.length ? (
        <ul className="ws-list" aria-label="Stopped domains">
          {domains.map((item) => (
            <li key={item}>
              Everyone at {item} is marked do not contact.{" "}
              <button
                type="button"
                className="ws-link"
                onClick={() => void run(() => setDomainDoNotContact(tenant.id, item, false), `Sam can write to ${item} again.`)}
              >
                Allow<span className="visually-hidden"> {item}</span>
              </button>
            </li>
          ))}
        </ul>
      ) : null}
      <label className="sam-imports-search">
        <span className="visually-hidden">Find an organization</span>
        <input value={query} placeholder="Find an organization" onChange={(event) => setQuery(event.target.value)} />
      </label>
      {!orgs ? null : orgs.length === 0 ? (
        <p className="ws-muted">No organizations yet. They appear as people are added.</p>
      ) : (
        <table className="ws-table">
          <thead>
            <tr>
              <th scope="col">Organization</th>
              <th scope="col">People</th>
              <th scope="col">
                <span className="visually-hidden">Stop or allow</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {orgs.map((org) => (
              <tr key={org.id}>
                <td>
                  <strong>{org.name}</strong>
                  {org.domain && org.domain !== org.name ? <p className="ws-muted">{org.domain}</p> : null}
                  {org.do_not_contact ? (
                    <span className="ws-chip" data-tone="quiet">
                      Do not contact
                    </span>
                  ) : null}
                </td>
                <td>{org.people}</td>
                <td>
                  <button
                    type="button"
                    className="ws-link"
                    onClick={() =>
                      void run(
                        () => setOrgDoNotContact(tenant.id, org.id, !org.do_not_contact),
                        org.do_not_contact ? `Sam can write to ${org.name} again.` : `Sam will not write to anyone at ${org.name}.`,
                      )
                    }
                  >
                    {org.do_not_contact ? "Allow" : "Stop"}
                    <span className="visually-hidden"> {org.name}</span>
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}

/** Every upload as a batch; a new file compared with Sam's list before anything changes.
 *  `campaigns` lets new people join a campaign that is not running. */
export function ImportsView({
  campaigns = [],
  onBack,
  onChanged,
}: {
  campaigns?: { id: string; name: string }[];
  onBack?: () => void;
  onChanged?: () => void;
}) {
  const { tenant } = useWorkspace();
  const toast = useToast();
  const [batches, setBatches] = useState<ImportBatch[] | null>(null);
  const [fields, setFields] = useState<string[]>([]);
  const [error, setError] = useState("");
  const [open, setOpen] = useState<ImportBatch | null>(null);
  const [file, setFile] = useState<{ filename: string; content: string } | null>(null);
  const [source, setSource] = useState("");
  const [campaignId, setCampaignId] = useState("");
  const [busy, setBusy] = useState(false);
  const [showWizard, setShowWizard] = useState(false);
  const [wizardJobId, setWizardJobId] = useState<string | null>(null);
  const [historyKey, setHistoryKey] = useState(0);

  const load = useCallback(async () => {
    const found = await fetchImports(tenant.id);
    setBatches(found.items);
    setFields(found.fields);
  }, [tenant.id]);
  const retry = useCallback(() => {
    setError("");
    load().catch((caught: unknown) => setError(messageOf(caught)));
  }, [load]);
  useEffect(() => {
    load().catch((caught: unknown) => setError(messageOf(caught)));
  }, [load]);

  const compare = async (mapping: string[] | null) => {
    if (!file) return;
    setBusy(true);
    try {
      const batch = await previewImport(tenant.id, {
        ...file,
        source_name: source,
        mapping,
        campaign_id: campaignId || null,
      });
      setOpen(batch);
      await load();
    } catch (caught) {
      toast.error(`The file was not compared. ${messageOf(caught)}`);
    } finally {
      setBusy(false);
    }
  };

  const apply = async (groups: string[], keys: string[]) => {
    if (!open) return;
    setBusy(true);
    try {
      const done = await applyImport(tenant.id, open.id, groups, keys);
      const applied = Object.entries(done.counts)
        .filter(([name]) => name.startsWith("applied_"))
        .reduce((sum, [, value]) => sum + value, 0);
      toast.success(`Applied ${plural(applied, "row", "rows")}. Nothing was sent.`);
      setOpen(done);
      setFile(null);
      await load();
      onChanged?.();
    } catch (caught) {
      toast.error(`Nothing was applied. ${messageOf(caught)}`);
    } finally {
      setBusy(false);
    }
  };

  const show = async (batchId: string) => {
    try {
      setOpen(await fetchImport(tenant.id, batchId));
    } catch (caught) {
      toast.error(messageOf(caught));
    }
  };

  return (
    <div className="sam-review">
      <div className="sam-row-head">
        <h2>Imports</h2>
        <div className="ws-actions">
          <button
            type="button"
            className="button"
            onClick={() => {
              setWizardJobId(null);
              setShowWizard((openNow) => !openNow);
            }}
          >
            {showWizard ? "Hide universal import" : "New universal import"}
          </button>
          {onBack ? (
            <button type="button" className="ws-link" onClick={onBack}>
              Back
            </button>
          ) : null}
        </div>
      </div>

      {showWizard ? (
        <UniversalImportWizard
          initialJobId={wizardJobId}
          onClose={() => setShowWizard(false)}
          onCompleted={() => {
            setHistoryKey((k) => k + 1);
            onChanged?.();
          }}
        />
      ) : null}

      <section className="ad-card ad-card-pad sam-card" aria-labelledby="imports-new-title">
        <h3 id="imports-new-title">Compare a new or revised file</h3>
        <p className="ws-muted">
          Sam shows who is new, what changed, who is now ready and what needs your decision. Nothing changes until you
          apply, and nobody gets a first email twice.
        </p>
        <div className="sam-imports-form">
          <label>
            <span>File</span>
            <input
              type="file"
              accept=".csv,.tsv,.txt,.xlsx,.xls,.xlsm,.json,.vcf"
              onChange={(event) => {
                const chosen = event.target.files?.[0];
                if (!chosen) return;
                void fileContent(chosen).then((content) => setFile({ filename: chosen.name, content }));
              }}
            />
          </label>
          <label>
            <span>Where is it from?</span>
            <input
              value={source}
              maxLength={120}
              placeholder="e.g. Weekly list from our data supplier"
              onChange={(event) => setSource(event.target.value)}
            />
          </label>
          {campaigns.length ? (
            <label>
              <span>New people join</span>
              <select value={campaignId} onChange={(event) => setCampaignId(event.target.value)}>
                <option value="">No campaign</option>
                {campaigns.map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.name}
                  </option>
                ))}
              </select>
            </label>
          ) : null}
        </div>
        <button type="button" className="button" disabled={!file || busy} onClick={() => void compare(null)}>
          Compare with my list
        </button>
      </section>

      {open ? (
        <section className="ad-card ad-card-pad sam-card" aria-labelledby="imports-open-title">
          <div className="sam-row-head">
            <h3 id="imports-open-title">
              {open.filename || "Import"} <span className="ws-muted">{when(open.created_at)}</span>
            </h3>
            <button type="button" className="ws-link" onClick={() => setOpen(null)}>
              Close
            </button>
          </div>
          {open.origin === "imports" ? (
            <BatchDiff
              key={open.id}
              batch={open}
              fields={fields}
              busy={busy}
              onApply={(groups, keys) => void apply(groups, keys)}
              onRemap={file && open.state === "preview" ? (mapping) => void compare(mapping) : undefined}
            />
          ) : (
            <p className="ws-muted">
              Added from the {open.origin_name}: {plural(open.counts.added ?? 0, "new person", "new people")}.
            </p>
          )}
        </section>
      ) : null}

      <section className="ad-card ad-card-pad sam-card" aria-labelledby="imports-list-title">
        <h3 id="imports-list-title">Every upload</h3>
        {!batches ? (
          <Loading what="Imports" error={error} onRetry={retry} />
        ) : batches.length === 0 ? (
          <p className="ws-muted">No uploads yet.</p>
        ) : (
          <table className="ws-table">
            <thead>
              <tr>
                <th scope="col">When</th>
                <th scope="col">File</th>
                <th scope="col">From</th>
                <th scope="col">State</th>
                <th scope="col">
                  <span className="visually-hidden">Open</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {batches.map((batch) => (
                <tr key={batch.id}>
                  <td>{when(batch.created_at)}</td>
                  <td>
                    {batch.filename || "Pasted text"}
                    {batch.source_name ? <p className="ws-muted">{batch.source_name}</p> : null}
                  </td>
                  <td>{batch.origin_name}</td>
                  <td>
                    <span className="ws-chip" data-tone={batch.state === "applied" ? "good" : "accent"}>
                      {batch.state === "applied" ? "Applied" : "Waiting for you"}
                    </span>
                  </td>
                  <td>
                    <button type="button" className="button button-secondary" onClick={() => void show(batch.id)}>
                      Open<span className="visually-hidden">: {batch.filename}</span>
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>

      <ImportHistoryPanel
        key={historyKey}
        onOpenJob={(id) => {
          setWizardJobId(id);
          setShowWizard(true);
        }}
        onChanged={onChanged}
      />

      <DoNotContact />
    </div>
  );
}
