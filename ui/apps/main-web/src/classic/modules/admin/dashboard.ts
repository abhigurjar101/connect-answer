import {
  Activity,
  BadgeCheck,
  BarChart3,
  Bell,
  Bot,
  Briefcase,
  Building2,
  CalendarDays,
  CalendarOff,
  ClipboardCheck,
  ClipboardList,
  Cog,
  Database,
  DollarSign,
  FileCode2,
  FileSpreadsheet,
  FileText,
  Hospital,
  KeyRound,
  Landmark,
  Layers,
  LayoutDashboard,
  ListChecks,
  Mail,
  Megaphone,
  Network,
  Package,
  Printer,
  Receipt,
  Repeat,
  Settings,
  ShieldCheck,
  Stethoscope,
  Tags,
  Timer,
  UserCog,
  Users,
  Warehouse,
  Workflow,
  type LucideIcon,
} from "lucide-react";


import { ADMIN_BASE } from "./shared";

/**
 * The old Admin dashboard's cards and the setup pages each one lists, in the old order and
 * with the old names. `permission` hides an item from a person known to lack it (the old
 * page did the same with its own permission keys).
 */
export interface AdminLink {
  name: string;
  to: string;
  icon: LucideIcon;
  permission?: string;
}

export interface AdminCard {
  id: string;
  title: string;
  icon: LucideIcon;
  /** The old card's icon colour. */
  color: string;
  links: AdminLink[];
}

const at = (path: string) => `${ADMIN_BASE}/${path}`;

export const GREEN = "#29a746";
export const PINK = "#e91e63";
export const BLUE = "#039be5";
export const GOLD = "#bb7b07";
export const DARKGRAY = "#5f6368";
export const PURPLE = "#7b1fa2";

