import { createQueryClient } from "@connect/cache-policy";

/** The one TanStack Query client for main-web (memory only, decision 003). */
export const queryClient = createQueryClient();
