# AWS (portability mapping only)

ADR-004 keeps AWS as a documented portability target, not a second production deployment.
Nothing here is provisioned. The earlier Terraform under `infrastructure/aws/` and the Render
deployment were removed when Azure became the strategic cloud.

If AWS is ever funded, mirror `infrastructure/providers/azure` module for module:

| Azure module | AWS equivalent |
|---|---|
| `aks` | EKS (managed node groups across three AZs, IRSA / Pod Identity for workload identity, Secrets Store CSI with the AWS provider) |
| `postgresql` | RDS for PostgreSQL 18 Multi-AZ, RDS Proxy or PgBouncer, 35-day backups |
| `redis` | ElastiCache (Valkey engine) — same core-command rule as ADR-013 |
| `storage` | S3 with versioning, lifecycle, Object Lock where needed; the existing `S3ObjectStore` adapter |
| `key-vault` | Secrets Manager + KMS |
| `acr` | ECR with image signing verification at admission (same Kyverno policies) |
| `log-analytics` | CloudWatch Logs / Managed Prometheus |
| `network` | VPC, private subnets, VPC endpoints |

The application code already targets ports (`ObjectStore`, cache client, `EmailSender`), so the
work is infrastructure and adapters, not modules.
