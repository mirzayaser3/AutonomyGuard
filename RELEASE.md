# Release guide

This project contains the dashboard service in `charts/autonomyguard/app`, Helm templates, standalone operator tooling, example configurations and optional tests. The default branch serves `dist/index.yaml` and the referenced versioned packages through raw GitHub URLs.

1. Prepare any changes under the application and chart source directories. Update the chart version in Chart.yaml, Makefile, the quickstart, the manual workflow and the installation examples. Update appVersion and server.py only when shipping a new application version. Copy the project README to the chart README.
2. Run `make lint` and `ah lint --kind helm --path charts`, then review the rendered resources. When ready for behavioral checks use `make test` and the opt-in Kind workflow. Only use dedicated lab clusters for live drills.
3. Build a **new version** with `make package`. Preserve published packages for previous versions. The repository index is generated from every package in dist. Helm embeds build timestamps, so rebuilding an existing version can change its digest.
4. Review the distribution file list and SHA256SUMS before committing. Never include a kubeconfig, a local credentials file, customer reports or private values. The public sample must come from the disposable built-in lab.
5. After publishing, pull the exact version from the repository into a clean directory and compare it with the package digest. Announce preview status until the manual validation plan is complete.

## Runtime validation plan for 1.0.0

- Run the walkthrough in `docs/PILOT.md` on dedicated staging infrastructure. Verify operator, viewer and metrics access with both generated files and an existing Secret. Check that the mapped NGINX Deployment appears under Plan and that stopping an approved exercise restores the relay.
- Verify that a missing workload, changed identity or stale approval blocks launch. Check both HTML outputs for accidental identifiers and confirm JSON integrity on the operator workstation.

- Install into a clean lab namespace, verify the Helm health hook and open the dashboard via a local port forward. Confirm the default installation adds no relay or NetworkPolicy.
- Confirm that one namespace, several named namespaces and the explicit all-namespaces mode expose only the expected resources. Review native results against the Kubernetes API. Verify custom conditions and a permitted Service GET.
- Run the local identity lab, check the HMAC and repeat for regression comparison. Confirm that replacing a persistent pod preserves history.
- Point an observation profile at a controlled Service and vary response status, latency and markers. Confirm the report never claims isolation.
- Compare observed edges with a scoped Istio query and verify that missing telemetry is reported clearly.
- Run the NGINX demo. Verify the fresh failure, delayed cache failure and independent endpoint. Stop mid-run and confirm subsequent requests recover. Exercise external mode only against a permitted test resource.
- On a CNI-enabled lab, verify the fixture policy is removed. Confirm the recommendation text matches recorded failures.
- Use two distinct lab installations. Confirm equivalent profiles compare and stale, changed, duplicated or missing data cannot pass. Import the JSON in Fleet.
- Rehearse upgrades and rollback on a standalone backup of an existing lab release.

The original test workflow is manual. The console checks run for pull requests to main and pushes to main. Commerce, fleet, workload and synthetic checks run on relevant path changes. The [console](docs/CONSOLE.md) is a separate chart and CI packages it as a preview artifact. See [the lab guide](docs/LABS.md). The fleet tools live in the source checkout. Keep published 1.0.1 archives immutable.
