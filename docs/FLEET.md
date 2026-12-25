# Running AutonomyGuard across clusters

Use the fleet runner from a trusted checkout on a Linux or macOS workstation or CI worker. Python 3.11+ and kubectl are enough to scan. Use one read-only kubeconfig per trust boundary. The installed-agent workflow additionally needs access to one AutonomyGuard installation per selected context. Helm 3 is only needed for new installations.

This is a pilot release for teams evaluating fleet operations. No customer outage can be triggered by the fleet commands. Disruption tests have their own [disposable lab](LABS.md).

## Start with a read-only scan

Here is a working command pattern for contexts named `staging-*` with a `shop` namespace. Replace the context pattern and namespace to match your inventory. Use an existing protected workspace, keep outputs out of Git and review the selected context names.

```bash
umask 077
WORK=$(mktemp -d)
echo "$WORK"
python3 scripts/fleet.py init --match 'staging-*' --namespace shop --out "$WORK/sites.json"
python3 -m json.tool "$WORK/sites.json"
python3 scripts/fleet.py scan "$WORK/sites.json" --workers 8 --out "$WORK/readiness"
```

Open `readiness/index.html` locally. Switch between clusters and checks, search by cluster ID or service, and filter failures and unknowns. Keep `fleet.json` for pipelines. A cluster with no matches is unknown. Every site is accounted for, including sites left unstarted by the stop budget. Keys, bearer tokens and kubeconfig contents are excluded from the generated reports. Inventory and reports still contain infrastructure names and can contain internal routes. Treat them as private.

| Exit | Meaning | Response |
|---|---|---|
| 0 | All selected sites passed, or every plan entry could be resolved | Check scope before proceeding |
| 1 | At least one check failed with complete coverage | Investigate affected operations |
| 2 | Evidence incomplete, access denied, changed selection, error or cancellation | Inspect unknowns and any recorded failures before retrying |

The scanner lists Services and EndpointSlices in each selected namespace in pages of 200. It requires only the [scan role](../deploy/fleet/scan-role.yaml) bound to your identity in those namespaces. A Service passes with an explicitly ready, non-terminating endpoint on a matching owner UID. A Service with no ready endpoint fails. Unsupported types, unresolved ownership without a ready match and unreliable readiness signals can yield unknown. No HTTP traffic goes to the application in this mode. This is a point-in-time survey, and resources can change between list requests.

## Choose a useful scope

Use the same settings for many clusters. Group sites by their namespace layout and credential boundary. Add repeated `--namespace` flags for up to 32 namespaces, and repeated `--label key=value` flags for an exact match on all specified Service labels. Set `--minimum` to an expected total count per cluster so a partially missing inventory is visible. Without it, one match suffices. For example, split 300 similarly configured contexts into 12 inventories of 25.

```bash
python3 scripts/fleet.py init --match 'eu-stage-*' \
  --namespace shop --namespace payments --label team=checkout \
  --minimum 10 --partition-size 25 --out "$WORK/waves"
```

Each file is independent. A scheduler can run a scan per file and retain the output per run. Avoid overlapping jobs against the same sites. Stagger regions and monitor API throttling before increasing concurrency. Observation and scan workers default to 8 and can range from 1 to 32. The limit applies to one process. Larger worker pools also increase kubeconfig credential-plugin traffic. Readiness scans have no stop budget by default. `--stop-after 3` stops admitting more clusters once three have failed or returned unknown. Active work can still complete.

The inventory binds each context name to a hash of the HTTPS API address. Review generated IDs, especially for contexts with long names. Duplicate endpoints, insecure contexts and changes to those bindings are rejected. An address hash cannot detect a cluster rebuilt behind the same URL or an alternate DNS alias. Use a reviewed, immutable kubeconfig for the entire job and verify the underlying cluster identities with your fleet registry.

## Optional installation across the fleet

Skip this section for a read-only survey or for existing releases. Installation changes Kubernetes resources. The installer uses only the packaged 1.0.1 chart from this checkout and verifies its SHA-256 digest. It installs a fresh release named `guard` in the dedicated `autonomyguard` namespace by default. It does not upgrade existing releases. If GitOps already manages the release, use that system for changes.

Before installation, provision the following in each cluster.

- Existing application namespaces and a dedicated agent namespace. Give the installer the necessary Helm and namespaced RBAC privileges separately from the reader identity. The chart provisions list-only Roles for inventory across the chosen namespaces. Labels only filter the displayed inventory.
- An existing Secret named `ag-keys` in the dedicated namespace. Use your secret manager to generate different random `access-token` and `evidence.key` values for every cluster. Each must be 32 to 256 printable non-space ASCII bytes. Optional `viewer-token` and `metrics-token` must also be distinct. Do not copy evidence keys to the fleet worker.
- A writable default StorageClass for the 1 GiB retained PVC. Restrict network reachability of the ClusterIP to approved clients. The application uses HTTP internally and bearer tokens. Keep the port private. Approve an immutable Python runtime digest with `--image-digest sha256:…` for controlled deployments. Omitting it uses the chart's default image tag.

