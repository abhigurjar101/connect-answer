import { useToast } from "@connect/ui-web";
import { useCallback, useEffect, useRef, useState } from "react";
import { useSearchParams } from "react-router";

import { isNoAccess } from "../../lib/access";
import { messageOf } from "../../lib/api";

/**
 * The data side of the shared module screens: one page of a list searched on the server,
 * one record, and a save that says how it went. Each tells a refusal for want of a
 * permission (`NoAccessError`) apart from any other problem, so a screen can show the
 * "no access" notice naming the permission instead of an error.
 */

/** How many rows one page of a list shows. */
export const PAGE = 50;

export interface Page<T> {
  rows: T[];
  total: number;
}

export interface PageQuery<F> {
  q: string;
  offset: number;
  limit: number;
  filters: F;
}

/** Drops empty values so a route only gets the filters a person set. */
export function only<T extends Record<string, unknown>>(params: T): Partial<T> {
  const kept: Partial<T> = {};
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null || value === "" || value === false) continue;
    if (key === "offset" && value === 0) continue;
    kept[key as keyof T] = (typeof value === "string" ? value.trim() : value) as T[keyof T];
    if (kept[key as keyof T] === "") delete kept[key as keyof T];
  }
  return kept;
}

export interface Loaded<T> {
  data: T | null;
  error: string;
  /** Set when the person lacks the permission: the notice that names it. */
  noAccess: string;
  refresh: () => void;
  setData: (value: T) => void;
}

function useFailure() {
  const [error, setError] = useState("");
  const [noAccess, setNoAccess] = useState("");
  const fail = useCallback((caught: unknown) => {
    if (isNoAccess(caught)) setNoAccess(caught.message);
    else setError(messageOf(caught));
  }, []);
  const clear = useCallback(() => {
    setError("");
    setNoAccess("");
  }, []);
  return { error, noAccess, fail, clear };
}

/** One thing loaded once, and again when `key` changes. `load` may change every render. */
export function useLoad<T>(load: () => Promise<T>, key: unknown[] = []): Loaded<T> {
  const [data, setData] = useState<T | null>(null);
  const { error, noAccess, fail, clear } = useFailure();
  const latest = useRef(load);
  latest.current = load;
  const signature = JSON.stringify(key);

  const refresh = useCallback(() => {
    clear();
    latest
      .current()
      .then(setData)
      .catch(fail);
    // The signature stands for the key; the loader is read from the ref.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [signature, clear, fail]);

  useEffect(() => {
    setData(null);
    refresh();
  }, [refresh]);

  return { data, error, noAccess, refresh, setData };
}

export interface Paged<T, F> extends Loaded<Page<T>> {
  q: string;
  offset: number;
  limit: number;
  filters: F;
  find: (text: string) => void;
  filter: (patch: Partial<F>) => void;
  move: (offset: number) => void;
}

/** One page of a list, searched and filtered on the server. A new search or filter goes
 *  back to the first page. */
export function usePaged<T, F extends object>(
  load: (query: PageQuery<F>) => Promise<Page<T>>,
  initial: F,
  key: unknown[] = [],
  limit = PAGE,
): Paged<T, F> {
  const [q, setQ] = useState("");
  const [offset, setOffset] = useState(0);
  const [filters, setFilters] = useState<F>(initial);
  const loaded = useLoad(() => load({ q, offset, limit, filters }), [...key, q, offset, limit, filters]);
  return {
    ...loaded,
    q,
    offset,
    limit,
    filters,
    find: (text) => {
      setQ(text.trim());
      setOffset(0);
    },
    filter: (patch) => {
      setFilters((current) => ({ ...current, ...patch }));
      setOffset(0);
    },
    move: setOffset,
  };
}

export interface Saver {
  busy: boolean;
  /** Runs `work`; on success shows `done` and calls `after` with the answer. A failure
   *  is shown as an error toast (a refusal names the missing permission). With `confirm`,
   *  the person is asked first and nothing happens if they say no. */
  run: <R>(work: () => Promise<R>, done: string, options?: { after?: (answer: R) => void; confirm?: string }) => Promise<R | undefined>;
}

export function useSaver(): Saver {
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const run: Saver["run"] = async (work, done, options = {}) => {
    if (options.confirm && !window.confirm(options.confirm)) return undefined;
    setBusy(true);
    try {
      const answer = await work();
      if (done) toast.success(done);
      options.after?.(answer);
      return answer;
    } catch (caught: unknown) {
      toast.error(messageOf(caught));
      return undefined;
    } finally {
      setBusy(false);
    }
  };
  return { busy, run };
}

/** The open tab, kept in the address (`?tab=`) so a link or a reload opens it again. */
export function useTab<K extends string>(keys: readonly K[], fallback: K, param = "tab"): [K, (next: K) => void] {
  const [query, setQuery] = useSearchParams();
  const asked = query.get(param);
  const tab = keys.find((key) => key === asked) ?? fallback;
  const choose = (next: K) =>
    setQuery(
      (current) => {
        const copy = new URLSearchParams(current);
        if (next === fallback) copy.delete(param);
        else copy.set(param, next);
        return copy;
      },
      { replace: true },
    );
  return [tab, choose];
}
