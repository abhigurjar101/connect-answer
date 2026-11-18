/**
 * Copy and sample data for the public landing page.
 *
 * Everything shown in product previews is invented sample data. Keep it free of
 * real patient, customer, or partner content.
 */

import centennialLogo from "./assets/clients/centennial-medical-group.png";
import connectDmeLogo from "./assets/clients/connect-dme.png";
import emsLogo from "./assets/clients/ems-medical-management.png";
import greenImagingLogo from "./assets/clients/green-imaging.png";
import homeSleepLogo from "./assets/clients/homesleep.png";
import davePhoto from "./assets/team/dave-patel.jpg";
import milanPhoto from "./assets/team/milan-kalola.jpg";
import sarveshPhoto from "./assets/team/sarvesh-patel.jpg";
import stevenPhoto from "./assets/team/steven-baker.jpg";
import orthomotionLogo from "./assets/clients/orthomotion-technology.png";
import rapidHstLogo from "./assets/clients/rapid-hst.png";

export type Tone = "ok" | "flag" | "info";

/** Client logos for the "Trusted by" row under the hero, in display order. */
export const clientLogos = [
  { name: "Green Imaging", src: greenImagingLogo, width: 190, height: 42 },
  { name: "HomeSleep LLC", src: homeSleepLogo, width: 190, height: 48 },
  { name: "Centennial Medical Group", src: centennialLogo, width: 192, height: 70 },
  { name: "EMS Medical Management", src: emsLogo, width: 190, height: 48 },
  { name: "OrthoMotion Technology", src: orthomotionLogo, width: 190, height: 44 },
  { name: "RapidHST", src: rapidHstLogo, width: 172, height: 70 },
];

export const proofStats = [
  { value: "55+", label: "years of healthcare experience on the management team" },
  { value: "40+", label: "years in DME from our VP of Business Development" },
  { value: "7+", label: "hospital systems served" },
  { value: "23", label: "AI employee roles for DME and medical teams" },
];

/** Company contact details, as published on connectanswer.com. */
export const contact = {
  email: "sales@connectanswer.com",
  phones: ["888-928-1363", "(703) 629-7311"],
  address: "14440 Cherry Lane Ct, Suite 115, Laurel, MD 20707",
};

/** Set VITE_CONTACT_URL to a scheduling link to replace the email fallback. */
export const contactHref: string =
  import.meta.env.VITE_CONTACT_URL ?? `mailto:${contact.email}?subject=Intro%20call`;

/** Customer quotes, excerpted word for word from connectanswer.com. */
export const testimonials: { quote: string; name: string; company: string; logo?: string }[] = [
  {
    quote:
      "Connect Answer has helped us streamline our processes, reduce mistakes, and accelerate reimbursement – I can’t speak highly enough of their team and their dedication to delivering solutions tailored to our needs.",
    name: "Luke Sterling",
    company: "Connect DME",
    logo: connectDmeLogo,
  },
  {
    quote:
      "Connect Answer has been a tremendous resource for turning what was once information into data and giving us and our clients visibility into patient progress throughout the lifecycle of an imaging order.",
    name: "Cristin Dickerson, MD",
    company: "Green Imaging",
    logo: greenImagingLogo,
  },
  {
    quote:
      "Partnering with Connect Answer has truly been a game-changer for our business, and we are deeply grateful for the collaboration and ongoing support.",
    name: "Joseph Pignataro",
    company: "HomeSleep LLC",
    logo: homeSleepLogo,
  },
  {
    quote:
      "Their ability to tailor solutions to specific business needs makes them the ideal partner for any organization looking to elevate performance and drive results.",
    name: "Nyika Wright, Executive Vice President",
    company: "Baxter Technology",
  },
  {
    quote:
      "More than just a service provider, Connect Answer has been a trusted partner that consistently goes above and beyond.",
    name: "Lisa Cummings",
    company: "Regional Home Care",
  },
];

