# Deployment scripts

Images are built from `infrastructure/docker/<host>.Dockerfile` (one per backend host and per
web app). Releases run in Azure Pipelines (`azure-pipelines.yml` → `.azuredevops/pipelines`):
build, sign and push by digest, then the control-plane/platform migration Job and a GitOps bump
of `deploy/overlays/<env>` that Argo CD rolls out. Runbooks: `AIDocs/09-Deployment`.
