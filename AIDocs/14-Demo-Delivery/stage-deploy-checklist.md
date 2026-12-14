# Stage deploy checklist (thread G1, step 1)

Written 14 Dec 2026 from the code on `main` (6204d812). Goal: first images on
`aks-connect-stage` / `rg-connect-stage` by Tuesday 15 Dec evening.

**Who:** **G** = Ghanshyam (every Azure admin action, every secret, every portal step,
Azure DevOps settings). **C** = Claude (code and docs in this repository, only after G
approves the design; red lane). Claude never runs `az` against Azure and never sees a
secret value. Every command below is for G to run in PowerShell from the repository root.

Sources read: `AIDocs/09-Deployment/pr-review-notes.md`, `deploy/README.md`,
`AIDocs/09-Deployment/Runbooks/azure-dev-bring-up.md` (the dev run is the template for
stage), `.azuredevops/pipelines/{deploy,build-images}.yml`,
`templates/{deploy-environment,variables}.yml`, `infrastructure/environments/stage`,
`deploy/overlays/stage`, `deploy/config/stage`, `deploy/policies`, `deploy/jobs/bootstrap`,
`deploy/argocd`, `scripts/infra/*`, `infrastructure/providers/azure`.

## Update 14 Dec: stage was built by the partner, not by OpenTofu

The partner's handover ([azure-stage-inventory.md](../09-Deployment/Runbooks/azure-stage-inventory.md))
shows stage exists under other names (`rg-connectai-stage`, `aks-connectai-stage`,
`kv-connectai-stage`, `connectaistaging`, `redis-connectai`, `postgresql-connectai-staging`,
VNet 10.62.0.0/16) with the Basic, public registry `moaregistry`. What that changes below:

| Section | Change |
|---|---|
| §0, §1, §2 (OpenTofu) | **Superseded** unless G wants stage imported into OpenTofu. Proposed: keep the partner's resources, create only what is missing (workload identities and federated credentials, signing key) with `az`, and commit the real names. `database-secrets.ps1` reads names from `tofu output`, so it needs the names as parameters (C). |
| §3, §5, §6, §7 | Every `rg-connect-stage`, `aks-connect-stage`, `acrconnectstage`, `kv-connect-stage`, `stconnectstage` becomes the partner's name (C, one PR). |
| §8, the 403 | The stage registry is **public**, so hosted agents can push to it; the 403 was the private **dev** registry. For stage only, the build can push straight to `moaregistry` and the release can skip the dev-to-stage copy. A pool is then needed only to reach the private Key Vault for signing. If it stays, it goes in the existing `snet-runners` (10.62.6.0/26), not a new 10.41.9.0/27 subnet. **Needs G's decision** (see the reply of 14 Dec). |
| §6, field key (B1) | `kv-connectai-stage` has **purge protection off**. A deleted field-encryption key would make every sealed field unreadable for good. Turn purge protection on before creating that key; it cannot be turned off again (G). |
| §7, ingress | Stage has a subnet for Application Gateway for Containers, while `deploy/base/ingress.yaml` is written for the AKS application routing add-on. G confirms which one; the other needs new manifests (C). |
| PostgreSQL | VNet-integrated server (`snet-postgresql`), not a private endpoint. The app expects PgBouncer on 6432: the server's built-in PgBouncer must be on (G: server parameter `pgbouncer.enabled = true`). |

## Blockers first

These stop stage even when every value below is filled in.

