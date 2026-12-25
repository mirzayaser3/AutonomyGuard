"""Generate disposable lab objects. Never print the generated secrets."""
import json
import secrets

NS = "ag-lab-shop"
IMAGE = "ag-shop:local"
STORE = "http://storefront." + NS + ".svc.cluster.local:8080"
# Dependency, uncached witness path, affected operation, unrelated operation, expect failure.
CASES = {
    "keycloak": ("/session", "/session", "/products", True),
    "redis": ("/stock", "/products", "/orders", False),
    "postgres": ("/orders", "/orders", "/products", True),
    "payments": ("/payment", "/payment", "/orders", True),
    "shipping": ("/delivery", "/delivery", "/payment", True),
}
SIGNALS = {
    "/session": ("Client credentials", "token-issued"),
    "/orders": ("Order history", "Notebook-42"),
    "/products": ("Browse products", "Notebook-42"),
    "/payment": ("Payment quote", "test-quote"),
    "/delivery": ("Delivery estimate", "two-days"),
    "/health": ("Storefront health", "healthy"),
}


def values():
    profiles = []
    for name, (path, affected, independent, _) in CASES.items():
        profiles.append(dict(
            id="shop-" + name, name="Shop - " + name, dependency=name,
            mode="staging", duration=12, interval=2, target=10, timeout=5, grace=240,
            witness=dict(name="Direct dependency signal", url=STORE + path,
                         status=200, failureStatus=503),
            checks=[dict(name=SIGNALS[p][0], contains=SIGNALS[p][1], url=STORE + p)
                    for p in (affected, independent, "/health")]))
    return dict(persistence={"enabled": False}, profiles=profiles,
                inventory=dict(namespace=NS, httpPaths=["/health"]))


def objects():
    passwords = {k: secrets.token_hex(24) for k in ("DB_PASSWORD", "CACHE_PASSWORD", "CLIENT_SECRET")}
    realm = dict(realm="shop", enabled=True, sslRequired="none", clients=[dict(
        clientId="shop", enabled=True, protocol="openid-connect", publicClient=False,
        secret=passwords["CLIENT_SECRET"], serviceAccountsEnabled=True,
        standardFlowEnabled=False, directAccessGrantsEnabled=False)])
    yield dict(apiVersion="v1", kind="Secret", metadata=dict(name="lab"),
               stringData={**passwords, "shop-realm.json": json.dumps(realm)})
    yield dict(apiVersion="v1", kind="ConfigMap", metadata=dict(name="seed"),
               data={"shop.sql": "CREATE TABLE orders (id integer PRIMARY KEY, item text); INSERT INTO orders VALUES (42,'Notebook-42');"})

    def env(key, src):
        return dict(name=key, valueFrom=dict(secretKeyRef=dict(name="lab", key=src)))

    def service(name, target, port, group="component"):
        return dict(apiVersion="v1", kind="Service",
                    metadata=dict(name=name, labels={"lab-group": group}),
                    spec=dict(selector={"app": target}, ports=[dict(
                        name="http" if port == 8080 else "tcp", port=port, targetPort=port)]))

    def workload(name, image, port=8080, args=None, variables=None, mounts=None,
                 volumes=None, probe="/health", memory="160Mi"):
        labels = {"app": name}
        yield service(name, name, port)
        container = dict(name=name, image=image, imagePullPolicy="IfNotPresent",
                         ports=[dict(containerPort=port)], env=variables or [],
                         volumeMounts=mounts or [], resources=dict(
                             requests=dict(cpu="20m", memory="48Mi"), limits=dict(memory=memory)))
        if args:
            container["args"] = args
        if image == IMAGE:
            container.update(imagePullPolicy="Never", securityContext=dict(
                readOnlyRootFilesystem=True, allowPrivilegeEscalation=False,
                runAsNonRoot=True, capabilities={"drop": ["ALL"]}))
            container["env"].append(dict(name="ROLE", value=name))
        check = {"httpGet": dict(path=probe, port=port)} if probe else {"tcpSocket": dict(port=port)}
        container["readinessProbe"] = dict(**check, periodSeconds=3, timeoutSeconds=2)
        pod = dict(automountServiceAccountToken=False, terminationGracePeriodSeconds=5,
                   containers=[container], volumes=volumes or [])
        yield dict(apiVersion="apps/v1", kind="Deployment", metadata=dict(name=name, labels=labels),
                   spec=dict(replicas=1, strategy={"type": "Recreate"}, selector=dict(matchLabels=labels),
                             template=dict(metadata=dict(labels=labels), spec=pod)))

    yield from workload("postgres", "postgres:16-alpine", 5432, probe=None, memory="384Mi",
        variables=[dict(name="POSTGRES_USER", value="shop"), env("POSTGRES_PASSWORD","DB_PASSWORD")],
        mounts=[dict(name="seed", mountPath="/docker-entrypoint-initdb.d", readOnly=True)],
        volumes=[dict(name="seed", configMap=dict(name="seed"))])
    yield from workload("redis", "redis:7.4-alpine", 6379, probe=None,
        args=["redis-server", "--requirepass", "$(CACHE_PASSWORD)"],
        variables=[env("CACHE_PASSWORD","CACHE_PASSWORD")])
    yield from workload("keycloak", "quay.io/keycloak/keycloak:26.8.4", memory="1200Mi",
        args=["start-dev", "--import-realm"], probe="/realms/shop",
        mounts=[dict(name="realm", mountPath="/opt/keycloak/data/import", readOnly=True)],
        volumes=[dict(name="realm", secret=dict(secretName="lab",
            items=[dict(key="shop-realm.json", path="shop-realm.json")]))])
    for name, key in [("storefront", None), ("orders", "DB_PASSWORD"), ("catalogue", "CACHE_PASSWORD"),
                      ("identity", "CLIENT_SECRET"), ("payments", None), ("shipping", None)]:
        yield from workload(name, IMAGE, variables=[env(key, key)] if key else [])
    # These are routing aliases, not separate businesses or independent pods.
    for i in range(200):
        yield service(f"test-route-{i:03d}", "storefront", 8080, "scale")
