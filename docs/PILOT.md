# Can customers keep using your app when a dependency fails?

A guided AutonomyGuard assessment covers **one staging application, one dependency, up to three agreed operations and one retest**. The application owner chooses the operations and success criteria. The platform operator controls the environment and rollback.

[See a sample report](https://github.com/mirzayaser3/AutonomyGuard/blob/main/docs/sample-report.png) · [Request a walkthrough](https://github.com/mirzayaser3/AutonomyGuard/issues/new?template=pilot.yml) · [Install the chart](https://github.com/mirzayaser3/AutonomyGuard#try-it-in-an-existing-namespace)

The request form is public. Use the high-level categories only. Keep private details and credentials out of GitHub. No access to your cluster is needed for the initial conversation.

## What you receive

- A list of agreed checks, their criticality and how to interpret the dependency signal.
- A time window for each observed failure, a recovery result and any gaps in evidence.
- An internal report with names for the engineering team and a redacted HTML summary for review. Either file can be printed to PDF locally.
- A proposed corrective action, owner and retest plan. Repeating an equivalent exercise on the same installation can show improvement or regression.

The tool reports observed behavior. These results cannot certify production availability, security, regulatory compliance or performance at scale. We can start with read-only observation if a staging interruption is inappropriate.

## Example decision

An application owner wants existing users to keep reading cached data for 60 seconds during an identity outage. New sign-ins must fail closed. A separate public endpoint should remain healthy. A blocked login can be the desired security behavior. Configure that login as supplementary and review its behavior separately. An HTTP failure alone cannot prove that the correct authorization decision was made.

| Check | Critical for continuity | Success signal |
| --- | --- | --- |
| Existing session | Yes | Synthetic GET returns a valid session marker through 60 s |
| New sign-in | No | Record availability and separately verify safe denial using the application’s test harness |
| Public endpoint | Yes | Synthetic GET remains healthy through 60 s |
| Dependency witness | Required for a staging outage | Distinct healthy, unavailable and recovered responses via the affected application |

## Try a demonstration without Kubernetes

From the extracted source tree, run `python3 scripts/demo.py` with Python 3.11 or later. Open the printed loopback address and sign in privately. The launcher ignores cluster settings and removes its temporary journal and keys on a normal exit. Download the report before stopping. The disposable identity exercise normally misses its target, while the probe service recovers. No customer data is involved.

## Try a Kubernetes demonstration

Use a fresh, **disposable cluster** with Helm 3 and kubectl. Set both variables to your lab kubeconfig and its exact context. The example creates the `guard` release in `ag-lab-pilot`. It uses ephemeral storage and creates a test NGINX client and a dedicated HTTP relay.

```sh
LAB_CONFIG="$HOME/.kube/my-pilot.yaml"
LAB_CONTEXT=kind-my-pilot
ROOT=https://raw.githubusercontent.com/mirzayaser3/AutonomyGuard/main/dist

helm install guard autonomyguard --repo "$ROOT" --version 1.0.0 \
  --kubeconfig "$LAB_CONFIG" --kube-context "$LAB_CONTEXT" \
  -n ag-lab-pilot --create-namespace -f "$ROOT/examples/pilot.yaml" \
  --wait --timeout 5m --atomic

helm test guard --kubeconfig "$LAB_CONFIG" --kube-context "$LAB_CONTEXT" -n ag-lab-pilot
kubectl --kubeconfig "$LAB_CONFIG" --context "$LAB_CONTEXT" \
  -n ag-lab-pilot exec deploy/guard-ag -- cat /data/access-token
echo
kubectl --kubeconfig "$LAB_CONFIG" --context "$LAB_CONTEXT" \
  -n ag-lab-pilot port-forward --address 127.0.0.1 svc/guard-ag 18080:8080
```

Open [Plan](http://127.0.0.1:18080/#guide). Keep the token private. Select **ag-lab-pilot / Deployment / guard-ag-demo**, the configured relay host and **HTTP relay outage**. Read the GET targets. Only confirm if the route serves the disposable client alone. Every client using that relay may receive HTTP 503. It normally restores after the window, with a timer for a stalled run. Verify recovery. The uncached request should fail first. The cached request may survive until expiry. The independent endpoint should stay healthy.

Export the report and evidence. Stop the port forward with Ctrl+C and remove only this disposable release from the same terminal.

```sh
helm uninstall guard --kubeconfig "$LAB_CONFIG" --kube-context "$LAB_CONTEXT" -n ag-lab-pilot
```

## Move to your own staging application

1. **Agree on boundaries.** Identify the staging owner, dependency, synthetic data, expected success and safe failure, maximum outage, independent rollback procedure and person who will restore the service. Exclude production, shared dependencies and unsafe or state-changing URLs.
2. **Check the baseline.** Install a separate release with inventory scoped to the application namespace. Review permissions and endpoints. Start with **Resources** or an [observation profile](https://github.com/mirzayaser3/AutonomyGuard/blob/main/examples/observe.yaml). Stop if routing, baseline responses, staging isolation or recovery ownership are unclear.
3. **Map the application.** Adapt [guided.yaml](https://github.com/mirzayaser3/AutonomyGuard/blob/main/examples/guided.yaml) to real workload names and safe test URLs. Install the file as Helm values. Service DNS must resolve in the cluster. Operators must verify that the checks and witness actually represent the selected dependency. Declared references and optional traffic metrics alone cannot prove this.
4. **Review and run.** In Plan, choose the application, configured dependency and staging profile. Confirm impact. The application team performs its approved, time-limited interruption only after `await_isolation`. The dashboard observes. Restore at `await_recovery`, at the agreed deadline or on any cancellation, loss of contact or unexpected effect, whichever is first. Stopping observation does not restore an externally managed outage.
5. **Verify and hand over.** Confirm healthy checks independently. Record incomplete evidence as inconclusive. Keep the JSON and signing key separately under customer control. Check every export before sharing. Establish a retention deadline and delete test data according to your policy.
6. **Repeat after the fix.** Preserve the installation, check definitions and targets for comparison. Document changes in traffic, deployment or environment alongside the result.

## Completion criteria

We close the pilot when the application owner can identify which operations stayed available, when observed failures began, whether recovery was verified and which action to take next. If an exercise is inconclusive, resolve the evidence gap before making a claim. A critical failure during a completed exercise is a finding.