Review the installation plan and its selected contexts. Only allow paths that are safe to GET across the authorized Services. Omit the HTTP path for status-only checks.

```bash
python3 scripts/onboard.py plan "$WORK/sites.json" --secret ag-keys \
  --http-path /readyz --out "$WORK/install.json"
cat "$WORK/install.json"
```

For a new pilot, substitute the printed digest after review.

```bash
python3 scripts/onboard.py install "$WORK/sites.json" --plan "$WORK/install.json" \
  --approve REPLACE_WITH_REVIEWED_DIGEST --workers 3 --out "$WORK/rollout"
```

The first site must install successfully before the next wave. Confirm the first site in the inventory is your intended canary. The installer runs 1 to 8 Helm processes at a time after the canary. It uses `--atomic --wait` and stops scheduling on the first failure. Prior successful installations remain in place. A timeout can leave an uncertain state. Inspect `helm status guard`, the PVC and events using that explicit context before retrying. Create a fresh inventory for remaining sites. To withdraw a fresh pilot, uninstall the specific release using its explicit context. A retained PVC can contain history. Follow your retention and backup process.

## Observe services on installed agents

Mount each agent's individual operator token in an access-controlled directory such as `/run/ag-tokens`, one file per site ID. Restrict file access to the runner, for example mode 0400. Use a trusted kubeconfig with permission to forward ports only in the dedicated agent namespace. The [example role](../deploy/fleet/forward-role.yaml) omits Secret reads and pod exec. A port-forward permission still allows access to other pods in its namespace. Keep other applications separate. The existing operator token carries broader rights than this runner uses.

```bash
TOKENS=/run/ag-tokens
python3 scripts/fleet.py plan "$WORK/sites.json" --tokens "$TOKENS" \
  --duration 30 --out "$WORK/plan"
```

For HTTP checks, add `--http-path /readyz` to the plan command and filter the inventory to eligible HTTP Services. The agent allowlist must include the path. Review `plan/index.html` and the target IDs in `plan/fleet.json`. A partial scan, unsupported route or empty selection stops approval. Starting an approved assessment will add runs to the agent history.

```bash
python3 scripts/fleet.py run "$WORK/sites.json" --tokens "$TOKENS" \
  --plan "$WORK/plan/fleet.json" --approve REPLACE_WITH_REVIEWED_DIGEST \
  --workers 8 --stop-after 3 --out "$WORK/observed"
```

A plan expires for admission after an hour. Its digest binds the reviewed inventory, installation identities, Service IDs, routes and settings. The runner writes an exclusive use marker beside the plan. This guards against accidental local replay. It is not a distributed approval service. Protect the plan and use a single scheduler or a shared CI lock per scope. The agent can cache an inventory refresh for three seconds. During execution, the runner rechecks inventory before each batch and the agent checks resource identities during sampling.

The first cluster must pass before others start. There is one observation at a time per agent, in windows of 100 status checks or eight allowlisted HTTP GETs. A 500-Service site at 30 seconds requires at least 2.5 minutes for status or 31.5 minutes for HTTP, plus discovery and transport. Use targeted HTTP labels for critical paths. A fleet report does not imply simultaneous observations.

On cancellation, further submissions stop. In-flight server observations may finish. Check `journal/<site>.jsonl` for submitted IDs and verified batches, and review the agent history before replanning. An entry marked `submitting` without `submitted` means the remote outcome is uncertain. No POST is automatically retried. Use a new directory for every output.

## Compare existing evidence

For example, collect recent evidence from the same preconfigured staging profile across installations.

```bash
python3 scripts/fleet.py collect "$WORK/sites.json" --tokens "$TOKENS" \
  --profile orders-identity --max-age 86400 --out "$WORK/comparison"
```

This command reads each installation's existing snapshot. It starts no drill. The agent verifies the stored evidence. The exported summary remains unsigned. Missing, stale, future-dated, mismatched and duplicate results block a fleet pass. Profile collection uses the named profile across the selected installations. Its operation scope comes from the profile, independent of the Service label filters.

## Current capacity and limits

The runner bounds one inventory to 2,000 site entries, one scan to 10,000 selected Services per site and 100 pages per collection per namespace, and a combined report to 500,000 rows. These are software limits, not tested production capacity. Split inventories well before reaching them. The 1.0.1 chart retains separate discovery limits including 5,000 objects per kind per scope and 10,000 total inventory rows. The new offline HTML replaces the old 32-site viewer for these fleet operations. Keep its JSON separate from the legacy dashboard import.

Use the [staging acceptance checklist](PILOT_CHECKLIST.md) before rollout. Test authentication and credential rotation, tenant isolation, application-level recovery, first and repeated installation, backup and restore, API throttling and the actual service mix in your staging environment. Each current agent uses a single writer and a PVC. A successful pod restart does not establish high availability. Use customer-owned access controls, retention and audit logs. The runner has no central SSO service, shared scheduler or cross-region failover.
