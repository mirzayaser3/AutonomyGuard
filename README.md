# AutonomyGuard

<img src="https://raw.githubusercontent.com/mirzayaser3/AutonomyGuard/main/docs/autonomyguard.png" width="72" height="72" alt="AutonomyGuard logo">

Published Helm chart **1.0.1** · Published application **1.0.0**

**Disconnected operation pilot · Source candidate 1.1.0-rc.1**

Run `python3 -B scripts/demo.py --pilot` from the repository root with Python 3.11+. Three local dependency outages and a configuration retest open in the Continuity review. Use `python3 -B scripts/demo.py --out autonomyguard-pilot.html` for an offline report. The [staging guide](docs/DISCONNECTED.md) includes per-operation targets, a 72-hour example and a read-only release check. Use this checkout for the candidate. The published archive below remains at 1.0.1.

**How long can your application keep serving users when a dependency goes offline?**

Choose a Kubernetes workload, review the dependency and measure the business operations that matter. AutonomyGuard records the last healthy sample, first observed failure and recovery. You can compare the same exercise after a fix.

[Request a guided pilot](https://github.com/mirzayaser3/AutonomyGuard/issues/new?template=pilot.yml) · [Pilot guide](https://github.com/mirzayaser3/AutonomyGuard/blob/main/docs/PILOT.md) · [Sample report](https://github.com/mirzayaser3/AutonomyGuard/blob/main/docs/sample-report.png) · [Helm chart](https://raw.githubusercontent.com/mirzayaser3/AutonomyGuard/main/dist/autonomyguard-1.0.1.tgz)

**For guided development and staging pilots.** The dashboard and probes run inside your environment. No SaaS account, external database, application changes or service mesh is required for resource status checks. Chart 1.0.1 passed its [Kind smoke test](https://github.com/mirzayaser3/AutonomyGuard/actions/runs/51695753511). The pilot request form is public. Do not post private information.

## Select clusters and applications in the fleet console

Preview the matching contexts with `--list`, then open a read-only dashboard. Start from this source checkout with Python 3.11+ and kubectl. Replace the pattern and namespace with your own.

```bash
python3 scripts/console.py --match 'staging-*' --namespace shop --list
python3 scripts/console.py --match 'staging-*' --namespace shop
```

Open [the local console](http://127.0.0.1:8765) and use the viewer key in your private terminal. Filter and select across pages, save the scope and download a readiness report. Add `--install --hub-context management` to the second command to install one shared console with Helm. Keep the collector running on a trusted machine. The scanned clusters need only list permissions.

[Console setup, access and scale limits](docs/CONSOLE.md) · [Staging checklist](docs/PILOT_CHECKLIST.md)

## Assess services across many clusters

The [fleet runner](docs/FLEET.md) in this source checkout can scan trusted kubeconfig contexts with namespace and label filters. It produces a searchable HTML report and JSON results. Start with a read-only scan. It requires no per-cluster agent or Secret access. Replace the context pattern and namespace with an approved scope.

```bash
WORK=$(mktemp -d)
python3 scripts/fleet.py init --match 'staging-*' --namespace shop --out "$WORK/sites.json"
python3 -m json.tool "$WORK/sites.json"
python3 scripts/fleet.py scan "$WORK/sites.json" --out "$WORK/readiness"
echo "$WORK/readiness/index.html"
```

Use [reviewed Helm onboarding and observation windows](docs/FLEET.md) for live HTTP checks or profile comparisons. To reproduce the dependency outage tests, run the [separate disposable commerce lab](docs/LABS.md). The fleet runner is separate from the 32-installation dashboard import. The published chart has not changed.

## Try it locally in under a minute

From a source checkout with Python 3.11 or later run `python3 scripts/demo.py`. Open the printed local address and use the temporary token privately. Choose **Identity outage → Review plan → Start drill**. Export **Shareable report** before pressing Ctrl+C. This demonstration needs no Kubernetes access.

In the 18-second sample below, a new sign-in failed immediately. Existing sessions first failed at 9 seconds. The public endpoint remained available and the local dependency recovered. These readings come from the disposable lab.

![Continuity assessment from a disposable identity lab](https://raw.githubusercontent.com/mirzayaser3/AutonomyGuard/main/docs/sample-report.png)

## Try it in an existing namespace

Use Helm 3, kubectl and Kubernetes 1.25 or newer. Choose a development context and an existing application namespace. You need permission to install in the release namespace and grant the inventory Role in each selected namespace. Replace the first two values below. Use a dedicated kubeconfig when working with multiple clusters.

```sh
CTX=kind-my-lab
APP_NS=shop

helm install guard autonomyguard \
  --repo https://raw.githubusercontent.com/mirzayaser3/AutonomyGuard/main/dist \
  --version 1.0.1 --kube-context "$CTX" \
  -n autonomyguard --create-namespace \
  --set-string inventory.namespace="$APP_NS" \
  --set persistence.enabled=false --wait --timeout 5m --atomic

kubectl --context "$CTX" -n autonomyguard exec deploy/guard-ag -- cat /data/access-token
echo
kubectl --context "$CTX" -n autonomyguard port-forward --address 127.0.0.1 svc/guard-ag 8080:8080
```

Open [Resources](http://127.0.0.1:8080/#resources), paste the token privately and keep the tunnel open. This quickstart uses temporary storage. Replacing the pod discards the history, installation identity and generated secrets. For persistence, omit `--set persistence.enabled=false` on a fresh install and provide a writable default StorageClass or configure an existing claim. If using `existingSecret`, retrieve the token from that Secret through your normal secret-management process.

For a new install from a checkout you can also run `bash scripts/quickstart.sh kind-my-lab shop payments`. It installs the versioned public chart and opens the local tunnel. The first argument sets the Kubernetes context and remaining arguments name existing namespaces. Set `AG_LOCAL_PORT=18080` for a different local port. An existing release should use the upgrade steps below.

## Plan a guided exercise

Open **Plan**. Choose a built-in exercise, a configured profile, or a Deployment, StatefulSet, DaemonSet, ReplicaSet, Job or CronJob in scope. Service matches use non-empty selectors against pod template labels. Declared references, recent observed traffic for unambiguous workload names and operator configuration are shown separately. Partial inventory and unavailable mappings are flagged.

- **Observe** reads controller status or sends GETs over approved service paths. A newly discovered dependency is never disrupted automatically.
- **Lab** interrupts a disposable provider. For the Kubernetes relay demo follow the [pilot guide](https://github.com/mirzayaser3/AutonomyGuard/blob/main/docs/PILOT.md). All requests to the dedicated route can be affected.
- **Staging** requires an explicit witness and customer-controlled interruption and restoration. Adapt `examples/guided.yaml` to link an approved profile to a workload. A guide binding is an operator assertion about that dependency. Check the URL list, routing, impact and rollback before confirming.

Plan reviews are single use, expire after five minutes and validate the application again at launch. Relay and staging plans require a positive confirmation. A bound profile cannot be started directly with `run` or `POST /api/runs`. Unbound profiles retain direct operator API and CLI access for automation. The CNI fixture uses its separate CLI procedure.

## Run your first assessment

1. Filter **Resources** by namespace, kind, Kubernetes signal, label or text. An application label such as `app.kubernetes.io/name=checkout` can bring several different resource kinds together.
2. Select individual resources across pages or choose **Select all matches**. Changing filters keeps your selections. **Clear** resets them.
3. Choose **Review checks** and read the complete target list. Select a 30-second, one-minute, five-minute or 15-minute window.
4. Choose **Start observation**. The first sample begins immediately and the target interval is ten seconds. Status checks only read the Kubernetes API. No outage is started.
5. Review the timeline and findings, export **Evidence**, and repeat after a deployment. **History** retains the results. **Fleet** can compare equivalent selections on separate installations.

![Resources picker with illustrative shop and payments data](https://raw.githubusercontent.com/mirzayaser3/AutonomyGuard/main/docs/resources-preview.png)

*Example dashboard with sample data. A positive status on a Deployment does not prove a business operation succeeded.*

### Choose your scope

Replace the single namespace flag in the quickstart with one of these alternatives, or use `-f examples/resources.yaml` after editing the file.

| Scope | Helm setting |
| --- | --- |
| Release namespace only | Omit inventory settings |
| One existing namespace | `--set-string inventory.namespace=shop` |
| Named namespaces | `--set 'inventory.namespaces={shop,payments}'` |
| All namespaces, including system namespaces | `--set inventory.allNamespaces=true` |
| Labs and configured profiles only | `--set inventory.enabled=false` |

Named scopes use one list-only Role and RoleBinding per namespace. All-namespaces mode explicitly creates a ClusterRole and ClusterRoleBinding and requires appropriate administrative access. It can expose workload specifications across the cluster. Prefer named scopes. UI filters are selection tools and do not limit service-account permissions. The chart grants no write access or direct read access to Secrets. Templates, labels and declared resource names can still be sensitive. Disabling inventory removes these grants and the service account token mount.

| Selectable resource | What the signal measures |
| --- | --- |
| Deployment, ReplicaSet, StatefulSet, DaemonSet | Available or ready replicas versus desired count. Zero desired replicas are inconclusive. |
| Pod, Job | Pod readiness or terminal phase, Job success or failure condition |
| Service | Explicitly ready, non-terminating EndpointSlice entries. Some configurations have no reliable endpoint signal. |
| PersistentVolumeClaim | Bound, pending or lost |
| HorizontalPodAutoscaler, PodDisruptionBudget | ScalingActive or DisruptionAllowed condition. A negative disruption budget signal can be intentional. |
| CronJob, Ingress, NetworkPolicy | Last success, reported address or declared policy. These provide context and remain inconclusive without a positive readiness signal. |
| Configured namespaced custom resource | Operator-specified positive status condition |

For a custom type, add an exact entry under `inventory.customResources` in a values file. Use a namespaced type your team controls. Specify an existing group, served version, plural resource name and condition where True indicates success. This expands list permissions to that resource in the chosen namespaces. Custom types cannot be combined with all-namespaces access.

```yaml
inventory:
  namespaces: [shop]
  customResources:
    - group: apps.example.com
      version: v1
      plural: widgets
      kind: Widget
      condition: Ready
```

The inventory is cached for 30 seconds. **Refresh list** can fetch a new scan after three seconds. Assessments fetch fresh status and pin each object to its original UID. A missing, replaced or unobservable object produces a gap. A required failure takes precedence over an unknown signal. Partial inventories show errors. Scans are bounded at 5,000 objects per kind per queried scope and 10,000 catalog rows overall. Narrow the scope when a limit is reported. The picker exposes up to 64 labels and 100 declared references per object.

### Check actual HTTP responses

To enable the optional Service GET mode, add `--set 'inventory.httpPaths={/readyz,/healthz}'` when installing. Approve only read-only paths that are safe to call across the selected Services. The default allowlist is empty. Limit the installation to trusted namespaces.

Select up to eight Services marked **GET**, choose **Review checks**, then choose the path. Review the exact URLs before starting. The server builds targets from catalog entries with selectors, a ClusterIP and exactly one eligible TCP port identified by `appProtocol: http` or `https`, or a name like `http-web`. Only HTTP 200 counts as success. The dashboard accepts no arbitrary URLs or headers. Existing HTTP profiles support custom response codes, content markers and latency budgets.

### Reuse the repository

The direct install above works without registering a repository. For subsequent installations and upgrades use the alias below. A local chart archive can also be supplied directly.

```sh
helm repo add autonomyguard https://raw.githubusercontent.com/mirzayaser3/AutonomyGuard/main/dist --force-update
helm repo update autonomyguard
helm search repo autonomyguard/autonomyguard --versions
```

To remove the temporary release, stop the port forward and run `helm uninstall guard --kube-context "$CTX" -n autonomyguard`. It leaves the application namespaces intact. A persistent installation can leave a retained PVC.


## What this version includes

| Capability | How to use it |
| --- | --- |
| Local labs and Kubernetes fixture | Three built-in HTTP outage scenarios in the source candidate. The optional CLI fixture uses a temporary NetworkPolicy for a disposable client. |
| 0.2 · Third-party workloads | Configure read-only GET checks against existing Services. No source changes are needed for compatible endpoints. |
| 0.3 · Runtime dependencies | Connect an existing Prometheus with Istio source metrics. See observed edges separately from workload declarations. |
| 0.4 · Dependency outages | Route a dedicated lab client's GET through a fixed-origin relay. Enable the optional NGINX demo for a self-contained lab. |
| 0.5 · Recommendations | Read actions and verification steps linked to each completed report. The service never applies configuration fixes. |
| 0.6 · Fleet assessment | Collect recent results from 2–32 installations and open the JSON locally in the Fleet tab. |
| 0.7 · Resource picker | Select existing resources by namespace, kind and labels. Compare native signals or allowlisted HTTP GETs. |

The 1.0 release adds guided selection, review, role-specific tokens, activity history and exportable HTML reports. The published chart version is 1.0.1.

## Operator CLI and example configurations

The CLI requires Python 3.11+ and its standard library. In the source bundle use `scripts/guard.py` and `examples/`. To get the standalone files alongside the chart from the Helm distribution, use a fresh directory, inspect the files and check their hashes before use.

```sh
ROOT=https://raw.githubusercontent.com/mirzayaser3/AutonomyGuard/main/dist
mkdir -p scripts examples
curl -fsSLo SHA256SUMS "$ROOT/SHA256SUMS"
curl -fsSLo scripts/guard.py "$ROOT/scripts/guard.py"
curl -fsSLo autonomyguard-1.0.1.tgz "$ROOT/autonomyguard-1.0.1.tgz"
curl -fsSLo scripts/quickstart.sh "$ROOT/scripts/quickstart.sh"
for name in observe discovery relay-demo external staging kind resources guided pilot; do
  curl -fsSLo "examples/$name.yaml" "$ROOT/examples/$name.yaml"
done
shasum -a 256 -c SHA256SUMS
```

A checksum from the same location helps detect transfer errors. For stronger release controls, review the source, pin a trusted commit or digest independently and mirror approved packages and images.

### Assess resources in a pipeline

Use a separate terminal with the same context and the port forward running. Keep the token out of command history. The CLI refuses an unfiltered assessment unless `--all` is explicit. Repeat namespace, name or kind filters to select alternatives. All supplied labels must match. Use singular kinds.

```sh
(
  export AG_TOKEN="$(kubectl --context "$CTX" -n autonomyguard exec deploy/guard-ag -- cat /data/access-token)"
  python3 scripts/guard.py resources --namespace shop --kind Deployment
  python3 scripts/guard.py assess --namespace shop --label app=checkout --preview
  python3 scripts/guard.py assess --namespace shop --label app=checkout --duration 60 --gate target --batches
)
```

Use `assess --all --preview` to see every visible target, then `assess --all --batches` if appropriate. Bulk runs require a complete inventory. Each window supports 100 status checks or eight GET requests per round. Larger CLI selections run sequentially with `--batches`, producing separate reports at different times. Use `--kind Service --http-path /readyz` for approved, eligible Services only. Each assessment creates a selection ID. Use that ID with the fleet command when comparing equivalent selections.

### Observe an existing service

Adapt `examples/observe.yaml` to an existing test application. Each profile may define up to eight safe HTTP(S) GETs to explicit Service DNS names of the form `service.namespace.svc.cluster.local`. Set `status` to the expected 2xx code, `contains` to a distinct marker within the first 64 KiB, `maxLatencyMs` to an optional time budget and `critical: false` for supplementary checks. Use synthetic data. URLs and markers go into a ConfigMap and Helm release, so keep credentials out of them. Redirects, query strings and user-controlled destinations are unsupported. The Python image must trust the TLS issuer.

For example, after editing the file, install a separate release with `helm install observe autonomyguard/autonomyguard --version 1.0.1 --kube-context "$CTX" -n ag-lab-observe --create-namespace -f examples/observe.yaml --wait`. The Service and Deployment for this release are `observe-ag`. Select the configured observation in **Plan**.

Observation measures availability and latency without introducing faults. In `mode: staging`, provide an uncached witness that reports a distinct error only when its upstream is unavailable. See `examples/staging.yaml`. Wait for `await_isolation` before interrupting the approved staging dependency yourself. Restore it at `await_recovery` or immediately after cancellation, interruption or any error. A failed baseline or unreachable witness produces an inconclusive result.

### See actual traffic

Set `discovery.enabled=true`, `discovery.prometheusUrl` to an in-cluster Prometheus Service root and `discovery.namespace` to one source namespace. See `examples/discovery.yaml`. The server queries Istio's `istio_requests_total` once a minute for the top 200 workload-to-service pairs by estimated request increase over five minutes. It ignores unknown labels and zero counts. The Dependencies tab and `python3 scripts/guard.py runtime` show the query time, errors, observed edges and optional relay totals.

An empty list can indicate missing instrumentation or idle services. TCP-only traffic and traffic outside the observed mesh can be absent. Prometheus must already expose an authorized, reachable query endpoint. The chart installs no monitoring stack. The separate Kubernetes inventory shows declared dependencies for the selected namespaces.

### Measure a timed HTTP outage

Install `examples/relay-demo.yaml` in a **dedicated disposable** namespace. The demo uses an unprivileged NGINX image, a nine-second cache and a local HTTP origin. It needs no external API. Replace the namespace in the token and port-forward commands with `ag-lab-demo`.

```sh
helm install guard autonomyguard/autonomyguard --version 1.0.1 \
  --kube-context "$CTX" -n ag-lab-demo --create-namespace \
  -f examples/relay-demo.yaml --wait --timeout 5m
```

Start **HTTP relay outage** only when ready. During the drill, every client of this one relay receives HTTP 503 on `/value`. Traffic normally resumes after the configured 3–300 second window. The gate also expires after the window plus ten seconds and resets on cancellation or process restart. The run requires a successful relay baseline, at least one blocked request, and successful traffic and checks during recovery. Use a single test client because unrelated traffic can affect those counters. A new warm-cache drill can see a shorter remaining lifetime.

For an external test, use `examples/external.yaml`. Set `relay.upstream` to a dedicated public HTTPS resource on port 443 that you own or may exercise. Configure the lab application to read `http://guard-ag-relay.ag-lab-shop.svc.cluster.local:8091/value` for that dependency. Replace the sample checks with real application routes and include an uncached route. Only clients routed through this relay experience the outage. The upstream stays online. No cluster-wide egress interception, packet loss or DNS failure is simulated.

The relay accepts a fixed plaintext GET and returns the HTTP 200 body as text, up to 64 KiB. It forwards no caller credentials, query, body or arbitrary path. It rejects redirects, compressed responses and non-public destinations for external mode. The in-cluster relay has no authentication. Restrict its reachability with your environment's network controls and serve only non-sensitive test data. Both lab extensions are disabled by default and require an `ag-lab-` namespace.

### Compare installations

Set `clusterName` per installation. A persisted installation ID distinguishes two releases even when their labels match. Use separate localhost tunnels, one per trusted installation. Assign `EAST_CONFIG` and `WEST_CONFIG` to their respective kubeconfig files. The following example assumes release `guard`, namespace `autonomyguard` and generated credentials.

```sh
# Terminal 1
kubectl --kubeconfig "$EAST_CONFIG" --context kind-east -n autonomyguard port-forward svc/guard-ag 18080:8080
# Terminal 2
kubectl --kubeconfig "$WEST_CONFIG" --context kind-west -n autonomyguard port-forward svc/guard-ag 28080:8080
# Terminal 3, with both file variables set
(
  export AG_EAST_TOKEN="$(kubectl --kubeconfig "$EAST_CONFIG" --context kind-east -n autonomyguard exec deploy/guard-ag -- cat /data/access-token)"
  export AG_WEST_TOKEN="$(kubectl --kubeconfig "$WEST_CONFIG" --context kind-west -n autonomyguard exec deploy/guard-ag -- cat /data/access-token)"
  python3 scripts/guard.py fleet --member east=18080 --member west=28080 --out fleet.json
)
```

Open **Fleet** in either dashboard and select the trusted file. The browser reads it locally. No cluster credentials or probe URLs are included in the exported summary. Each source verifies its report HMAC. The summary file itself is unsigned and contains internal labels. Keep it private. Re-export to refresh. A fleet report compares previously collected evidence and starts no drills.

Add `--profile catalog --max-age 86400` to require a specific profile and maximum age in seconds. A gate returns 0 for all passed, 1 for a conclusive failure and 2 for an incomplete comparison. Missing data, mismatched profile fingerprints including URLs, expired results, running or invalid reports and unreachable sites prevent a pass. Duplicate installation IDs are rejected. Fleet snapshots include configured profiles and up to 20 recent dynamic selections for the same installation, label and namespace scope. Equivalent selections match by stable object names, types and configuration across installations. Without a profile gate, exit status describes collection success.

## Read the evidence

First failure is a sample time. The transition lies between the last healthy and first failed observations. A passing result requires all critical capabilities to meet the target at sampled points. Outage modes also require baseline, isolation and recovery evidence. Observation has no isolation or recovery phase. A required failure in the identity lab or NGINX demo is expected. It illustrates the application's behavior even when the experiment finishes correctly. Results from a lab apply to that lab alone.

Targets must fit the duration, with 2–6000 intervals. For longer manual drills, allow up to seven days and choose an interval longer than the expected latency. Each run stores timings, observations, comparisons and rule-based recommendations with an HMAC-SHA256 integrity check. Recommendations may identify immediate dependency exposure, delayed failures, lease expiry, certificate renewal risk or regressions. Confirm their cause before acting.

### Access and reports

| Role | Token file | Permissions |
| --- | --- | --- |
| Operator | `access-token` | Start and stop drills, inspect inventory, view activity and export evidence and reports |
| Viewer | `viewer-token` | See overview, internal names, run details and samples, download a redacted report. Only issue to trusted readers. |
| Monitoring | `metrics-token` | Read `/metrics` only |

Generated tokens live under `/data`. With `existingSecret`, provide distinct `access-token` and `evidence.key`, plus optional `viewer-token` and `metrics-token`. Missing optional keys disable those roles. All values must be independent random 32–256 byte printable ASCII strings without spaces. Restrict pod exec and storage access. They can expose every credential. Restart after rotation. Never hand a dashboard credential or signing key to a prospect.

**Shareable report** produces a self-contained HTML summary without site, workload, endpoint, drill ID, custom check names, timestamps or raw errors. Built-in lab labels are retained. The results and timings may still be sensitive. Review before sharing. Print to PDF in a browser if desired. **Internal report** includes identifiers. **Evidence** contains the original JSON. The service verifies the HMAC before exporting these files. HTML itself is unsigned.

Under History, operators can inspect the newest 100 recorded actions. The local journal retains up to 1,000 start, stop request and export events separately from drill retention. Each entry identifies the access role only. The log does not capture every read and is not tamper-proof.

Use the dashboard and CLI through a private local tunnel. For the default release in this guide, while the port forward is active, use the following commands when you are ready.

```sh
(
  export AG_TOKEN="$(kubectl --context "$CTX" -n autonomyguard exec deploy/guard-ag -- cat /data/access-token)"
  python3 scripts/guard.py status
  python3 scripts/guard.py run lab-identity --gate observe --out first-report.json
  python3 scripts/guard.py snapshot
  python3 scripts/guard.py guide
  python3 scripts/guard.py activity
  DRILL_ID="$(python3 -c 'import json; print(json.load(open("first-report.json"))["report"]["id"])')"
  python3 scripts/guard.py report "$DRILL_ID" --out summary.html
)
```

Use new output filenames for every run. Put `--port 18080` before the subcommand when needed. The `observe` gate accepts either conclusive outcome. The `target` gate fails on a missed target. The `regression` gate compares against the previous matching, verified result and fails on a newly failing check or a first failure more than one interval earlier. Missing or inconclusive evidence returns 2. Verify a downloaded report using `python3 scripts/guard.py verify first-report.json --key /private/path/evidence.key` on a trusted machine. Anyone with the signing key can forge a report. Keep it separate and private.

### Optional CNI fixture

The independent `fixture.enabled=true` option deploys a disposable origin and client. Use a CNI enforcing NetworkPolicy and a dedicated lab. `examples/kind.yaml` also disables persistence for fresh, ephemeral installs. With matching port forward, token and kubeconfig, the only CLI command that writes Kubernetes objects is `python3 scripts/guard.py --port 18080 fixture --namespace ag-lab-demo --context "$CTX" --kubeconfig "$KUBECONFIG" --release guard --timeout 180`. The CLI creates a temporary deny-egress policy selecting the fixture client. It attempts removal at recovery and on interruption. If the CLI is forcibly killed or the API is unavailable, inspect the named policy and remove that exact policy using the emergency command printed by the CLI. The dashboard service account has no Kubernetes write permissions.

## Upgrade and maintain

Before upgrading from 0.1.0 or 0.6.0, finish any drills, export evidence, make a consistent backup of the SQLite volume and retain the original signing key. Keep the release, namespace, PVC, Secret and inventory settings. Review the expanded inventory permissions above, then reapply explicit values to the new defaults. Avoid `--reuse-values` across this version change because it can omit new defaults. Use a private working directory and an explicit lab context.

```sh
umask 077
helm get values guard --kube-context "$CTX" -n autonomyguard -o yaml > previous.private.yaml
# Review the file, using an empty YAML mapping {} if it contains only null.
helm upgrade guard autonomyguard/autonomyguard --version 1.0.1 \
  --kube-context "$CTX" -n autonomyguard -f previous.private.yaml \
  --set-string clusterName=my-lab --wait --timeout 5m --atomic
```

Back up the volume and keys before upgrading. Startup adds the activity table if absent. Existing signed history remains accessible with the same keys. Fleet collection requires a run under the current installation identity. The default single replica uses a retained 1 GiB PVC and keeps 50 runs. For storage reuse after an uninstall set `persistence.existingClaim` to the retained claim. Rotate a pre-existing Secret with separate printable 32–256 byte `access-token` and `evidence.key` values, restart the pod and retain old signing keys for older files.

The dashboard uses a ClusterIP on port 8080 and plain HTTP. Restrict internal access. Do not expose it directly on the internet. This version uses shared bearer tokens by role, SQLite and one writer. It has no built-in SSO, per-user permissions or high availability. Use dedicated staging infrastructure. The default images use tags. Set `image.digest` and an approved `relay.demoImage` digest for reproducible environments.

The source candidate adds operator-only GET routes at `/api/continuity` and `/api/continuity/report`. Authenticated GET routes include `/api/overview`, `/api/inventory`, `/api/resources`, `/api/resources/refresh`, `/api/runtime`, `/api/snapshot`, `/api/runs/{id}`, `/api/runs/{id}/evidence` and `/metrics`. Use JSON POST `/api/runs` with `{"profile":"lab-identity"}` to start and `/api/runs/{id}/stop` with `{}` to stop. The picker sends JSON POST `/api/assess` with `ids` from the catalog, `duration` in seconds and optional `httpPath`. Health routes `/readyz` and `/healthz` are unauthenticated. Operators can inspect `/api/guide` and `/api/activity`. Send JSON `{"app":"id","edge":"id","action":"status"}` to `POST /api/guide/plan` with the IDs from the guide. Use an empty edge only when the workload has none. Supported actions include `profile:<id>` and `get:<service id>:<approved path>`. Review the response before sending `ticket` and boolean `consent` to `POST /api/guide/start`. HTML downloads use `/api/runs/{id}/report` and `/api/runs/{id}/internal-report`.

## Source bundle

Run `make lint` for static checks, `make package` to rebuild the local Helm repository and `make test` when ready to run the Python suite. The original test workflow is manual. Additional [lab workflows](docs/LABS.md) run on manual dispatch or matching changes to the development branch. For a local-only UI use `python3 -B charts/autonomyguard/app/server.py` from a private source directory and retrieve the generated token in `data/access-token`.
