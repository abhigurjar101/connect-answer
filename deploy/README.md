# deploy/

Kubernetes manifests for Azure Kubernetes Service (ADR-004), applied by Argo CD. Infrastructure
itself (AKS, PostgreSQL, Redis, storage, Key Vault, ACR) is OpenTofu under
`infrastructure/providers/azure`. Runbooks: `AIDocs/operations/`.

```text
deploy/
├── base/                 # every host: Deployment, Service, PDB, HPA, probes, NetworkPolicy, Ingress
├── config/
│   ├── base/             # one ConfigMap per host + connect-common-config (no secrets)
│   └── {dev,stage,prod}/ # Kustomize Components merged over base; release.env written by the pipeline
├── overlays/{dev,stage,prod}/  # namespace, image digests, identities, Key Vault, hosts, replicas
├── jobs/
│   ├── migrate-platform/ # control-plane + platform migrations, run by the pipeline before rollout
│   └── tenant-fleet/     # manual fleet migration Job template (no CronJob, on purpose)
├── argocd/               # AppProject + one Application per environment + Kyverno policies
└── policies/             # Kyverno: cosign signature + SLSA provenance + SBOM, non-root, no :latest, ACR only
```

Render an environment: `kubectl kustomize deploy/overlays/stage` (or `kustomize build`).

## Hosts

| Host | Kind | Port | Strategy (22 §3.1) | Replicas dev / stage / prod | PDB |
|---|---|---|---|---|---|
| `connect-api` | Gunicorn + UvicornWorker | 8080 | Rolling, surge 25 %, 0 unavailable, minReady 15 s | HPA 1–2 / 2–4 / 2–10 | minAvailable 50 % |
| `connect-bff` | Gunicorn + UvicornWorker | 8080 | Same as api | HPA 1–2 / 2–3 / 2–6 | minAvailable 50 % |
| `connect-continuous-worker` | asyncio | health 8081 | Rolling one at a time (surge 0) | 1 / 1 / 2 | minAvailable 1 (prod) |
| `connect-workflow-worker` | asyncio | health 8081 | Rolling one at a time | 1 / 1 / 2 | minAvailable 1 (prod) |
| `connect-scheduler` | asyncio, leader-elected | health 8081 | Recreate | 1 | maxUnavailable 1 |
| `connect-intelligence` | HTTP, internal only | 8080 | Rolling, surge 50 % | 0 (enable per environment) | minAvailable 1 |
| `connect-{marketing,admin,main}-web` | nginx static | 8080 | Rolling, surge 25 % | 1 / 2 / 2 | minAvailable 50 % |

Every pod: `terminationGracePeriodSeconds: 60`, `preStop` sleep 5 s, probes `/health/startup`
(5 s × 24 = 120 s), `/health/live` (10 s × 3, 2 s timeout), `/health/ready` (10 s × 3) from
20 §5.1; non-root (uid 10001, nginx 101), read-only root filesystem, all capabilities dropped,
`RuntimeDefault` seccomp, Pod Security Admission `restricted` on the namespace.

Where a host has a single replica (workers in dev and stage, everything in dev), the overlay
turns its `minAvailable: 1` PDB into `maxUnavailable: 1`, because a `minAvailable` PDB on one
replica blocks every node drain. The scheduler always uses `maxUnavailable: 1`: 22 §3.1 accepts
a short gap without a scheduler over two schedulers.

### Resource values (blueprint is silent; set from the ADR-004 §4.1a envelope, revise after load test gate 5)

| Host | Requests | Limits | Why |
|---|---|---|---|
| api | 500m / 768Mi | 2 CPU / 1536Mi | 2 Gunicorn workers × ~300 MiB, engine cache of 150 tenants |
| bff | 250m / 384Mi | 1 CPU / 768Mi | Session edge, little work per request |
| continuous-worker, workflow-worker | 250m / 512Mi | 1 CPU / 1Gi | One asyncio process, engine cache of 64 tenants |
| scheduler | 100m / 256Mi | 500m / 512Mi | Fires jobs, does not run them |
| intelligence | 1 CPU / 2Gi | 4 CPU / 6Gi | OCR/ML models; size again when enabled |
| web apps | 50m / 64Mi | 250m / 128Mi | Static files |
| migration Jobs | 250m / 512Mi | 1 CPU / 1Gi | Sequential runner |

CPU limits are set so one noisy pod cannot starve a node in the small v1 pools; memory limits
equal roughly twice the request.

## Configuration and secrets

- `config/base/*.env` + `config/<env>/*.env` become ConfigMaps whose names carry a content
  hash, so a config change rolls the pods. `release.env` holds `CONNECT_CONFIG_VERSION` and the
  git SHA, rewritten by the deploy pipeline (22 §1, §6.1).
- Secrets never live in git. Each workload identity (`connect-api`, `connect-bff`,
  `connect-worker`, `connect-intelligence`, `connect-migrate`) has a `SecretProviderClass` that
  maps Key Vault secret names to `CONNECT_*` variables and syncs a Secret `<identity>-secrets`.
  **Every secret listed must exist in that environment's Key Vault**, or the pod will not
  start; remove a line with an overlay patch for an integration that is not in use yet.
- The migration identity alone holds the migrate-role DSNs and the direct (non-PgBouncer)
  tenant cluster URL.

## Network

`base/network-policies.yaml` denies everything, then allows DNS; ingress controller
(`app-routing-system`) → api, bff, web apps; bff → api and Ory Hydra (namespace `ory`);
continuous-worker and workflow-worker → intelligence (the only callers it accepts); backend →
Azure private endpoints in `10.0.0.0/8` (5432, 6432, 10000, 443), the OpenTelemetry collector
(namespace `observability`), and HTTPS to public addresses (Entra token exchange for workload
identity and the outbound integrations).

Ingress (AKS application routing, managed nginx): `api.<domain>` → api; `app.<domain>` →
main-web with `/bff` → bff; `admin.<domain>` → admin-web with `/bff` → bff; `www.<domain>` →
marketing-web with `/api/` → api. Web bundles therefore call their own origin and are the
same image in every environment.

## Not here

- Ory Hydra and the platform login app deployments (ADR-004 §4.1a) — namespace `ory`, to be
  added when identity (blueprint step 2) is built.
- OpenTelemetry collector, Argo CD and Kyverno installation — cluster add-ons installed once
  per cluster.
- WAF in front of the ingress (15 §7, "Should").
- **ClamAV (import malware scan).** Local Compose exposes `clamav` on profile `clamav` /
  `full` (`docker-compose.yml`). Stage and prod overlays intentionally leave
  `CONNECT_CLAMAV_HOST` empty so uploads **fail closed** until ops points the host at a
  cluster scanner. There is no ClamAV Deployment/Service under `deploy/` yet. Adding one,
  and setting the host in stage/prod, needs an infrastructure owner change (red lane) and
  a healthy synthetic scan before import promotion. See
  `AIDocs/testing/import-release-status.md`.
