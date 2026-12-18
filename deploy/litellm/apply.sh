#!/usr/bin/env bash
# Connects an existing LiteLLM Deployment to the mlops-mcp servers. Safe to run again (idempotent).
#
#   cp deploy/litellm/tokens.env.example deploy/litellm/tokens.env   # fill in the tokens
#   vi deploy/litellm/mcp_servers.yaml                               # cluster URLs
#   oc login <cluster where LiteLLM runs>
#   ./deploy/litellm/apply.sh
#
# What it does in $NAMESPACE (default mlops-apps):
#   - ConfigMap mlops-mcp-servers  <- mcp_servers.yaml, mounted at /etc/litellm-mcp/
#   - Secret    mlops-mcp-tokens   <- tokens.env, added to the container as env vars (MCP_TOKEN_*)
#   - ConfigMap mlops-mcp-trusted-ca (OpenShift injects the trusted CA bundle), SSL_CERT_FILE points to it
#   - restarts the Deployment
# It only adds env vars and volumes to the LiteLLM Deployment; nothing else in it is changed.
# Once, by hand: add the include line to LiteLLM's config.yaml (the script prints it).
set -euo pipefail
cd "$(dirname "$0")"
NAMESPACE=${NAMESPACE:-mlops-apps}
DEPLOYMENT=${DEPLOYMENT:-litellm}
CONTAINER=${CONTAINER:-}                       # empty = the Deployment's first container
SERVERS_FILE=${SERVERS_FILE:-mcp_servers.yaml}
TOKENS_FILE=${TOKENS_FILE:-tokens.env}
OC=${OC:-oc}

[ -f "$TOKENS_FILE" ] || { echo "missing $TOKENS_FILE (copy tokens.env.example)"; exit 1; }
if grep -qE '^[A-Z0-9_]+=$' "$TOKENS_FILE"; then
  echo "empty token(s) in $TOKENS_FILE:"; grep -E '^[A-Z0-9_]+=$' "$TOKENS_FILE" | cut -d= -f1; exit 1
fi
for v in $(grep -o 'os.environ/[A-Z0-9_]*' "$SERVERS_FILE" | cut -d/ -f2 | sort -u); do
  grep -q "^$v=" "$TOKENS_FILE" || { echo "$SERVERS_FILE needs $v, not in $TOKENS_FILE"; exit 1; }
done

o() { $OC -n "$NAMESPACE" "$@"; }
o get deploy "$DEPLOYMENT" >/dev/null
[ -n "$CONTAINER" ] || CONTAINER=$(o get deploy "$DEPLOYMENT" -o jsonpath='{.spec.template.spec.containers[0].name}')

o create configmap mlops-mcp-servers --from-file=mcp_servers.yaml="$SERVERS_FILE" --dry-run=client -o yaml | o apply -f -
# Values are stored as "Bearer <token>": static_headers sends them verbatim, auth_value strips the prefix.
o create secret generic mlops-mcp-tokens \
  --from-env-file=<(sed -E 's/^([A-Z0-9_]+)=(Bearer )?/\1=Bearer /' "$TOKENS_FILE") --dry-run=client -o yaml | o apply -f -
o apply -f trusted-ca.yaml

o set env "deploy/$DEPLOYMENT" -c "$CONTAINER" --from=secret/mlops-mcp-tokens
current=$(o get deploy "$DEPLOYMENT" -o jsonpath="{.spec.template.spec.containers[?(@.name=='$CONTAINER')].env[?(@.name=='SSL_CERT_FILE')].value}")
if [ -z "$current" ] || [ "$current" = /etc/litellm-mcp-ca/ca-bundle.crt ]; then
  o set env "deploy/$DEPLOYMENT" -c "$CONTAINER" SSL_CERT_FILE=/etc/litellm-mcp-ca/ca-bundle.crt
else
  echo "NOTE: SSL_CERT_FILE is already $current; left as is. That bundle must trust the mlops-mcp Routes."
fi
o set volume "deploy/$DEPLOYMENT" -c "$CONTAINER" --add --overwrite --name=mlops-mcp-servers \
  --type=configmap --configmap-name=mlops-mcp-servers --mount-path=/etc/litellm-mcp --read-only=true
o set volume "deploy/$DEPLOYMENT" -c "$CONTAINER" --add --overwrite --name=mlops-mcp-ca \
  --type=configmap --configmap-name=mlops-mcp-trusted-ca --mount-path=/etc/litellm-mcp-ca --read-only=true
o rollout restart "deploy/$DEPLOYMENT"
o rollout status "deploy/$DEPLOYMENT" --timeout=300s

cat <<'MSG'

Done. If not done yet, add these lines to LiteLLM's config.yaml once (then run this script again to restart):

  include:
    - /etc/litellm-mcp/mcp_servers.yaml
  general_settings:
    require_key_mcp_access_defined: true   # merge into your existing general_settings

Check (with a virtual key that has object_permission.mcp_access_groups: [openshift_readonly]):
  curl -s "$LITELLM_URL/mcp-rest/tools/list" -H "Authorization: Bearer $KEY"
MSG
