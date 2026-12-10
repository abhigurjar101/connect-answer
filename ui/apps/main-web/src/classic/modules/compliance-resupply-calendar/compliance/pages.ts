import type { ClassicPage } from "../../../registry/types";

export const COMPLIANCE = "/classic/complianceDashboard";

const PCD = `${COMPLIANCE}/patientComplianceDashboard`;
const DEVICE_TWIN = "/app/compliance/devices/:deviceId";

const dashboard = () => import("./PatientCompliance").then((m) => m.PatientComplianceDashboard);
const device = () => import("./PatientCompliance").then((m) => m.DeviceCompliancePage);

/** The old compliance area: the bucket dashboard, the bucket grid, All Patient, the
 *  patient compliance dashboard (bucket, device, tab, the Notes add page) and one device.
 *
 *  Several pages name the new UI's device page as their twin. The switch back from the new
 *  UI takes the first one, so `devices/:deviceId` (no other parameter) comes first. */
export const compliancePages: ClassicPage[] = [
  {
    path: COMPLIANCE,
    title: "Compliance Dashboard",
    newPath: "/app/compliance",
    lazy: () => import("./ComplianceDashboard").then((m) => m.ComplianceDashboard),
  },
  { path: `${COMPLIANCE}/devices/:deviceId`, title: "Patient Compliance", newPath: DEVICE_TWIN, lazy: device },
  { path: `${COMPLIANCE}/devices/:deviceId/:tab`, title: "Patient Compliance", newPath: DEVICE_TWIN, lazy: device },
  { path: `${COMPLIANCE}/devices/:deviceId/internalNotes/add`, title: "Patient Compliance", newPath: DEVICE_TWIN, lazy: device },
  { path: `${COMPLIANCE}/complianceList`, title: "Compliance List", lazy: () => import("./ComplianceList").then((m) => m.ComplianceList) },
  { path: `${COMPLIANCE}/complianceList/:bucketId`, title: "Compliance List", lazy: () => import("./ComplianceList").then((m) => m.ComplianceList) },
  {
    path: `${COMPLIANCE}/patientSearch`,
    title: "All Patient",
    lazy: () => import("./CompliancePatientSearch").then((m) => m.CompliancePatientSearch),
  },
  { path: PCD, title: "Patient Compliance Dashboard", lazy: dashboard },
  { path: `${PCD}/:bucketId`, title: "Patient Compliance Dashboard", lazy: dashboard },
  { path: `${PCD}/:bucketId/:deviceId`, title: "Patient Compliance Dashboard", newPath: DEVICE_TWIN, lazy: dashboard },
  { path: `${PCD}/:bucketId/:deviceId/:tab`, title: "Patient Compliance Dashboard", newPath: DEVICE_TWIN, lazy: dashboard },
  { path: `${PCD}/:bucketId/:deviceId/internalNotes/add`, title: "Patient Compliance Dashboard", newPath: DEVICE_TWIN, lazy: dashboard },
];
