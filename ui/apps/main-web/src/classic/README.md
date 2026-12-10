# Classic look

The earlier product's screens, rebuilt module by module in React on the new backend. A
person switches between the two looks with **New look** in the header of either shell.

- New look **on**: the current screens under `/app` (Azure DevOps style).
- New look **off**: the classic screens under `/classic`, which follow the old product's
  menu, labels, field order, grid columns, colours and spacing. The Azure DevOps rule does
  not apply here.

Rules for everything in this folder:

- Write it fresh. Never paste the old Angular templates, SCSS, images or fonts. Colours and
  layout are re-created in `theme/classic.css`; the font is Mulish (Google Fonts).
- Data only from the new API: the generated client (`@connect/api-contracts`) or the
  existing `src/features/*/api.ts` helpers. Never the old backend.
- A field the old screen had and the new API lacks: show it disabled with **Coming soon**
  (`soon` on any field, or `<ComingSoon />`), and list it in your report.
- Classic code lives only under `src/classic/`. It may import `ui/packages/*` and
  `src/features/*/api.ts`. New-UI features never import from `src/classic/`.
- Hide what the person may not do (`useClassicAccess`, below); the API checks every call
  anyway, and a refusal shows the `lib/access.ts` words.

## The switch

| Piece | Where |
| --- | --- |
| Preference API | `GET /api/v1/me/preferences`, `PUT /api/v1/me/preferences` (`{"ui": "new" \| "classic" \| null}`), `PUT /api/v1/me/preferences/organization` (owner or admin, the organization's default). Identity module, tenant migration `t_0077`. |
| What applies | the person's choice, else the organization's default, else `new`. |
| Client | `src/app/uiMode/preference.ts` (server, with a copy in `localStorage`; offline the copy is used and a choice made offline is sent at the next load), `useUiMode.ts`, `UiSwitch.tsx`. |
| Organization default | Setup > Organization profile, "Default look" (owners and admins). |
| Keeping the page | every classic page may name its new-UI twin in `newPath`; the switch and the entry redirect use that map (`classicRouteMap`). No twin: the other look's home page. |
| Entry redirect | opening a shell in the look the person did not choose sends them, once, to the twin page in their look. A page with no twin stays where it is, so links always open. |

## Layout of this folder

```
classic/
  README.md            this file
  routes.tsx           the /classic route: shell + every registered page
  registry/            the module registry (types, checks, menu tree, route map, placeholder)
  shell/               ClassicLayout, Header, SideNav, PageHeader, HomePage, access
  components/          shared classic components (import from "../../components")
  theme/classic.css    the classic look, every rule under .ca-classic
  modules/<module>/    one folder per builder; index.ts registers it
```

## Registry contract

Each module default-exports `defineClassicModule` from `modules/<module>/index.ts`. The
registry finds it by that file name (`import.meta.glob`), so builders never edit a shared
file. Import the helpers from `../../registry/types` and `../../registry/building`, never
from `../../registry` (that file loads every module).

```ts
import { DollarSign } from "lucide-react";
import { buildingPage } from "../../registry/building";
import { defineClassicModule } from "../../registry/types";

export default defineClassicModule({
  id: "billing",              // the folder name
  builder: "billing",
  nav: [
    // order = position in the old menu; permission hides it from people known to lack it
    { id: "billing", title: "Billing", icon: DollarSign, order: 5,
      to: "/classic/billing/billingDashboard", permission: "billing.see" },
  ],
  pages: [
    {
      path: "/classic/billing/billingDashboard/claims/:claimId",
      title: "Claim",                          // the blue title bar
      newPath: "/app/claims/:claimId",         // the new UI's twin, same :params
      lazy: () => import("./ClaimPage").then((m) => m.ClaimPage),
    },
    buildingPage({ path: "/classic/billing/forms", title: "Billing Forms" }),
  ],
});
```

`ClassicNavItem`: `id` (stable, the old config's id), `title` (old label), `icon` (lucide),
`order`, `to` (absolute `/classic/...`), `group: true` for a collapsable group (no `to`),
`parent` (a group's id; any module may add to another module's group), `permission`
(`@connect/permissions` code), `manageOnly` (owners and admins), `hidden` (registered, not
shown).

`ClassicPage`: `path` (absolute, under `/classic`), `title`, `crumbs` (optional; by default
the shell builds Dashboard > menu group or item > title), `lazy` or `component`, `newPath`,
`bare` (the page draws its own title bar).

The registry refuses to start (and `registry.test.ts` fails) on duplicate module ids, menu
ids or paths, paths outside `/classic`, items whose `parent` is not a group, and pages with
nothing to show.

To build a page: replace its `buildingPage({...})` with a page that has `lazy`, keep the
`path` (other modules and the home page link to it), keep or add `newPath`. Put the page and
its tests in your module folder.

A page sets its title bar buttons (or a different title or breadcrumb) while it is shown:

```tsx
const header = useMemo(() => ({ actions: <button className="cc-btn">Add Order</button> }), []);
useClassicHeader(header);
```

## Shared components

All from `src/classic/components` (`import { DataGrid, ... } from "../../components"`).

**DataGrid**: the old grid: floating filters, header sorting, "Items per page" (10, 25, 50,
100; default 50), page arrows, and the gear menu (Save Grid Settings with `storageKey`,
Clear All Filters, Export Visible, column chooser).

```tsx
const columns: GridColumn<Order>[] = [
  { id: "number", header: "Order #" },
  { id: "status", header: "Status", cell: (o) => <StatusChip status={o.status} />,
    filter: { options: STATUSES.map((s) => ({ value: s, label: STATUS_LABEL[s]! })) } },
  { id: "branch_id", header: "Branch", hidden: true },
];
// client side: every row; the grid filters, sorts and pages
<DataGrid label="Orders" columns={columns} rows={orders} rowKey={(o) => o.id} onRowClick={open} />
// server side: the grid tells you the query
const { query, onQueryChange } = useGridQuery();
const page = useQuery({ queryKey: ["orders", query], queryFn: () =>
  fetchOrders(tenant.id, { offset: query.offset, limit: query.limit, status: query.filters.status }) });
<DataGrid label="Orders" columns={columns} rows={page.data?.rows ?? []} total={page.data?.total}
  query={query} onQueryChange={onQueryChange} loading={page.isPending}
  error={page.error ? messageOf(page.error) : undefined} rowKey={(o) => o.id} />
```

**Form fields**: `TextField`, `DateField` (ISO `yyyy-mm-dd`), `SelectField` (dropdown,
`options`, `placeholder="Select"`), `TextArea`, `Checkbox`, `FormGrid` (old form columns),
`ComingSoon`. Every field takes `label`, `required`, `error`, `hint`, `soon`.

```tsx
<FormGrid>
  <TextField label="First Name" required value={first} onChange={(e) => setFirst(e.target.value)} error={errors.first} />
  <DateField label="Date of Birth" value={dob} onChange={(e) => setDob(e.target.value)} />
  <SelectField label="Gender" placeholder="Select" options={GENDERS} value={g} onChange={(e) => setG(e.target.value)} />
  <TextField label="Marital Status" soon />  {/* not in the new API yet */}
</FormGrid>
```

**Tabs**: `<Tabs label="Order" items={[{ id: "info", label: "Order Info", content: <Info /> }, { id: "notes", label: "Order Notes", content: <Notes />, hidden: !canSeeNotes }]} />`
(controlled with `value`/`onChange`).

**Dialogs**: `<Dialog title="Add Note" onClose={close} actions={<button className="cc-btn">Save</button>}>...</Dialog>`;
confirmations: `const confirm = useConfirm(); if (await confirm({ message: "Void this claim?", danger: true })) ...`.

**Toasts**: `const toast = useClassicToast(); toast.success("Saved successfully.")` (also
`error`, `warning`, `info`).

**FileUpload**: `<FileUpload accept=".pdf,.png,.jpg" maxMb={25} onFiles={(files) => upload(files)} />`;
refused files are named under the box. Upload with `features/documents/api.ts`.

**AddressBlock**: `<AddressBlock value={address} onChange={setAddress} required showTimezone timezoneOptions={lists.optionsOf("time_zone")} />`
(value `{ line1, line2, city, state, postal_code, timezone }`, the API's shape; the time zone
is the `time_zone` list's code, `TIMEZONE_OPTIONS` when no list is passed); `formatAddress(a)`
for read-only text.

**Header cards**: `<PatientHeaderCard name="..." dateOfBirth="..." caId={contact.number} mobile="..." branch="..." actions={...} />`,
`<OrderHeaderCard number="1001" status="on_hold" statusLabel="On hold" patient="..." type="..." dateNeeded="..." />`.

**StatusChip**: `<StatusChip status="on_hold" />` (tone from the words; or `tone="success"`).

**Card / LoadState**: `<Card title="My Tasks">...</Card>`,
`<LoadState loading={q.isPending} error={q.error} onRetry={q.refetch}>...</LoadState>` (a
`NoAccessError` shows which permission is missing).

**Access**: `const access = useClassicAccess();` then `access.can("orders.see")`,
`access.canWrite("orders.change")`, `access.canManage`. When the person's permission sheet is
readable (owners and admins), denied items hide; otherwise (`access.known === false`)
everything shows and the API's refusal explains.

**Page being built**: `buildingPage({ path, title, newPath })` registers a placeholder;
`<PageBeingBuilt title="..." />` renders it.

## Module map

Old menu order, then the old dashboard area's pages. "New API" is the feature helper to use
(`src/features/<feature>/api.ts`) or the module of the generated client.

| Old menu item (order) | Classic path | Module folder | Builder | New API | New UI twin |
| --- | --- | --- | --- | --- | --- |
| Dashboard > User (1) | `/classic/dashboard/user` | `home` | classicshell | orders, workqueue | `/app` |
| Dashboard > Closed (1) | `/classic/dashboard/report` | `patients-orders` | patients-orders | orders, reporting | none |
| Compliance (2) | `/classic/complianceDashboard` | `compliance-resupply-calendar` | compliance-resupply-calendar | compliance | `/app/compliance` |
| Patient Dashboard (3) | `/classic/chatDashboard` | `chat-portals` | chat-portals | messaging | `/app/messaging` |
| Mail (4) | `/classic/email` | `crm-reports` | crm-reports | messaging (email) | none |
| Billing (5) | `/classic/billing/billingDashboard` | `billing` | billing | billing | `/app/claims` |
| AP Dashboard (6) | `/classic/ap/apDashboard` | `payables` | payables | payables | `/app/payables` |
| Inventory (7) | `/classic/inventory/inventoryDashboard` | `inventory` | inventory | inventory, payables | `/app/inventory` |
| Report > Business Intelligence (8) | `/classic/report/bi/biDashboard` | `crm-reports` | crm-reports | reporting | none |
| Report > CA Report (8) | `/classic/report/ca/caDashboard` | `crm-reports` | crm-reports | reporting | `/app/reports` |
| Report > Power BI Report (8) | `/classic/report/powerBi/powerBiDashboard` | `crm-reports` | crm-reports | reporting | none |
| Calendar (9) | `/classic/calendar/appointment` | `compliance-resupply-calendar` | compliance-resupply-calendar | scheduling | `/app/scheduling` |
| Document Management (10) | `/classic/document/documentManagement` | `patients-orders` | patients-orders | documents | `/app/documents` |
| Resupply (11) | `/classic/resupply` | `compliance-resupply-calendar` | compliance-resupply-calendar | resupply | `/app/resupply` |
| CRM (12) | `/classic/crm/crmDashboard` | `crm-reports` | crm-reports | crm, directory | `/app/crm` |
| Patient Registration (13, hidden in the old menu) | `/classic/patientRegistration/patientRegistrationDashboard` | `patients-orders` | patients-orders | contacts, portal | none |
| Care Navigator (14) | `/classic/nurseNavigator/navigatorDashboard` | `chat-portals` | chat-portals | workqueue, messaging, contacts | none |
| Facility Portal (15) | `/classic/labPortal/labPortalBucketList` | `chat-portals` | chat-portals | documents, orders (no facility portal API yet) | none |
| Admin (16) | `/classic/admin/adminDashboard` | `admin` | admin | workspace setup, reference, rules, workflows, module settings, integrations | `/app/setup` |
| AI Employees (16.5, new) | `/classic/employees`, `/classic/sam`, `/classic/intake`, `/classic/scribe`, `/classic/employees/usage` | `ai-employees` | classicshell (done) | employees, sam, intake, scribe | the same pages under `/app` |
| Product Tour (17) | `/classic/product-tour` | `chat-portals` | chat-portals | none (static help) | none |
| Header: notifications bell | `/classic/dashboard/user/notification` | `patients-orders` | patients-orders | workqueue (Needs you items) | `/app/workqueue` |
| Header: chat | `/classic/chatDashboard` | `chat-portals` | chat-portals | messaging | `/app/messaging` |
| Header: My Profile | `/classic/profile` | `admin` | admin | auth (account security) | `/app/account/security` |
| Header: Support Ticket | `/classic/support` | `admin` | admin | none yet | none |

Pages registered under each module (placeholders until built):

- **patients-orders** (`/classic/dashboard/user/...`): `buckets` (Order buckets, twin
  `/app/orders`), `unAssignedOrders`, `incomingFax` (intake from fax: intake, documents),
  `insuranceExpiryInfo` (coverage), `sameDayDeliveryOrders`, `cmnRx` and `cmns` (Rx/CMN:
  orders paperwork), `pars` (PAR: coverage authorizations), `documentAlerts`,
  `patientSearch` (contacts, twin `/app/contacts`), `patientManagement/:contactId` (twin
  `/app/contacts/:contactId`), `orders/:orderId` (Order Info, twin `/app/orders/:orderId`),
  `notification`, `ocrSearch`; plus `/classic/dashboard/report`, Document Management (and
  `/:documentId`), Patient Registration. The home page's buckets link to `buckets?status=`,
  `buckets?approval=`, `unAssignedOrders` and `notification`; My Tasks rows link to
  `orders/:orderId` and `patientManagement/:contactId`.
- **billing** (`/classic/billing/billingDashboard/...`): the dashboard, `billing-search`,
  `readyConfirmation`, `batchClaim`, `deposit` (remittances), `paymentReceipt`, `erl`,
  `writeoff`, `viewPatientStatement` (patient accounts), `gridDetails/:bucketTypeCd`,
  `claims/:claimId`; and `/classic/billing/forms` (the old `system-pdfs` billing forms:
  orders paperwork, documents).
- **payables** (`/classic/ap/apDashboard/...`): `apInbox`, `apInreview`, `apApproval`,
  `apRejected`, `apVendor`, `apPayable`, `apPayment`, `apPaid`, `apInvoice`,
  `apReconcileIncomingInvoice`, `vendors/:vendorId`, `bills/:billId`.
- **inventory** (`/classic/inventory/inventoryDashboard/...`): `vendor`, `product`,
  `product/:itemId`, `purchase-order`, `purchases`, `transferInventory`, `inventoryStatus`,
  `searchSerialNoStatus`.
- **crm-reports**: Mail; the three Report dashboards and `/classic/report/ca/:reportId`;
  CRM `bucket`, `referralSourceManagement`, `allTask`, `pendingApproval`,
  `referralSourceSearch`, `addDoctorFromNpiRegistry` (directory), `accounts/:accountId`.
- **compliance-resupply-calendar**: Compliance `complianceList`, `patientSearch`,
  `patientComplianceDashboard`, `devices/:deviceId`; Calendar `appointment`, `routingTab`,
  `mapTab`, `appointment/:appointmentId`; Resupply `buckets`, `resupplyPtientManagement`,
  `enrolments/:enrolmentId`.
- **chat-portals**: Patient Dashboard and `broadcastHistory`; Care Navigator; Facility
  Portal and `facilityPortaldownloadList`; Product Tour.
- **admin**: the Admin dashboard (its five setup cards: Super Admin Function, Tenant Setup,
  Billing Setup, General Setup, Other Setup, and every page they open), `users`, `role`,
  `branch-office`, `company`, `team-setup`; My Profile; Support Ticket. Add the other setup
  pages as you build them.

## Tests

- `registry/registry.test.ts`: the modules on disk, the old menu order, hiding, the route map.
- `components/components.test.tsx`: grid paging, sorting, filters, column chooser and server
  mode; fields; address; tabs; confirm; toasts; upload; header cards; chips.
- `shell/ClassicLayout.test.tsx`: the shell, the home page buckets and My Tasks, a page
  being built with its breadcrumb, Admin hidden from members, switching back to the new look.
- `src/app/uiMode/uiMode.test.tsx`: the preference (server, offline copy, pending choice),
  the switch, and the entry redirect.

Each module adds vitest tests for its main screens: it renders, a grid loads, a form saves
through a mocked API (`vi.mock("../../../features/<feature>/api", ...)`).
