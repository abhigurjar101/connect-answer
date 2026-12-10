import type { ClassicPage } from "../../../registry/types";
import { ADMIN_BASE, ADMIN_CRUMBS } from "../shared";

const PROVIDER_CRUMBS = [...ADMIN_CRUMBS, { label: "Insurance Provider", to: `${ADMIN_BASE}/insuranceProvider` }];
const FEE_CRUMBS = [...ADMIN_CRUMBS, { label: "Fee Schedule", to: `${ADMIN_BASE}/feeSchedule` }];

/** The "Billing Setup" card's pages of the old Admin dashboard. */
export const billingPages: ClassicPage[] = [
  {
    path: `${ADMIN_BASE}/insuranceProvider`,
    title: "Insurance Provider",
    crumbs: ADMIN_CRUMBS,
    newPath: "/app/coverage",
    lazy: () => import("./InsuranceProviderListPage").then((m) => m.InsuranceProviderListPage),
  },
  {
    path: `${ADMIN_BASE}/insuranceProvider/:payerId`,
    title: "Insurance Provider",
    crumbs: PROVIDER_CRUMBS,
    newPath: "/app/coverage",
    lazy: () => import("./InsuranceProviderPage").then((m) => m.InsuranceProviderPage),
  },
  {
    path: `${ADMIN_BASE}/feeSchedule`,
    title: "Fee Schedule",
    crumbs: ADMIN_CRUMBS,
    newPath: "/app/pricing",
    lazy: () => import("./FeeSchedulePage").then((m) => m.FeeSchedulePage),
  },
  {
    path: `${ADMIN_BASE}/feeSchedule/:scheduleId`,
    title: "Fee Schedule Detail",
    crumbs: FEE_CRUMBS,
    newPath: "/app/pricing/schedules/:scheduleId",
    lazy: () => import("./FeeSchedulePage").then((m) => m.FeeSchedulePage),
  },
  {
    path: `${ADMIN_BASE}/medicareFeeSchedule`,
    title: "Medicare Fee Schedule",
    crumbs: ADMIN_CRUMBS,
    newPath: "/app/pricing",
    lazy: () => import("./MedicareFeeSchedulePage").then((m) => m.MedicareFeeSchedulePage),
  },
  {
    path: `${ADMIN_BASE}/hcpcCode`,
    title: "HCPCS / CPT Code",
    crumbs: ADMIN_CRUMBS,
    lazy: () => import("./CodeListPages").then((m) => m.HcpcsCodePage),
  },
  {
    path: `${ADMIN_BASE}/icd10`,
    title: "ICD-10 Code",
    crumbs: ADMIN_CRUMBS,
    lazy: () => import("./CodeListPages").then((m) => m.Icd10Page),
  },
  {
    path: `${ADMIN_BASE}/payerManagement`,
    title: "Insurance Payer",
    crumbs: ADMIN_CRUMBS,
    newPath: "/app/eligibility",
    lazy: () => import("./PayerManagementPage").then((m) => m.PayerManagementPage),
  },
  {
    path: `${ADMIN_BASE}/billingTransactionCodeSetupList`,
    title: "Transaction Code Setup",
    crumbs: ADMIN_CRUMBS,
    lazy: () => import("./CodeListPages").then((m) => m.TransactionCodePage),
  },
];
