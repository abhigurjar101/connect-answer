# Connect Answer dev on Azure: setup and access request

**For:** the Azure subscription Owner and the Entra ID / Azure DevOps administrators
**Subscription:** Taskflow-Answer-DEV-CSP · **Region:** East US 2 · **Environment:** dev only

Connect Answer's dev environment is created with OpenTofu (infrastructure as code). The plan
has been checked read-only against this subscription: 73 resources, all in one new resource
group, `rg-connect-dev`, plus a small state group, `rg-connect-tfstate`. No existing resource
is changed, and nothing outside those two groups is touched.

This request is everything needed before the first apply. Please do not create PostgreSQL,
Redis, AKS, the container registry or the Key Vault for this project by hand: OpenTofu
creates and configures them, and hand-made copies would clash with it.

| Part | Who | Permission needed |
|---|---|---|
| A. Register services, state storage, resource groups, build identity | Sarvesh (or anyone with Contributor) | Contributor on the subscription (already held) |
| B. Two security groups | Entra ID administrator | Groups Administrator, or a user allowed to create groups |
| C. Build service connection | Azure DevOps administrator | Project Administrator or Endpoint Administrator |
| D. Role assignments | Subscription Owner | Owner or User Access Administrator |
| E. Send the values back | Whoever did each part | — |

Every command below is for **Azure Cloud Shell (Bash)**. Set these first, in each session:

```bash
az account set --subscription "Taskflow-Answer-DEV-CSP"
SUB=$(az account show --query id -o tsv)
LOCATION=eastus2
```

---

## A. Services, state storage and resource groups (Contributor)

### A1. Register the two Azure services the plan uses

```bash
az provider register -n Microsoft.ContainerService
az provider register -n Microsoft.DBforPostgreSQL
# Wait until both say "Registered" (a few minutes):
az provider show -n Microsoft.ContainerService --query registrationState -o tsv
az provider show -n Microsoft.DBforPostgreSQL --query registrationState -o tsv
```

### A2. Storage for the OpenTofu state

The state file holds the PostgreSQL admin password, so the account allows sign-in through
Entra ID only (no shared keys) and has no public blob access. Versioning and soft delete keep
earlier states recoverable.

```bash
az group create -n rg-connect-tfstate -l $LOCATION \
  --tags application=connect-answer managed_by=manual purpose=tfstate

az storage account create -n stconnecttfstatecaai -g rg-connect-tfstate -l $LOCATION \
  --sku Standard_ZRS --kind StorageV2 --https-only true --min-tls-version TLS1_2 \
  --allow-blob-public-access false --allow-shared-key-access false

az storage account blob-service-properties update -n stconnecttfstatecaai -g rg-connect-tfstate \
  --enable-versioning true \
  --enable-delete-retention true --delete-retention-days 30 \
  --enable-container-delete-retention true --container-delete-retention-days 30

# Created through Resource Manager, so no data-plane role is needed yet:
az storage container-rm create --storage-account stconnecttfstatecaai -g rg-connect-tfstate \
  -n tfstate --public-access off
```

### A3. The dev resource group

Created now so the Owner can grant access on this group alone instead of the whole
subscription. OpenTofu takes it over on the first run.

```bash
az group create -n rg-connect-dev -l $LOCATION \
  --tags application=connect-answer environment=dev managed_by=opentofu data_class=synthetic
```

### A4. The identity the build pipeline uses to push images

A managed identity with no secret; Azure DevOps signs in as it through workload identity
federation (part C).

```bash
az group create -n rg-connect-shared -l $LOCATION \
  --tags application=connect-answer managed_by=manual purpose=identities
az identity create -n id-connect-build -g rg-connect-shared -l $LOCATION
az identity show -n id-connect-build -g rg-connect-shared \
  --query "{clientId:clientId, principalId:principalId}" -o table
```

Keep the **clientId** for part C and the **principalId** for part E.

---

## B. Security groups (Entra ID administrator)

