import { Closing, Rollout, Testimonials, Trust } from "./components/Company";
import { PageHero, PageLayout } from "./components/PageLayout";
import { ClientLogos, Modules } from "./components/Platform";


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
