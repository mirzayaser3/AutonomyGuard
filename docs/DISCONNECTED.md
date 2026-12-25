# Can an order still ship if central configuration is offline?

Use this pilot to choose a dependency, measure specific operations while it is unavailable, and retest after one change. An outage of a single route supports a claim about that route only. Full site isolation requires a separate, approved exercise covering every relevant connection.

## Run the local pilot

From the repository root, use Python 3.11 or later. No cloud account, Kubernetes access or packages are needed.

```bash
python3 -B scripts/demo.py --pilot
```

Four six-second drills run on loopback. Open the printed address and enter the private token. In **Continuity**, open **Configuration outage** and select **Previous run** to inspect the live-only client. Use **Internal report** on the Continuity page for a combined handoff. Export individual evidence before closing the terminal. The temporary journal and verification key are removed at exit.

To run the same drills and write just the report, choose a new output file.

```bash
python3 -B scripts/demo.py --out autonomyguard-pilot.html
```

| Dependency | What to look for | Decision to discuss |
| --- | --- | --- |
| Identity issuer | New sign-ins fail immediately. A signed session works until its three-second lease expires. The public endpoint stays available. | Which operations require a live issuer? Keep authorization and expiry checks intact. |
| Artifact origin | Loaded and cached copies work. A cold download fails. | Can a new replica start with a verified local copy? |
| Configuration service | A live lookup fails. A retest with a local snapshot serves the same rule and an expired copy is rejected. | How old may the rules be, and what must stop when they expire? |

The runner checks these expected outcomes and the configuration improvement. A successful demo includes intentional failures. It does not certify a customer deployment. Normal dashboard runs of the configuration lab enable the snapshot.

## Prepare a staging exercise

Choose a single test application, an owner, a rollback operator and an independently accessible recovery path. Agree on the operations, target durations and data freshness limits before viewing results. Keep the verifier, storage, DNS and operator access available during the interruption. Preload or mirror the chart image if the registry could be unavailable.

Copy [the 72-hour values template](../examples/disconnected-72h.yaml) to a private location and replace all endpoints and markers. Use dedicated, read-only synthetic GETs. Do not send customer data, credentials or sensitive markers. One endpoint must perform a fresh upstream call from the application's network path, report 200 when healthy and return its specific failure code only when that dependency is unavailable. A missing witness or ambiguous response makes the result inconclusive. The other endpoints must check application responses against known values. A readiness signal alone cannot prove an operation succeeded.

The sample tests a shipping calculation and an existing order for 259,200 seconds, plus an optional estimate with an 86,400-second target. It schedules a check every 60 seconds, including the endpoints of the window, and sets a 90-second maximum gap. A per-check `target` overrides the profile default. Both are measured in seconds. A qualifying failure on a required check misses the target. An observation gap across the required window prevents a pass. Optional checks must still be healthy at baseline and recovery.

Start with a short rehearsal. For example, set duration and default target to 120, interval to 5, maxGap to 8, timeout to 2 and the optional target to 60. Each profile allows two to 6,000 intervals. Use persistent storage. The chart runs one writer. A restart during a drill makes it inconclusive. Do not upgrade or restart the verifier while a drill is running.

Install the candidate from this checkout on an approved staging context. The published 1.0.1 archive lacks the new review and target options. These commands create a separate release. They do not start an outage.

```bash
CTX=your-staging-context
VALUES=/path/to/reviewed.private.yaml
helm lint --strict charts/autonomyguard -f "$VALUES"
helm install continuity ./charts/autonomyguard --kube-context "$CTX" \
  -n ag-continuity --create-namespace -f "$VALUES" --wait --atomic
kubectl --context "$CTX" -n ag-continuity exec deploy/continuity-ag -- cat /data/access-token
echo
kubectl --context "$CTX" -n ag-continuity port-forward --address 127.0.0.1 svc/continuity-ag 8080:8080
```

Use the published setup for a private token if you supply your own Secret. The sample disables Kubernetes inventory. No cluster roles or in-cluster disruption privileges are needed by the dashboard.

## Run, improve and verify

1. Open [Plan](http://127.0.0.1:8080/#guide) and choose the configured scenario. Review the dependency, witness, paths, targets and rollback plan. Stop if a target is ambiguous.
2. Start the drill. Wait for **await isolation** before the operator performs the agreed interruption. Do not touch production. If the witness cannot establish isolation, restore normal routing and investigate.
3. At **await recovery**, restore the dependency immediately. Also restore on cancellation, loss of contact, restart or errors. The service never restores external systems. Verify the application and downstream state independently.
4. Save the original evidence JSON and internal report. In **Continuity**, read the last healthy and first failed samples. The transition lies between them. A full pass establishes a lower bound at sample times. It cannot rule out failures between observations.
5. Assign an owner to the first failed required operation. Check traces and application logs before choosing a change. For shipping rules, test a validated local copy with a defined expiry. Also test cold starts, stale data and refresh after reconnection.
6. Rerun on the same installation, scope and unmodified probe profile. The comparison uses the last matching conclusive run with verified evidence. A changed target, URL or interval starts a new comparison. Record the two application revisions alongside the evidence.
7. For a longer target, update the reviewed file and upgrade the same release while idle. Repeat the full exercise. Short results cannot be extrapolated to 72 hours.

```bash
helm upgrade continuity ./charts/autonomyguard --kube-context "$CTX" \
  -n ag-continuity -f "$VALUES" --wait --atomic
```

## Read evidence in a release pipeline

With a private port forward and the operator token supplied through `AG_TOKEN`, use the source checkout's client. Each command reads existing results.

```bash
python3 scripts/guard.py continuity --out autonomyguard-continuity.html
python3 scripts/guard.py continuity --profile orders-configuration --require-hours 72 --max-age 86400
```

The first command exports an internal, unsigned HTML summary with identifiers. The second requires a matching staging drill completed within 24 hours, a sampling gap limit and a target of at least 72 hours on **every required operation**. Use the profile flag for a gate. Without it, the command only displays or exports the review.

| Exit | Meaning |
| --- | --- |
| 0 | All required operations met their targets at sample times. |
| 1 | Verified evidence shows a required target was missed. |
| 2 | Evidence is absent, incomplete, unverified, stale, from a lab, or insufficient for the requested duration, or the command failed. |

The review excludes simple observations and the separate network-policy fixture. Running, cancelled and invalid results cannot reuse an older pass. It groups staging, relay and lab results separately. The newest matching observation is historical evidence for that profile. Check the deployed revision and the tested scope before release. The service cannot attest to every network path or provide regulatory certification.
