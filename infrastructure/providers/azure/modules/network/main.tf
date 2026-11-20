# Virtual network, subnets and private DNS zones for the platform (ADR-004 §3 "Network").
# Every data service is reached through a private endpoint in snet-private-endpoints; each
# service module creates its own endpoint and registers it in the zone this module owns.
# ADR-004 allows reusing an existing VNet: then create only the two subnets in it.

variable "name_prefix" {
  type = string
}

variable "resource_group_name" {
  type = string
}

variable "location" {
  type = string
}

variable "address_space" {
  type = list(string)
}

variable "aks_nodes_subnet_cidr" {
  description = "AKS nodes (Azure CNI overlay: pods use a separate, non-routed CIDR)."
  type        = string
}

variable "private_endpoints_subnet_cidr" {
  type = string
}

variable "build_agents_subnet_cidr" {
  description = "ACR Tasks agent pool (builds images inside the VNet, past the registry firewall). Empty: none."
  type        = string
  default     = ""
}

variable "tags" {
  type    = map(string)
  default = {}
}

locals {
  private_dns_zones = {
    postgres = "privatelink.postgres.database.azure.com"
    redis    = "privatelink.redis.azure.net"
    blob     = "privatelink.blob.core.windows.net"
    vault    = "privatelink.vaultcore.azure.net"
    acr      = "privatelink.azurecr.io"
  }
}

resource "azurerm_virtual_network" "this" {
  name                = "vnet-${var.name_prefix}"
  resource_group_name = var.resource_group_name
  location            = var.location
  address_space       = var.address_space
  tags                = var.tags
}

resource "azurerm_subnet" "aks_nodes" {
  name                 = "snet-aks-nodes"
  resource_group_name  = var.resource_group_name
  virtual_network_name = azurerm_virtual_network.this.name
  address_prefixes     = [var.aks_nodes_subnet_cidr]
}

resource "azurerm_subnet" "private_endpoints" {
  name                              = "snet-private-endpoints"
  resource_group_name               = var.resource_group_name
  virtual_network_name              = azurerm_virtual_network.this.name
  address_prefixes                  = [var.private_endpoints_subnet_cidr]
  private_endpoint_network_policies = "Enabled"
}

resource "azurerm_subnet" "build_agents" {
  count                = var.build_agents_subnet_cidr == "" ? 0 : 1
  name                 = "snet-build-agents"
  resource_group_name  = var.resource_group_name
  virtual_network_name = azurerm_virtual_network.this.name
  address_prefixes     = [var.build_agents_subnet_cidr]
  # The agents pull base images from public registries.
  default_outbound_access_enabled = true
}

resource "azurerm_network_security_group" "private_endpoints" {
  name                = "nsg-${var.name_prefix}-private-endpoints"
  resource_group_name = var.resource_group_name
  location            = var.location
  tags                = var.tags

  # Only the AKS node subnet (and therefore the pods behind it) reaches the data services.
  security_rule {
    name                       = "allow-aks-to-data-services"
    priority                   = 100
    direction                  = "Inbound"
    access                     = "Allow"
    protocol                   = "Tcp"
    source_address_prefix      = var.aks_nodes_subnet_cidr
    source_port_range          = "*"
    destination_address_prefix = var.private_endpoints_subnet_cidr
    destination_port_ranges    = ["443", "5432", "6432", "10000"]
  }

  # The build agents reach only the registry's private endpoint (HTTPS).
  dynamic "security_rule" {
    for_each = var.build_agents_subnet_cidr == "" ? [] : [var.build_agents_subnet_cidr]
    content {
      name                       = "allow-build-agents-to-registry"
      priority                   = 110
      direction                  = "Inbound"
      access                     = "Allow"
      protocol                   = "Tcp"
      source_address_prefix      = security_rule.value
      source_port_range          = "*"
      destination_address_prefix = var.private_endpoints_subnet_cidr
      destination_port_range     = "443"
    }
  }

  security_rule {
    name                       = "deny-other-vnet-inbound"
    priority                   = 4000
    direction                  = "Inbound"
    access                     = "Deny"
    protocol                   = "*"
    source_address_prefix      = "VirtualNetwork"
    source_port_range          = "*"
    destination_address_prefix = "*"
    destination_port_range     = "*"
  }
}

resource "azurerm_subnet_network_security_group_association" "private_endpoints" {
  subnet_id                 = azurerm_subnet.private_endpoints.id
  network_security_group_id = azurerm_network_security_group.private_endpoints.id
}

resource "azurerm_private_dns_zone" "this" {
  for_each            = local.private_dns_zones
  name                = each.value
  resource_group_name = var.resource_group_name
  tags                = var.tags
}

resource "azurerm_private_dns_zone_virtual_network_link" "this" {
  for_each              = local.private_dns_zones
  name                  = "link-${each.key}-${var.name_prefix}"
  resource_group_name   = var.resource_group_name
  private_dns_zone_name = azurerm_private_dns_zone.this[each.key].name
  virtual_network_id    = azurerm_virtual_network.this.id
  registration_enabled  = false
  tags                  = var.tags
}

output "vnet_id" {
  value = azurerm_virtual_network.this.id
}

output "aks_nodes_subnet_id" {
  value = azurerm_subnet.aks_nodes.id
}

output "private_endpoints_subnet_id" {
  value = azurerm_subnet.private_endpoints.id
}

output "build_agents_subnet_id" {
  value = one(azurerm_subnet.build_agents[*].id)
}

output "private_dns_zone_ids" {
  description = "Map: postgres, redis, blob, vault, acr -> private DNS zone id."
  value       = { for key, zone in azurerm_private_dns_zone.this : key => zone.id }
}
