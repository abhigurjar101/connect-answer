import { Closing, Leadership, Rollout, Testimonials, Trust } from "./components/Company";
import { Roster } from "./components/Explore";
import { PageHero, PageLayout } from "./components/PageLayout";
import { ClientLogos, Modules } from "./components/Platform";
import { workforceCount } from "./workforce";

import "./home.css";

/** Inner public pages. Each opens with its own colour. */

export function PlatformPage() {
  return (
    <PageLayout title="Platform">
      <PageHero
        tone="night"
        eyebrow="The platform"
        lede="Intake, scheduling, compliance, orders, CRM, and reporting share one record, so nothing is typed twice."
      >
        Everything a DME runs, <em>in one system.</em>
      </PageHero>
      <Modules />
      <Rollout />
      <Trust />
      <Closing />
    </PageLayout>
  );
}

export function EmployeesPage() {
  return (
    <PageLayout title="AI employees">
      <PageHero
        tone="clay"
        eyebrow="AI employees for DME, medical and business teams"
        lede="They work inside Connect Answer, on the same order your staff see, and hand off to a person when the work calls for one."
      >
        {workforceCount} AI employees. <em>One job each.</em>
      </PageHero>
      <Roster />
      <Closing />
    </PageLayout>
  );
}

export function CustomersPage() {
  return (
    <PageLayout title="Customers">
      <PageHero
        tone="plum"
        eyebrow="Customers"
        lede="DME suppliers, sleep providers, and imaging groups, in their own words."
      >
        Results, <em>in their words.</em>
      </PageHero>
      <ClientLogos />
      <Testimonials />
      <Closing />
    </PageLayout>
  );
}

export function CompanyPage() {
  return (
    <PageLayout title="Company">
      <PageHero
        tone="cocoa"
        eyebrow="Company"
        lede="More than 55 years of healthcare experience on the management team, including more than 40 in DME."
      >
        The people behind <em>Connect Answer.</em>
      </PageHero>
      <Leadership />
      <Closing />
    </PageLayout>
  );
}
