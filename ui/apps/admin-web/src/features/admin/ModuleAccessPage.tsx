import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router";

import { messageOf } from "../../lib/api";
import {
  listModuleAccess,
  setTenantModule,
  statusLabels,
  statusTones,
  type ModuleAccess,
  type ModuleInfo,
  type TenantModules,
} from "./api";
import { EnterpriseDataGrid, type Column, type PageState, type SortState } from "@connect/data-grid";
import { ReasonDialog } from "./ReasonDialog";
import { useStaff } from "../../app/staffAuth";

interface Change {
  row: TenantModules;
  module: ModuleInfo;
  enabled: boolean;
}

export function ModuleAccessPage() {
  const { call, can } = useStaff();
  const [query, setQuery] = useState("");
  const [applied, setApplied] = useState("");
  const [paging, setPaging] = useState<PageState>({ page: 0, pageSize: 25 });
  const [sort, setSort] = useState<SortState>({ key: "name", direction: "asc" });
  const [data, setData] = useState<ModuleAccess | null>(null);
  const [error, setError] = useState("");
  const [change, setChange] = useState<Change | null>(null);
  const [changeError, setChangeError] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const mayChange = can("modules.manage");

  useEffect(() => {
    let current = true;
    setError("");
    listModuleAccess(call, {
      status: "",
      query: applied,
      limit: paging.pageSize,
      offset: paging.page * paging.pageSize,
      sort: sort.key,
      direction: sort.direction,
    })
      .then((found) => {
        if (current) setData(found);
      })
      .catch((caught: unknown) => {
        if (current) setError(messageOf(caught));
      });
    return () => {
      current = false;
    };
  }, [call, applied, paging, sort]);

  const firstPage = () => setPaging((existing) => ({ ...existing, page: 0 }));

  const confirm = async (reason: string) => {
    if (!change) return;
    setBusy(true);
    setChangeError("");
    setNotice("");
    try {
      const updated = await setTenantModule(
        call,
        change.row.tenant.id,
        change.module.key,
        change.enabled,
        reason,
      );
      setData((existing) =>
        existing
          ? {
              ...existing,
              items: existing.items.map((item) =>
                item.tenant.id === updated.tenant.id ? updated : item,
              ),
            }
          : existing,
      );
      setNotice(
        `${change.module.name} is now ${change.enabled ? "on" : "off"} for ${change.row.tenant.name}. Recorded in the audit log.`,
      );
      setChange(null);
    } catch (caught) {
      setChangeError(messageOf(caught));
    } finally {
      setBusy(false);
    }
  };

  const modules = data?.modules;
  const columns = useMemo<Column<TenantModules>[]>(
    () => [
      {
        key: "name",
        header: "Organization",
        sortKey: "name",
        render: (row) => (
          <>
            <strong>
              <Link to={`/admin/tenants/${row.tenant.id}`}>{row.tenant.name}</Link>
            </strong>
            <br />
            <span className="ad-muted">{row.tenant.code}</span>
          </>
        ),
      },
      {
        key: "status",
        header: "Status",
        sortKey: "lifecycle_status",
        render: (row) => (
          <span className="ad-chip" data-tone={statusTones[row.tenant.lifecycle_status]}>
            {statusLabels[row.tenant.lifecycle_status] ?? row.tenant.lifecycle_status}
          </span>
        ),
      },
      ...(modules ?? []).map(
        (module): Column<TenantModules> => ({
          key: module.key,
          header: module.name,
          render: (row) => {
            const on = row.enabled.includes(module.key);
            return (
              <label className="ad-check" title={module.description}>
                <input
                  type="checkbox"
                  checked={on}
                  disabled={!mayChange || row.tenant.lifecycle_status === "archived"}
                  aria-label={`${module.name} for ${row.tenant.name}`}
                  onChange={() => {
                    setChangeError("");
                    setNotice("");
                    setChange({ row, module, enabled: !on });
                  }}
                />
              </label>
            );
          },
        }),
      ),
    ],
    [modules, mayChange],
  );

  return (
    <>
      <div className="ad-head">
        <div>
          <h1>Module access</h1>
          <p className="ad-sub">
            Choose which parts of Connect Answer each organization can use. A new organization
            starts with none. Every change asks for a reason and is recorded.
          </p>
        </div>
      </div>

      <p className="ad-notice" role="status">
        {notice}
      </p>

      <div className="ad-card">
        <div className="ad-toolbar">
          <form
            role="search"
            onSubmit={(event) => {
              event.preventDefault();
              setApplied(query);
              firstPage();
            }}
          >
            <label className="visually-hidden" htmlFor="module-search">
              Search by name or code
            </label>
            <input
              id="module-search"
              type="search"
              placeholder="Search by name or code"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
            />
            <button type="submit" className="ad-button ad-button-quiet">
              Search
            </button>
          </form>
        </div>
        {mayChange ? null : (
          <p className="ad-muted ad-toolbar-note">Your role can see module access but not change it.</p>
        )}
        <EnterpriseDataGrid
          caption="Module access"
          columns={columns}
          rows={data ? data.items : null}
          rowKey={(row) => row.tenant.id}
          total={data?.total ?? 0}
          paging={paging}
          onPaging={setPaging}
          sort={sort}
          onSort={(next) => {
            setSort(next);
            firstPage();
          }}
          error={error}
          empty="No organizations match."
        />
      </div>

      <ReasonDialog
        title={
          change
            ? `Turn ${change.enabled ? "on" : "off"} ${change.module.name} for ${change.row.tenant.name}?`
            : null
        }
        note={
          change?.enabled
            ? `${change.module.description} Their people get access as soon as you confirm.`
            : "Their people lose access to this module as soon as you confirm. Their data is kept."
        }
        confirmLabel={change?.enabled ? "Turn on" : "Turn off"}
        busy={busy}
        error={changeError}
        onCancel={() => setChange(null)}
        onConfirm={(reason) => void confirm(reason)}
      />
    </>
  );
}
