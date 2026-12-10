/** The old screens' timezone names and the IANA names the API keeps. */
export const ZONES: [label: string, iana: string][] = [
  ["Eastern", "America/New_York"],
  ["Central", "America/Chicago"],
  ["Mountain", "America/Denver"],
  ["Arizona", "America/Phoenix"],
  ["Pacific", "America/Los_Angeles"],
  ["Alaska", "America/Anchorage"],
  ["Hawaii", "Pacific/Honolulu"],
];

/** "Eastern" for America/New_York; an unknown name is shown as it is. */
export function zoneLabel(iana: string): string {
  return ZONES.find(([, name]) => name === iana)?.[0] ?? iana;
}

/** America/New_York for "Eastern"; an IANA name is kept; empty stays empty. */
export function zoneName(label: string): string {
  return ZONES.find(([shown]) => shown === label)?.[1] ?? label;
}

export const ZONE_OPTIONS = ZONES.map(([label, iana]) => ({ value: iana, label }));
