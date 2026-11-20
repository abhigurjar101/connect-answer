# dev environment. Sizes are the blueprint-silent defaults explained in
# infrastructure/providers/azure/README.md; revise after the load test (gate 5) and the
# Pricing Calculator run (gate 4).
#
# Ids are not kept here. `scripts/infra/env_settings.py dev ...` writes the subscription,
# tenant, groups, build identity and budget contacts to ids.local.tfvars next to this file
# (git-ignored), and `scripts/infra/plan.ps1 dev` passes both files. The zero GUIDs below
# only keep `tofu validate` working without them.

environment     = "dev"
subscription_id = "00000000-0000-0000-0000-000000000000" # from ids.local.tfvars
tenant_id       = "00000000-0000-0000-0000-000000000000" # from ids.local.tfvars
location        = "eastus2"
# stconnectdev, acrconnectdev and stconnecttfstate are taken elsewhere in Azure (inventory, 19 Nov 2026).
name_suffix = "caai"

tags = {
  cost_center = "connect-answer"
  owner       = "platform"
}

vnet_address_space            = ["10.40.0.0/16"]
aks_nodes_subnet_cidr         = "10.40.0.0/22"
private_endpoints_subnet_cidr = "10.40.8.0/24"
# ACR Tasks agent pool: builds images inside the VNet (the registry accepts no public agents).
build_agents_subnet_cidr = "10.40.9.0/27"

kubernetes_version         = "1.36"
aks_sku_tier               = "Free"
aks_system_vm_size         = "Standard_D2ds_v5"
aks_system_min_count       = 1
aks_system_max_count       = 2
aks_user_vm_size           = "Standard_D2ds_v5"
aks_user_min_count         = 1
aks_user_max_count         = 3
aks_admin_group_object_ids = ["00000000-0000-0000-0000-000000000000"] # from ids.local.tfvars

postgres_sku_name                   = "GP_Standard_D2ds_v5"
postgres_storage_mb                 = 131072
postgres_high_availability          = false # zone-redundant HA is not offered to this subscription in eastus2
postgres_backup_retention_days      = 35
postgres_entra_admin_object_id      = "00000000-0000-0000-0000-000000000000" # from ids.local.tfvars
postgres_entra_admin_principal_name = "sg-connect-dev-postgres-admins"

postgres_geo_redundant_backup = false

redis_sku_name          = "Balanced_B0"
redis_high_availability = false

storage_replication_type = "LRS"

key_vault_sku_name            = "standard"
operator_ip_ranges            = [] # plan.ps1 -OperatorIp adds the runner's address for one apply
secrets_officer_principal_ids = [] # from ids.local.tfvars: the platform admins group

acr_push_principal_ids    = [] # from ids.local.tfvars: id-connect-build
acr_public_network_access = true

log_retention_days = 30

budget_amount         = 400
budget_contact_emails = [] # from ids.local.tfvars
