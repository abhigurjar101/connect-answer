# Rollback

Target: healthy on the previous release within **10 minutes** of the decision (22 §4.2).

## Decide

1. **Behaviour change behind a flag?** Flip the flag or kill switch first (seconds, no deploy,
   22 §5). Stop here if that fixes it.
2. **Contract migration already applied?** Then rolling back the application is **not safe**
   (the old code reads a dropped column). Fix forward instead.
3. Otherwise roll the application back. Expand and Transition migrations are safe to leave in
   place: the previous release tolerates them by contract (22 §2). Schema is never rolled back;
   data loss is recovered with PITR ([data recovery](data-recovery.md)).

## Roll back the application (no rebuild)

The previous digests are in git: the overlay as it was before the release commit.

```bash
git log --oneline -- deploy/overlays/<env>/kustomization.yaml   # find the release commit
git revert --no-edit <release commit>                            # restores digests and release.env
git push origin main
```

Argo CD syncs the revert. Watch it:

```bash
kubectl -n argocd get application connect-<env> -w
kubectl -n connect-<env> rollout status deployment/connect-api --timeout=10m
curl -fsS https://api.<domain>/health/ready
curl -fsS https://app.<domain>/version.json     # shows the previous git SHA
```

If the pipeline is the problem, the same can be done in an emergency with
`argocd app rollback connect-<env> <history id>`; then disable auto-sync until the revert is in
git, or Argo CD will roll forward again.

## What a rollback does not undo

Schema state, data already written, messages already published, webhooks already delivered.
Config is versioned separately: the revert above restores `release.env` with the digests; a
config change made in a different commit needs its own revert.

## Portals

A portal rollback is the same revert. Clients holding the new `index.html` reload onto the old
bundle at their next navigation; the CDN (when one is added) needs an invalidation of `/` and
`/version.json`.

## Afterwards

Record the rollback in the release record (decision time, healthy time). Two consecutive
rollbacks for problems a 5 % canary would have caught make canary the default for api (22 §3.1).
