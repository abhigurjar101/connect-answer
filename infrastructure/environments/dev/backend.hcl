# OpenTofu state for dev (azurerm backend, Entra ID auth, no storage keys).
# The state account is created once by hand (see AIDocs/09-Deployment/Runbooks/azure-first-provisioning.md)
# with versioning, soft delete and no public blob access. State holds the PostgreSQL admin
# password, so only the platform admins and the OpenTofu runner may read it.
resource_group_name  = "rg-connect-tfstate"
storage_account_name = "stconnecttfstatecaai" # stconnecttfstate is taken elsewhere in Azure
container_name       = "tfstate"
key                  = "connect-dev.tfstate"
use_azuread_auth     = true