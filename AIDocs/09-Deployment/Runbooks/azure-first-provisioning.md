# Azure first provisioning

Once per environment (dev, then stage, then prod). Secrets never go in git, and neither do
subscription, tenant and principal ids: names and sizes go in
`infrastructure/environments/<env>/terraform.tfvars`, ids in the git-ignored
`ids.local.tfvars` beside it (`scripts/infra/env_settings.py`), and secrets straight into
Key Vault (`scripts/infra/database-secrets.ps1`). For dev, follow
[bringing up dev](azure-dev-bring-up.md), which runs these steps with the scripts.

## 1. Gates before anything is created (ADR-004 §7)

Tick each one and link the evidence (ticket, calculator export, load test report) in the
release record. Production is not provisioned until every box is ticked.

- [ ] **Gate 1 — Inventory.** Subscriptions, regions, resource groups, AKS clusters, App
      Service plans, VM scale sets, VNets and subnets, NAT/firewall, Key Vaults, ACRs, Log
      Analytics workspaces, storage accounts, caches and MySQL SKUs of the existing estate.
- [ ] **Gate 2 — Reuse decision.** Which shared resources have spare capacity and whether
      their network, access, retention and compliance boundaries allow reuse (ADR-004 §6). If
      an existing AKS, workspace or registry is reused, change the matching module input
      (`log_analytics_create = false`, or remove the module) before the first plan.
- [ ] **Gate 3 — PostgreSQL 18 in the region.** Flexible Server 18 available, pgvector version
      confirmed, zone-redundant HA available in the region, built-in PgBouncer on, and
      `pgbouncer.max_prepared_statements` > 0 (the module sets 200).
- [ ] **Gate 4 — Pricing Calculator** for the chosen SKUs, storage, IOPS, backup retention and
      traffic. Set `budget_amount` from it.
- [ ] **Gate 5 — Load test** of the 25-tenant envelope: API p95/p99, DB CPU/IOPS/connections,
      PgBouncer pool wait, cache working set, worker throughput, log GB/day. Adjust node pools,
      PostgreSQL SKU and `deploy/` resources from it.
- [ ] **Gate 6 — Compliance.** BAA scope, service eligibility, data-flow diagrams, PHI
      handling, key ownership, backup/restore, incident response and evidence for every new
      service (ADR-010 register entries).
- [ ] **Gate 7 — Budget recorded.** The shared-versus-dedicated decision and the approved
      monthly budget.
- [ ] **Gate 8 — Managed Redis SKU** from the load test (`redis_sku_name`).
- [ ] **Gate 9 — Geo-redundant backup** decided for the production server
      (`postgres_geo_redundant_backup`). It cannot be changed after the server exists.

## 2. One-time state storage

A platform admin, from Cloud Shell:

```bash
az group create -n rg-connect-tfstate -l <region>
az storage account create -n stconnecttfstate -g rg-connect-tfstate -l <region> \
  --sku Standard_ZRS --min-tls-version TLS1_2 --allow-blob-public-access false \
  --allow-shared-key-access false
az storage account blob-service-properties update -n stconnecttfstate -g rg-connect-tfstate \
  --enable-versioning true --enable-delete-retention true --delete-retention-days 30
az storage container create -n tfstate --account-name stconnecttfstate --auth-mode login
```

Grant `Storage Blob Data Contributor` on the account to the OpenTofu runner identity and the
platform admins only. The state holds the PostgreSQL admin password.

## 3. Entra groups and service connections

- Groups: platform admins (AKS admin, Key Vault Secrets Officer), PostgreSQL admins.
- Azure DevOps service connections (workload identity federation, no secrets):
  `sc-connect-build` (AcrPush on the dev registry), `sc-connect-signing` (signing identity for
  cosign), `sc-connect-stage`, `sc-connect-prod` (AcrPush on their registry, AcrPull on the
  previous one, AKS RBAC Writer on the `connect-<env>` namespace, Argo CD read).
- Azure DevOps environments `connect-stage` and `connect-prod`: add an **Exclusive lock** check
  to both, and **Approvals** (two named approvers) to `connect-prod`.
- Variable group `connect-release` with `LAST_RESTORE_DRILL_DATE` (YYYY-MM-DD).
- Repository: allow the build service to push to `main` for the GitOps commit (bypass policy
  for that identity only), or point Argo CD at a protected `release` branch instead.

## 4. Apply OpenTofu

Fill the `REPLACE` values in `infrastructure/environments/<env>/terraform.tfvars` and
`backend.hcl`. Run from a runner that can reach the private endpoints (or add its address to
`operator_ip_ranges` for this apply and remove it after).

```bash
cd infrastructure/providers/azure
tofu init -backend-config=../../environments/<env>/backend.hcl
tofu validate
tofu plan -var-file=../../environments/<env>/terraform.tfvars -out=<env>.tfplan
tofu apply <env>.tfplan
tofu output
```

## 5. Secrets into Key Vault

From `tofu output`: `postgres_fqdn`, `redis_hostname`. Create the database roles and databases
with `connect-migrate` (control-plane, platform) as the backend documents, then set every secret
named in `deploy/base/secret-provider-classes.yaml` (for example
`connect-control-plane-database-url`, `connect-tenant-cluster-pooled-url` on port 6432,
`connect-tenant-cluster-direct-url` on port 5432, `connect-cache-url` as
`rediss://:<key>@<redis_hostname>:10000/0`). A secret that is listed but missing stops the pod
from starting: remove unused integrations from the class with an overlay patch instead of
storing a dummy value.

Import the TLS certificate as `connect-<env>-tls` (Key Vault certificate) for the ingress.

## 6. Cluster add-ons (platform admin, once per cluster)

1. Argo CD (namespace `argocd`) and Kyverno (namespace `kyverno`), from their pinned Helm
   charts, mirrored into the environment's ACR.
2. OpenTelemetry collector in namespace `observability` with the redaction processor.
3. Ory Hydra and the platform login app in namespace `ory` (identity work, blueprint step 2).
4. `kubectl apply -k deploy/argocd` — creates the project, the policies application and the
   environment applications.

## 7. Wire the overlay

In `deploy/overlays/<env>/kustomization.yaml` replace every `REPLACE-<env>-<identity>-client-id`
with `tofu output workload_identity_client_ids`, and `REPLACE-entra-tenant-id`. In
`deploy/policies/verify-images.yaml` (three places) and `deploy/policies/image-signing.pub`, replace
`REPLACE-signing-public-key` with the body of `tofu output image_signing_public_key_pem` from prod
(decision D29: images are signed with the Key Vault key `connect-image-signing`, not keyless).
Check `deploy/config/<env>/common.env`
against `tofu output key_vault_uri` and `blob_account_url`. Commit; the first release pipeline
run fills the image digests.

## 8. Before the first production tenant

- [ ] All six restore drills passed (20 §11) — see [restore drill](restore-drill.md).
- [ ] `/health/ready` on api and bff, `/version.json` on all three web apps.
- [ ] Kyverno rejects an unsigned test image in `connect-<env>` (try `kubectl run` with a
      public image; it must be refused).
- [ ] NetworkPolicy: a pod in `connect-<env>` cannot reach `connect-intelligence` unless it is
      a worker.
