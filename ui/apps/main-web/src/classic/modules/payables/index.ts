import { Banknote } from "lucide-react";

import { defineClassicModule } from "../../registry/types";

/**
 * The old AP dashboard (`ap-module`) and its buckets. Builder: payables.
 * New API feature: payables (vendors, purchase orders, bills, payments).
 */
const BASE = "/classic/ap/apDashboard";
const crumbs = [{ label: "AP Dashboard", to: BASE }];

export default defineClassicModule({
  id: "payables",
  builder: "payables",
  nav: [{ id: "ap", title: "AP Dashboard", icon: Banknote, order: 6, to: BASE, permission: "payables.see" }],
  pages: [
    { path: BASE, title: "AP Dashboard", newPath: "/app/payables", lazy: () => import("./IncomingInvoices").then((m) => m.ApHome) },
    { path: `${BASE}/apInbox`, title: "Inbox", crumbs, newPath: "/app/payables", lazy: () => import("./IncomingInvoices").then((m) => m.ApInbox) },
    { path: `${BASE}/apInreview`, title: "In Review", crumbs, lazy: () => import("./IncomingInvoices").then((m) => m.ApInreview) },
    { path: `${BASE}/apApproval`, title: "Approval", crumbs, lazy: () => import("./IncomingInvoices").then((m) => m.ApApproval) },
    { path: `${BASE}/apRejected`, title: "Rejected / Deleted", crumbs, lazy: () => import("./IncomingInvoices").then((m) => m.ApRejected) },
    { path: `${BASE}/apVendor`, title: "Facility", crumbs, lazy: () => import("./Vendors").then((m) => m.ApVendor) },
    { path: `${BASE}/apPayable`, title: "Payable", crumbs, lazy: () => import("./Payments").then((m) => m.ApPayable) },
    { path: `${BASE}/apPayment`, title: "Pending Payment", crumbs, lazy: () => import("./Payments").then((m) => m.ApPayment) },
    { path: `${BASE}/apPaid`, title: "Paid", crumbs, lazy: () => import("./Payments").then((m) => m.ApPaid) },
    { path: `${BASE}/apInvoice`, title: "Invoice", crumbs, lazy: () => import("./BillEntry").then((m) => m.BillEntry) },
    { path: `${BASE}/apReconcileIncomingInvoice`, title: "Reconciliation", crumbs, lazy: () => import("./Vendors").then((m) => m.ApReconcile) },
    {
      path: `${BASE}/vendors/:vendorId`,
      title: "Facility",
      crumbs: [...crumbs, { label: "Facility", to: `${BASE}/apVendor` }],
      newPath: "/app/payables/vendors/:vendorId",
      lazy: () => import("./Vendors").then((m) => m.VendorTab),
    },
    { path: `${BASE}/bills/:billId`, title: "Bill", crumbs, newPath: "/app/payables/bills/:billId", lazy: () => import("./Vendors").then((m) => m.BillPage) },
  ],
});
