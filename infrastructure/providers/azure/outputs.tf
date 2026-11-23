# Everything the Kubernetes overlay and the pipelines need. No secret values.

output "resource_group_name" {
  value = module.resource_group.name
}

output "aks_name" {
  value = module.aks.name
}

output "aks_oidc_issuer_url" {
  value = module.aks.oidc_issuer_url
}

output "acr_login_server" {
  description = "deploy/overlays/<env> images newName prefix."
  value       = module.acr.login_server
}

output "key_vault_name" {
  description = "SecretProviderClass keyvaultName."
  value       = module.key_vault.name
}

output "key_vault_uri" {
  description = "CONNECT_KEY_VAULT_URL."
  value       = module.key_vault.uri
}

output "blob_account_url" {
  description = "CONNECT_AZURE_BLOB_ACCOUNT_URL."
  value       = module.storage.blob_endpoint
}

output "postgres_fqdn" {
  description = "Host for the CONNECT_*_DATABASE_URL secrets: 5432 direct, 6432 PgBouncer."
  value       = module.postgresql.fqdn
}

output "redis_hostname" {
  description = "Host for the CONNECT_CACHE_URL secret (rediss://, port 10000)."
  value       = module.redis.hostname
}

output "workload_identity_client_ids" {
  description = "identity => client id for the overlay's ServiceAccounts and SecretProviderClasses."
  value       = module.workload_identity.client_ids
}

output "image_signing_public_key_pem" {
  description = "The cosign public key Kyverno verifies images with (empty outside prod)."
  value       = module.key_vault.image_signing_public_key_pem
}
