#!/usr/bin/env bash
# Install a fresh, ephemeral preview. Does not run any drills or change existing releases.
set -euo pipefail
if [[ $# -lt 2 || -z "$1" || "$1" = -* ]]; then
  echo 'Usage: bash quickstart.sh CONTEXT APP_NAMESPACE [APP_NAMESPACE ...]' >&2
  exit 2
fi
context="$1"
shift
ns=autonomyguard
port="${AG_LOCAL_PORT:-8080}"
if ! [[ "$port" =~ ^[1-9][0-9]{0,4}$ ]] || ((port>65535)); then
  echo "Use a local port between 1 and 65535" >&2
  exit 2
fi
for app in "$@"; do
  if ! [[ "$app" =~ ^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$ ]]; then
    echo "Expected existing namespace names" >&2
    exit 2
  fi
done
scope="$(IFS=,; echo "$*")"
echo "Context $context · Release guard in $ns · Read-only inventory in $scope"
helm install guard autonomyguard \
  --repo https://raw.githubusercontent.com/mirzayaser3/AutonomyGuard/main/dist \
  --version 1.0.1 --kube-context "$context" \
  --namespace "$ns" --create-namespace --wait --timeout 5m --atomic \
  --set persistence.enabled=false --set "inventory.namespaces={$scope}"
echo "Open http://127.0.0.1:$port/#resources and use the token from this command in a second terminal with the same KUBECONFIG."
printf 'kubectl --context %q -n autonomyguard exec deploy/guard-ag -- cat /data/access-token; echo\n' "$context"
echo "Ctrl+C stops forwarding and leaves the release installed."
exec kubectl --context "$context" -n "$ns" port-forward --address 127.0.0.1 svc/guard-ag "$port:8080"
