# prod environment. Placeholders marked REPLACE come from the ADR-004 §7 inventory (gates 1, 2, 7).
# Sizes are the blueprint-silent defaults explained in infrastructure/providers/azure/README.md;
# revise after the load test (gate 5) and the Pricing Calculator run (gate 4).

environment     = "prod"
subscription_id = "00000000-0000-0000-0000-000000000000" # REPLACE
tenant_id       = "00000000-0000-0000-0000-000000000000" # REPLACE
location        = "eastus2"                              # REPLACE after gate 1 and 3

tags = {
  cost_center = "connect-answer"
  owner       = "platform"
}

vnet_address_space            = ["10.42.0.0/16"]
aks_nodes_subnet_cidr         = "10.42.0.0/22"
private_endpoints_subnet_cidr = "10.42.8.0/24"

kubernetes_version         = "1.34"
aks_sku_tier               = "Standard"
aks_system_vm_size         = "Standard_D2ds_v5"
aks_system_min_count       = 3
aks_system_max_count       = 3
aks_user_vm_size           = "Standard_D4ds_v5"
aks_user_min_count         = 3
aks_user_max_count         = 6
aks_admin_group_object_ids = ["00000000-0000-0000-0000-000000000000"] # REPLACE: platform admins group

postgres_sku_name                   = "GP_Standard_D4ds_v5"
postgres_storage_mb                 = 524288
postgres_high_availability          = true
postgres_backup_retention_days      = 35
postgres_entra_admin_object_id      = "00000000-0000-0000-0000-000000000000" # REPLACE
postgres_entra_admin_principal_name = "sg-connect-prod-postgres-admins"      # REPLACE

# ADR-004 §7 gate 9: geo-redundant backup is fixed when the server is created. Decide, record the
# decision in the release record, then set this before the first apply. false = in-region only.

postgres_geo_redundant_backup = false

redis_sku_name          = "Balanced_B3"
redis_high_availability = true

storage_replication_type = "ZRS"

key_vault_sku_name            = "standard"
operator_ip_ranges            = []
secrets_officer_principal_ids = [] # REPLACE: operators group and the OpenTofu runner identity

# The cosign image-signing key lives here only (images are built once and promoted, D29).
image_signing_key          = true
image_signer_principal_ids = [] # REPLACE: the Azure Pipelines signing service connection's object id

acr_push_principal_ids    = [] # REPLACE: CI (dev) / deploy (stage, prod) service connection identities
acr_public_network_access = true

log_retention_days = 90

budget_amount         = 2400
budget_contact_emails = [] # REPLACE