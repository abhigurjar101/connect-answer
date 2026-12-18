# Azure infrastructure (OpenTofu)

One root module, one state file per environment. Values per environment are in
`infrastructure/environments/<env>/terraform.tfvars`, backend settings in `backend.hcl`.

```powershell
tofu -chdir=infrastructure/providers/azure init -backend-config=../../environments/stage/backend.hcl
tofu -chdir=infrastructure/providers/azure plan  -var-file=../../environments/stage/terraform.tfvars -out=stage.tfplan
tofu -chdir=infrastructure/providers/azure apply stage.tfplan
```

Run it from a runner that can reach the private endpoints (a self-hosted agent in the VNet, or
add the runner's public address to `operator_ip_ranges` for the first apply). The runbook is
`AIDocs/operations/runbooks/azure-first-provisioning.md`.

## Modules

| Module | Creates | Notes |
|---|---|---|
| `resource-group` | Resource group, monthly budget | Budget alerts at 80 % actual and 100 % forecast |
| `log-analytics` | Workspace | Or reuse an existing one (`log_analytics_create = false`) |
| `network` | VNet, `snet-aks-nodes`, `snet-private-endpoints` + NSG, private DNS zones (postgres, redis, blob, vault, acr) | Each service module adds its own private endpoint |
| `aks` | AKS Standard tier, system pool (critical add-ons only) and `apps` user pool, both across zones 1–3 | Azure CNI overlay + Cilium policy, Entra RBAC, local accounts off, OIDC issuer, workload identity, Secrets Store CSI (rotation 2 min), Container Insights, application routing (managed nginx), patch auto-upgrade in a Sunday window |
| `postgresql` | Flexible Server 18, private endpoint, Entra admin, server parameters, admin password in Key Vault | HA zone-redundant when `postgres_high_availability`; built-in PgBouncer (transaction mode, `max_prepared_statements = 200`); `azure.extensions` = VECTOR, PG_STAT_STATEMENTS, PGCRYPTO, CITEXT, BTREE_GIN; backups 35 days; geo-redundant backup is a variable; `prevent_destroy` |
| `redis` | Azure Managed Redis, private endpoint | `EnterpriseCluster` policy (single endpoint, plain client), TLS only, `VolatileLRU` |
| `storage` | StorageV2, `tenant-files` and `universal-imports` containers, lifecycle policy, private endpoint | Shared keys off, versioning, change feed, soft delete 30 days, point-in-time restore 29 days, Cool after 30 days, Cold after 180, versions deleted after 90; optional CMK. Apply still needs owner sign-off before stage/prod; existing accounts need the new container created or confirmed. |
| `key-vault` | Key Vault (RBAC), private endpoint, Secrets Officer assignments | Purge protection, 90-day soft delete, `premium` if tenant keys must be HSM-backed |
| `acr` | Premium registry per environment, AcrPush/AcrPull | Zone redundant; untagged manifests kept 30 days; public endpoint on for Microsoft-hosted agents until agents run in the VNet |
| `workload-identity` | One user-assigned identity per ServiceAccount, federated credentials, roles | api/worker: Key Vault Secrets + Crypto User, Blob Data Contributor, Blob Delegator; bff: Secrets + Crypto; intelligence: Secrets, Blob Data Reader; migrate: Secrets |

## Sizes chosen where the blueprint is silent

| Setting | dev | stage | prod | Why |
|---|---|---|---|---|
| AKS tier | Free | Standard | Standard | ADR-004 §4.3: Standard where an SLA matters |
| System pool | 1–2 × D2ds_v5 | 2–3 × D2ds_v5 | 3 × D2ds_v5 | One per zone in prod |
| User pool | 1–3 × D2ds_v5 | 2–4 × D4ds_v5 | 3–6 × D4ds_v5 | ADR-004 §4.1a workloads; revise after load test |
| PostgreSQL | D2ds_v5, 128 GiB | D2ds_v5, 256 GiB | D4ds_v5, 512 GiB, zone-redundant HA | ADR-004 §4.1/§4.2 illustrative SKUs; GP needed for PgBouncer |
| Managed Redis | Balanced_B0 | Balanced_B1 | Balanced_B3 HA | ADR-004 §4.1 middle option until the load test |
| Blob redundancy | LRS | LRS | ZRS | Zone failure in prod |
| Log retention | 30 days | 30 days | 90 days | |
| Budget (USD/month) | 400 | 700 | 2,400 | ADR-004 §4.3 planning envelope |
| Address space | 10.40.0.0/16 | 10.41.0.0/16 | 10.42.0.0/16 | Non-overlapping, so environments can be peered to the existing estate |

## Not validated here

`tofu validate` was not run when these files were written (no OpenTofu or Terraform on the
authoring machine). Run `tofu init -backend=false && tofu validate` first; check especially the
`azurerm_managed_redis` block and the PostgreSQL `version = "18"` value against the provider
version you lock.
