# Staging acceptance checklist

Record the result, owner and evidence location for each item in your own change system. Start with a low-risk namespace and two non-production clusters that use your normal authentication and networking.

## Before installing

- Compare the approved cluster list with the generated context inventory. Confirm API address ownership and credential expiry. Keep environments in separate inventories.
- Compare the scanner's Service count with an independent count for the selected namespaces and labels. Set a minimum per inventory. Use a known failure to verify the report can fail.
- Run a reader-only scan and confirm the worker cannot list Secrets, create pods or change workloads. Confirm tenant boundaries with the platform owner. A label filter cannot enforce access restrictions.
- Review Helm manifests and approved image digests, network policies, namespace quotas, PVC storage, data retention and key handling. Name the rollback owner. Keep the agent off the public internet.

## Acceptance rehearsal

| Exercise | Expected result |
|---|---|
| Run an agentless scan with one unavailable cluster | The selected cluster is unknown. The fleet cannot pass. |
| Remove access to EndpointSlices in a lab namespace | The site is unknown. An incomplete list cannot count as healthy. |
| Replace a selected Service after planning | Reviewed observation refuses the changed identity. Recreate the plan after review. |
| Make a canary check fail in staging | The next clusters stay unstarted. Read the journal before retrying. |
| Replace one agent pod | Retained evidence and installation identity survive on the PVC. |
| Approve an older plan or re-use a consumed plan file | The local approval check refuses the submission. |
| Exercise a cold cache, a warm cache and an interruption beyond the expected fallback period | Per-operation outcomes match the service owner's requirements. |
| Rehearse key rotation, backup restore and version rollback | The team can recover the required evidence without exposing credentials. |

## Expanding coverage

Take a baseline of API throttling, client authentication errors, network use, worker memory and end-to-end report age before each expansion. Start with low concurrency. Agree on limits with the platform team, then increase through manageable groups, for example 2, 10, 25 and 50 sites. Include an offline site and slow API access in a test wave. Run a longer soak at the intended concurrency before expanding to hundreds of sites. Stop on lost coverage, unexpected traffic or a breached limit. Archive results under the agreed policy.

## Operational boundaries

Use the CLI from a trusted runner with managed identities, a protected approval process and central logs. Give each team access only to its own scopes. A plan digest detects a changed file. It cannot authenticate an approver. A local marker prevents accidental reuse within one directory. Keep an external concurrency lock for repeated jobs. Current site agents use shared role credentials and a single writer. A production rollout that requires native SSO, automatic failover or immutable central audit records needs additional controls and validation.
