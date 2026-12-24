# AutonomyGuard 0.6.0

Measure how long a Kubernetes application can keep serving requests when a dependency becomes unavailable. Compare a cold request, a warmed cache and an independent endpoint on a shared timeline. Each report records sample times, first failures, recovery evidence and follow-up actions.

**Preview for isolated development and staging environments.** This version is pending runtime validation. There is no public demo service. Each operator installs a private instance and controls its data. The application, operator CLI and Helm chart source are maintained together here. The published chart index lives in `dist/`.

## Install from Helm

Use Helm 3, kubectl, Kubernetes 1.25 or newer, and a writable default StorageClass. Choose an isolated development kubeconfig and set the variables in each terminal. Confirm the selected context is the one you intend to use.

```sh
export KUBECONFIG="$HOME/.kube/my-lab.yaml"
export CTX=kind-my-lab
kubectl --context "$CTX" cluster-info
helm repo add autonomyguard https://raw.githubusercontent.com/mirzayaser3/AutonomyGuard/main/dist
helm repo update autonomyguard
helm install guard autonomyguard/autonomyguard --version 0.6.0 \
  --kube-context "$CTX" --namespace autonomyguard --create-namespace \
  --set-string clusterName=my-lab --wait --timeout 5m
```

For an ephemeral first install without a default StorageClass, append `--set persistence.enabled=false`. Replacing such a pod loses its history, installation identity and generated keys. Helm also accepts `./autonomyguard-0.6.0.tgz` directly in place of `autonomyguard/autonomyguard --version 0.6.0`. The chart carries its own source code and runs on the Python 3.13 slim image. No external database or image build is required.

Retrieve the token privately and start a local tunnel. Keep that terminal open.

```sh
kubectl --context "$CTX" -n autonomyguard exec deploy/guard-ag -- cat /data/access-token
echo
kubectl --context "$CTX" -n autonomyguard port-forward svc/guard-ag 8080:8080
```

Open http://127.0.0.1:8080 in a browser and paste the token. If you supplied `existingSecret`, retrieve the access token from that Secret through your normal secret-management process. The default installation makes no changes to application networking. Choose **New drill** only when ready to collect samples.

## What this version includes

| Capability | How to use it |
| --- | --- |
| Local labs and Kubernetes fixture | Two built-in HTTP outage scenarios. The optional CLI fixture uses a temporary NetworkPolicy for a disposable client. |
| 0.2 · Third-party workloads | Configure read-only GET checks against existing Services. No source changes are needed for compatible endpoints. |
| 0.3 · Runtime dependencies | Connect an existing Prometheus with Istio source metrics. See observed edges separately from workload declarations. |
| 0.4 · Dependency outages | Route a dedicated lab client's GET through a fixed-origin relay. Enable the optional NGINX demo for a self-contained lab. |
| 0.5 · Recommendations | Read actions and verification steps linked to each completed report. The service never applies configuration fixes. |
| 0.6 · Fleet assessment | Collect recent results from 2–32 installations and open the JSON locally in the Fleet tab. |

The version labels above describe features bundled in this release. The published chart version is 0.6.0.

## Operator CLI and example configurations

The CLI requires Python 3.11+ and its standard library. In the source bundle use `scripts/guard.py` and `examples/`. To get the standalone files alongside the chart from the Helm distribution, use a fresh directory, inspect the files and check their hashes before use.

```sh
ROOT=https://raw.githubusercontent.com/mirzayaser3/AutonomyGuard/main/dist
mkdir -p scripts examples
curl -fsSLo SHA256SUMS "$ROOT/SHA256SUMS"
curl -fsSLo scripts/guard.py "$ROOT/scripts/guard.py"
curl -fsSLo autonomyguard-0.6.0.tgz "$ROOT/autonomyguard-0.6.0.tgz"
for name in observe discovery relay-demo external staging kind; do
  curl -fsSLo "examples/$name.yaml" "$ROOT/examples/$name.yaml"
done
shasum -a 256 -c SHA256SUMS
```