```bash
az ad group create --display-name sg-connect-dev-platform-admins \
  --mail-nickname sg-connect-dev-platform-admins \
  --description "Connect Answer dev: AKS cluster admin, Key Vault secrets officer, runs OpenTofu"

az ad group create --display-name sg-connect-dev-postgres-admins \
  --mail-nickname sg-connect-dev-postgres-admins \
  --description "Connect Answer dev: PostgreSQL Entra administrators"

# Add the platform administrators (Sarvesh at least) to both groups:
USER_ID=$(az ad user show --id <user@domain> --query id -o tsv)
az ad group member add --group sg-connect-dev-platform-admins --member-id $USER_ID
az ad group member add --group sg-connect-dev-postgres-admins --member-id $USER_ID

# Object ids, for parts D and E:
az ad group show -g sg-connect-dev-platform-admins --query id -o tsv
az ad group show -g sg-connect-dev-postgres-admins --query id -o tsv
```

---

## C. Build service connection (Azure DevOps administrator)

The build pipeline expects a service connection named **`sc-connect-build`**.

1. Azure DevOps → Project settings → Service connections → **New service connection** →
   **Azure Resource Manager**.
2. Identity type **App registration or managed identity (manual)**, credential **Workload
   identity federation**. Name it `sc-connect-build`.
3. Azure DevOps shows an **Issuer** and a **Subject identifier**. Create the federated
   credential on the identity from A4 with those two values:

   ```bash
   az identity federated-credential create -n ado-sc-connect-build \
     --identity-name id-connect-build -g rg-connect-shared \
     --issuer "<Issuer from Azure DevOps>" \
     --subject "<Subject identifier from Azure DevOps>" \
     --audiences api://AzureADTokenExchange
   ```

4. Back in Azure DevOps enter the subscription (Taskflow-Answer-DEV-CSP), the identity's
   **clientId** from A4 and the tenant id. The identity gets its only permission (AcrPush on
   the new dev registry) when OpenTofu runs, so if verification fails now, choose **Save
   without verification**.
5. Do not tick "Grant access permission to all pipelines"; authorize the build pipeline only.

---

## D. Role assignments (subscription Owner)

Contributor cannot create role assignments, and the plan creates 15 (the app's own managed
identities reading Key Vault and Blob storage, AKS pulling from the registry). These grants
let the platform admins group run OpenTofu without Owner. All are limited to the two new
resource groups.

```bash
ADMINS=$(az ad group show -g sg-connect-dev-platform-admins --query id -o tsv)
DEV_RG=/subscriptions/$SUB/resourceGroups/rg-connect-dev
STATE=$(az storage account show -n stconnecttfstatecaai -g rg-connect-tfstate --query id -o tsv)
```

### D1. Create and change resources in `rg-connect-dev`

```bash
az role assignment create --assignee-object-id $ADMINS --assignee-principal-type Group \
  --role Contributor --scope $DEV_RG \
  --description "Connect Answer dev: OpenTofu creates the environment"
```

### D2. Grant only the roles the app needs, only inside `rg-connect-dev`

Role Based Access Control Administrator with a condition: the group can create or remove
assignments of these eight roles only, and cannot grant Owner, Contributor or User Access
Administrator.

| Role | Id |
|---|---|
| Key Vault Secrets User | 4633458b-17de-408a-b874-0445c86b69e6 |
| Key Vault Crypto User | 12338af0-0e69-4776-bea7-57ae8d297424 |
| Key Vault Secrets Officer | b86a8fe4-44ce-4948-aee5-eccb2c155cd7 |
| Storage Blob Data Contributor | ba92f5b4-2d11-453d-a403-e96b0029c9fe |
| Storage Blob Data Reader | 2a2b9908-6ea1-4ae2-8e65-a410df84e7d1 |
| Storage Blob Delegator | db58b8e5-c6ad-4a2a-8342-4190687cbf4a |
| AcrPull | 7f951dda-4ed3-4680-a7ca-43fe172d538d |
| AcrPush | 8311e382-0749-4cb8-b61a-304f252e45ec |

