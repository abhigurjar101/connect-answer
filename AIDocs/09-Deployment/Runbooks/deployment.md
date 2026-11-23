# Deployment

A merge to `main` releases. Nobody runs `kubectl apply` for a normal release.

## What the pipeline does

1. **Gates** (`backend`, `frontend`, `security`): lockfiles, lint, types, import contracts,
   tests against PostgreSQL 18 and Valkey, migration tests, OpenAPI drift, gitleaks,
   pip-audit, pnpm audit, Trivy on IaC.
2. **build_images**: every image is built once, Trivy-scanned (Critical blocks), pushed to
   `acrconnectdev` by digest, signed with cosign, and given a CycloneDX SBOM and SLSA
   provenance attestation. The `release` artifact lists the nine digests.
3. **deploy_stage**, then **deploy_prod** after approval, each:
   1. (prod) refuses if the last restore drill is older than 35 days;
   2. copies the signed digests into the environment's registry (`cosign copy`) and verifies
      signature and attestations; prod also refuses High or Critical CVEs;
   3. runs `deploy/jobs/migrate-platform` with the new api digest:
      `connect-migrate control-plane && connect-migrate platform`. A failure stops the
      release before any pod changes;
   4. commits the digests to `deploy/overlays/<env>` and the `config_version` to
      `deploy/config/<env>/release.env`;
   5. waits for Argo CD to sync that commit and report Healthy, waits for every rollout, checks
      `https://api.<domain>/health/ready` and that each web app's `/version.json` carries the
      release SHA.

Expected order of pods (22 §3.1): api and bff surge 25 % with none unavailable; workers roll
one at a time; the scheduler is recreated; web apps roll, then `/version.json` changes.

## Tenant fleet migration (after the rollout)

Only for releases with a tenant-schema revision. Business hours in the region, platform on-call,
never unattended (22 §9).

```bash
az aks get-credentials -g rg-connect-<env> -n aks-connect-<env>
cd deploy/jobs/tenant-fleet
sed -i "s#../../config/dev#../../config/<env>#" kustomization.yaml
kustomize edit set namespace connect-<env>
kustomize edit set namesuffix -- -$(date +%Y%m%d%H%M)
kustomize edit set image connect-api=acrconnect<env>.azurecr.io/connect-api@<api digest from the release>
# optional: edit job.yaml args to start with the canary tenant only
kustomize build . | kubectl apply -f -
kubectl -n connect-<env> logs -f job/connect-migrate-fleet-<suffix>
```

Do not commit these edits. The runner migrates tenants one by one with a lease and a named
restore point each, retries ×3, then quarantines. Before a Contract-phase release, the fleet
lag must be 0 for 7 days and no tenant may be quarantined (22 §2).

## Config-only change

Edit `deploy/config/<env>/*.env` in a PR. The ConfigMap name hash changes, so Argo CD rolls the
hosts that read it. Secrets change in Key Vault; the CSI driver picks them up within 2 minutes,
and pods read environment variables only at start, so restart the hosts:
`kubectl -n connect-<env> rollout restart deployment`.

## Checks if something is stuck

- `kubectl -n argocd get application connect-<env>` — sync and health.
- `kubectl -n connect-<env> get events --sort-by=.lastTimestamp | tail -30` — Kyverno
  refusals show as `admission webhook ... denied`.
- `kubectl -n connect-<env> describe pod <pod>` — a missing Key Vault secret shows as a CSI
  mount error.