export const ADMIN_CARDS: AdminCard[] = [
  {
    id: "superAdminFunction",
    title: "Super Admin Function",
    icon: Cog,
    color: GREEN,
    links: [
      { name: "Role & Access", to: at("role"), icon: KeyRound, permission: "organization.people" },
      { name: "Workflow Status", to: at("work-flow-status"), icon: Workflow, permission: "workflows.see" },
      { name: "Clearing House Setup", to: at("clearingHouseSetup"), icon: Landmark, permission: "integrations.see" },
      { name: "Billing Module Setup", to: at("billingConfig"), icon: DollarSign, permission: "billing.see" },
      { name: "CA Audit Setup", to: at("adminAudit"), icon: ClipboardCheck },
      { name: "Tenant Feature", to: at("feature"), icon: ListChecks },
      { name: "Tenant Setting", to: at("tenantConfiguration"), icon: Settings, permission: "organization.setup" },
      { name: "Incoming Email", to: at("connectEmailConf"), icon: Mail, permission: "messaging.see" },
      { name: "Orchestration", to: at("orchestration"), icon: Network, permission: "workflows.see" },
      { name: "Job", to: at("jobs"), icon: Timer },
      { name: "Custom Dashboard Config", to: at("customDashboard"), icon: LayoutDashboard, permission: "reporting.see" },
    ],
  },
  {
    id: "tenantSetup",
    title: "Tenant Setup",
    icon: Package,
    color: PINK,
    links: [
      { name: "User & Permission", to: at("users"), icon: Users, permission: "organization.people" },
      { name: "Team Setup", to: at("team-setup"), icon: UserCog, permission: "organization.people" },
      { name: "Branch Office", to: at("branch-office"), icon: Building2, permission: "organization.setup" },
      { name: "Warehouse", to: at("warehouse"), icon: Warehouse, permission: "inventory.see" },
      { name: "Order Type", to: at("ordertypes"), icon: ClipboardList, permission: "orders.see" },
      { name: "Doctor / Provider", to: at("doctor"), icon: Stethoscope, permission: "directory.see" },
      { name: "Facility Group", to: at("facility"), icon: Hospital, permission: "directory.see" },
      { name: "Holiday", to: at("holidaySetup"), icon: CalendarOff, permission: "scheduling.see" },
    ],
  },
  {
    id: "billingSetup",
    title: "Billing Setup",
    icon: DollarSign,
    color: BLUE,
    links: [
      { name: "Insurance Provider", to: at("insuranceProvider"), icon: ShieldCheck, permission: "coverage.see" },
      { name: "Fee Schedule", to: at("feeSchedule"), icon: Receipt, permission: "billing.see" },
      { name: "Medicare Fee Schedule", to: at("medicareFeeSchedule"), icon: Receipt, permission: "billing.see" },
      { name: "HCPCS / CPT Code", to: at("hcpcCode"), icon: Tags },
      { name: "ICD-10 Code", to: at("icd10"), icon: FileCode2 },
      { name: "Insurance Payer", to: at("payerManagement"), icon: BadgeCheck, permission: "coverage.see" },
      { name: "Transaction Code Setup", to: at("billingTransactionCodeSetupList"), icon: FileSpreadsheet },
    ],
  },
  {
    id: "generalSetup",
    title: "General Setup",
    icon: Layers,
    color: GOLD,
    links: [
      { name: "Type & Status", to: at("configurationTypeStatus"), icon: Settings },
      { name: "Outbound Template", to: at("templateManagement"), icon: FileText, permission: "messaging.see" },
      { name: "Calendar & Scheduler", to: at("resource-working-hours"), icon: CalendarDays, permission: "scheduling.see" },
      { name: "Campaign & Outreach", to: at("campaigns"), icon: Megaphone, permission: "resupply.see" },
      { name: "Compliance Rule", to: at("complianceRule"), icon: ClipboardCheck, permission: "rules.see" },
      { name: "Compliance Future Order", to: at("complianceFutureOrder"), icon: Repeat, permission: "compliance.see" },
      { name: "Long Term Monitoring", to: at("complianceLongTermMonitoring"), icon: Activity, permission: "compliance.see" },
    ],
  },
  {
    id: "otherSetup",
    title: "Other Setup",
    icon: Briefcase,
    color: DARKGRAY,
    links: [
      { name: "New Fax", to: at("faxworkforce"), icon: Printer },
      { name: "Facility Portal", to: at("labPortalConfiguration"), icon: Hospital, permission: "portal.see" },
      { name: "Data Migration", to: at("custom-data-migration"), icon: Database },
      { name: "Application Version", to: at("softwareVersion"), icon: BadgeCheck },
      { name: "Automation", to: at("automation"), icon: Bell, permission: "messaging.see" },
      { name: "AI Config", to: at("aiConfig"), icon: Bot },
    ],
  },
  {
    id: "smartenConfiguration",
    title: "Business Intelligence",
    icon: BarChart3,
    color: PURPLE,
    links: [
      { name: "Tenant License Information", to: at("tenant"), icon: BadgeCheck },
      { name: "Report Group", to: at("grouping"), icon: Layers },
      { name: "User & Role", to: at("smarten/users"), icon: Users },
      { name: "Report Group Permission", to: at("smarten/grouppermission"), icon: KeyRound },
      { name: "Object Permission", to: at("smarten/objectpermission"), icon: KeyRound },
      { name: "Data Permission", to: at("smarten/datapermission"), icon: KeyRound },
    ],
  },
  {
    id: "powerBiConfiguration",
    title: "Power BI Config",
    icon: BarChart3,
    color: GREEN,
    links: [
      { name: "Power BI Report", to: at("powerBiReportConfig"), icon: BarChart3, permission: "reporting.see" },
      { name: "Power BI Report Group", to: at("powerBiGroupConfig"), icon: Layers, permission: "reporting.see" },
      { name: "User & Role", to: at("powerBiGroupAssignUser"), icon: Users, permission: "reporting.see" },
    ],
  },
];