| # | Blocker | Fix | Who |
|---|---|---|---|
| B1 | **Hosts cannot start outside dev without a Key Vault field key.** `Settings` refuses `CONNECT_FIELD_KEK=secret:...` when `CONNECT_ENV=stage` (`backend/src/connect/platform/config/settings.py:567`), and `keyvault:<url>` needs a wrapper that nothing registers (`register_keyvault_wrapper` has no caller; `field_keys.py:57`). | Build the Key Vault key wrapper in `connect.integrations` and register it from the hosts (red lane: PHI encryption, D38). G creates the key (see §6). Decide whether this is G1 or a new thread; G2 does not cover it. | C (code), G (key) |
| B2 | **Registry 403.** Hosted agents cannot reach the dev registry, which the build pushes to and the stage release copies from (`deploy.yml` `sourceRegistry: acrconnectdevcaai.azurecr.io`). | §8: needs G's choice. | G decides, then G + C |
| B3 | **No signing key.** `deploy-environment.yml:89` fails on `REPLACE` in `image-signing.pub`; `cosign verify` then needs real signatures; Kyverno `connect-verify-images` is `Enforce` for `connect-stage`. The KMS key is planned only in `kv-connect-prod` (`build-images.yml:29`), which does not exist. | §4: needs G's choice of where the key lives. | G decides, then G + C |
| B4 | **The release pushes straight to `main`** (`deploy-environment.yml:164`). If `main` has branch policies, the push is refused. | ADO: Project settings > Repositories > Connect Answer AI > Security > `<project> Build Service` > "Bypass policies when pushing" = Allow, and "Contribute" = Allow. Confirm this is acceptable for the demo. | G |
| B5 | **Pods wait forever for missing secrets.** Stage uses the base `SecretProviderClass` lists, which name Sentry, Anthropic, Twilio and FluidPay. | Stage patch like `deploy/overlays/dev/secret-provider-classes.dev.yaml` (G1 step 3). | C |
| B6 | **No sign-in.** Hydra and the login app have no manifests (`deploy/README.md` "Not here"). | G1 step 3: `deploy/addons/hydra` in namespace `ory`, BFF client, `CONNECT_HYDRA_*` / `CONNECT_BFF_*` config. | C, then G installs |
| B7 | **Domain undecided.** `deploy.yml`, the stage overlay and `common.env` say `stage.connectanswer.com`; the review notes say the product moves to `connectanswer.ai`. | G decides before DNS and TLS (§7). | G |

## 0. Confirm what exists (read-only, about 10 minutes)

Stage was never applied from this repository as far as the code shows (no
`ids.local.tfvars`, no client ids). Check before planning anything:

```powershell
az login --tenant <tenant id>
az account set --subscription <stage subscription id>
az resource list --resource-group rg-connect-stage --query "[].{name:name, type:type}" -o table
az aks show -g rg-connect-stage -n aks-connect-stage --query "{k8s:kubernetesVersion, oidc:oidcIssuerProfile.issuerUrl, wi:securityProfile.workloadIdentity.enabled}" -o json
```

- If the resource group holds only the AKS cluster (made by hand), OpenTofu must import it
  or it will try to create a second one. Tell C what the list shows; the plan differs.
- Stage names have **no suffix** (`terraform.tfvars` has no `name_suffix`), so OpenTofu
  will create `kv-connect-stage`, `acrconnectstage`, `stconnectstage`. Dev needed `caai`
  because names were taken. Check they are free:

```powershell
az acr check-name --name acrconnectstage
az storage account check-name --name stconnectstage
az rest --method post --url "https://management.azure.com/subscriptions/<sub id>/providers/Microsoft.KeyVault/checkNameAvailability?api-version=2023-07-01" --body '{\"name\":\"kv-connect-stage\",\"type\":\"Microsoft.KeyVault/vaults\"}'
```

  If any is taken, tell C: a suffix changes the overlay, `common.env`, `deploy.yml` and the
  Argo app together.

## 1. `infrastructure/environments/stage/backend.hcl`

| Value | Where it comes from | Who |
|---|---|---|
| `storage_account_name = "stconnecttfstate"` (REPLACE if taken) | Use the state account dev already uses (same `rg-connect-tfstate`): `az storage account list -g rg-connect-tfstate --query "[].name" -o tsv`. Dev's `infrastructure/environments/dev/backend.hcl` shows the name in use. | G reads, C commits the name |

## 2. `infrastructure/environments/stage/terraform.tfvars`

Follow dev: ids that identify the subscription and tenant go in the git-ignored
`ids.local.tfvars`, written by `scripts/infra/env_settings.py stage ...`, not in the
committed file.

