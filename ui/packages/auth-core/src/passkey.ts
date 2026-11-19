/**
 * Passkeys in the browser (D40). The server sends WebAuthn options as JSON with binary
 * values in base64url; these turn them into what `navigator.credentials` takes, and the
 * credential it returns back into JSON for the server. Written out rather than relying on
 * `PublicKeyCredential.parseCreationOptionsFromJSON`, which older Safari lacks.
 */

type Json = Record<string, unknown>;

export function toBase64Url(buffer: ArrayBuffer): string {
  const bytes = new Uint8Array(buffer);
  let text = "";
  for (const byte of bytes) text += String.fromCharCode(byte);
  return btoa(text).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

export function fromBase64Url(value: string): ArrayBuffer {
  const padded = value.replace(/-/g, "+").replace(/_/g, "/") + "===".slice((value.length + 3) % 4);
  const text = atob(padded);
  const bytes = new Uint8Array(text.length);
  for (let index = 0; index < text.length; index += 1) bytes[index] = text.charCodeAt(index);
  return bytes.buffer;
}

function descriptors(list: unknown): PublicKeyCredentialDescriptor[] | undefined {
  if (!Array.isArray(list)) return undefined;
  return list.map((item: Json) => ({
    type: "public-key",
    id: fromBase64Url(String(item.id)),
    transports: Array.isArray(item.transports) ? (item.transports as AuthenticatorTransport[]) : undefined,
  }));
}

export function creationOptions(json: Json): PublicKeyCredentialCreationOptions {
  const user = json.user as Json;
  return {
    ...(json as unknown as PublicKeyCredentialCreationOptions),
    challenge: fromBase64Url(String(json.challenge)),
    user: { ...(user as unknown as PublicKeyCredentialUserEntity), id: fromBase64Url(String(user.id)) },
    excludeCredentials: descriptors(json.excludeCredentials),
  };
}

export function requestOptions(json: Json): PublicKeyCredentialRequestOptions {
  return {
    ...(json as unknown as PublicKeyCredentialRequestOptions),
    challenge: fromBase64Url(String(json.challenge)),
    allowCredentials: descriptors(json.allowCredentials),
  };
}

function credentialJson(credential: PublicKeyCredential): Json {
  const response = credential.response as AuthenticatorAttestationResponse & AuthenticatorAssertionResponse;
  const body: Json = { clientDataJSON: toBase64Url(response.clientDataJSON) };
  if ("attestationObject" in response && response.attestationObject) {
    body.attestationObject = toBase64Url(response.attestationObject);
    body.transports = typeof response.getTransports === "function" ? response.getTransports() : [];
  }
  if ("signature" in response && response.signature) {
    body.authenticatorData = toBase64Url(response.authenticatorData);
    body.signature = toBase64Url(response.signature);
    if (response.userHandle) body.userHandle = toBase64Url(response.userHandle);
  }
  return {
    id: credential.id,
    rawId: toBase64Url(credential.rawId),
    type: credential.type,
    response: body,
    authenticatorAttachment: credential.authenticatorAttachment ?? undefined,
    clientExtensionResults: credential.getClientExtensionResults(),
  };
}

/** Whether this browser can make and use passkeys at all. */
export function passkeysSupported(): boolean {
  return typeof window !== "undefined" && typeof window.PublicKeyCredential === "function" && !!navigator.credentials;
}

/** The person cancelled, or the device said no: not an error worth more than a line. */
export function passkeyCancelled(caught: unknown): boolean {
  return caught instanceof DOMException && (caught.name === "NotAllowedError" || caught.name === "AbortError");
}

/** Makes a new passkey on this device. Rejects with a DOMException when cancelled. */
export async function createPasskey(options: Json): Promise<Json> {
  const made = await navigator.credentials.create({ publicKey: creationOptions(options) });
  if (!made) throw new DOMException("No passkey was made.", "NotAllowedError");
  return credentialJson(made as PublicKeyCredential);
}

/** Asks the device for one of its passkeys for this site, signed over the challenge. */
export async function getPasskey(options: Json): Promise<Json> {
  const found = await navigator.credentials.get({ publicKey: requestOptions(options) });
  if (!found) throw new DOMException("No passkey was chosen.", "NotAllowedError");
  return credentialJson(found as PublicKeyCredential);
}
