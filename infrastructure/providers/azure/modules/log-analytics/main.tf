# Log Analytics workspace for AKS Container Insights and resource diagnostics.
# ADR-004 allows reusing an existing workspace: set create = false and pass existing_id.

variable "create" {
  type    = bool
  default = true
}

variable "existing_id" {
  type    = string
  default = ""
}

variable "name" {
  type = string
}

variable "resource_group_name" {
  type = string
}

variable "location" {
  type = string
}

variable "retention_in_days" {
  type    = number
  default = 30
}

variable "daily_quota_gb" {
  description = "Ingestion cap per day; -1 for none. Caps the cost line in ADR-004 §4.1."
  type        = number
  default     = -1
}

variable "tags" {
  type    = map(string)
  default = {}
}

resource "azurerm_log_analytics_workspace" "this" {
  count               = var.create ? 1 : 0
  name                = var.name
  resource_group_name = var.resource_group_name
  location            = var.location
  sku                 = "PerGB2018"
  retention_in_days   = var.retention_in_days
  daily_quota_gb      = var.daily_quota_gb
  tags                = var.tags
}

output "id" {
  value = var.create ? azurerm_log_analytics_workspace.this[0].id : var.existing_id
}
