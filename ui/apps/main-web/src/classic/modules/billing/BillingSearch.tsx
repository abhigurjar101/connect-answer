import { useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { useNavigate, useSearchParams } from "react-router";

import { CLAIM_STATUS, fetchClaims, LEVEL, type Claim } from "../../../features/billing/api";
import { fetchContacts } from "../../../features/contacts/api";
import { messageOf } from "../../../lib/api";
import { DataGrid, useClassicAccess, useClassicHeader, useGridQuery } from "../../components";
import { ClaimSearchBox } from "./BillingDashboard";
import { claimColumns, useClaimLookups } from "./columns";
import { BASE, BulkActionDialog, useChosen, useTenantId } from "./shared";

/**
 * The old "Search Patient Claim" page: every claim (or the claims of the patients whose
 * name matches the words typed in the title bar), with "Bulk Action" for the chosen ones.
 */
export function BillingSearch() {
  const tenantId = useTenantId();
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const words = params.get("q") ?? "";
  const { query, onQueryChange } = useGridQuery();
  const access = useClassicAccess();
  const chosen = useChosen();
  const [bulk, setBulk] = useState(false);
  const header = useMemo(() => ({ actions: <ClaimSearchBox /> }), []);
  useClassicHeader(header);

  const statusWanted = Object.entries(CLAIM_STATUS).find(([, label]) => label === query.filters.status)?.[0];
  const levelWanted = Object.entries(LEVEL).find(([, label]) => label === query.filters.level)?.[0];

  const found = useQuery({
    queryKey: ["classic", "billing", "search", tenantId, words, words ? null : query, statusWanted],
    retry: false,
    queryFn: async (): Promise<{ rows: Claim[]; total: number }> => {
      if (!words) return fetchClaims(tenantId, { status: statusWanted, offset: query.offset, limit: query.limit });
      const people = await fetchContacts(tenantId, { q: words, limit: 20 });
      const lists = await Promise.all(people.rows.map((contact) => fetchClaims(tenantId, { contact_id: contact.id, limit: 100 })));
      const rows = lists.flatMap((list) => list.rows);
      return { rows, total: rows.length };
    },
  });
  const rows = (found.data?.rows ?? []).filter((row) => !levelWanted || row.level === levelWanted);
  const columns = claimColumns(useClaimLookups(rows), chosen);

  return (
    <div>
      {words ? (
        <p>
          Claims of patients matching <strong>{words}</strong>.{" "}
          <button type="button" className="cc-btn cc-btn-stroked" onClick={() => void navigate(`${BASE}/billing-search`)}>
            Clear
          </button>
        </p>
      ) : null}
      {words ? (
        <DataGrid
          label="Search Patient Claim"
          columns={columns}
          rows={rows}
          loading={found.isPending}
          error={found.error ? messageOf(found.error) : undefined}
          rowKey={(row) => row.id}
          onRowClick={(row) => void navigate(`${BASE}/claims/${row.id}`)}
          storageKey="billing-search"
          exportName="billing-search"
        />
      ) : (
        <DataGrid
          label="Search Patient Claim"
          columns={columns}
          rows={rows}
          total={found.data?.total}
          query={query}
          onQueryChange={onQueryChange}
          loading={found.isPending}
          error={found.error ? messageOf(found.error) : undefined}
          rowKey={(row) => row.id}
          onRowClick={(row) => void navigate(`${BASE}/claims/${row.id}`)}
          storageKey="billing-search"
          exportName="billing-search"
        />
      )}
      {access.canWrite("billing.claims.change") && chosen.ids.length > 0 ? (
        <div className="cb-footer">
          <button type="button" className="cc-btn cc-btn-accent" onClick={() => setBulk(true)}>
            Bulk Action
          </button>
        </div>
      ) : null}
      {bulk ? (
        <BulkActionDialog
          claimIds={chosen.ids}
          onClose={() => setBulk(false)}
          onDone={() => {
            setBulk(false);
            chosen.clear();
            void found.refetch();
          }}
        />
      ) : null}
    </div>
  );
}
