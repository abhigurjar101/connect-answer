/** Small framework-free helpers shared by the web apps and mobile. */

export function joinUrl(base: string, path: string): string {
  const left = base.endsWith("/") ? base.slice(0, -1) : base;
  const right = path.startsWith("/") ? path : `/${path}`;
  return `${left}${right}`;
}

/** Drops trailing slashes, so `${base}/path` never doubles them. */
export function trimTrailingSlashes(value: string): string {
  return value.replace(/\/+$/, "");
}

/** A postal address as the API sends it. */
export interface PostalAddress {
  line1: string;
  line2: string;
  city: string;
  state: string;
  postal_code: string;
}

/** One line for an address: "1 Main St, Suite 2 · Richmond, VA 23220". */
export function formatAddress(address: PostalAddress): string {
  const street = [address.line1, address.line2].filter(Boolean).join(", ");
  const place = [address.city, [address.state, address.postal_code].filter(Boolean).join(" ")]
    .filter(Boolean)
    .join(", ");
  return [street, place].filter(Boolean).join(" · ");
}

/** "already registered" becomes "Already registered." */
export function asSentence(text: string): string {
  if (!text) return text;
  const upper = text.charAt(0).toUpperCase() + text.slice(1);
  return /[.!?]$/.test(upper) ? upper : `${upper}.`;
}
