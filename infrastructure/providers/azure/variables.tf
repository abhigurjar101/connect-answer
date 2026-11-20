# Inputs for one environment. Values live in infrastructure/environments/<env>/terraform.tfvars.
# Defaults are the staging-sized, non-HA choices; production overrides them.

variable "environment" {
  description = "dev, stage or prod."
  type        = string

  validation {
    condition     = contains(["dev", "stage", "prod"], var.environment)
    error_message = "environment must be dev, stage or prod."
  }
}

variable "subscription_id" {
  type = string
}

variable "tenant_id" {
  type = string
}

variable "location" {
  description = "Confirm the region in ADR-004 §7 gate 1 (pgvector and zone-redundant HA availability: gate 3)."
  type        = string
}

variable "name_suffix" {
  description = "Appended to globally unique names (storage, Key Vault, ACR) if the plain name is taken."
  type        = string
  default     = ""
}

variable "tags" {
  type    = map(string)
  default = {}
}

# Network

variable "vnet_address_space" {
  type = list(string)
}

variable "aks_nodes_subnet_cidr" {
  type = string
}

variable "private_endpoints_subnet_cidr" {
  type = string
}

variable "build_agents_subnet_cidr" {
  description = "Subnet for the ACR Tasks agent pool that builds images inside the VNet, past the registry firewall. Empty: no pool."
  type        = string
  default     = ""
}

# AKS

variable "kubernetes_version" {
  type    = string
  default = "1.34"
}

variable "aks_sku_tier" {
  description = "Standard for the SLA-backed control plane (ADR-004 §4.3)."
  type        = string
  default     = "Standard"
}

variable "aks_system_vm_size" {
  type    = string
  default = "Standard_D2ds_v5"
}

variable "aks_system_min_count" {
  type    = number
  default = 3
}

variable "aks_system_max_count" {
  type    = number
  default = 3
}

variable "aks_user_vm_size" {
  type    = string
  default = "Standard_D4ds_v5"
}

variable "aks_user_min_count" {
  type    = number
  default = 3
}

variable "aks_user_max_count" {
  type    = number
  default = 6
}

variable "aks_admin_group_object_ids" {
  type = list(string)
}

# PostgreSQL

variable "postgres_sku_name" {
  type    = string
  default = "GP_Standard_D2ds_v5"
}

variable "postgres_storage_mb" {
  type    = number
  default = 262144
}

variable "postgres_high_availability" {
  type    = bool
  default = false
}

variable "postgres_geo_redundant_backup" {
  description = "ADR-004 §7 gate 9: decide before the production server is created."
  type        = bool
  default     = false
}

variable "postgres_backup_retention_days" {
  type    = number
  default = 35
}

variable "postgres_entra_admin_object_id" {
  type = string
}

variable "postgres_entra_admin_principal_name" {
  type = string
}

# Cache

variable "redis_sku_name" {
  description = "ADR-004 §7 gate 8: choose from the load test (Balanced_B1 / B3 / B5)."
  type        = string
  default     = "Balanced_B1"
}

variable "redis_high_availability" {
  type    = bool
  default = false
}

# Storage

variable "storage_replication_type" {
  type    = string
  default = "LRS"
}

variable "storage_customer_managed_key_id" {
  type    = string
  default = ""
}

variable "storage_customer_managed_key_identity_id" {
  type    = string
  default = ""
}

# Key Vault

variable "key_vault_sku_name" {
  type    = string
  default = "standard"
}

variable "operator_ip_ranges" {
  description = "Operator or runner public CIDRs allowed to reach Key Vault and ACR. Keep empty when OpenTofu runs inside the VNet."
  type        = list(string)
  default     = []
}

variable "secrets_officer_principal_ids" {
  description = "Groups and identities allowed to set Key Vault secrets (include the OpenTofu runner)."
  type        = list(string)
  default     = []
}

# Registry

variable "acr_push_principal_ids" {
  description = "Pipeline service connection identities that push or promote images."
  type        = list(string)
  default     = []
}

variable "acr_public_network_access" {
  type    = bool
  default = true
}

# Monitoring and cost

variable "log_analytics_create" {
  description = "false to reuse an existing workspace (ADR-004 §6 rule 3)."
  type        = bool
  default     = true
}

variable "log_analytics_existing_id" {
  type    = string
  default = ""
}

variable "log_retention_days" {
  type    = number
  default = 30
}

variable "log_daily_quota_gb" {
  type    = number
  default = -1
}

variable "budget_amount" {
  description = "Monthly USD budget for the environment's resource group (ADR-004 §4)."
  type        = number
  default     = 0
}

variable "budget_contact_emails" {
  type    = list(string)
  default = []
}

variable "image_signing_key" {
  description = "Create the cosign image-signing key in this environment's Key Vault (prod only)."
  type        = bool
  default     = false
}

variable "image_signer_principal_ids" {
  description = "Object ids allowed to sign with that key (the pipeline's signing service connection)."
  type        = list(string)
  default     = []
}
