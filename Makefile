CHART := charts/autonomyguard
VERSION := 1.1.0-rc.1
.PHONY: run test lint package
run:
	python3 -B $(CHART)/app/server.py

test:
	python3 -B -m unittest discover -s tests -v

lint:
	helm template guard $(CHART) -n autonomyguard -f examples/disconnected-72h.yaml >/dev/null
	helm lint --strict $(CHART)
	helm template guard $(CHART) -n ag-lab-demo -f examples/kind.yaml >/dev/null
	helm template guard $(CHART) -n autonomyguard -f examples/staging.yaml >/dev/null
	helm template guard $(CHART) -n ag-lab-shop -f examples/external.yaml >/dev/null
	helm template guard $(CHART) -n ag-lab-demo -f examples/observe.yaml -f examples/relay-demo.yaml -f examples/discovery.yaml >/dev/null
	helm template guard $(CHART) -n autonomyguard -f examples/resources.yaml >/dev/null
	helm template guard $(CHART) -n autonomyguard --set inventory.allNamespaces=true >/dev/null
	helm template guard $(CHART) -n ag-lab-pilot -f examples/pilot.yaml >/dev/null
	helm template guard $(CHART) -n autonomyguard -f examples/guided.yaml >/dev/null
	node --check $(CHART)/app/ui.js
	python3 -B -c 'import ast,pathlib; [ast.parse(p.read_text(),str(p)) for d in ("scripts","tests","$(CHART)/app") for p in pathlib.Path(d).glob("*.py")]'
	bash -n scripts/quickstart.sh

package: lint
	mkdir -p dist/scripts dist/examples
	cp scripts/guard.py scripts/quickstart.sh dist/scripts/
	cp examples/*.yaml dist/examples/
	cp README.md dist/
	helm package $(CHART) --destination dist
	helm repo index dist
	cd dist && shasum -a 256 autonomyguard-$(VERSION).tgz scripts/guard.py scripts/quickstart.sh examples/*.yaml > SHA256SUMS

.PHONY: fleet-test fleet-scale
fleet-test:
	python3 -B -m unittest discover -s tests -p test_fleet.py -v

fleet-scale:
	python3 -B lab/fleet/scale.py --out "$$(mktemp -d)/fleet"

.PHONY: console-check
console-check:
	node --check charts/autonomyguard-console/app/console.js
	helm lint --strict charts/autonomyguard-console
	helm template ag-console charts/autonomyguard-console --set existingSecret=keys --set persistence.enabled=false >/dev/null
