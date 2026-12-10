/**
 * Single sign-on, one-time sign-in codes and the digital PIN (identity, final parity).
 * The person's own routes are under `/auth`; the organization's under `/tenants/{id}`.
 */
import { apiCall } from "../../lib/api";

const base = (tenantId: string) => `/tenants/${encodeURIComponent(tenantId)}`;

export type CodeChannel = "sms" | "email";

export interface SignInCodeStatus {
  sms_allowed: boolean;
  email_allowed: boolean;
  /** The person's way of getting codes; null when off. */
  channel: CodeChannel | null;
  phone_masked: string;
  email_masked: string;
  pending_channel: CodeChannel | null;
}

export const fetchSignInCodes = () => apiCall<SignInCodeStatus>("/auth/sign-in-codes");

export const startSignInCodes = (channel: CodeChannel, phone = "") =>
  apiCall<{ sent_to: string }>("/auth/sign-in-codes/start", { method: "POST", body: { channel, phone } });

export const confirmSignInCodes = (code: string) =>
  apiCall<SignInCodeStatus>("/auth/sign-in-codes/confirm", { method: "POST", body: { code } });

export const sendSignInCodesOff = () =>
  apiCall<{ sent_to: string }>("/auth/sign-in-codes/off/send", { method: "POST" });

export const turnOffSignInCodes = (code: string) =>
  apiCall<SignInCodeStatus>("/auth/sign-in-codes/off", { method: "POST", body: { code } });

export interface DigitalPinStatus {
  /** The organization asks for the PIN before signatures. */
  required: boolean;
  is_set: boolean;
  locked: boolean;
  set_at: string | null;
}

export const fetchDigitalPin = () => apiCall<DigitalPinStatus>("/auth/pin");

export const setDigitalPin = (pin: string, current = "") =>
  apiCall<DigitalPinStatus>("/auth/pin", { method: "PUT", body: { pin, current } });

export interface SignInOptions {
  sms_codes: boolean;
  email_codes: boolean;
  digital_pin: boolean;
  pin_lockout: number;
  pin_lockout_min: number;
  pin_lockout_max: number;
  updated_at: string | null;
}

export type SignInOptionsInput = Pick<SignInOptions, "sms_codes" | "email_codes" | "digital_pin" | "pin_lockout">;

export const fetchSignInOptions = (tenantId: string) =>
  apiCall<SignInOptions>(`${base(tenantId)}/sign-in-options`);

export const saveSignInOptions = (tenantId: string, body: SignInOptionsInput) =>
  apiCall<SignInOptions>(`${base(tenantId)}/sign-in-options`, { method: "PUT", body });

export interface SingleSignOn {
  enabled: boolean;
  idp_entity_id: string;
  idp_sso_url: string;
  idp_certificate: string;
  certificate_subject: string;
  certificate_expires_at: string | null;
  require_saml: boolean;
  sp_entity_id: string;
  acs_url: string;
  metadata_url: string;
  updated_at: string | null;
}

export type SingleSignOnInput = Pick<
  SingleSignOn,
  "enabled" | "idp_entity_id" | "idp_sso_url" | "idp_certificate" | "require_saml"
>;

export const fetchSingleSignOn = (tenantId: string) =>
  apiCall<SingleSignOn>(`${base(tenantId)}/single-sign-on`);

export const saveSingleSignOn = (tenantId: string, body: SingleSignOnInput) =>
  apiCall<SingleSignOn>(`${base(tenantId)}/single-sign-on`, { method: "PUT", body });

export interface PersonPin {
  user_id: string;
  locked: boolean;
}

export const fetchPeoplePins = (tenantId: string) => apiCall<PersonPin[]>(`${base(tenantId)}/people-pins`);

export const clearPersonPin = (tenantId: string, userId: string) =>
  apiCall<void>(`${base(tenantId)}/people/${encodeURIComponent(userId)}/pin`, { method: "DELETE" });
