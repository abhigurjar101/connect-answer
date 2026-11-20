# Azure Container Registry, one per environment (ADR-004 §3 "Registry / delivery").
# CI pushes to the dev registry; the deploy pipeline promotes a release to stage and prod with
# `cosign copy`, which keeps the digest, the signature and the attestations. The image never
# changes between stages (22 §6.2) while registry permissions stay per environment.
# Premium: private endpoint, zone redundancy, retention of untagged manifests.

variable "name" {
  description = "5-50 alphanumerics, globally unique."
  type        = string
}

variable "resource_group_name" {
  type = string
}

variable "location" {
  type = string
}

variable "public_network_access" {
  description = "Microsoft-hosted pipeline agents push over the public endpoint. Turn off once agents run inside the VNet."
  type        = bool
  default     = true
}

variable "allowed_ip_ranges" {
  type    = list(string)
  default = []
}

variable "untagged_retention_days" {
  type    = number
  default = 30
}

variable "push_principal_ids" {
  description = "CI identities that push (AcrPush)."
  type        = list(string)
  default     = []
}

variable "pull_principals" {
  description = "Identities that pull (AcrPull), by a fixed name. A map, because the AKS kubelet id is only known after apply and for_each keys must be known at plan time."
  type        = map(string)
  default     = {}
}

variable "private_endpoint_subnet_id" {
  type = string
}

variable "private_dns_zone_id" {
  type = string
}

variable "agent_pool" {
  description = "Create a dedicated ACR Tasks agent pool, which builds inside the VNet and pushes through the private endpoint. Known at plan time, unlike the subnet id."
  type        = bool
  default     = false
}

variable "agent_pool_subnet_id" {
  type    = string
  default = null
}

variable "tags" {
  type    = map(string)
  default = {}
}

resource "azurerm_container_registry" "this" {
  name                          = var.name
  resource_group_name           = var.resource_group_name
  location                      = var.location
  sku                           = "Premium"
  admin_enabled                 = false
  anonymous_pull_enabled        = false
  public_network_access_enabled = var.public_network_access
  zone_redundancy_enabled       = true
  data_endpoint_enabled         = true
  network_rule_bypass_option    = "AzureServices"
  retention_policy_in_days      = var.untagged_retention_days
  tags                          = var.tags

  dynamic "network_rule_set" {
    for_each = length(var.allowed_ip_ranges) > 0 ? [1] : []
    content {
      default_action = "Deny"
      dynamic "ip_rule" {
        for_each = var.allowed_ip_ranges
        content {
          action   = "Allow"
          ip_range = ip_rule.value
        }
      }
    }
  }
}

# Billed per vCPU-second while agents run (S1: 2 vCPU). It sits at zero agents;
# scripts/infra/build-images.ps1 starts one for a build and stops it afterwards.
resource "azurerm_container_registry_agent_pool" "build" {
  count                     = var.agent_pool ? 1 : 0
  name                      = "build"
  resource_group_name       = var.resource_group_name
  location                  = var.location
  container_registry_name   = azurerm_container_registry.this.name
  tier                      = "S1"
  instance_count            = 0
  virtual_network_subnet_id = var.agent_pool_subnet_id
  tags                      = var.tags

  lifecycle {
    # The build script scales it up and back down; that is not drift.
    ignore_changes = [instance_count]
  }
}

resource "azurerm_role_assignment" "push" {
  for_each             = toset(var.push_principal_ids)
  scope                = azurerm_container_registry.this.id
  role_definition_name = "AcrPush"
  principal_id         = each.value
}

resource "azurerm_role_assignment" "pull" {
  for_each                         = var.pull_principals
  scope                            = azurerm_container_registry.this.id
  role_definition_name             = "AcrPull"
  principal_id                     = each.value
  skip_service_principal_aad_check = true
}

resource "azurerm_private_endpoint" "this" {
  name                = "pe-${var.name}"
  resource_group_name = var.resource_group_name
  location            = var.location
  subnet_id           = var.private_endpoint_subnet_id
  tags                = var.tags

  private_service_connection {
    name                           = "psc-${var.name}"
    private_connection_resource_id = azurerm_container_registry.this.id
    subresource_names              = ["registry"]
    is_manual_connection           = false
  }

  private_dns_zone_group {
    name                 = "acr"
    private_dns_zone_ids = [var.private_dns_zone_id]
  }
}

output "id" {
  value = azurerm_container_registry.this.id
}

output "login_server" {
  value = azurerm_container_registry.this.login_server
}
