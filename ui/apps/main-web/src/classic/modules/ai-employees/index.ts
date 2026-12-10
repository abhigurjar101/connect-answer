import { Bot, FileText, Gauge, Mic, Package, Phone, UserPlus, Users } from "lucide-react";

import { defineClassicModule } from "../../registry/types";
import { mounted } from "./mount";

/**
 * AI employees in the classic menu: the new UI's own screens (the directory, Sam, Intake,
 * Scribe and AI usage), unchanged, inside the classic shell. Owned by classicshell.
 *
 * Links inside these screens point at `/app/...`; opening one while the classic look is
 * chosen comes back here through the route map (`newPath`).
 */

export default defineClassicModule({
  id: "ai-employees",
  builder: "classicshell",
  nav: [
    { id: "aiEmployees", title: "AI Employees", icon: Bot, order: 16.5, group: true },
    { id: "aiDirectory", title: "Directory", icon: Users, order: 1, parent: "aiEmployees", to: "/classic/employees" },
    { id: "aiSam", title: "Sam", icon: Phone, order: 2, parent: "aiEmployees", to: "/classic/sam" },
    { id: "aiIntake", title: "Intake", icon: FileText, order: 3, parent: "aiEmployees", to: "/classic/intake" },
    { id: "aiScribe", title: "Scribe", icon: Mic, order: 4, parent: "aiEmployees", to: "/classic/scribe" },
    { id: "aiAlex", title: "Alex", icon: UserPlus, order: 4.5, parent: "aiEmployees", to: "/classic/alex" },
    { id: "aiResupply", title: "Resupply", icon: Package, order: 4.7, parent: "aiEmployees", to: "/classic/employees/resupply" },
    {
      id: "aiUsage",
      title: "AI Usage",
      icon: Gauge,
      order: 5,
      parent: "aiEmployees",
      to: "/classic/employees/usage",
    },
  ],
  pages: [
    {
      path: "/classic/employees",
      title: "AI Employees",
      newPath: "/app/employees",
      lazy: () => import("../../../features/employees/EmployeesPage").then((m) => mounted(m.EmployeesPage)),
    },
    {
      path: "/classic/employees/usage",
      title: "AI Usage",
      newPath: "/app/employees/usage",
      lazy: () => import("../../../features/employees/UsagePage").then((m) => mounted(m.UsagePage)),
    },
    {
      path: "/classic/sam",
      title: "Sam",
      newPath: "/app/sam",
      lazy: () => import("../../../features/sam/SamPage").then((m) => mounted(m.SamPage)),
    },
    {
      path: "/classic/sam/how-it-works",
      title: "How Sam works",
      newPath: "/app/sam/how-it-works",
      lazy: () => import("../../../features/sam/GuidePage").then((m) => mounted(m.SamGuidePage)),
    },
    {
      path: "/classic/agency",
      title: "Clients",
      newPath: "/app/agency",
      lazy: () => import("../../../features/sam/AgencyPage").then((m) => mounted(m.AgencyPage)),
    },
    {
      path: "/classic/intake",
      title: "Intake",
      newPath: "/app/intake",
      lazy: () => import("../../../features/intake/IntakePage").then((m) => mounted(m.IntakePage)),
    },
    {
      path: "/classic/intake/guide",
      title: "How Intake works",
      newPath: "/app/intake/guide",
      lazy: () => import("../../../features/intake/GuidePage").then((m) => mounted(m.GuidePage)),
    },
    {
      path: "/classic/intake/cases/:caseId",
      title: "Intake Case",
      newPath: "/app/intake/cases/:caseId",
      lazy: () => import("../../../features/intake/CasePage").then((m) => mounted(m.CasePage)),
    },
    {
      path: "/classic/scribe",
      title: "Scribe",
      newPath: "/app/scribe",
      lazy: () => import("../../../features/scribe/ScribePage").then((m) => mounted(m.ScribePage)),
    },
    {
      path: "/classic/scribe/how-it-works",
      title: "How Scribe works",
      newPath: "/app/scribe/how-it-works",
      lazy: () => import("../../../features/scribe/GuidePage").then((m) => mounted(m.GuidePage)),
    },
    {
      path: "/classic/scribe/patients/:patientId",
      title: "Scribe Patient",
      newPath: "/app/scribe/patients/:patientId",
      lazy: () => import("../../../features/scribe/PatientPage").then((m) => mounted(m.PatientPage)),
    },
    {
      path: "/classic/scribe/sessions/:sessionId",
      title: "Scribe Session",
      newPath: "/app/scribe/sessions/:sessionId",
      lazy: () => import("../../../features/scribe/SessionPage").then((m) => mounted(m.SessionPage)),
    },
    {
      path: "/classic/alex",
      title: "Alex",
      newPath: "/app/alex",
      lazy: () => import("../../../features/acquisition/AcquisitionPage").then((m) => mounted(m.AcquisitionPage)),
    },
    {
      path: "/classic/alex/how-it-works",
      title: "How Alex works",
      newPath: "/app/alex/how-it-works",
      lazy: () => import("../../../features/employees/AlexGuidePage").then((m) => mounted(m.AlexGuidePage)),
    },
    {
      path: "/classic/alex/settings",
      title: "Alex Settings",
      newPath: "/app/alex/settings",
      lazy: () => import("../../../features/employees/AlexSettingsPage").then((m) => mounted(m.AlexSettingsPage)),
    },
    {
      path: "/classic/employees/resupply",
      title: "Resupply",
      newPath: "/app/employees/resupply",
      lazy: () => import("../../../features/employees/ResupplyEmployeePage").then((m) => mounted(m.ResupplyEmployeePage)),
    },
    {
      path: "/classic/employees/resupply/how-it-works",
      title: "How Resupply works",
      newPath: "/app/employees/resupply/how-it-works",
      lazy: () => import("../../../features/employees/ResupplyEmployeeGuidePage").then((m) => mounted(m.ResupplyEmployeeGuidePage)),
    },
    {
      path: "/classic/employees/resupply/settings",
      title: "Resupply Settings",
      newPath: "/app/employees/resupply/settings",
      lazy: () => import("../../../features/employees/ResupplyEmployeeSettingsPage").then((m) => mounted(m.ResupplyEmployeeSettingsPage)),
    },
    {
      path: "/classic/alex/leads/:leadId",
      title: "Alex Lead",
      newPath: "/app/alex/leads/:leadId",
      lazy: () => import("../../../features/acquisition/LeadPage").then((m) => mounted(m.LeadPage)),
    },
    {
      path: "/classic/alex/questionnaires/:versionId",
      title: "Alex Questionnaire",
      newPath: "/app/alex/questionnaires/:versionId",
      lazy: () => import("../../../features/acquisition/QuestionnairePage").then((m) => mounted(m.QuestionnairePage)),
    },
  ],
});

