import { QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";

import { queryClient } from "./queryClient";
import { SessionProvider, sessionStore } from "./session";

export function AppProviders({ children }: { children: ReactNode }) {
  return (
    <QueryClientProvider client={queryClient}>
      <SessionProvider store={sessionStore}>{children}</SessionProvider>
    </QueryClientProvider>
  );
}
