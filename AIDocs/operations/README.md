# Deployment

The platform runs on Azure (ADR-004): AKS, Azure Database for PostgreSQL Flexible Server 18
with built-in PgBouncer, Azure Managed Redis, Blob Storage, Key Vault and a container registry
per environment. Render and the AWS Terraform are retired.

| Piece | Where |
|---|---|
| Images (one per host and per web app) | `infrastructure/docker/` |
| Local stack | `docker-compose.yml` (profiles `hydra`, `intelligence`, `clamav`, `rabbitmq`, `full`) |
| Kubernetes manifests, config, Argo CD, Kyverno | `deploy/` (see `deploy/README.md`) |
| Azure infrastructure (OpenTofu) | `infrastructure/providers/azure`, values in `infrastructure/environments/{dev,stage,prod}` |
| Pipelines | `azure-pipelines.yml` → `.azuredevops/pipelines/` |

## Release flow

```text
PR ──> backend ─┐
       frontend ├─> (main only) build_images ──> deploy_stage ──> [approval] ──> deploy_prod
       security ┘       scan · push by digest      promote (cosign copy) · migrate control-plane
                        · sign · SBOM · SLSA       and platform · bump overlay digests · Argo CD
                                                   rollout · health gate
```

- The release is the tuple (image digests, schema revisions, `config_version`) (22 §1). All
  three are in the GitOps commit; web apps show the git SHA at `/version.json`.
- Control-plane and platform migrations run as a Job **before** the rollout. The tenant fleet
  migrates **after** it, started by a person (`deploy/jobs/tenant-fleet`).
- Kyverno refuses any pod whose image is not from ACR by digest, signed by the pipeline, and
  carrying SLSA provenance and a CycloneDX SBOM.

## Runbooks

| Runbook | When |
|---|---|
| [Azure first provisioning](runbooks/azure-first-provisioning.md) | Once per environment, after the ADR-004 §7 gates |
| [Azure dev inventory](runbooks/azure-dev-inventory.md), [Azure stage inventory](runbooks/azure-stage-inventory.md) | What exists in each environment (stage was built by the partner by hand) |
| [Deployment](runbooks/deployment.md) | Every release, and the tenant fleet migration |
| [Rollback](runbooks/rollback.md) | A release misbehaves |
| [Restore drill](runbooks/restore-drill.md) | Monthly (single tenant), quarterly (PITR, cluster, control plane) |
| [Data recovery](runbooks/data-recovery.md) | A real restore |
| [Incident response](runbooks/incident-response.md), [PHI incident](runbooks/phi-incident.md) | Incidents |
| [Website release](runbooks/website-release.md) | History of the marketing site and accounts release |

## SLOs the release gates protect (20 §2)

API availability 99.9 %, read p95 ≤ 300 ms, write p95 ≤ 800 ms, outbox delivery p95 ≤ 30 s.
