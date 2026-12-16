#!/usr/bin/env bash
# Test only: runs deploy/litellm/apply.sh against a LiteLLM in namespace mlops-apps of kind cluster ocp-prod,
# then calls all three clusters through it. Needs test/kind/up.sh first.
set -euo pipefail
cd "$(dirname "$0")/../.."
W=test/.work
k() { kubectl --context kind-ocp-prod "$@"; }
docker image inspect ghcr.io/berriai/litellm:v1.113.5 >/dev/null 2>&1 || docker pull -q ghcr.io/berriai/litellm:v1.113.5
kind load docker-image ghcr.io/berriai/litellm:v1.113.5 --name ocp-prod >/dev/null
k apply -f test/kind/litellm-incluster.yaml >/dev/null

# kind has no OpenShift CA injection: fill the bundle the way OpenShift would (public CAs + test CA).
cat /etc/ssl/cert.pem "$W/ca.crt" > "$W/bundle.pem"
# (create, not apply: the bundle is too big for the last-applied annotation)
k -n mlops-apps delete configmap mlops-mcp-trusted-ca --ignore-not-found >/dev/null
k -n mlops-apps create configmap mlops-mcp-trusted-ca --from-file=ca-bundle.crt="$W/bundle.pem" >/dev/null

printf 'MCP_TOKEN_OCP_PROD=%s\nMCP_TOKEN_OCP_UAT=%s\nMCP_TOKEN_OCP_DEV=%s\n' \
  "$(cat $W/ocp-prod.reader.token)" "$(cat $W/ocp-uat.reader.token)" "$(cat $W/ocp-dev.reader.token)" > "$W/tokens.env"
OC="oc --context kind-ocp-prod" SERVERS_FILE="$PWD/test/kind/mcp_servers.incluster.yaml" TOKENS_FILE="$PWD/$W/tokens.env" \
  ./deploy/litellm/apply.sh >/dev/null

pkill -f "port-forward.*14100:4000" 2>/dev/null || true
nohup kubectl --context kind-ocp-prod -n mlops-apps port-forward svc/litellm 14100:4000 > "$W/litellm-incluster.pf.log" 2>&1 &
sleep 3
echo "in-cluster LiteLLM: http://127.0.0.1:14100"
