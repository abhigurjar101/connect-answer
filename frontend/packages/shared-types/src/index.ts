export interface Tenant {
  id: string;
  name: string;
  slug: string;
  healthcare_enabled: boolean;
  created_at: string;
  code: string;
  organization_type: string;
  lifecycle_status: string;
}

export interface TenantList {
  items: Tenant[];
  next_cursor: string | null;
}

export interface Membership {
  id: string;
  tenant_id: string;
  user_id: string;
  role: string;
  created_at: string;
}

export interface ApiErrorBody {
  error: {
    code: string;
    message: string;
  };
}