/** The inner pages. Each has its own colour, used by its hero and its home-page card. */
export const pageLinks = [
  {
    href: "/platform",
    label: "Platform",
    tone: "night",
    blurb: "Six connected modules, how rollout works, and how data is protected.",
  },
  {
    href: "/ai-employees",
    label: "AI employees",
    tone: "clay",
    blurb: "Every role, grouped by the workflow it works in, with its current status.",
  },
  {
    href: "/customers",
    label: "Customers",
    tone: "plum",
    blurb: "What DME, sleep, and imaging teams say about working with us.",
  },
  {
    href: "/company",
    label: "Company",
    tone: "cocoa",
    blurb: "The people behind Connect Answer and who to talk to about what.",
  },
] as const;

export const navLinks = pageLinks;

export const heroOrder = {
  title: "CPAP setup order",
  source: "Sleep clinic referral, 4 pages",
  fields: [
    { label: "Equipment", value: "CPAP with heated humidifier", tone: "ok" },
    { label: "Coverage", value: "Eligibility verified", tone: "ok" },
    { label: "Medical necessity", value: "Sleep study on file", tone: "ok" },
    { label: "Prescription", value: "Signature missing", tone: "flag" },
  ] satisfies { label: string; value: string; tone: Tone }[],
  /** The faxed page the flag came from, drawn as a sketch. */
  page: {
    label: "Fax page 2 of 4",
    read: "CPAP, heated humidifier",
    missing: "Prescriber signature",
  },
  reason:
    "Page 2 has the prescriber's printed name, but the signature line is blank. The payer needs a signed order.",
  next: "Signature requested from the clinic. Sent to staff.",
  steps: ["Received", "Read", "Verified", "Scheduled"],
  activeStep: 2,
};

export type PlatformModule = {
  id: string;
  name: string;
  headline: string;
  body: string;
  capabilities: string[];
  preview: { label: string; status: string; tone: Tone }[];
};

