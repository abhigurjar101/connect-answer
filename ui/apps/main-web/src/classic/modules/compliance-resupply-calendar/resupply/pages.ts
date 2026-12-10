import type { ClassicPage } from "../../../registry/types";

export const RESUPPLY = "/classic/resupply";

const MANAGEMENT = `${RESUPPLY}/resupplyPtientManagement`;
const ORDER = `${MANAGEMENT}/:contactId/:cycleId`;
const CYCLE_TWIN = "/app/resupply/cycles/:cycleId";

const management = () => import("./PatientManagement").then((m) => m.PatientManagement);

/** One resupply order's screen on one of its old tabs (and Order History, a dialog). */
const orderPage = (path: string): ClassicPage => ({
  path,
  title: "Resupply Order Management",
  newPath: CYCLE_TWIN,
  crumbs: [
    { label: "Resupply", to: RESUPPLY },
    { label: "Resupply Orders", to: MANAGEMENT },
  ],
  lazy: management,
});

/**
 * The old Resupply area: the dashboard of buckets, a bucket's grid, the resupply orders
 * list and one order's patient management screen (Contact Patient, Notes, Documents, Edit
 * Detail, Order History), plus the enrolment ("Resupply Patient") page.
 */
export const resupplyPages: ClassicPage[] = [
  {
    path: RESUPPLY,
    title: "Resupply Dashboard",
    newPath: "/app/resupply",
    lazy: () => import("./ResupplyDashboard").then((m) => m.ResupplyDashboard),
  },
  {
    path: `${RESUPPLY}/buckets`,
    title: "Resupply Bucket",
    newPath: "/app/resupply",
    crumbs: [{ label: "Resupply", to: RESUPPLY }],
    lazy: () => import("./ResupplyBucketList").then((m) => m.ResupplyBucketList),
  },
  {
    path: `${RESUPPLY}/buckets/:bucketTypeCd`,
    title: "Resupply Bucket",
    newPath: "/app/resupply",
    crumbs: [{ label: "Resupply", to: RESUPPLY }],
    lazy: () => import("./ResupplyBucketList").then((m) => m.ResupplyBucketList),
  },
  {
    path: MANAGEMENT,
    title: "Resupply Patient Management",
    newPath: "/app/resupply",
    crumbs: [{ label: "Resupply", to: RESUPPLY }],
    lazy: () => import("./ResupplyOrderList").then((m) => m.ResupplyOrderList),
  },
  // Before the order pages: the new UI's cycle link opens here first (the order pages need
  // the patient's id too, which that link does not carry).
  {
    path: `${RESUPPLY}/cycles/:cycleId`,
    title: "Resupply Order Management",
    newPath: CYCLE_TWIN,
    crumbs: [{ label: "Resupply", to: RESUPPLY }],
    lazy: () => import("./CycleRedirect").then((m) => m.CycleRedirect),
  },
  orderPage(ORDER),
  orderPage(`${ORDER}/contactPatient`),
  orderPage(`${ORDER}/contactPatient/editFlg`),
  orderPage(`${ORDER}/resupplyNotes`),
  orderPage(`${ORDER}/resupplyNotes/:noteId`),
  orderPage(`${ORDER}/resupplyDocuments`),
  orderPage(`${ORDER}/editDetail`),
  orderPage(`${ORDER}/editDetail/editFlg`),
  orderPage(`${ORDER}/orderHistory`),
  {
    path: `${RESUPPLY}/enrolments/:enrolmentId`,
    title: "Resupply Patient",
    newPath: "/app/resupply/enrolments/:enrolmentId",
    crumbs: [{ label: "Resupply", to: RESUPPLY }],
    lazy: () => import("./EnrolmentPage").then((m) => m.EnrolmentPage),
  },
];
