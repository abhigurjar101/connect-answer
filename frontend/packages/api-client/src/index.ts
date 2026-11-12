import type { ApiErrorBody, Membership, Tenant, TenantList } from "@connect/shared-types";

import { joinUrl } from "@connect/utilities";

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;

  constructor(status: number, code: string, message: string) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

export class ApiClient {
  constructor(
    private readonly baseUrl: string,
    private readonly headers: () => HeadersInit,
  ) {}

  listTenants(): Promise<TenantList> {
    return this.request<TenantList>("/api/v1/tenants");
  }

  createTenant(input: {
    name: string;
    slug: string;
    healthcare_enabled: boolean;
  }): Promise<Tenant> {
    return this.request<Tenant>("/api/v1/tenants", {
      method: "POST",
      body: JSON.stringify(input),
    });
  }

  addMembership(
    tenantId: string,
    input: { user_id: string; role: string },
  ): Promise<Membership> {
    return this.request<Membership>(`/api/v1/tenants/${tenantId}/memberships`, {
      method: "POST",
      body: JSON.stringify(input),
    });
  }

  private async request<T>(path: string, init: RequestInit = {}): Promise<T> {
    const headers = new Headers(this.headers());
    headers.set("content-type", "application/json");
    const response = await fetch(joinUrl(this.baseUrl, path), { ...init, headers });
    if (!response.ok) {
      const body = (await response.json()) as Partial<ApiErrorBody>;
      throw new ApiError(
        response.status,
        body.error?.code ?? "error",
        body.error?.message ?? response.statusText,
      );
    }
    return (await response.json()) as T;
  }
}
