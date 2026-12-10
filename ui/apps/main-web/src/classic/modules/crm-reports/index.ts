import {
  AtSign,
  ChartColumnBig,
  ChartColumnIncreasing,
  FileChartPie,
  Users,
} from "lucide-react";

import { defineClassicModule } from "../../registry/types";

/**
 * The old Mail, Report (Business Intelligence, CA Report, Power BI Report) and CRM.
 * Builder: crm-reports. New API features: messaging (email), reporting, crm, directory,
 * workqueue (CRM tasks), orders.
 */
const CRM = "/classic/crm/crmDashboard";
const CRM_CRUMB = { label: "CRM Dashboard", to: CRM };
const REPORT_CRUMB = { label: "Report" };

const crm = () => import("./crm/CrmDashboardPage");
const lists = () => import("./crm/TaskAndOpportunityPages");
const sources = () => import("./crm/ReferralSourceLists");
const searches = () => import("./crm/SearchPages");
const source = () => import("./crm/ReferralSourcePage");
const adds = () => import("./crm/AddPages");
const reports = () => import("./reports/ReportPages");

export default defineClassicModule({
  id: "crm-reports",
  builder: "crm-reports",
  nav: [
    {
      id: "mail",
      title: "Mail",
      icon: AtSign,
      order: 4,
      to: "/classic/email",
      permission: "messaging.see",
    },
    {
      id: "reports",
      title: "Report",
      icon: ChartColumnBig,
      order: 8,
      group: true,
    },
    {
      id: "business_intelligence",
      title: "Business Intelligence",
      icon: ChartColumnIncreasing,
      order: 1,
      parent: "reports",
      to: "/classic/report/bi/biDashboard",
      permission: "reporting.see",
    },
    {
      id: "caReport",
      title: "CA Report",
      icon: FileChartPie,
      order: 2,
      parent: "reports",
      to: "/classic/report/ca/caDashboard",
      permission: "reporting.see",
    },
    {
      id: "powerBiReport",
      title: "Power BI Report",
      icon: FileChartPie,
      order: 3,
      parent: "reports",
      to: "/classic/report/powerBi/powerBiDashboard",
      permission: "reporting.see",
    },
    {
      id: "crmdashboard",
      title: "CRM",
      icon: Users,
      order: 12,
      to: CRM,
      permission: "crm.see",
    },
  ],
  pages: [
    {
      path: "/classic/email",
      title: "Mail",
      lazy: () => import("./mail/MailPage").then((m) => m.MailPage),
    },
    {
      path: "/classic/report/bi/biDashboard",
      title: "Business Intelligence",
      crumbs: [REPORT_CRUMB],
      lazy: () => reports().then((m) => m.BiPage),
    },
    {
      path: "/classic/report/ca/caDashboard",
      title: "CA Report",
      crumbs: [REPORT_CRUMB],
      newPath: "/app/reports",
      lazy: () => reports().then((m) => m.CaReportPage),
    },
    {
      path: "/classic/report/ca/:reportId",
      title: "CA Report",
      crumbs: [
        REPORT_CRUMB,
        { label: "CA Report", to: "/classic/report/ca/caDashboard" },
      ],
      newPath: "/app/reports/:reportId",
      lazy: () => reports().then((m) => m.CaReportPage),
    },
    {
      path: "/classic/report/powerBi/powerBiDashboard",
      title: "Power BI Report",
      crumbs: [REPORT_CRUMB],
      lazy: () => reports().then((m) => m.PowerBiPage),
    },
    {
      path: CRM,
      title: "CRM Dashboard",
      newPath: "/app/crm",
      lazy: () => crm().then((m) => m.CrmDashboardPage),
    },
    {
      path: `${CRM}/bucket`,
      title: "Referral Source",
      crumbs: [CRM_CRUMB],
      lazy: () => sources().then((m) => m.ReferralSourceBucketPage),
    },
    {
      path: `${CRM}/bucket/crmReferralSource`,
      title: "Referral Source",
      crumbs: [CRM_CRUMB],
      lazy: () => sources().then((m) => m.ReferralSourceBucketPage),
    },
    {
      path: `${CRM}/bucket/crmOpportunities`,
      title: "Opportunities",
      crumbs: [CRM_CRUMB],
      lazy: () => lists().then((m) => m.OpportunitiesBucketPage),
    },
    {
      path: `${CRM}/bucket/crmVisitMaps`,
      title: "Visit Maps",
      crumbs: [CRM_CRUMB],
      lazy: () => searches().then((m) => m.VisitMapsPage),
    },
    {
      path: `${CRM}/bucket/crmOrders`,
      title: "Order",
      crumbs: [CRM_CRUMB],
      lazy: () => searches().then((m) => m.CrmOrdersPage),
    },
    {
      path: `${CRM}/referralSourceManagement`,
      title: "Referral Source",
      crumbs: [CRM_CRUMB],
      lazy: () => source().then((m) => m.NewReferralSourcePage),
    },
    {
      path: `${CRM}/allTask`,
      title: "All Task",
      crumbs: [CRM_CRUMB],
      lazy: () => lists().then((m) => m.AllTaskPage),
    },
    {
      path: `${CRM}/pendingApproval`,
      title: "Approval Pending",
      crumbs: [CRM_CRUMB],
      lazy: () => lists().then((m) => m.PendingApprovalPage),
    },
    {
      path: `${CRM}/referralSourceSearch`,
      title: "Referral Source Search",
      crumbs: [CRM_CRUMB],
      lazy: () => sources().then((m) => m.ReferralSourceSearchPage),
    },
    {
      path: `${CRM}/addDoctorFromNpiRegistry`,
      title: "NPI Registry Search",
      crumbs: [CRM_CRUMB],
      newPath: "/app/directory",
      lazy: () => searches().then((m) => m.NpiRegistryPage),
    },
    {
      path: `${CRM}/accounts/:accountId`,
      title: "Referral Source",
      crumbs: [CRM_CRUMB],
      newPath: "/app/crm/accounts/:accountId",
      lazy: () => source().then((m) => m.ReferralSourcePage),
    },
    {
      path: `${CRM}/task/addTask`,
      title: "Add Task",
      crumbs: [CRM_CRUMB],
      lazy: () => adds().then((m) => m.AddTaskPage),
    },
    {
      path: `${CRM}/opportunity/addOpportunity`,
      title: "Add Opportunity",
      crumbs: [CRM_CRUMB],
      lazy: () => adds().then((m) => m.AddOpportunityPage),
    },
    {
      path: `${CRM}/opportunity/:opportunityId`,
      title: "Opportunity",
      crumbs: [CRM_CRUMB],
      lazy: () => adds().then((m) => m.EditOpportunityPage),
    },
  ],
});
