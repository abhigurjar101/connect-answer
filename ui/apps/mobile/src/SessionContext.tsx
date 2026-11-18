import { createSessionContext } from "@connect/auth-core/react";
import Constants from "expo-constants";
import { createContext, useContext, useMemo, type ReactNode } from "react";
import { Platform } from "react-native";

import { readConfig } from "./config";
import { createMobileApi, createSessionStore, type Session } from "./session";
import type { ApiClient } from "@connect/api-client";

const { SessionProvider, useSession } = createSessionContext<Session>();
const ApiContext = createContext<ApiClient | null>(null);

export function AppProviders({ children }: { children: ReactNode }) {
  const { api, store } = useMemo(() => {
    const config = readConfig(Constants.expoConfig?.extra, Constants.expoConfig?.version);
    const client = createMobileApi(config, Platform.OS === "ios" ? "ios" : "android");
    return { api: client, store: createSessionStore(client) };
  }, []);
  return (
    <ApiContext.Provider value={api}>
      <SessionProvider store={store}>{children}</SessionProvider>
    </ApiContext.Provider>
  );
}

export function useApi(): ApiClient {
  const api = useContext(ApiContext);
  if (!api) throw new Error("useApi must be used within AppProviders");
  return api;
}

export { useSession };
