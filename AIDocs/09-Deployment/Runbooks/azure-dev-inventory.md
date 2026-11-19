# Azure dev inventory and first plan (19 Nov 2026)

Evidence for ADR-004 §7 gates 1–3 in the dev subscription, gathered read-only with the Azure
CLI. Nothing was created, changed or registered; no keys, secrets or connection strings were
read. Subscription and tenant ids are left out of this file on purpose.

## What is there

- Subscription **Taskflow-Answer-DEV-CSP** (directory MyOffice Answer), the only one the
  signed-in account sees. It is shared: AI services, ML workspaces, a MySQL flexible server
  (`tfa-dev-db`), a Redis cache, a container app environment with its own ACR, a Key Vault,
  two storage accounts, automation runbooks and VM network security groups, mostly in
  `eastus`.
- Resource groups: `TFA-Dev-Storage-Group`, `TFA-dev-group`, `TFA-db-group`, `ghanshyamj-rg`,
  `NetworkWatcherRG`, `DefaultResourceGroup-eastus`, and one Visual Studio Online group.
- No AKS cluster and no PostgreSQL server yet. Nothing named `connect-*` exists.
- VNets: `TFA-dev-vnet` 10.0.0.0/24 and `vnet01` 172.16.0.0/26. Ours, 10.40.0.0/16, does not
  overlap either.

## Gate results

| Check | Result |
|---|---|
| Region (tfvars: `eastus2`) | Usable. Regional quota 50 vCPUs, DDSv5 family 50, none used; dev needs at most 10 |
| `Standard_D2ds_v5` | No restrictions in eastus2, zones 1–4 |
| PostgreSQL 18, `GP_Standard_D2ds_v5` | Offered in eastus2, not offer-restricted |
| Zone-redundant HA for PostgreSQL | **Not available** to this subscription in eastus2 (`ZoneRedundantHa` disabled). Fine for dev (HA off); decide before stage/prod |
| AKS versions in eastus2 | 1.34–1.37 under standard support; 1.34 (tfvars) is the oldest. Suggest 1.36 for dev |
| Resource providers | `Microsoft.ContainerService` and `Microsoft.DBforPostgreSQL` **not registered**. The rest are |
| Global names | `stconnecttfstate`, `stconnectdev`, `acrconnectdev` are taken elsewhere in Azure. With `name_suffix = "caai"` all four names (state account, storage, ACR, Key Vault) are free |

## Access: the blocker

The signed-in account is **Contributor** on the subscription, plus data roles on two existing
resources. The plan creates **15 role assignments** (workload identities on Key Vault and Blob,
the AKS kubelet on ACR, the routing add-on on Key Vault). Contributor cannot create role
assignments, so an apply would stop there. One of these is needed:

- an Owner runs the apply, or
- the OpenTofu runner identity gets **Role Based Access Control Administrator** on
  `rg-connect-dev` only, with the condition limiting it to the roles the plan assigns
  (Key Vault Secrets User, Key Vault Crypto User, Storage Blob Data Contributor, Storage Blob
  Data Reader, Storage Blob Delegator, AcrPull; plus AcrPush and Key Vault Secrets Officer once
  the CI identity and secrets officers are filled in).

## The plan

`tofu plan` for dev against the real subscription, local state in a scratch copy (the state
account does not exist yet), resource provider registration switched off
(`ARM_RESOURCE_PROVIDER_REGISTRATIONS=none`), no plan file saved:

**73 to add, 0 to change, 0 to destroy**, no errors, no warnings. Sensitive values show as
`(sensitive value)` only.

The first run found a bug, fixed in the same change as this file: the ACR pull grant used
`for_each` over the AKS kubelet id, which is only known after apply, so a real apply would
have failed. It is now a map with a fixed key. A deprecated argument on the federated
identity credentials was removed.

## Before an apply (each needs a go-ahead)

1. Register the two providers (`az provider register -n Microsoft.ContainerService` and
   `-n Microsoft.DBforPostgreSQL`).
2. Create the state account (runbook step 2) as `stconnecttfstatecaai`, and set it in
   `infrastructure/environments/dev/backend.hcl`.
3. Fill the `REPLACE` values in `dev/terraform.tfvars`: subscription and tenant ids,
   `name_suffix = "caai"`, the platform admins group (AKS admin), the PostgreSQL admins group,
   the secrets officers, the CI push identity, budget contacts. With the zero GUIDs the AKS
   and PostgreSQL admin settings would fail.
4. Sort out access (above).
5. Gate 4: price the plan in the Pricing Calculator (ACR Premium, two to five D2ds_v5 nodes,
   PostgreSQL GP D2ds_v5 with 128 GB, Managed Redis B0, Log Analytics) against the 400 budget.
6. Gate 2: decide whether to reuse the existing Log Analytics workspace
   (`log_analytics_create = false`) or keep ours separate.
