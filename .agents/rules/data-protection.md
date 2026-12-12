---
paths:
  - "kube/deploy/apps/**"
  - "kube/deploy/core/**"
  - "kube/clusters/**"
  - "kube/templates/**"
---

# Persistent data and recovery

When a change touches persistent state or upgrades an app with migrations, trace the workload to its actual PVC and database. Check who creates each resource, what gets pruned and whether reverting Git can recover the old data format.

- For a VolSync update, follow `VS_APP_CURRENT_VERSION` to the updates ReplicationSource. Check whether the app can roll out while the last successful backup belongs to the previous trigger. Completion requires a successful sync with `status.lastManualSync` matching the requested `spec.trigger.manual`.
- For shared Postgres, verify that the pguser template produces the expected CNPG Database, DatabaseRole and credentials. A Crunchy PostgresCluster users patch has no CNPG target. For a new dedicated cluster, check that bootstrap can succeed with the available backups.
- Trace any pre-migration backup to the resource that consumes the version and the condition that holds back the rollout. Identify the recovery point and restore procedure. If only manifests are available, report runtime completion as unverified.
