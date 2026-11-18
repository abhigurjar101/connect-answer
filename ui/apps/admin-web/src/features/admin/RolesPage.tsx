import { useEffect, useState } from "react";
import { Link } from "react-router";

import { messageOf } from "../../lib/api";
import {
  formatWhen,
  getRoles,
  listMembers,
  listTenants,
  type LabelledItem,
  type MemberRole,
  type Page,
  type RoleCatalog,
  type RoleInfo,
  type TenantSummary,
} from "./api";
import { EnterpriseDataGrid, type Column, type PageState } from "@connect/data-grid";
import { useStaff } from "../../app/staffAuth";

const memberColumns: Column<MemberRole>[] = [
  {
    key: "person",
    header: "Person",
    render: (item) => (
      <>
        <strong>{item.full_name || item.email}</strong>
        <br />
        <span className="ad-muted">{item.email}</span>
      </>
    ),
  },
  {
    key: "tenant",
    header: "Organization",
    render: (item) => (
      <>
        <Link to={`/admin/tenants/${item.tenant_id}`}>{item.tenant_name}</Link>
        <br />
        <span className="ad-muted">{item.tenant_code}</span>
      </>
    ),
  },
  { key: "role", header: "Role", render: (item) => item.role_label },
  { key: "joined", header: "Joined", render: (item) => formatWhen(item.joined_at) },
];

interface MatrixProps {
  caption: string;
  rowHeader: string;
  rows: LabelledItem[];
  roles: RoleInfo[];
}

/** What each role may do: one row per permission, one column per role. */
function Matrix({ caption, rowHeader, rows, roles }: MatrixProps) {
  return (
    <div className="dt ad-matrix">
      <div className="dt-scroll">
        <table>
          <caption className="visually-hidden">{caption}</caption>
          <thead>
            <tr>
              <th scope="col">{rowHeader}</th>
              {roles.map((role) => (
                <th key={role.key} scope="col" data-align="center">
                  {role.label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={row.key}>
                <th scope="row">{row.label}</th>
                {roles.map((role) =>
                  role.grants.includes(row.key) ? (
                    <td key={role.key} data-align="center" className="ad-yes">
                      <span aria-hidden="true">✓</span>
                      <span className="visually-hidden">Yes</span>
                    </td>
                  ) : (
                    <td key={role.key} data-align="center" className="ad-no">
                      <span aria-hidden="true">–</span>
                      <span className="visually-hidden">No</span>
                    </td>
                  ),
                )}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function RoleNotes({ roles }: { roles: RoleInfo[] }) {
  return (
    <dl className="ad-roles">
      {roles.map((role) => (
        <div key={role.key}>
          <dt>{role.label}</dt>
          <dd>{role.description}</dd>
        </div>
      ))}
    </dl>
  );
}

export function RolesPage() {
  const { call } = useStaff();
  const [catalog, setCatalog] = useState<RoleCatalog | null>(null);
  const [catalogError, setCatalogError] = useState("");
  const [role, setRole] = useState("");
  const [paging, setPaging] = useState<PageState>({ page: 0, pageSize: 25 });
  const [members, setMembers] = useState<Page<MemberRole> | null>(null);
  const [membersError, setMembersError] = useState("");
  // People live in each organization's own database (D30), so staff look at one at a time.
  const [organizations, setOrganizations] = useState<TenantSummary[]>([]);
  const [tenantId, setTenantId] = useState("");

  useEffect(() => {
    let current = true;
    getRoles(call)
      .then((found) => {
        if (current) setCatalog(found);
      })
      .catch((caught: unknown) => {
        if (current) setCatalogError(messageOf(caught));
      });
    return () => {
      current = false;
    };
  }, [call]);

  useEffect(() => {
    let current = true;
    listTenants(call, { limit: 100, offset: 0, status: "", query: "", sort: "name", direction: "asc" })
      .then((found) => {
        if (current) setOrganizations(found.items);
      })
      .catch((caught: unknown) => {
        if (current) setMembersError(messageOf(caught));
      });
    return () => {
      current = false;
    };
  }, [call]);

  useEffect(() => {
    let current = true;
    setMembersError("");
    if (!tenantId) {
      setMembers(null);
      return () => {
        current = false;
      };
    }
    listMembers(call, tenantId, role, { limit: paging.pageSize, offset: paging.page * paging.pageSize })
      .then((found) => {
        if (current) setMembers(found);
      })
      .catch((caught: unknown) => {
        if (current) setMembersError(messageOf(caught));
      });
    return () => {
      current = false;
    };
  }, [call, tenantId, role, paging]);

  return (
    <>
      <div className="ad-head">
        <div>
          <h1>Roles and permissions</h1>
          <p className="ad-sub">
            What each role can do, and who holds which role in each organization. Roles are fixed
            for now, so this page is read only.
          </p>
        </div>
      </div>

      {catalogError ? (
        <p className="ad-error" role="alert">
          {catalogError}
        </p>
      ) : null}
      {catalog === null && !catalogError ? (
        <p className="ad-sub" role="status">
          Loading roles...
        </p>
      ) : null}

      {catalog ? (
        <>
          <div className="ad-card">
            <div className="ad-card-head">
              <div>
                <h2>Staff roles</h2>
                <p className="ad-muted">
                  For Connect Answer staff. An administrator assigns these in Microsoft Entra, so
                  the list of staff lives there.
                </p>
              </div>
            </div>
            <Matrix
              caption="What each staff role can do"
              rowHeader="Staff can"
              rows={catalog.staff_permissions}
              roles={catalog.staff_roles}
            />
            <RoleNotes roles={catalog.staff_roles} />
          </div>

          <div className="ad-card">
            <div className="ad-card-head">
              <div>
                <h2>Organization roles</h2>
                <p className="ad-muted">
                  For a customer organization and its own people. Its administrators assign these
                  on their Users page.
                </p>
              </div>
            </div>
            <Matrix
              caption="What each organization role can do"
              rowHeader="In their organization, a person can"
              rows={catalog.tenant_capabilities}
              roles={catalog.tenant_roles}
            />
            <RoleNotes roles={catalog.tenant_roles} />
          </div>
        </>
      ) : null}

      <div className="ad-card">
        <div className="ad-card-head">
          <h2>Who holds which role</h2>
          <div>
            <label className="visually-hidden" htmlFor="member-organization">
              Organization
            </label>
            <select
              id="member-organization"
              value={tenantId}
              onChange={(event) => {
                setTenantId(event.target.value);
                setPaging((existing) => ({ ...existing, page: 0 }));
              }}
            >
              <option value="">Choose an organization</option>
              {organizations.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.name} ({item.code})
                </option>
              ))}
            </select>

            <label className="visually-hidden" htmlFor="member-role">
              Role
            </label>
            <select
              id="member-role"
              value={role}
              onChange={(event) => {
                setRole(event.target.value);
                setPaging((existing) => ({ ...existing, page: 0 }));
              }}
            >
              <option value="">All roles</option>
              {(catalog?.tenant_roles ?? []).map((item) => (
                <option key={item.key} value={item.key}>
                  {item.label}
                </option>
              ))}
            </select>
          </div>
        </div>
        <EnterpriseDataGrid
          caption="Who holds which role"
          columns={memberColumns}
          rows={members ? members.items : null}
          rowKey={(item) => `${item.tenant_id}:${item.user_id}`}
          total={members?.total ?? 0}
          paging={paging}
          onPaging={setPaging}
          error={membersError}
          empty={tenantId ? "Nobody holds a role here yet." : "Choose an organization to see its people."}
        />
      </div>
    </>
  );
}
