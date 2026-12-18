# Blob storage behind the ObjectStore port (ADR-011): private endpoint, no shared keys
# (workload identity and user delegation SAS only), versioning, change feed, soft delete,
# point-in-time restore, lifecycle tiering, optional customer-managed key.

variable "name" {
  description = "3-24 lowercase letters and digits."
  type        = string
}

variable "resource_group_name" {
  type = string
}

variable "location" {
  type = string
}

variable "replication_type" {
  description = "ZRS in production (zone failure), LRS elsewhere."
  type        = string
  default     = "ZRS"
}

variable "containers" {
  type    = list(string)
  # tenant-files: general ObjectStore. universal-imports: importing module default
  # (CONNECT_IMPORTS_STORAGE_CONTAINER). Both stay private-endpoint only.
  default = ["tenant-files", "universal-imports"]
}

variable "soft_delete_days" {
  type    = number
  default = 30
}

variable "customer_managed_key_id" {
  description = "Key Vault key versionless id for CMK encryption; empty uses Microsoft-managed keys."
  type        = string
  default     = ""
}

variable "customer_managed_key_identity_id" {
  description = "User-assigned identity that can wrap and unwrap with the CMK."
  type        = string
  default     = ""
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

locals {
  use_cmk = var.customer_managed_key_id != ""
}

resource "azurerm_storage_account" "this" {
  name                              = var.name
  resource_group_name               = var.resource_group_name
  location                          = var.location
  account_kind                      = "StorageV2"
  account_tier                      = "Standard"
  account_replication_type          = var.replication_type
  access_tier                       = "Hot"
  min_tls_version                   = "TLS1_2"
  https_traffic_only_enabled        = true
  public_network_access_enabled     = false
  shared_access_key_enabled         = false
  default_to_oauth_authentication   = true
  allow_nested_items_to_be_public   = false
  cross_tenant_replication_enabled  = false
  infrastructure_encryption_enabled = true
  tags                              = var.tags

  dynamic "identity" {
    for_each = local.use_cmk ? [1] : []
    content {
      type         = "UserAssigned"
      identity_ids = [var.customer_managed_key_identity_id]
    }
  }

  dynamic "customer_managed_key" {
    for_each = local.use_cmk ? [1] : []
    content {
      key_vault_key_id          = var.customer_managed_key_id
      user_assigned_identity_id = var.customer_managed_key_identity_id
    }
  }

  blob_properties {
    versioning_enabled  = true
    change_feed_enabled = true

    change_feed_retention_in_days = var.soft_delete_days + 7

    delete_retention_policy {
      days = var.soft_delete_days
    }

    container_delete_retention_policy {
      days = var.soft_delete_days
    }

    restore_policy {
      days = var.soft_delete_days - 1
    }
  }

  network_rules {
    default_action = "Deny"
    bypass         = ["AzureServices"]
  }

  lifecycle {
    prevent_destroy = true
  }
}

resource "azurerm_storage_container" "this" {
  for_each              = toset(var.containers)
  name                  = each.value
  storage_account_id    = azurerm_storage_account.this.id
  container_access_type = "private"
}

resource "azurerm_storage_management_policy" "this" {
  storage_account_id = azurerm_storage_account.this.id

  rule {
    name    = "tier-and-expire-versions"
    enabled = true

    filters {
      blob_types = ["blockBlob"]
    }

    actions {
      base_blob {
        tier_to_cool_after_days_since_modification_greater_than = 30
        tier_to_cold_after_days_since_modification_greater_than = 180
      }

      version {
        delete_after_days_since_creation = 90
      }

      snapshot {
        delete_after_days_since_creation_greater_than = 90
      }
    }
  }
}

resource "azurerm_private_endpoint" "blob" {
  name                = "pe-${var.name}-blob"
  resource_group_name = var.resource_group_name
  location            = var.location
  subnet_id           = var.private_endpoint_subnet_id
  tags                = var.tags

  private_service_connection {
    name                           = "psc-${var.name}-blob"
    private_connection_resource_id = azurerm_storage_account.this.id
    subresource_names              = ["blob"]
    is_manual_connection           = false
  }

  private_dns_zone_group {
    name                 = "blob"
    private_dns_zone_ids = [var.private_dns_zone_id]
  }
}

resource "azurerm_monitor_diagnostic_setting" "blob" {
  name                       = "diag-${var.name}-blob"
  target_resource_id         = "${azurerm_storage_account.this.id}/blobServices/default"
  log_analytics_workspace_id = var.log_analytics_workspace_id

  enabled_log {
    category = "StorageWrite"
  }

  enabled_log {
    category = "StorageDelete"
  }

  enabled_metric {
    category = "Transaction"
  }
}

output "id" {
  value = azurerm_storage_account.this.id
}

output "name" {
  value = azurerm_storage_account.this.name
}

output "blob_endpoint" {
  value = azurerm_storage_account.this.primary_blob_endpoint
}
