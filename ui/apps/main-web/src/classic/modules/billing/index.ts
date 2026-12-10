import { DollarSign } from "lucide-react";

import { defineClassicModule } from "../../registry/types";

/**
 * The old Billing dashboard and its pages, plus the billing forms (old `system-pdfs`).
 * Builder: billing. New API features: billing (claims, the claim work list, remittances,
 * deposits, patients' payments and statements, write-offs).
 */
const BASE = "/classic/billing/billingDashboard";
const crumbs = [{ label: "Billing", to: BASE }];

export default defineClassicModule({
  id: "billing",
  builder: "billing",
  nav: [{ id: "billing", title: "Billing", icon: DollarSign, order: 5, to: BASE, permission: "billing.see" }],
  pages: [
    { path: BASE, title: "Billing Dashboard", newPath: "/app/claims", lazy: () => import("./BillingDashboard").then((m) => m.BillingDashboard) },
    { path: `${BASE}/billing-search`, title: "Search Patient Claim", newPath: "/app/claims", lazy: () => import("./BillingSearch").then((m) => m.BillingSearch) },
    { path: `${BASE}/readyConfirmation`, title: "Ready For Billing", lazy: () => import("./ReadyConfirmation").then((m) => m.ReadyConfirmation) },
    { path: `${BASE}/batchClaim`, title: "Batch Claim", lazy: () => import("./BatchClaim").then((m) => m.BatchClaim) },
    { path: `${BASE}/deposit`, title: "Deposit Details", newPath: "/app/remittances", lazy: () => import("./Deposit").then((m) => m.DepositPage) },
    {
      path: `${BASE}/deposit/:depositId`,
      title: "Deposit",
      crumbs: [...crumbs, { label: "Deposit Details", to: `${BASE}/deposit` }],
      lazy: () => import("./Deposit").then((m) => m.DepositForm),
    },
    { path: `${BASE}/paymentReceipt`, title: "Payment Receipt", lazy: () => import("./PaymentReceipt").then((m) => m.PaymentReceiptPage) },
    {
      path: `${BASE}/paymentReceipt/new`,
      title: "Add Payment Receipt",
      crumbs: [...crumbs, { label: "Payment Receipt", to: `${BASE}/paymentReceipt` }],
      lazy: () => import("./PaymentReceipt").then((m) => m.AddPaymentReceipt),
    },
    {
      path: `${BASE}/paymentReceipt/:kind/:receiptId`,
      title: "Payment Receipt Details",
      crumbs: [...crumbs, { label: "Payment Receipt", to: `${BASE}/paymentReceipt` }],
      lazy: () => import("./PaymentReceipt").then((m) => m.ReceiptDetail),
    },
    { path: `${BASE}/erl`, title: "ERL Details", newPath: "/app/remittances", lazy: () => import("./Erl").then((m) => m.ErlPage) },
    { path: `${BASE}/writeoff`, title: "Write Off", lazy: () => import("./WriteOff").then((m) => m.WriteOffPage) },
    { path: `${BASE}/viewPatientStatement`, title: "Patient Statement", newPath: "/app/accounts", lazy: () => import("./PatientStatement").then((m) => m.PatientStatementPage) },
    { path: `${BASE}/gridDetails/:bucketTypeCd`, title: "Billing Bucket", lazy: () => import("./GridDetails").then((m) => m.GridDetails) },
    { path: `${BASE}/parentChildWorkFlow/:bucketTypeCd`, title: "Billing Bucket", lazy: () => import("./ParentChildWorkflow").then((m) => m.ParentChildWorkflow) },
    { path: `${BASE}/claims/:claimId`, title: "Claim Details", newPath: "/app/claims/:claimId", lazy: () => import("./ClaimPage").then((m) => m.ClaimPage) },
    { path: "/classic/billing/forms", title: "Billing Forms", lazy: () => import("./BillingForms").then((m) => m.BillingForms) },
  ],
});
