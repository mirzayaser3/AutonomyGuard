#!/usr/bin/env bash
# Install in the selected lab or development context. No network faults are triggered.
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ $# != 1 || -z "$1" || "$1" = -* ]]; then
  echo 'Usage: ./scripts/quickstart.sh kind-app-cluster' >&2
  exit 2
fi
context="$1"
ns="autonomyguard"
echo "Installing guard into context $context, namespace $ns"
helm install guard ./charts/autonomyguard --kube-context "$context" \
  --namespace "$ns" --create-namespace --wait --timeout 5m
kubectl --context "$context" -n "$ns" rollout status deployment/guard-ag --timeout=90s
echo "Get your token in a second terminal:"
printf 'kubectl --context %q -n autonomyguard exec deploy/guard-ag -- cat /data/access-token; echo\n' "$context"
echo "Open http://127.0.0.1:8080. Ctrl+C stops forwarding and leaves the release installed."
exec kubectl --context "$context" -n "$ns" port-forward svc/guard-ag 8080:8080