| Value | Command or portal step | Who |
|---|---|---|
| `subscription_id` | `az account show --query id -o tsv` (signed in to the stage subscription) | G, into `ids.local.tfvars` |
| `tenant_id` | `az account show --query tenantId -o tsv` | G, into `ids.local.tfvars` |
| `location` (REPLACE after gate 1 and 3) | `az aks show -g rg-connect-stage -n aks-connect-stage --query location -o tsv`; must match the existing cluster | G reads, C commits |
| `aks_admin_group_object_ids` | `az ad group show --group <platform admins group name> --query id -o tsv` | G, `--platform-admins-group` |
| `postgres_entra_admin_object_id` | `az ad group show --group sg-connect-stage-postgres-admins --query id -o tsv`. If the group does not exist: Entra admin center > Groups > New group (security), name `sg-connect-stage-postgres-admins` | G, `--postgres-admins-group` |
| `postgres_entra_admin_principal_name` | The group name above, if different | G reads, C commits |
| `secrets_officer_principal_ids` | Platform admins group id (as dev); add the OpenTofu runner if one exists | G, via `env_settings.py` |
| `acr_push_principal_ids` | Object id of the identity behind `sc-connect-stage` (§5): ADO service connection > Manage App registration / identity > Object id, or `az ad sp show --id <app id> --query id -o tsv` | G, `--build-principal` |
| `budget_contact_emails` | Who gets the budget alerts | G, `--budget-email` |
| `image_signing_key` / `image_signer_principal_ids` (not in the file yet) | Only if §4 picks the stage vault | G decides, C commits |

Then, as in the dev runbook steps 1 to 3 (each apply is a go-ahead for G):

```powershell
uv run python scripts/infra/env_settings.py stage --subscription-id <guid> --tenant-id <guid> --platform-admins-group <guid> --postgres-admins-group <guid> --build-principal <guid> --budget-email <email> --budget 700
powershell -File scripts/infra/plan.ps1 stage -ImportResourceGroup -OperatorIp <your public IPv4>
tofu -chdir="infrastructure/providers/azure" apply "$env:LOCALAPPDATA\connect-dev\tofu\stage.tfplan"
```

Note: `env_settings.py` checks that the build principal is `id-connect-build`; for stage
it is the deploy identity, so G may need `--no-verify` (C can fix the check if wanted).

## 3. `deploy/overlays/stage/kustomization.yaml`

| Value | Command | Who |
|---|---|---|
| `REPLACE-stage-api-client-id`, `-bff-`, `-worker-`, `-intelligence-`, `-migrate-` (each twice: ServiceAccount and SecretProviderClass) | `tofu -chdir="infrastructure/providers/azure" output -json workload_identity_client_ids` after the stage apply. Client ids are identifiers, not secrets | G runs, C commits |
| `REPLACE-entra-tenant-id` | `az account show --query tenantId -o tsv` (the CSI driver needs it; dev commits it the same way) | G runs, C commits |
| `kv-connect-stage`, `acrconnectstage.azurecr.io`, ingress hosts | Correct only if §0 found the names free and B7 keeps `.com` | G confirms |
| Image digests `sha256:000...` | Written by the release pipeline; no hand edit | pipeline |
| TLS certificate `connect-stage-tls` in `kv-connect-stage` | §7 | G |

Also hard-wired to dev and needed once for stage: `deploy/jobs/bootstrap/kustomization.yaml`
(namespace `connect-dev`, `config/dev`, dev registry) and
`deploy/jobs/bootstrap/secret-provider-class.yaml` (dev migrate client id, dev vault, tenant
id). C adds a stage variant; G gives the migrate client id from the output above and the
first `connect-api` digest:

```powershell
az acr repository show-manifests --name acrconnectstage --repository connect-api --orderby time_desc --top 1 --query "[0].digest" -o tsv
```

## 4. `deploy/policies/image-signing.pub` and `verify-images.yaml`

`REPLACE-signing-public-key` appears in `image-signing.pub` and three times in
`verify-images.yaml`. A public key is not a secret, so C can commit it once G provides it.

Decision for G (B3):

1. **Key in `kv-connect-stage` now** (recommended for the demo): set `image_signing_key =
   true` and `image_signer_principal_ids = [<sc-connect-signing object id>]` in stage, apply,
   then `tofu -chdir="infrastructure/providers/azure" output -raw image_signing_public_key_pem`.
   C points `signingKmsKey` in `build-images.yml` at
   `azurekms://kv-connect-stage.vault.azure.net/connect-image-signing`. When prod exists, the
   key moves (new public key, one policy PR).
2. Keyless (`signingMode: keyless`): no key to keep, but needs Fulcio/Rekor reachable and a
   different Kyverno attestor. More change than option 1.
3. Unsigned for the demo: Kyverno `Audit` for `connect-stage` and the cosign checks skipped.
   Fastest, but it weakens a control (D29) and needs G's explicit approval.

Either way G creates the `sc-connect-signing` service connection (§5) and, for option 1,
runs the apply.

## 5. `.azuredevops/pipelines/deploy.yml` and templates

