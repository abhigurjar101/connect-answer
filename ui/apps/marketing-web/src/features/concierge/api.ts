/** Calls to the concierge module of the API (`/api/v1/concierge/*`). */

import { env } from "../../lib/env";

const apiBase = env.apiBaseUrl;

export const CONTACT_FALLBACK = {
  email: "sales@connectanswer.com",
  phone: "(703) 629-7311",
};

export const FALLBACK_TEXT = `You can reach the team at ${CONTACT_FALLBACK.email} or ${CONTACT_FALLBACK.phone}.`;

async function errorMessage(response: Response, fallback: string): Promise<string> {
  try {
    const body: unknown = await response.json();
    if (body && typeof body === "object") {
      const error = (body as { error?: unknown }).error;
      if (typeof error === "string") return error;
      if (error && typeof error === "object") {
        const message = (error as { message?: unknown }).message;
        if (typeof message === "string") return message;
      }
      const detail = (body as { detail?: unknown }).detail;
      if (typeof detail === "string") return detail;
    }
  } catch {
    // Not JSON; fall through to the generic message.
  }
  return fallback;
}

export interface LeadInput {
  name: string;
  email: string;
  company: string;
  message: string;
  /** Hidden field that only bots fill in. */
  website: string;
}

export async function submitLead(input: LeadInput): Promise<void> {
  const response = await fetch(`${apiBase}/api/v1/concierge/lead`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(input),
  });
  if (!response.ok) {
    throw new Error(await errorMessage(response, `That didn't send. ${FALLBACK_TEXT}`));
  }
}
