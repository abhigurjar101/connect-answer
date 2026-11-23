# One user-assigned managed identity per Kubernetes ServiceAccount (deploy/base/
# service-accounts.yaml), federated to the AKS OIDC issuer, with the least Azure roles each
# host needs. The client ids go into the overlay's ServiceAccount and SecretProviderClass.

variable "name_prefix" {
  type = string
}

variable "resource_group_name" {
  type = string
}

variable "location" {
  type = string
}

variable "oidc_issuer_url" {
  type = string
}

variable "namespace" {
  description = "Kubernetes namespace of the environment, for example connect-prod."
  type        = string
}

variable "key_vault_id" {
  type = string
}

variable "storage_account_id" {
  type = string
}

variable "tags" {
  type    = map(string)
  default = {}
}

locals {
  # identity => roles. Every identity reads secrets (CSI driver + CONNECT_SECRET_STORE); the
  # worker and migrate identities also write them, because they create tenant databases.
  identities = {
    api = {
      service_account = "connect-api"
      roles = {
        key_vault_secrets = "Key Vault Secrets User"
        key_vault_crypto  = "Key Vault Crypto User"
        blob_data         = "Storage Blob Data Contributor"
        blob_delegator    = "Storage Blob Delegator"
      }
    }
    bff = {
      service_account = "connect-bff"
      roles = {
        key_vault_secrets = "Key Vault Secrets User"
        key_vault_crypto  = "Key Vault Crypto User"
      }
    }
    worker = {
      service_account = "connect-worker"
      roles = {
        # Writes each new tenant database's credentials (Fleet.provision on approval).
        key_vault_secrets = "Key Vault Secrets Officer"
        key_vault_crypto  = "Key Vault Crypto User"
        blob_data         = "Storage Blob Data Contributor"
        blob_delegator    = "Storage Blob Delegator"
      }
    }
    intelligence = {
      service_account = "connect-intelligence"
      roles = {
        key_vault_secrets = "Key Vault Secrets User"
        blob_data         = "Storage Blob Data Reader"
      }
    }
    migrate = {
      service_account = "connect-migrate"
      roles = {
        # Writes the tenant cluster's addresses (connect-migrate cluster) and the database
        # credentials of tenants it provisions.
        key_vault_secrets = "Key Vault Secrets Officer"
      }
    }
    # Ory Hydra, in its own namespace: reads its database URL and secrets (deploy/addons/hydra).
    hydra = {
      namespace       = "ory"
      service_account = "hydra"
      roles = {
        key_vault_secrets = "Key Vault Secrets User"
      }
    }
  }

  role_assignments = merge([
    for identity, spec in local.identities : {
      for key, role in spec.roles : "${identity}.${key}" => {
        identity = identity
        role     = role
        scope    = startswith(key, "key_vault") ? var.key_vault_id : var.storage_account_id
      }
    }
  ]...)
}

resource "azurerm_user_assigned_identity" "this" {
  for_each            = local.identities
  name                = "id-${var.name_prefix}-${each.key}"
  resource_group_name = var.resource_group_name
  location            = var.location
  tags                = var.tags
}

resource "azurerm_federated_identity_credential" "this" {
  for_each  = local.identities
  name      = "fic-${each.value.service_account}"
  parent_id = azurerm_user_assigned_identity.this[each.key].id
  issuer    = var.oidc_issuer_url
  subject   = "system:serviceaccount:${try(each.value.namespace, var.namespace)}:${each.value.service_account}"
  audience  = ["api://AzureADTokenExchange"]
}

resource "azurerm_role_assignment" "this" {
  for_each             = local.role_assignments
  scope                = each.value.scope
  role_definition_name = each.value.role
  principal_id         = azurerm_user_assigned_identity.this[each.value.identity].principal_id
  principal_type       = "ServicePrincipal"
}

output "client_ids" {
  description = "identity => client id, for deploy/overlays/<env> (REPLACE-<env>-<identity>-client-id)."
  value       = { for key, identity in azurerm_user_assigned_identity.this : key => identity.client_id }
}