| Item | Command or portal step | Who |
|---|---|---|
| Service connection `sc-connect-stage` | ADO > Project settings > Service connections > New > Azure Resource Manager > Workload identity federation (automatic) > scope `rg-connect-stage`. Then roles for its identity: `AcrPush` on `acrconnectstage`, `AcrPull` on `acrconnectdevcaai`, `Azure Kubernetes Service Cluster User Role` and `Azure Kubernetes Service RBAC Writer` (namespace `connect-stage`) on the cluster, `Reader` on `argocd` namespace for the health gate: `az role assignment create --assignee <object id> --role AcrPush --scope $(az acr show -n acrconnectstage --query id -o tsv)` (and so on) | G |
| Service connection `sc-connect-signing` (`variables.yml:15`) | As above; role `Key Vault Crypto User` on the signing key comes from OpenTofu (§4) | G |
| ADO environment `connect-stage` | Pipelines > Environments > New > `connect-stage`; add check "Exclusive lock" (the template relies on it, `deploy-environment.yml:142`) | G |
| Variable group `connect-release` / `LAST_RESTORE_DRILL_DATE` | Not needed for stage (`requireRestoreDrillWithinDays` is 0) | none |
| `domain: stage.connectanswer.com` | B7 | G decides, C edits |
| `sourceRegistry: acrconnectdevcaai.azurecr.io` | Private: B2 / §8 | G decides |
| Build Service push to `main` | B4 | G |
| `pool: vmImage: ubuntu-24.04` (deploy, build-images) | Changes with §8 | C after the choice |

`infrastructure/docker/base-images.env`: **nothing to fill.** All four bases are pinned by
digest (read 18 Nov 2026); the `PLACEHOLDER` guard in `build-images.yml:44` passes.
Bumping them is the weekly patch job, not a stage blocker.

## 6. Missing Key Vault secrets and keys in `kv-connect-stage`

Every name the base `SecretProviderClass` lists must exist or the pod waits (B5). Values go
straight into Key Vault from the scripts; nothing is printed.

| Secret(s) | How | Who |
|---|---|---|
| `connect-control-plane-database-url[-migrate]`, `connect-platform-database-url[-migrate]`, `connect-tenant-cluster-pooled-url`, `connect-tenant-cluster-direct-url`, `connect-cache-url`, `connect-secret-key`, `connect-postgres-bootstrap-url`, `connect-hydra-dsn`, `connect-hydra-secrets-system`, `connect-hydra-secrets-cookie`, `connect-bff-client-secret` | `powershell -File scripts/infra/database-secrets.ps1 stage` (from an address in `operator_ip_ranges`) | G |
| `connect-azure-openai-api-key`, `-endpoint`; `connect-graph-*`, `connect-email-from`, `connect-concierge-leads-to`; `connect-outreach-microsoft-*`; `connect-vapi-*`; `connect-intelligence-api-key` (generated) | `powershell -File scripts/infra/integration-secrets.ps1 stage -FromEnvFile <stage-only env file>` with **stage's own** keys, never dev's or a laptop's | G |
| `connect-sentry-dsn`, `connect-anthropic-api-key`, `connect-twilio-auth-token`, `connect-fluidpay-api-key` | Not needed for the demo: C writes the stage patch that leaves them out (B5) | C |
| Document Intelligence key, Availity client id/secret | No `SecretProviderClass` entry or Key Vault name exists yet. C adds the names (G1 step 3); G then sets them with `az keyvault secret set --vault-name kv-connect-stage --name <name> --file <file>` (a file, so the value never sits in shell history) | C names, G values |
| Field-encryption key (B1) | `az keyvault key create --vault-name kv-connect-stage --name connect-field-kek --kty RSA-HSM --size 3072 --ops wrapKey unwrapKey` (standard vault: use `--kty RSA`), then `CONNECT_FIELD_KEK=keyvault:<key url without version>` in stage config. Workload identities need `Key Vault Crypto User` on it | G (key), C (config, wrapper) |
| After the bootstrap Job | `az keyvault secret delete --vault-name kv-connect-stage --name connect-postgres-bootstrap-url` | G |

Non-secret config C adds to `deploy/config/stage/common.env` once G supplies names:
`CONNECT_TENANT_CLUSTER_CODE`, `CONNECT_TENANT_CLUSTER_REGION` (dev has them, stage does
not), `CONNECT_AZURE_OPENAI_DEPLOYMENT` and `_API_VERSION` (G: `az cognitiveservices
account deployment list -g <rg> -n <openai resource> -o table`), Document Intelligence
endpoint name, Availity base URL, `CONNECT_FIELD_KEK`, Hydra and BFF URLs. Web builds need
`VITE_MARKETING_URL`, `VITE_MAIN_APP_URL`, `VITE_ADMIN_APP_URL` per environment (C).

