# Fleet console

Choose clusters and applications, save an exact selection and share a readiness report. Local mode needs Python 3.11+ and kubectl on Linux or macOS. Shared mode adds Helm 3 for the first installation. The existing AutonomyGuard agents and Helm chart 1.0.1 can stay as they are.

## Try it locally

Run from the root of a trusted source checkout. Replace the context pattern and namespace with yours. Use a dedicated kubeconfig with only trusted contexts and credential plugins. Start in staging.

```bash
python3 scripts/console.py --match 'staging-*' --namespace shop --list
python3 scripts/console.py --match 'staging-*' --namespace shop
```

Open [the console](http://127.0.0.1:8765) on the same machine and enter the viewer key printed in your terminal. Keep the command running. Ctrl+C ends the local session and removes the in-memory inventory. No cluster resources are created.

- Repeat `--match` for more context names or patterns. Matching contexts are fixed on startup. Restart to include new ones. Select any subset in the browser.
- Repeat `--namespace` for more namespaces or explicitly use `--all-namespaces` with cluster-wide list permissions. Each selected cluster gets the same namespace filter. Use separate runners for different access boundaries.
- Add `--services` for Service and EndpointSlice readiness. By default an application is one Deployment, StatefulSet or DaemonSet per cluster and namespace. A Service and its backing workload are separate entries.
- Run `python3 lab/fleet/console_demo.py demo.html` for an offline synthetic walkthrough. Open that file in a browser. This mode has no access to clusters.

## Install one shared console

Use a dedicated management namespace with a default StorageClass and a private operator terminal. Give the installer normal Helm permissions in that namespace. The following installs a new release named `ag-console`, opens a loopback port-forward, prints a viewer key on a TTY, and starts syncing. The management context does not need to be one of the scanned contexts.

```bash
python3 scripts/console.py --install --hub-context management \
  --match 'staging-*' --namespace shop --namespace payments --services
```

For later sessions, omit `--install`. A failed first install does not authorize an upgrade or deletion of an existing release. Changing the port with `--port 9876` changes the local URL too. The hub stores only the most recent complete upload, including entries marked unavailable. When the collector stops, the inventory becomes stale. No agents, chart changes, Secrets or writes are needed on the scanned clusters.

To manage the chart separately, use the same release name. You can set `existingSecret`, `image`, `persistence.existingClaim`, `persistence.storageClass` and `staleSeconds`. A fresh release generates distinct viewer and publisher keys by default. With GitOps, provide an existing Secret to avoid automatic key regeneration on offline rendering.

```bash
helm install ag-console charts/autonomyguard-console --kube-context management \
  --namespace autonomyguard --create-namespace --atomic --wait
python3 scripts/console.py --hub-context management --match 'staging-*' --namespace shop
```

For a separate viewer, have the platform administrator provide only the viewer key over an approved channel. Give the viewer approved private connectivity, for example a loopback tunnel in a dedicated namespace.

```bash
kubectl --context management -n autonomyguard port-forward svc/ag-console 8765:8080
```

## Choose a scope

1. Filter **Clusters** by context name, then tick individual rows or **Select all**. Selecting all applies across pages to the current matches.
2. In **Applications**, filter by name, namespace, kind and readiness. Pick individual instances or all matches. Searching `checkout-api` can select that application across the fleet. Changing filters retains selections. Removing a cluster removes its applications. Use **Keep matched clusters** to explicitly remove clusters that have no checked applications.
3. Use **Selected only** to inspect the scope. **Save scope** downloads identifiers for the checked rows. **Load scope** replaces the current selection. Treat these JSON files as private inventory data.
4. Use **Review selection** to evaluate the most recent published inventory. Download the JSON report for the exact results, including selected clusters without coverage. A review does not trigger a new Kubernetes scan. The collector runs periodically. **Refresh** fetches its latest snapshot.
5. A selected cluster with no checked applications, an expired scan, a disconnected console, a missing object or a changed Kubernetes UID produces an incomplete result. Review newly created objects explicitly. Reusing the same name does not select a replacement.

Readiness compares the latest observed replica state to the desired count. Zero desired replicas and unobserved generations are unknown. Service readiness looks for a ready, non-terminating endpoint associated with the Service UID. A green report cannot verify a business transaction. For dedicated observation windows see [the operator workflow](FLEET.md). Use [isolated labs](LABS.md) for disruption tests.

## Operate the collector

The collector is a separate process. Keep it running on a trusted machine, or run the command below on a managed schedule. Use one writer per console. Prevent overlapping runs. Each upload replaces the entire previous inventory. Use different consoles for separate teams or trust boundaries. Stop the previous collector before changing the scope.

```bash
python3 scripts/console.py --hub-context management --match 'eu-stage-*' \
  --namespace shop --workers 8 --publisher-file /run/ag/publisher --once
```

A successful one-shot upload with inventory on every cluster exits 0. Missing coverage or an upload failure exits 2. This code describes collection. Review the report for application readiness. The continuous collector waits 60 seconds between scans by default. Set `--interval` from 15 to 3,600 seconds. Monitor scan duration, access failures, API throttling and report age. Size the expiry above the scan plus the schedule interval and clock skew. The default expiry is 300 seconds. A dead port-forward requires a fresh connection. Restart after a pod replacement or key rotation.

| Boundary | Setting |
|---|---|
| Parallel cluster reads | 8 by default, configurable from 1 to 32 |
| Snapshot | Up to 2,000 distinct HTTPS contexts, 10,000 rows per cluster, 500,000 total rows and 64 MiB of JSON, whichever limit is reached first |
| Dashboard | Browser fetches the complete snapshot on change, checks every 15 seconds while visible and paginates locally |
| Data | One writer, one replica and one current snapshot. The default chart-created 1 GiB PVC is removed on Helm uninstall. Use an existing claim for an independent retention policy. |

Those limits bound the software. Validate your actual fleet in growing staging groups. Large inventories need memory on the worker, the hub and the viewer. Split by environment or region if the scan takes too long. Context identity is bound to the context name and API address. Review the underlying cluster registry and use an immutable kubeconfig throughout a run. Rebuilding behind the same API address is not detected by address alone.

## Access and retention

- Use the [workload reader](../deploy/fleet/console-role.yaml) in the approved application namespaces. Add the [Service reader](../deploy/fleet/scan-role.yaml) for `--services`. Have your platform administrator bind the Roles to the collector identity. Listing workloads can expose their full specifications to the collector. Only names, kinds, namespaces, hashed identifiers, readiness and collection metadata go to the console.
- The one-command installation reads the release Secret in the management namespace. For ongoing collection, supply `--publisher-file` from a secret manager with mode 0400 and grant only the [forwarding role](../deploy/fleet/console-forward.yaml). Port-forward privileges can reach other pods in that namespace. Isolate it.
- A pre-provisioned Secret must have distinct `viewer` and `publisher` values of 32–128 random ASCII letters, digits, underscores or hyphens. Mount only the publisher credential on the worker. Restart the hub and runner after rotating keys. Anyone with the viewer key can see the entire inventory. Filtering does not provide authorization.
- The hub has no Kubernetes service account token. It uses a private HTTP ClusterIP. Restrict network reachability, keep access over the approved tunnel and do not expose it directly on the internet. Use your own identity gateway, TLS and network policies for a shared environment. This preview has no native SSO, per-person audit or automatic failover.
- To withdraw this installation, stop the collector, retain any required reports, confirm the management context, and uninstall only the `ag-console` release in the selected namespace. Keep external storage and secret cleanup under the organization's retention policy.

## Verify the build

Run `make test lint console-check`. The [console workflow](../.github/workflows/console.yaml) tests the two-cluster installation in disposable Kind clusters, checks browser selection with synthetic data, and packages a preview artifact. It does not publish to the Helm index. Use the [staging checklist](PILOT_CHECKLIST.md) before expanding.