A checksum from the same location helps detect transfer errors. For stronger release controls, review the source, pin a trusted commit or digest independently and mirror approved packages and images.

### Observe an existing service

Adapt `examples/observe.yaml` to an existing test application. Each profile may define up to eight safe HTTP(S) GETs to explicit Service DNS names of the form `service.namespace.svc.cluster.local`. Set `status` to the expected 2xx code, `contains` to a distinct marker within the first 64 KiB, `maxLatencyMs` to an optional time budget and `critical: false` for supplementary checks. Use synthetic data. URLs and markers go into a ConfigMap and Helm release, so keep credentials out of them. Redirects, query strings and user-controlled destinations are unsupported. The Python image must trust the TLS issuer.

For example, after editing the file, install a separate release with `helm install observe autonomyguard/autonomyguard --version 0.6.0 --kube-context "$CTX" -n ag-lab-observe --create-namespace -f examples/observe.yaml --wait`. The Service and Deployment for this release are `observe-ag`. Choose **Observation** in New drill.

Observation measures availability and latency without introducing faults. In `mode: staging`, provide an uncached witness that reports a distinct error only when its upstream is unavailable. See `examples/staging.yaml`. Wait for `await_isolation` before interrupting the approved staging dependency yourself. Restore it at `await_recovery` or immediately after cancellation, interruption or any error. A failed baseline or unreachable witness produces an inconclusive result.

### See actual traffic

Set `discovery.enabled=true`, `discovery.prometheusUrl` to an in-cluster Prometheus Service root and `discovery.namespace` to one source namespace. See `examples/discovery.yaml`. The server queries Istio's `istio_requests_total` once a minute for the top 200 workload-to-service pairs by estimated request increase over five minutes. It ignores unknown labels and zero counts. The Dependencies tab and `python3 scripts/guard.py runtime` show the query time, errors, observed edges and optional relay totals.

An empty list can indicate missing instrumentation or idle services. TCP-only traffic and traffic outside the observed mesh can be absent. Prometheus must already expose an authorized, reachable query endpoint. The chart installs no monitoring stack. Kubernetes inventory lists declared references in one namespace with a 30-second cache. Its Role grants list access to Deployments, StatefulSets, DaemonSets, CronJobs and NetworkPolicies. Workload templates can contain sensitive data. Disable inventory with `inventory.enabled=false` to disable the API token mount and inventory permissions.

### Measure a timed HTTP outage

Install `examples/relay-demo.yaml` in a **dedicated disposable** namespace. The demo uses an unprivileged NGINX image, a nine-second cache and a local HTTP origin. It needs no external API. Replace the namespace in the token and port-forward commands with `ag-lab-demo`.

