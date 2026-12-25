# Reproduce the fleet and shop tests

Use a source checkout, Python 3.11+, Docker, Helm 3, kubectl and Kind. Start each live experiment on a development worker with enough Docker capacity. The scripts use unique Kind cluster names and temporary kubeconfigs. They accept no external context, namespace or dependency argument. They delete only their generated clusters on normal completion, errors and handled interrupts. If the machine or process is forcibly terminated, inspect the printed names with `kind get clusters` and clean up just those lab clusters. Images and build caches may remain.

## Shop continuity

```bash
python3 -B lab/commerce/run.py --create-disposable-kind
```

The runner creates a three-tier shop with a storefront, catalogue, order history, identity adapter, payment quote and delivery estimate services. The adapters use a real Keycloak development realm, Redis and PostgreSQL. All data is synthetic. The quote and delivery endpoints are local test doubles. No card network, customer login or external shipping request is involved. PostgreSQL seeds its sample order on startup. This check covers query availability after recovery, not data durability.

The runner adds 200 Service aliases pointing to the same storefront to exercise paginated discovery. It installs the unchanged chart, waits for service routing and checks Helm health. It then scales a single lab dependency down and back up under a workload identity check. The application confirms the outage through an uncached read. Each drill has a ten-second target, a twelve-second observation period and two-second sampling. It requires the unrelated operation and storefront to keep working and all operations to recover. When checking Redis, product browsing falls back to the order database. The test stops if the expected behavior differs or evidence is incomplete.

| Dependency | Operation observed | Expected outcome while offline |
|---|---|---|
| Keycloak | Service account requests a new access token | Token request unavailable |
| Redis | Browse a product | Product available from PostgreSQL |
| PostgreSQL | Read a seeded order | Order unavailable |
| Payments test service | Retrieve a quote | Quote unavailable |
| Shipping test service | Get a delivery estimate | Estimate unavailable |

A successful job means the tool measured the expected behavior, including the four expected application failures. Read the generated `ag-shop-*.json` summary. The worker does not export raw tokens, Kubernetes secrets or full evidence keys. Only the lab scripts change dependency availability. Never use development credentials, ephemeral databases or these outage mechanics in shared environments.

## Two-cluster onboarding

```bash
python3 -B lab/fleet/verify.py --create-disposable-kind
```

The runner creates two Kind clusters and two distinct key sets, then runs the plan and installation flow from the [fleet guide](FLEET.md). Each cluster has a separate PVC and 201 test routes pointing to that cluster's agent. The runner scans both clusters, observes one approved HTTP route per cluster for 30 seconds, replaces one pod and compares stored evidence across both installations. It approves a generated plan automatically only inside its own disposable environments.

## Separate HTTP workloads

```bash
python3 -B lab/fleet/workloads.py --create-disposable-kind
```

This larger check creates a fresh control plane and two workers, deploys 200 independent one-replica HTTP Deployments with matching Services, and reads each unique response from inside the cluster. It also checks native Service readiness and uses AutonomyGuard to observe two batches of 100 Services. All pods run the same lightweight test implementation. This is a workload-count test. It does not reproduce 200 distinct business applications or sustained customer traffic.

## Synthetic scale check without a cluster

```bash
python3 -B lab/fleet/scale.py --clusters 300 --services 500 --workers 8 --out synthetic-trial
```

The generator replaces calls to kubectl with paginated fixtures. It checks the scanner, scheduler and result counts, and generates a searchable offline report in `synthetic-trial/synthetic/index.html`. Fifteen failing clusters and fifteen unknown clusters are intentional for the default 300-site fixture. The simulation exits successfully only if those classifications match. Runtime and memory measurements apply to the local generator and scanner. They exclude live API traffic, authentication overhead and port forwarding.

The optional dashboard test needs the Python Playwright package and a local Chrome or Chromium install. Other fleet commands use the standard library only.

```bash
python3 -B lab/fleet/dashboard.py synthetic-trial/synthetic/index.html
```
