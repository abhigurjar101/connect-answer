import { onCLS, onINP, onLCP, type Metric } from "web-vitals";

import { reportVital } from "./index";

/** Reports LCP, INP and CLS through `reportVital` (decision 008). Call once per page load. */
export function startWebVitals(): void {
  const send = (metric: Metric) => reportVital(metric.name, metric.value, { rating: metric.rating });
  onLCP(send);
  onINP(send);
  onCLS(send);
}
