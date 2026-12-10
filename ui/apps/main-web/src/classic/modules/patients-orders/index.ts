import { FileChartLine, FolderCog, MapPin } from "lucide-react";

import { defineClassicModule } from "../../registry/types";

/**
 * The old dashboard area: patients, orders and their buckets, intake (incoming fax), Rx/CMN
 * and PAR, notifications, document management and patient registration.
 * Builder: patients-orders.
 * New API features: contacts, orders, workqueue, documents, coverage, intake.
 *
 * Folders: `buckets/` (order buckets and the other dashboard lists, notifications, the
 * Closed dashboard), `paperwork/` (Rx/CMN and PAR buckets), `fax/` (incoming fax, OCR
 * search), `documents/` (Document Management), `registration/` (Patient Registration),
 * `patients/` (patient search and patient management with its tabs), `orders/` (the order
 * page with its tabs), `shared/` (formatting, lookups, notes, test helpers).
 */
const USER = "/classic/dashboard/user";
const DOCS = "/classic/document/documentManagement";

export default defineClassicModule({
  id: "patients-orders",
  builder: "patients-orders",
  nav: [
    {
      id: "report",
      title: "Closed",
      icon: FileChartLine,
      order: 2,
      parent: "dashboards",
      to: "/classic/dashboard/report",
      permission: "orders.see",
    },
    {
      id: "documentManagement",
      title: "Document Management",
      icon: FolderCog,
      order: 10,
      to: DOCS,
      permission: "documents.see",
    },
    {
      // Hidden in the old menu (its permission could never be held); the page is reachable.
      id: "patientRegistration",
      title: "Patient Registration",
      icon: MapPin,
      order: 13,
      to: "/classic/patientRegistration/patientRegistrationDashboard",
      hidden: true,
    },
  ],
  pages: [
    {
      path: "/classic/dashboard/report",
      title: "Closed",
      lazy: () => import("./buckets/ClosedDashboardPage").then((m) => m.ClosedDashboardPage),
    },
    {
      path: `${USER}/buckets`,
      title: "Buckets",
      newPath: "/app/orders",
      lazy: () => import("./buckets/BucketsPage").then((m) => m.BucketsPage),
    },
    {
      path: `${USER}/unAssignedOrders`,
      title: "Unassigned Orders",
      lazy: () => import("./buckets/UnassignedOrdersPage").then((m) => m.UnassignedOrdersPage),
    },
    {
      path: `${USER}/incomingFax`,
      title: "Incoming Fax",
      newPath: "/app/intake",
      lazy: () => import("./fax/IncomingFaxPage").then((m) => m.IncomingFaxPage),
    },
    {
      path: `${USER}/incomingFax/:faxId`,
      title: "Fax Process",
      crumbs: [{ label: "Dashboard", to: USER }, { label: "Incoming Fax", to: `${USER}/incomingFax` }],
      lazy: () => import("./fax/FaxProcessPage").then((m) => m.FaxProcessPage),
    },
    {
      path: `${USER}/insuranceExpiryInfo`,
      title: "Insurance Expiry",
      lazy: () => import("./buckets/InsuranceExpiryPage").then((m) => m.InsuranceExpiryPage),
    },
    {
      path: `${USER}/sameDayDeliveryOrders`,
      title: "Same Day Delivery Orders",
      lazy: () => import("./buckets/SameDayDeliveryPage").then((m) => m.SameDayDeliveryPage),
    },
    {
      path: `${USER}/cmnRx`,
      title: "Rx/CMN",
      lazy: () => import("./paperwork/CmnRxPage").then((m) => m.CmnRxPage),
    },
    {
      path: `${USER}/documentAlerts`,
      title: "Document Alerts",
      lazy: () => import("./buckets/DocumentAlertsPage").then((m) => m.DocumentAlertsPage),
    },
    {
      path: `${USER}/cmns`,
      title: "Rx/CMN",
      lazy: () => import("./paperwork/CmnBucketPage").then((m) => m.CmnBucketPage),
    },
    {
      path: `${USER}/pars`,
      title: "PAR",
      lazy: () => import("./paperwork/ParBucketPage").then((m) => m.ParBucketPage),
    },
    {
      path: `${USER}/pars/:authorizationId`,
      title: "PAR",
      crumbs: [{ label: "Dashboard", to: USER }, { label: "PAR", to: `${USER}/pars` }],
      newPath: "/app/coverage/authorizations/:authorizationId",
      lazy: () => import("./paperwork/ParPage").then((m) => m.ParPage),
    },
    {
      path: `${USER}/patientSearch`,
      title: "Patient Search",
      newPath: "/app/contacts",
      lazy: () => import("./patients/PatientSearchPage").then((m) => m.PatientSearchPage),
    },
    {
      path: `${USER}/patientManagement/new`,
      title: "Add Patient",
      crumbs: [{ label: "Dashboard", to: USER }, { label: "Patient Search", to: `${USER}/patientSearch` }],
      lazy: () => import("./patients/PatientAddPage").then((m) => m.PatientAddPage),
    },
    {
      path: `${USER}/patientManagement/:contactId`,
      title: "Patient",
      newPath: "/app/contacts/:contactId",
      crumbs: [{ label: "Dashboard", to: USER }, { label: "Patient Search", to: `${USER}/patientSearch` }],
      lazy: () => import("./patients/PatientManagementPage").then((m) => m.PatientManagementPage),
    },
    {
      path: `${USER}/orders/new`,
      title: "Add Order",
      lazy: () => import("./orders/OrderAddPage").then((m) => m.OrderAddPage),
    },
    {
      path: `${USER}/orders/:orderId`,
      title: "Order Info",
      newPath: "/app/orders/:orderId",
      lazy: () => import("./orders/OrderPage").then((m) => m.OrderPage),
    },
    {
      path: `${USER}/notification`,
      title: "Notifications",
      newPath: "/app/workqueue",
      lazy: () => import("./buckets/NotificationsPage").then((m) => m.NotificationsPage),
    },
    {
      path: `${USER}/ocrSearch`,
      title: "OCR Search",
      lazy: () => import("./fax/OcrSearchPage").then((m) => m.OcrSearchPage),
    },
    {
      path: DOCS,
      title: "Document Management",
      newPath: "/app/documents",
      lazy: () => import("./documents/DocumentManagementPage").then((m) => m.DocumentManagementPage),
    },
    {
      path: `${DOCS}/:documentId`,
      title: "Document",
      newPath: "/app/documents/:documentId",
      crumbs: [{ label: "Document Management", to: DOCS }],
      lazy: () => import("./documents/DocumentPage").then((m) => m.DocumentPage),
    },
    {
      path: "/classic/patientRegistration/patientRegistrationDashboard",
      title: "Patient Registration",
      lazy: () => import("./registration/PatientRegistrationPage").then((m) => m.PatientRegistrationPage),
    },
  ],
});
