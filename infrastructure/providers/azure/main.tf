# Connect Answer platform on Azure, one environment per state file (ADR-004).
#
#   tofu -chdir=infrastructure/providers/azure init -backend-config=../../environments/prod/backend.hcl
#   tofu -chdir=infrastructure/providers/azure plan -var-file=../../environments/prod/terraform.tfvars
#
# Ory Hydra, Argo CD, Kyverno and the OpenTelemetry collector run on this cluster but are
# installed by the platform runbook, not here.

locals {
  name_prefix  = "connect-${var.environment}"
  compact_name = "connect${var.environment}${var.name_suffix}"
  namespace    = "connect-${var.environment}"

  tags = merge(
    {
      application = "connect-answer"
      environment = var.environment
      managed_by  = "opentofu"
      data_class  = var.environment == "prod" ? "phi-capable" : "synthetic"
    },
    var.tags,
  )
}

module "resource_group" {
  source                = "./modules/resource-group"
  name                  = "rg-${local.name_prefix}"
  location              = var.location
  tags                  = local.tags
  budget_amount         = var.budget_amount
  budget_contact_emails = var.budget_contact_emails
}

module "log_analytics" {
  source              = "./modules/log-analytics"
  create              = var.log_analytics_create
  existing_id         = var.log_analytics_existing_id
  name                = "log-${local.name_prefix}"
  resource_group_name = module.resource_group.name
  location            = var.location
  retention_in_days   = var.log_retention_days
  daily_quota_gb      = var.log_daily_quota_gb
  tags                = local.tags
}

module "network" {
  source                        = "./modules/network"
  name_prefix                   = local.name_prefix
  resource_group_name           = module.resource_group.name
  location                      = var.location
  address_space                 = var.vnet_address_space
  aks_nodes_subnet_cidr         = var.aks_nodes_subnet_cidr
  private_endpoints_subnet_cidr = var.private_endpoints_subnet_cidr
  build_agents_subnet_cidr      = var.build_agents_subnet_cidr
  tags                          = local.tags
}

module "key_vault" {
  source                        = "./modules/key-vault"
  name                          = "kv-${local.name_prefix}${var.name_suffix}"
  resource_group_name           = module.resource_group.name
  location                      = var.location
  tenant_id                     = var.tenant_id
  sku_name                      = var.key_vault_sku_name
  allowed_ip_ranges             = var.operator_ip_ranges
  secrets_officer_principal_ids = var.secrets_officer_principal_ids
  image_signing_key             = var.image_signing_key
  image_signer_principal_ids    = var.image_signer_principal_ids
  private_endpoint_subnet_id    = module.network.private_endpoints_subnet_id
  private_dns_zone_id           = module.network.private_dns_zone_ids["vault"]
  log_analytics_workspace_id    = module.log_analytics.id
  tags                          = local.tags
}

module "aks" {
  source                     = "./modules/aks"
  name                       = "aks-${local.name_prefix}"
  resource_group_name        = module.resource_group.name
  location                   = var.location
  tenant_id                  = var.tenant_id
  kubernetes_version         = var.kubernetes_version
  sku_tier                   = var.aks_sku_tier
  nodes_subnet_id            = module.network.aks_nodes_subnet_id
  system_vm_size             = var.aks_system_vm_size
  system_min_count           = var.aks_system_min_count
  system_max_count           = var.aks_system_max_count
  user_vm_size               = var.aks_user_vm_size
  user_min_count             = var.aks_user_min_count
  user_max_count             = var.aks_user_max_count
  admin_group_object_ids     = var.aks_admin_group_object_ids
  log_analytics_workspace_id = module.log_analytics.id
  tags                       = local.tags
}

module "acr" {
  source                     = "./modules/acr"
  name                       = "acr${local.compact_name}"
  resource_group_name        = module.resource_group.name
  location                   = var.location
  public_network_access      = var.acr_public_network_access
  allowed_ip_ranges          = var.operator_ip_ranges
  push_principal_ids         = var.acr_push_principal_ids
  pull_principals            = { aks_kubelet = module.aks.kubelet_object_id }
  private_endpoint_subnet_id = module.network.private_endpoints_subnet_id
  private_dns_zone_id        = module.network.private_dns_zone_ids["acr"]
  agent_pool                 = var.build_agents_subnet_cidr != ""
  agent_pool_subnet_id       = module.network.build_agents_subnet_id
  tags                       = local.tags
}

module "postgresql" {
  source                     = "./modules/postgresql"
  name                       = "psql-${local.name_prefix}"
  resource_group_name        = module.resource_group.name
  location                   = var.location
  tenant_id                  = var.tenant_id
  sku_name                   = var.postgres_sku_name
  storage_mb                 = var.postgres_storage_mb
  high_availability          = var.postgres_high_availability
  geo_redundant_backup       = var.postgres_geo_redundant_backup
  backup_retention_days      = var.postgres_backup_retention_days
  entra_admin_object_id      = var.postgres_entra_admin_object_id
  entra_admin_principal_name = var.postgres_entra_admin_principal_name
  # The admin password is written to the vault: wait until the runner may write there.
  key_vault_id               = module.key_vault.writable_id
  private_endpoint_subnet_id = module.network.private_endpoints_subnet_id
  private_dns_zone_id        = module.network.private_dns_zone_ids["postgres"]
  log_analytics_workspace_id = module.log_analytics.id
  tags                       = local.tags
}

module "redis" {
  source                     = "./modules/redis"
  name                       = "redis-${local.name_prefix}"
  resource_group_name        = module.resource_group.name
  location                   = var.location
  sku_name                   = var.redis_sku_name
  high_availability          = var.redis_high_availability
  private_endpoint_subnet_id = module.network.private_endpoints_subnet_id
  private_dns_zone_id        = module.network.private_dns_zone_ids["redis"]
  tags                       = local.tags
}

module "storage" {
  source                           = "./modules/storage"
  name                             = "st${local.compact_name}"
  resource_group_name              = module.resource_group.name
  location                         = var.location
  replication_type                 = var.storage_replication_type
  customer_managed_key_id          = var.storage_customer_managed_key_id
  customer_managed_key_identity_id = var.storage_customer_managed_key_identity_id
  private_endpoint_subnet_id       = module.network.private_endpoints_subnet_id
  private_dns_zone_id              = module.network.private_dns_zone_ids["blob"]
  log_analytics_workspace_id       = module.log_analytics.id
  tags                             = local.tags
}

module "workload_identity" {
  source              = "./modules/workload-identity"
  name_prefix         = local.name_prefix
  resource_group_name = module.resource_group.name
  location            = var.location
  oidc_issuer_url     = module.aks.oidc_issuer_url
  namespace           = local.namespace
  key_vault_id        = module.key_vault.id
  storage_account_id  = module.storage.id
  tags                = local.tags
}

# The AKS Key Vault CSI add-on identity is not used for secrets (each pod uses its own
# workload identity), so it gets no Key Vault role. The application routing add-on reads the
# TLS certificate from Key Vault.
resource "azurerm_role_assignment" "web_app_routing_certificates" {
  scope                = module.key_vault.id
  role_definition_name = "Key Vault Secrets User"
  principal_id         = module.aks.web_app_routing_identity_object_id
  principal_type       = "ServicePrincipal"
}
