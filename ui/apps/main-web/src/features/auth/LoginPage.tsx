import { BffLoginPage } from "./BffLoginPage";

/** What another page passes when it sends the person here. */
export interface LoginLocationState {
  from?: string;
  notice?: string;
}

/** The sign-in page: through the BFF and Hydra, the only way in (decision D32). */
export function LoginPage() {
  return <BffLoginPage />;
}
