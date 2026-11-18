# Azure Database for PostgreSQL Flexible Server 18 (ADR-002, ADR-004 §3, §4.5, §7 gate 3).
# One server per environment holds the control-plane DB, the platform DB, Hydra's DB and the
# tenant databases (v1: one cluster per region, decision 017).
#
# - Built-in PgBouncer 1.25 in transaction mode on 6432, max_prepared_statements set explicitly
#   (the documented default is 0; 02 §2.2 requires > 0).
# - azure.extensions allow-lists VECTOR (pgvector) and the few others the platform uses.
# - Zone-redundant HA in production; backups kept 35 days (the PITR window, 20 §11).
# - geo_redundant_backup can only be chosen when the server is created (ADR-004 §4.5).
# - Public access is off; the server is reached through a private endpoint.

variable "name" {
  type = string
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

variable "postgres_version" {
  type    = string
  default = "18"
}

variable "sku_name" {
  description = "General Purpose or Memory Optimized only: built-in PgBouncer needs one of them."
  type        = string
}

variable "storage_mb" {
  type = number
}

variable "storage_tier" {
  type    = string
  default = null
}

variable "zone" {
  type    = string
  default = "1"
}

variable "high_availability" {
  description = "Zone-redundant HA (synchronous standby in standby_zone)."
  type        = bool
}

variable "standby_zone" {
  type    = string
  default = "2"
}

variable "backup_retention_days" {
  type    = number
  default = 35
}

variable "geo_redundant_backup" {
  description = "Decide before the production server exists (ADR-004 §7 gate 9). Changing it later replaces the server."
  type        = bool
}

variable "pgbouncer_max_prepared_statements" {
  type    = number
  default = 200
}

variable "pgbouncer_default_pool_size" {
  type    = number
  default = 50
}

variable "allowed_extensions" {
  type    = list(string)
  default = ["VECTOR", "PG_STAT_STATEMENTS", "PGCRYPTO", "CITEXT", "BTREE_GIN"]
}

variable "administrator_login" {
  type    = string
  default = "connect_admin"
}

variable "entra_admin_object_id" {
  description = "Entra group that administers the server (break-glass and the migration runner's provisioner rights)."
  type        = string
}

variable "entra_admin_principal_name" {
  type = string
}

variable "maintenance_day_of_week" {
  description = "0 = Sunday. The cluster maintenance window for ACCESS EXCLUSIVE DDL (22 §2)."
  type        = number
  default     = 0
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

variable "key_vault_id" {
  description = "The administrator password is written here, never to an output."
  type        = string
}

variable "tags" {
  type    = map(string)
  default = {}
}

resource "random_password" "admin" {
  length           = 40
  special          = true
  override_special = "-_.~"
}

resource "azurerm_postgresql_flexible_server" "this" {
  name                          = var.name
  resource_group_name           = var.resource_group_name
  location                      = var.location
  version                       = var.postgres_version
  sku_name                      = var.sku_name
  storage_mb                    = var.storage_mb
  storage_tier                  = var.storage_tier
  auto_grow_enabled             = true
  zone                          = var.zone
  backup_retention_days         = var.backup_retention_days
  geo_redundant_backup_enabled  = var.geo_redundant_backup
  public_network_access_enabled = false
  administrator_login           = var.administrator_login
  administrator_password        = random_password.admin.result

  authentication {
    active_directory_auth_enabled = true
    password_auth_enabled         = true
    tenant_id                     = var.tenant_id
  }

  dynamic "high_availability" {
    for_each = var.high_availability ? [1] : []
    content {
      mode                      = "ZoneRedundant"
      standby_availability_zone = var.standby_zone
    }
  }

  maintenance_window {
    day_of_week  = var.maintenance_day_of_week
    start_hour   = 3
    start_minute = 0
  }

  tags = var.tags

  lifecycle {
    prevent_destroy = true
    ignore_changes = [
      zone,
      high_availability[0].standby_availability_zone,
    ]
  }
}

resource "azurerm_postgresql_flexible_server_active_directory_administrator" "this" {
  server_name         = azurerm_postgresql_flexible_server.this.name
  resource_group_name = var.resource_group_name
  tenant_id           = var.tenant_id
  object_id           = var.entra_admin_object_id
  principal_name      = var.entra_admin_principal_name
  principal_type      = "Group"
}

locals {
  server_parameters = {
    "azure.extensions"                    = join(",", var.allowed_extensions)
    "pgbouncer.enabled"                   = "true"
    "pgbouncer.pool_mode"                 = "TRANSACTION"
    "pgbouncer.max_prepared_statements"   = tostring(var.pgbouncer_max_prepared_statements)
    "pgbouncer.default_pool_size"         = tostring(var.pgbouncer_default_pool_size)
    "pgbouncer.ignore_startup_parameters" = "extra_float_digits,options"
    "require_secure_transport"            = "on"
    "ssl_min_protocol_version"            = "TLSv1.2"
    "log_min_duration_statement"          = "1000"
    "log_lock_waits"                      = "on"
    "idle_in_transaction_session_timeout" = "60000"
  }
}

resource "azurerm_postgresql_flexible_server_configuration" "this" {
  for_each  = local.server_parameters
  name      = each.key
  server_id = azurerm_postgresql_flexible_server.this.id
  value     = each.value
}

resource "azurerm_key_vault_secret" "admin_password" {
  name         = "connect-postgres-admin-password"
  value        = random_password.admin.result
  key_vault_id = var.key_vault_id
  content_type = "password"
}

resource "azurerm_private_endpoint" "this" {
  name                = "pe-${var.name}"
  resource_group_name = var.resource_group_name
  location            = var.location
  subnet_id           = var.private_endpoint_subnet_id
  tags                = var.tags

  private_service_connection {
    name                           = "psc-${var.name}"
    private_connection_resource_id = azurerm_postgresql_flexible_server.this.id
    subresource_names              = ["postgresqlServer"]
    is_manual_connection           = false
  }

  private_dns_zone_group {
    name                 = "postgres"
    private_dns_zone_ids = [var.private_dns_zone_id]
  }
}

resource "azurerm_monitor_diagnostic_setting" "this" {
  name                       = "diag-${var.name}"
  target_resource_id         = azurerm_postgresql_flexible_server.this.id
  log_analytics_workspace_id = var.log_analytics_workspace_id

  enabled_log {
    category = "PostgreSQLLogs"
  }

  enabled_log {
    category = "PostgreSQLFlexSessions"
  }

  enabled_metric {
    category = "AllMetrics"
  }
}

output "id" {
  value = azurerm_postgresql_flexible_server.this.id
}

output "fqdn" {
  value = azurerm_postgresql_flexible_server.this.fqdn
}

output "direct_port" {
  value = 5432
}

output "pgbouncer_port" {
  value = 6432
}