export const platformModules: PlatformModule[] = [
  {
    id: "intake",
    name: "AI-assisted intake",
    headline: "Intake that reads the paperwork first.",
    body: "Referrals are checked for completeness before they reach your team, so staff time goes to the cases that need a person.",
    capabilities: [
      "Medical necessity review support",
      "Insurance and eligibility verification",
      "Missing information identified",
      "Exceptions flagged for staff follow-up",
    ],
    preview: [
      { label: "Order 1042 · CPAP setup", status: "Eligibility verified", tone: "ok" },
      { label: "Order 1043 · Oxygen concentrator", status: "Needs signature", tone: "flag" },
      { label: "Order 1044 · Nebulizer", status: "Ready to schedule", tone: "info" },
    ],
  },
  {
    id: "scheduling",
    name: "Scheduling",
    headline: "Scheduling that follows your rules.",
    body: "A configurable scheduling module built for the way DME setups, deliveries, and follow-ups are actually coordinated.",
    capabilities: [
      "Scheduling workflow management",
      "Workflows customized to your operation",
      "Coordination with intake and orders",
      "Organization-specific requirements",
    ],
    preview: [
      { label: "Tue 9:30 · In-home setup", status: "Confirmed", tone: "ok" },
      { label: "Tue 11:00 · Mask refit", status: "Awaiting patient", tone: "info" },
      { label: "Wed 2:15 · Delivery", status: "Route conflict", tone: "flag" },
    ],
  },
  {
    id: "compliance",
    name: "Interactive Compliance",
    headline: "PAP compliance without the chase.",
    body: "Monitor therapy compliance, see which patients need follow-up, and work them through clear buckets instead of spreadsheets.",
    capabilities: [
      "PAP therapy compliance monitoring",
      "Compliance exception identification",
      "Work bucket management",
      "Patient engagement and follow-up",
    ],
    preview: [
      { label: "Usage below threshold", status: "12 patients", tone: "flag" },
      { label: "High mask leak", status: "5 patients", tone: "flag" },
      { label: "On track this period", status: "148 patients", tone: "ok" },
    ],
  },
  {
    id: "orders",
    name: "Order management",
    headline: "One order, from intake to claim.",
    body: "Follow every order through its operational steps, with the claim submission workflow connected to the same record.",
    capabilities: [
      "Order workflow management",
      "Coordination of operational activity",
      "Order processing support",
      "Claim submission workflow support",
    ],
    preview: [
      { label: "Order 1042 · CPAP setup", status: "Scheduled", tone: "ok" },
      { label: "Order 1038 · Resupply", status: "Shipped", tone: "ok" },
      { label: "Order 1031 · Hospital bed", status: "Claim in review", tone: "info" },
    ],
  },
  {
    id: "crm",
    name: "Integrated CRM",
    headline: "Relationships tied to real operations.",
    body: "Manage referral sources and contacts with the operational context beside them, not in a separate tool.",
    capabilities: [
      "Contact and relationship management",
      "Connected to operational workflows",
      "Relevant information in one view",
      "Coordinated customer activity",
    ],
    preview: [
      { label: "Sleep clinic · referral source", status: "Follow-up due", tone: "info" },
      { label: "Pulmonology group", status: "9 referrals this month", tone: "ok" },
      { label: "Home health agency", status: "No contact in 60 days", tone: "flag" },
    ],
  },
  {
    id: "reporting",
    name: "Reporting and BI",
    headline: "Operations and finance on one page.",
    body: "Operational and financial reporting drawn from the same connected data, so leadership sees the business as a whole.",
    capabilities: [
      "Operational reporting",
      "Financial reporting",
      "Consolidated business information",
      "Visibility into performance",
    ],
    preview: [
      { label: "Intake turnaround", status: "By location", tone: "info" },
      { label: "Compliance by period", status: "By payer", tone: "info" },
      { label: "Orders to claims", status: "By week", tone: "info" },
    ],
  },
];

export type RoleStatus = "In pilot" | "Next up" | "Roadmap";

export const statusTone: Record<RoleStatus, Tone> = {
  "In pilot": "ok",
  "Next up": "flag",
  Roadmap: "info",
};

export const rolloutSteps = [
  { title: "Understand", body: "We learn the systems and workflows you run today." },
  { title: "Prioritize", body: "Together we name the operational problems worth solving first." },
  { title: "Choose a start", body: "Pick one workflow or module to begin with." },
  { title: "Check the fit", body: "We evaluate the integrations that workflow depends on." },
  { title: "Implement", body: "The agreed solution goes live for that workflow." },
  { title: "Validate", body: "Confirm it works and that the results are what you expected." },
  { title: "Expand", body: "Add the next workflow or module when you are ready." },
];

export const safeguards = [
  { title: "Tenant isolation", body: "Each organization's records are separated at the database level." },
  { title: "Access control", body: "User permissions decide who can see and do what." },
  { title: "Auditability", body: "Actions by people and AI employees leave a reviewable trail." },
  {
    title: "Agreements first",
    body: "A business associate agreement is signed before any real patient data is used.",
  },
];

export const leaders = [
  {
    name: "Dave Patel",
    photo: davePhoto,
    title: "Founder and Chief Executive Officer",
    topics: "Enterprise strategy, architecture, and implementation",
  },
  {
    name: "Sarvesh Patel",
    photo: sarveshPhoto,
    title: "Chief Operating Officer and Chief Information Officer",
    topics: "Operations, AI employees, automation, and AI partnerships",
  },
  {
    name: "Steven Baker",
    photo: stevenPhoto,
    title: "Vice President of Business Development",
    topics: "Business development and DME partnerships",
  },
  {
    name: "Milan Kalola",
    photo: milanPhoto,
    title: "Vice President of Client Services",
    topics: "Client services and ongoing support",
  },
];