```bash
set +H   # the condition contains "!"; stop Bash treating it as history expansion
ROLES="4633458b-17de-408a-b874-0445c86b69e6, 12338af0-0e69-4776-bea7-57ae8d297424, b86a8fe4-44ce-4948-aee5-eccb2c155cd7, ba92f5b4-2d11-453d-a403-e96b0029c9fe, 2a2b9908-6ea1-4ae2-8e65-a410df84e7d1, db58b8e5-c6ad-4a2a-8342-4190687cbf4a, 7f951dda-4ed3-4680-a7ca-43fe172d538d, 8311e382-0749-4cb8-b61a-304f252e45ec"

CONDITION="((!(ActionMatches{'Microsoft.Authorization/roleAssignments/write'})) OR (@Request[Microsoft.Authorization/roleAssignments:RoleDefinitionId] ForAnyOfAnyValues:GuidEquals {$ROLES})) AND ((!(ActionMatches{'Microsoft.Authorization/roleAssignments/delete'})) OR (@Resource[Microsoft.Authorization/roleAssignments:RoleDefinitionId] ForAnyOfAnyValues:GuidEquals {$ROLES}))"

az role assignment create --assignee-object-id $ADMINS --assignee-principal-type Group \
  --role "Role Based Access Control Administrator" --scope $DEV_RG \
  --condition "$CONDITION" --condition-version "2.0" \
  --description "Connect Answer dev: OpenTofu assigns app roles, limited to eight data roles"
```

### D3. Read and write the OpenTofu state

```bash
az role assignment create --assignee-object-id $ADMINS --assignee-principal-type Group \
  --role "Storage Blob Data Contributor" --scope $STATE \
  --description "Connect Answer dev: OpenTofu state"
```

### D4. Protect the state from deletion (recommended)

```bash
az lock create -n keep-tfstate --lock-type CanNotDelete -g rg-connect-tfstate \
  --notes "Holds the Connect Answer OpenTofu state"
```

### Check

```bash
az role assignment list --assignee $ADMINS --all \
  --query "[].{role:roleDefinitionName, scope:scope, condition:condition!=null}" -o table
```

Expect three rows: Contributor and Role Based Access Control Administrator (condition: true)
on `rg-connect-dev`, and Storage Blob Data Contributor on the state account. New role
assignments can take a few minutes to apply.

---

## E. Send back to Sarvesh

None of these are secrets.

- [ ] Subscription id and tenant id (`az account show --query "{sub:id, tenant:tenantId}"`)
- [ ] Object id of `sg-connect-dev-platform-admins`
- [ ] Object id of `sg-connect-dev-postgres-admins`
- [ ] principalId of `id-connect-build` (A4), and that `sc-connect-build` exists
- [ ] Email addresses for budget alerts
- [ ] The approved monthly budget for dev (the plan assumes USD 400; check it in the Azure
      Pricing Calculator: ACR Premium, 2–5 D2ds_v5 nodes, PostgreSQL General Purpose
      D2ds_v5 with 128 GB, Azure Managed Redis Balanced B0, Log Analytics)
- [ ] Whether to reuse an existing Log Analytics workspace or create a separate one
      (default: separate)

## What happens next

1. Sarvesh's machine signs in as a member of `sg-connect-dev-platform-admins`.
2. The dev settings are filled in and `rg-connect-dev` is imported into OpenTofu.
3. A fresh plan is reviewed (no changes in Azure).
4. On approval, the apply runs. During it the runner's public IP is allowed through the Key
   Vault and registry firewalls, and removed afterwards; both otherwise accept only private
   traffic.
5. Secrets go into Key Vault, the cluster add-ons are installed, and the first deploy runs.

Not in this request (later, separately): stage and prod, the image-signing identity
(`sc-connect-signing`) and a pipeline that runs OpenTofu.
