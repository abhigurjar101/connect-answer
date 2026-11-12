export type PrincipalKind = "staff" | "client";

export interface Principal {
  userId: string;
  email: string;
  kind: PrincipalKind;
  tenantIds: string[];
}

export const DEV_STAFF: Principal = {
  userId: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
  email: "staff@example.test",
  kind: "staff",
  tenantIds: [],
};

export const DEV_CLIENT: Principal = {
  userId: "33333333-3333-4333-8333-333333333333",
  email: "owner@example.test",
  kind: "client",
  tenantIds: ["11111111-1111-4111-8111-111111111111"],
};

export function devHeaders(principal: Principal): HeadersInit {
  return {
    "X-Connect-Dev-Kind": principal.kind,
    "X-Connect-Dev-User-Id": principal.userId,
    "X-Connect-Dev-Email": principal.email,
    "X-Connect-Dev-Tenant-Ids": principal.tenantIds.join(","),
  };
}

export interface EntraStaffConfig {
  tenantId: string;
  clientId: string;
  redirectUri: string;
}

export function entraAuthorizeUrl(config: EntraStaffConfig): string {
  const query = new URLSearchParams({
    client_id: config.clientId,
    response_type: "code",
    redirect_uri: config.redirectUri,
    scope: "openid profile email",
  });
  return `https://login.microsoftonline.com/${config.tenantId}/oauth2/v2.0/authorize?${query.toString()}`;
}