```sh
helm install guard autonomyguard/autonomyguard --version 0.6.0 \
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

Add `--profile catalog --max-age 86400` to require a specific profile and maximum age in seconds. A gate returns 0 for all passed, 1 for a conclusive failure and 2 for an incomplete comparison. Missing data, mismatched profile fingerprints including URLs, expired results, running or invalid reports and unreachable sites prevent a pass. Duplicate installation IDs are rejected. Only current profiles with evidence recorded by this installation since its upgrade count. Without a profile gate, exit status describes collection success.

## Read the evidence

First failure is a sample time. The transition lies between the last healthy and first failed observations. A passing result requires all critical capabilities to meet the target at sampled points. Outage modes also require baseline, isolation and recovery evidence. Observation has no isolation or recovery phase. A required failure in the identity lab or NGINX demo is expected. It illustrates the application's behavior even when the experiment finishes correctly. Results from a lab apply to that lab alone.

Targets must fit the duration, with 2–6000 intervals. For longer manual drills, allow up to seven days and choose an interval longer than the expected latency. Each run stores timings, observations, comparisons and rule-based recommendations with an HMAC-SHA256 integrity check. Recommendations may identify immediate dependency exposure, delayed failures, lease expiry, certificate renewal risk or regressions. Confirm their cause before acting.

The dashboard and operator CLI share one bearer token. Use it through a private local tunnel. For the default release in this guide, while the port forward is active, use the following commands when you are ready.

```sh
(
  export AG_TOKEN="$(kubectl --context "$CTX" -n autonomyguard exec deploy/guard-ag -- cat /data/access-token)"
  python3 scripts/guard.py status
  python3 scripts/guard.py run lab-identity --gate observe --out first-report.json
  python3 scripts/guard.py snapshot
)
```

Use new output filenames for every run. Put `--port 18080` before the subcommand when needed. The `observe` gate accepts either conclusive outcome. The `target` gate fails on a missed target. The `regression` gate compares against the previous matching, verified result and fails on a newly failing check or a first failure more than one interval earlier. Missing or inconclusive evidence returns 2. Verify a downloaded report using `python3 scripts/guard.py verify first-report.json --key /private/path/evidence.key` on a trusted machine. Anyone with the signing key can forge a report. Keep it separate and private.

### Optional CNI fixture

The independent `fixture.enabled=true` option deploys a disposable origin and client. Use a CNI enforcing NetworkPolicy and a dedicated lab. `examples/kind.yaml` also disables persistence for fresh, ephemeral installs. With matching port forward, token and kubeconfig, the only CLI command that writes Kubernetes objects is `python3 scripts/guard.py --port 18080 fixture --namespace ag-lab-demo --context "$CTX" --kubeconfig "$KUBECONFIG" --release guard --timeout 180`. The CLI creates a temporary deny-egress policy selecting the fixture client. It attempts removal at recovery and on interruption. If the CLI is forcibly killed or the API is unavailable, inspect the named policy and remove that exact policy using the emergency command printed by the CLI. The dashboard service account has no Kubernetes write permissions.

## Upgrade and maintain

Before upgrading from 0.1.0, finish any drills, export evidence, make a consistent backup of the SQLite volume and retain the original signing key. Keep the release, namespace, PVC, Secret and inventory settings. Reapply your explicit values to the new defaults. Avoid `--reuse-values` across this version change because it can omit new defaults. Use a private working directory and an explicit lab context.

```sh
umask 077
helm get values guard --kube-context "$CTX" -n autonomyguard -o yaml > previous.private.yaml
# Review the file, using an empty YAML mapping {} if it contains only null.
helm upgrade guard autonomyguard/autonomyguard --version 0.6.0 \
  --kube-context "$CTX" -n autonomyguard -f previous.private.yaml \
  --set-string clusterName=my-lab --wait --timeout 5m --atomic
```

The database schema is unchanged. Existing signed history remains accessible with the same keys. Fleet collection requires a new run under the current identity. The default single replica uses a retained 1 GiB PVC and keeps 50 runs. For storage reuse after an uninstall set `persistence.existingClaim` to the retained claim. Rotate a pre-existing Secret with separate printable 32–256 byte `access-token` and `evidence.key` values, restart the pod and retain old signing keys for older files.

The dashboard uses a ClusterIP on port 8080 and plain HTTP. Restrict internal access. Do not expose it directly on the internet. This preview uses a single operator token, SQLite and one writer. It has no built-in SSO, per-user permissions or high availability. Use dedicated staging infrastructure. The default images use tags. Set `image.digest` and an approved `relay.demoImage` digest for reproducible environments.

Authenticated GET routes include `/api/overview`, `/api/inventory`, `/api/runtime`, `/api/snapshot`, `/api/runs/{id}`, `/api/runs/{id}/evidence` and `/metrics`. Use JSON POST `/api/runs` with `{"profile":"lab-identity"}` to start and `/api/runs/{id}/stop` with `{}` to stop. Health routes `/readyz` and `/healthz` are unauthenticated. The metrics token also grants operator access.

## Source bundle

Run `make lint` for static checks, `make package` to rebuild the local Helm repository and `make test` when ready to run the Python suite. The optional GitHub Actions workflow in the source bundle runs only on manual dispatch. For a local-only UI use `python3 -B charts/autonomyguard/app/server.py` from a private source directory and retrieve the generated token in `data/access-token`.
