import { guarded } from "../../lib/access";
import { apiCall } from "../../lib/api";

/** Video visits: staff start one from a patient's record or an appointment; the patient
 *  joins from the secure link sent to them. Off until Twilio Video is set up. */

export interface VideoVisit {
  id: string;
  contact_id: string;
  appointment_id: string | null;
  status: "open" | "ended" | string;
  created_at: string;
  created_by: string;
  joined_at: string | null;
  ended_at: string | null;
}

export interface VideoVisits {
  available: boolean;
  visits: VideoVisit[];
}

export interface VideoStarted {
  visit: VideoVisit;
  link: string;
  sent: boolean;
}

export interface VideoPass {
  room: string;
  token: string;
  identity: string;
  simulated: boolean;
}

export type SendBy = "text" | "email" | "none";

const base = (tenantId: string) => `/tenants/${tenantId}/portal/video-visits`;
const run = <T>(what: string, call: () => Promise<T>) => guarded("portal.video", what, call);

export const fetchVideoVisits = (tenantId: string, filter: { contact_id?: string; appointment_id?: string }) => {
  const query = Object.entries(filter)
    .filter(([, value]) => value)
    .map(([key, value]) => `${key}=${encodeURIComponent(String(value))}`)
    .join("&");
  return guarded("portal.video", "video visits", () => apiCall<VideoVisits>(`${base(tenantId)}${query ? `?${query}` : ""}`));
};

export const startVideoVisit = (tenantId: string, body: { contact_id: string; appointment_id: string | null; send_by: SendBy }) =>
  run("starting a video visit", () => apiCall<VideoStarted>(base(tenantId), { method: "POST", body }));

export const newVideoLink = (tenantId: string, visitId: string, sendBy: SendBy) =>
  run("a new video link", () => apiCall<VideoStarted>(`${base(tenantId)}/${visitId}/link`, { method: "POST", body: { send_by: sendBy } }));

export const joinVideoVisit = (tenantId: string, visitId: string) =>
  run("joining the video visit", () => apiCall<VideoPass>(`${base(tenantId)}/${visitId}/join`, { method: "POST" }));

export const endVideoVisit = (tenantId: string, visitId: string) =>
  run("ending the video visit", () => apiCall<VideoVisit>(`${base(tenantId)}/${visitId}/end`, { method: "POST" }));

export const patientJoinVideo = (tenantId: string, token: string) =>
  apiCall<VideoPass>(`/public/video/${tenantId}/join`, { method: "POST", body: { token } });
