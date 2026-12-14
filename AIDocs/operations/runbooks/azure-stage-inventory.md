# Azure stage inventory (built by the infrastructure partner, 20 Nov 2026)

What exists in the stage environment, from the partner's handover email (Noventiq, ticket
`PR202611200846MMGUY`, 20 Nov 2026). The partner built it by hand in the portal, **not**
with the OpenTofu in `infrastructure/`, so names and address ranges differ from
`infrastructure/environments/stage` and `deploy/overlays/stage`. The email itself stays out
of the repository (it holds the partner staff's personal contact details); Ghanshyam keeps
it. No secrets, keys or connection strings are recorded here. Subscription and tenant ids
are left out on purpose.

Billing: monthly (pay-as-you-go) plan; reserved instances are bought once stage is tested.

## Resources

All in resource group **`rg-connectai-stage`**, region **East US 2**.

| Resource | Name | Settings |
|---|---|---|
| AKS | `aks-connectai-stage` | Kubernetes 1.36.5, **Free** tier, system and user node pools, 128 GB OS disk per node |
| Key Vault | `kv-connectai-stage` | Standard, soft delete on, **purge protection off**; Ghanshyam has Key Vault Administrator |
| Azure Managed Redis | `redis-connectai` | Balanced B1, non-TLS access off |
| Storage account | `connectaistaging` | StorageV2, Standard, LRS |
| PostgreSQL flexible server | `postgresql-connectai-staging` | PostgreSQL 18.6, General Purpose D2ds v5 (2 vCores, 8 GiB), 256 GiB, HA off, zone 2, VNet-integrated in `snet-postgresql` |
| Container registry | `moaregistry` | **Basic** SKU, attached to the AKS cluster, public endpoint, no private endpoint (Basic cannot have one); it existed before this project |
| Load balancer | `kubernetes` (AKS-managed) | Public IP `48.204.178.26` |
| Azure Monitor workspace | `connectaiazuremonitorworkspace-eus2` | Managed Prometheus |

## Network

VNet **`vnet-connectai-stage`**:

| Subnet | Range | Purpose |
|---|---|---|
| `snet-aks` | 10.62.0.0/22 | AKS node pools |
| `snet-agc` | 10.62.4.0/24 | Application Gateway for Containers |
| `snet-pe` | 10.62.5.0/24 | Private endpoints |
| `snet-runners` | 10.62.6.0/26 | Azure DevOps runner pool |
| `snet-postgresql` | 10.62.7.0/27 | PostgreSQL flexible server (delegated) |

Private connectivity:

| Service | Private DNS zone |
|---|---|
| PostgreSQL | `postgresql-connectai-staging.private.postgres.database.azure.com` |
| Blob storage | `privatelink.blob.core.windows.net` |
| Managed Redis | `privatelink.redis.azure.net` |
| Key Vault | `privatelink.vaultcore.azure.net` |

## Not in the handover (ask or check)

- Managed identities and federated credentials for the five workload identities
  (`connect-api`, `-bff`, `-worker`, `-intelligence`, `-migrate`) and Hydra; whether AKS has
  workload identity and the OIDC issuer on.
- Whether AKS has the Key Vault CSI driver add-on and the application routing add-on, or
  whether ingress is meant to go through Application Gateway for Containers only (there is a
  subnet for it, but no gateway resource is listed).
- Azure OpenAI and Document Intelligence resources for stage.
- DNS zone and TLS certificate for the stage hosts.
- Outbound internet for `snet-runners` (NAT gateway or other).
- Entra groups for AKS admins and PostgreSQL admins.
- Whether `moaregistry` is shared with other MyOffice Answer products.

Read-only commands that answer most of these:

```powershell
az resource list -g rg-connectai-stage --query "[].{name:name, type:type}" -o table
az identity list -g rg-connectai-stage --query "[].{name:name, clientId:clientId}" -o table
az aks show -g rg-connectai-stage -n aks-connectai-stage --query "{wi:securityProfile.workloadIdentity.enabled, oidc:oidcIssuerProfile.enabled, appRouting:ingressProfile.webAppRouting.enabled, kvCsi:addonProfiles.azureKeyvaultSecretsProvider.enabled, apiPrivate:apiServerAccessProfile.enablePrivateCluster}" -o json
az network vnet subnet show -g rg-connectai-stage --vnet-name vnet-connectai-stage -n snet-runners --query "{delegations:delegations[].serviceName, nat:natGateway.id, nsg:networkSecurityGroup.id}" -o json
```

## What differs from the repository

The repository assumed OpenTofu would build stage. Every stage file names the OpenTofu
resources instead of these:

| Repository says | Stage has | Where it is written |
|---|---|---|
| `rg-connect-stage`, `aks-connect-stage` | `rg-connectai-stage`, `aks-connectai-stage` | `.azuredevops/pipelines/deploy.yml` |
| `acrconnectstage.azurecr.io` (Premium, private) | `moaregistry.azurecr.io` (Basic, public) | `deploy.yml`, `deploy/overlays/stage/kustomization.yaml` |
| `kv-connect-stage` | `kv-connectai-stage` | overlay, `deploy/config/stage/common.env` |
| `stconnectstage` | `connectaistaging` | `deploy/config/stage/common.env` |
| VNet 10.41.0.0/16 | 10.62.0.0/16 | `infrastructure/environments/stage/terraform.tfvars` |
| Kubernetes 1.34, Standard tier | 1.36.5, Free tier | `terraform.tfvars` |
| AKS application routing (managed nginx) | Application Gateway for Containers subnet | `deploy/base/ingress.yaml` annotations |
