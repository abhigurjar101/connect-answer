import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef } from "react";
import { useLocation, useNavigate } from "react-router";

import { CLASSIC_HOME, classicRouteMap, NEW_HOME } from "../../classic/registry";
import { useSession } from "../session";
import {
  loadPreference,
  localPreference,
  saveChoice,
  saveOrganizationDefault,
  type UiMode,
  type UiPreference,
} from "./preference";

const queryKey = (userId: string) => ["me", "preferences", userId] as const;

/** Where the same work is in the other look, or that look's home page. */
export function equivalentPath(target: UiMode, pathname: string): string {
  if (target === "classic") return classicRouteMap.toClassic(pathname) ?? CLASSIC_HOME;
  return classicRouteMap.toNew(pathname) ?? NEW_HOME;
}

/** The person's look of the workspace, and the ways to change it. */
export function useUiMode() {
  const { session } = useSession();
  const userId = session?.user.id ?? "";
  const client = useQueryClient();
  const query = useQuery({
    queryKey: queryKey(userId),
    enabled: Boolean(userId),
    queryFn: () => loadPreference(userId),
    placeholderData: () => localPreference(userId),
    staleTime: 5 * 60_000,
    retry: false,
  });
  const preference: UiPreference = query.data ?? localPreference(userId);

  const choose = useMutation({
    mutationFn: (mode: UiMode) => saveChoice(userId, mode, preference),
    onMutate: (mode) => {
      client.setQueryData<UiPreference>(queryKey(userId), { ...preference, mode, chosen: mode });
    },
    onSuccess: (found) => client.setQueryData(queryKey(userId), found),
    onError: () => client.setQueryData(queryKey(userId), preference),
  });

  const setDefault = useMutation({
    mutationFn: (mode: UiMode | null) => saveOrganizationDefault(userId, mode),
    onSuccess: (found) => client.setQueryData(queryKey(userId), found),
  });

  return {
    preference,
    /** False until the server (or, offline, this browser's copy) has answered. */
    settled: !query.isPlaceholderData && !query.isPending,
    choose: (mode: UiMode) => choose.mutateAsync(mode),
    choosing: choose.isPending,
    setOrganizationDefault: (mode: UiMode | null) => setDefault.mutateAsync(mode),
  };
}

/**
 * Opening a shell whose look the person did not choose sends them to the same page in the
 * look they chose, once, when they arrive. A page with no equivalent stays where it is, so a
 * link always opens.
 */
export function useUiModeEntry(shell: UiMode) {
  const { preference, settled } = useUiMode();
  const { pathname, search, hash } = useLocation();
  const navigate = useNavigate();
  const decided = useRef(false);

  useEffect(() => {
    if (decided.current || !settled) return;
    decided.current = true;
    if (preference.mode === shell) return;
    const target =
      shell === "new" ? classicRouteMap.toClassic(pathname) : classicRouteMap.toNew(pathname);
    if (target) void navigate(`${target}${search}${hash}`, { replace: true });
  }, [settled, preference.mode, shell, pathname, search, hash, navigate]);
}
