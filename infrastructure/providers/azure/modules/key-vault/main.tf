# Key Vault per environment (ADR-004 §3 "Secrets and keys"): Azure RBAC (no access policies),
# purge protection, private endpoint. Holds application secrets read by the Secrets Store CSI
# driver, the tenant database references (16), and the keys that wrap per-tenant DEKs (19).

variable "name" {
  description = "3-24 characters, globally unique."
  type        = string
}

variable "resource_group_name" {
  type = string
}

variable "location" {
  type = string
}

variable "tenant_id" {
  type = string
}

variable "sku_name" {
  description = "premium when per-tenant keys must be HSM-backed (ADR-004 §4.1 Key Vault line)."
  type        = string
  default     = "standard"
}

variable "soft_delete_retention_days" {
  type    = number
  default = 90
}

variable "allowed_ip_ranges" {
  description = "Public addresses (CIDR) allowed through the firewall, for the operator running OpenTofu or setting secrets. Empty = private endpoint only."
  type        = list(string)
  default     = []
}

variable "secrets_officer_principal_ids" {
  description = "Groups or identities that may set secrets (operators, the OpenTofu runner)."
  type        = list(string)
  default     = []
}

variable "image_signing_key" {
  description = "Create the cosign key that signs every image (one vault holds it: prod)."
  type        = bool
  default     = false
}

variable "image_signer_principal_ids" {
  description = "Identities that sign images (the Azure Pipelines signing service connection)."
  type        = list(string)
  default     = []
}

variable "private_endpoint_subnet_id" {
  type = string
}

variable "private_dns_zone_id" {
  type = string
}

variable "log_analytics_workspace_id" {
  type = string
}

variable "tags" {
  type    = map(string)
  default = {}
}

resource "azurerm_key_vault" "this" {
  name                          = var.name
  resource_group_name           = var.resource_group_name
  location                      = var.location
  tenant_id                     = var.tenant_id
  sku_name                      = var.sku_name
  rbac_authorization_enabled    = true
  purge_protection_enabled      = true
  soft_delete_retention_days    = var.soft_delete_retention_days
  public_network_access_enabled = length(var.allowed_ip_ranges) > 0
  tags                          = var.tags

  network_acls {
    default_action = "Deny"
    bypass         = "AzureServices"
    ip_rules       = var.allowed_ip_ranges
  }

  lifecycle {
    prevent_destroy = true
  }
}

resource "azurerm_role_assignment" "secrets_officer" {
  for_each             = toset(var.secrets_officer_principal_ids)
  scope                = azurerm_key_vault.this.id
  role_definition_name = "Key Vault Secrets Officer"
  principal_id         = each.value
}

resource "azurerm_private_endpoint" "this" {
  name                = "pe-${var.name}"
  resource_group_name = var.resource_group_name
  location            = var.location
  subnet_id           = var.private_endpoint_subnet_id
  tags                = var.tags

  private_service_connection {
    name                           = "psc-${var.name}"
    private_connection_resource_id = azurerm_key_vault.this.id
    subresource_names              = ["vault"]
    is_manual_connection           = false
  }

  private_dns_zone_group {
    name                 = "vault"
    private_dns_zone_ids = [var.private_dns_zone_id]
  }
}

resource "azurerm_monitor_diagnostic_setting" "this" {
  name                       = "diag-${var.name}"
  target_resource_id         = azurerm_key_vault.this.id
  log_analytics_workspace_id = var.log_analytics_workspace_id

  enabled_log {
    category = "AuditEvent"
  }

  enabled_metric {
    category = "AllMetrics"
  }
}

output "id" {
  value = azurerm_key_vault.this.id
}

# A new data-plane role assignment takes a while to apply. Without this wait the first apply
# can try to write a secret (the PostgreSQL admin password) before the runner may, and fail
# with 403.
resource "time_sleep" "secrets_officer" {
  count           = length(var.secrets_officer_principal_ids) > 0 ? 1 : 0
  depends_on      = [azurerm_role_assignment.secrets_officer]
  create_duration = "120s"
}

output "writable_id" {
  description = "The vault id, known only once the secrets officers may write to it. Use it for secrets OpenTofu writes."
  value       = azurerm_key_vault.this.id
  depends_on  = [time_sleep.secrets_officer]
}

output "name" {
  value = azurerm_key_vault.this.name
}

output "uri" {
  value = azurerm_key_vault.this.vault_uri
}

# Image signing (22 §7, decision D29): cosign signs with this key through `azurekms://`;
# the private key never leaves Key Vault. Kyverno verifies with the public key below.
# Creating a key needs the crypto role, not the secrets role (RBAC vaults).
resource "azurerm_role_assignment" "crypto_officer" {
  for_each             = var.image_signing_key ? toset(var.secrets_officer_principal_ids) : toset([])
  scope                = azurerm_key_vault.this.id
  role_definition_name = "Key Vault Crypto Officer"
  principal_id         = each.value
}

resource "azurerm_key_vault_key" "image_signing" {
  count        = var.image_signing_key ? 1 : 0
  depends_on   = [azurerm_role_assignment.crypto_officer]
  name         = "connect-image-signing"
  key_vault_id = azurerm_key_vault.this.id
  key_type     = "EC"
  curve        = "P-256"
  key_opts     = ["sign", "verify"]
  tags         = var.tags

  lifecycle {
    prevent_destroy = true
  }
}

resource "azurerm_role_assignment" "image_signer" {
  for_each             = var.image_signing_key ? toset(var.image_signer_principal_ids) : toset([])
  scope                = azurerm_key_vault_key.image_signing[0].resource_versionless_id
  role_definition_name = "Key Vault Crypto User"
  principal_id         = each.value
}

output "image_signing_public_key_pem" {
  description = "Paste into deploy/policies/verify-images.yaml (REPLACE-signing-public-key)."
  value       = var.image_signing_key ? azurerm_key_vault_key.image_signing[0].public_key_pem : ""
}
