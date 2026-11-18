import { CallMe } from "./components/CallMe";
import { Closing } from "./components/Company";
import { Explore } from "./components/Explore";
import { Hero, OrderProof } from "./components/Hero";
import { PageLayout } from "./components/PageLayout";
import { ProofStrip } from "./components/Platform";
import { Workforce } from "./components/Workforce";

import "./home.css";

/** The public home page. The platform, team, customers, and company have their own pages. */
export function HomePage() {
  return (
    <PageLayout>
      <Hero />
      <OrderProof />
      <ProofStrip />
      <Workforce />
      <Explore />
      <CallMe />
      <Closing />
    </PageLayout>
  );
}