## 7. DNS, TLS and ingress

| Item | Command or portal step | Who |
|---|---|---|
| DNS zone | After B7: `az network dns zone create -g rg-connect-stage -n stage.<domain>`, then add the NS records it lists at the parent zone or registrar | G |
| Ingress address | `kubectl get svc -n app-routing-system nginx -o jsonpath="{.status.loadBalancer.ingress[0].ip}"`; A records `api`, `app`, `admin`, `www` to it (or `az aks approuting zone add -g rg-connect-stage -n aks-connect-stage --ids <zone id> --attach-zones`) | G |
| Certificate `connect-stage-tls` covering the four hosts | Key Vault > Certificates > Generate/Import (or `az keyvault certificate import --vault-name kv-connect-stage -n connect-stage-tls -f <pfx>`), then let the routing add-on read it: `az aks approuting update -g rg-connect-stage -n aks-connect-stage --enable-kv --attach-kv $(az keyvault show -n kv-connect-stage --query id -o tsv)` | G |

## 8. The 403: options and recommendation

**Why it fails.** Every image step touches a registry's data plane: build pushes to
`acrconnectdevcaai`, cosign signs and attests, and the stage release
`cosign copy`s from dev to `acrconnectstage` and verifies. Microsoft-hosted agents come
from changing public addresses and the dev registry allows only private traffic and the
operator. The ACR task tried in November failed for a second reason: since 1 June 2025 ACR
denies tasks that use a system-assigned identity to bypass the firewall unless
`networkRuleBypassAllowedForTasks=true` (Microsoft Learn, "Manage network bypass policy
for tasks").

| Option | What it fixes | Cost |
|---|---|---|
| A. ACR Tasks agent pool in a VNet subnet (commit `bb603d8`, reverted) | Only the `docker build`/push. Scanning, signing and the release's `cosign copy` still run on hosted agents and still get 403, so signing has to move into ACR task steps and promotion to `az acr import` (plus the `.sig`/`.att` artefacts). | Small Azure change; large pipeline rewrite of `build-images.yml` and `deploy-environment.yml`. About USD 0.72 an hour while building. |
| **B. Pipeline agents inside the VNet** (Managed DevOps Pool injected into a new subnet of the stage VNet; a single self-hosted VM if that stalls) | Everything: the pipelines stay as written except `pool:`. | About 1 to 2 hours of G's Azure work; C changes `pool:` in two places. |
| C. `networkRuleBypassAllowedForTasks=true` on the dev registry | `scripts/infra/build-images.ps1` works today | One command, but images are unsigned and the release still cannot copy them; it also widens a firewall bypass. Stop-gap only. |
| D. Open the registry to hosted-agent IP ranges | Everything, briefly | Thousands of weekly-changing ranges; defeats the private registry. Not proposed. |

**Decided 14 Dec 2026 (Ghanshyam): B, a Managed DevOps Pool in the stage VNet.** It is the only option that
unblocks build, sign and release together without rewriting two pipelines two days before
the demo, and agents are patched by Microsoft. Steps for G:

1. Register providers: `az provider register -n Microsoft.DevOpsInfrastructure` and
   `az provider register -n Microsoft.DevCenter`.
2. Subnet `snet-pipeline-agents` `10.41.9.0/27` in the stage VNet, delegated to
   `Microsoft.DevOpsInfrastructure/pools`; grant the `DevOpsInfrastructure` service
   principal `Reader` and `Network Contributor` on the VNet. Check outbound internet from
   the subnet (base images, PyPI, npm): new subnets may have no default outbound access, in
   which case add a NAT gateway.
3. Let the agents reach both registries privately: a private endpoint for
   `acrconnectdevcaai` in the stage private-endpoint subnet (its DNS zone group writes the
   records into stage's `privatelink.azurecr.io` zone). `acrconnectstage` already has one.
4. Portal: Dev Center + project, then Managed DevOps Pool `connect-stage-agents`
   (Ubuntu 24.04 image, 1 to 2 agents, standby 0), organization `dpat1411`, project
   Connect Answer AI, networking "Agents injected into existing virtual network".
5. Authorize the pool for the pipeline: Project settings > Agent pools >
   `connect-stage-agents` > Security > Pipeline permissions > add the pipeline (otherwise the
   first run waits for "Permit"). Tell C the pool name; C switches `pool:` in
   `build-images.yml` and `deploy-environment.yml` (red-lane PR for G to approve).
6. Reach: the signing key and Key Vault (§4 option 1 puts the key in `kv-connect-stage`,
   whose private endpoint is already in the stage VNet) and the AKS API (public, Entra
   sign-in; OpenTofu sets no private cluster) are reachable from the pool. If the key stays
   in another vault, that vault needs a private endpoint in the stage VNet too.
7. Hardening (security review, 14 Dec): the build job runs repository code (Dockerfiles,
   package installs) inside the stage VNet. Builds run only on `main` after review, but
   still:
   - pool agent profile **Stateless** (a fresh agent per job), so nothing persists between
     jobs;
   - an NSG on `snet-pipeline-agents` that allows outbound 443 to the two registry private
     endpoints, the Key Vault private endpoint (signing) and the internet, and **denies**
     the PostgreSQL (5432, 6432), Redis (10000) and blob private endpoints in
     `10.41.8.0/24`;
   - pipeline permissions on the pool limited to this one pipeline (step 5), not "all
     pipelines".
   A stronger split (build and scan on hosted agents, only push/sign/attest on the pool)
   needs a pipeline redesign; proposed for after the demo.

Pipeline design (waiting for G's approval):

- Only two jobs touch a registry, so only they move: `image` in `build-images.yml` (the
  nine-image matrix) and the deployment job in `templates/deploy-environment.yml`. Both get
  `pool: { name: connect-stage-agents }`. `preflight`, `release` (manifest) and the CI
  pipelines stay on `ubuntu-24.04` hosted agents, which cost nothing extra.
- The pool name is a literal in those two places; a variable would need compile-time
  template expressions for one value.
- The pool's image is `ubuntu-24.04/latest`, the same software as the hosted agents
  (Docker, az, bash), so no step changes.
- Pool size sets build time: the matrix runs nine images. Maximum 3 agents, standby 0,
  is the suggested balance; 1 agent builds them one after another.
- The prod release uses the same template and would run on this pool, a stage-VNet agent
  holding the prod service connection. Out of scope (Ghanshyam, 14 Dec): this work is stage
  only; prod comes later in its own subscription, when the first customer moves. Then add a
  `pool` parameter to the template and give prod its own pool (security review: HIGH).

Later (not this week): fold the subnet, private endpoint and pool into OpenTofu so they
are not hand-made.

## 9. Argo CD repository token (expires around 20 Dec)

- The token in dev's cluster expires around **20 Dec 2026**. Stage has none yet.
- G: Azure DevOps > User settings > Personal access tokens > New token, organization
  `dpat1411`, scope **Code: Read** only, expiry 90 days; one token per cluster so either
  can be revoked alone. Then, with the kubectl context on each cluster:

```powershell
powershell -File scripts/infra/argocd-repo-access.ps1 dev
powershell -File scripts/infra/argocd-repo-access.ps1 stage
```

  The script reads the token without echoing it. Put the new expiry in the team calendar.
- `kubectl apply -k deploy/argocd` creates the dev, stage **and prod** Applications on
  whatever cluster it runs against. On `aks-connect-stage` apply only `project.yaml`,
  `connect-policies.yaml` and `connect-stage.yaml` (or C adds per-cluster kustomizations).
- After the demo: move Argo CD to a workload identity so no token expires.

## 10. Order for Monday and Tuesday

1. G: §0 checks; decide B7 (domain), §4 (signing key), §8 (agents). Tell C.
2. G: §2 plan and apply; §5 service connections and environment; B4 permission.
3. G: §8 agent pool; C: `pool:` PR.
4. G: §6 secrets scripts; C: stage secret patch, config names, bootstrap variant, field-key
   wrapper (B1), Hydra manifests.
5. G: cluster add-ons (`scripts/infra/cluster-addons.ps1 stage mirror`, then `install`),
   §9 Argo CD token, apply the Argo apps.
6. Build pipeline run, then bootstrap Job, then the release (migrations, overlay bump,
   Argo sync, health gate). Then `connect-migrate cluster` for the tenant cluster.
7. G: close firewalls (`plan.ps1 stage` without `-OperatorIp`), §7 DNS and TLS checks.
