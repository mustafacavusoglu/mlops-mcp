#!/usr/bin/env bash
# Local test bed: 3 kind clusters stand in for 3 OpenShift clusters.
# Deploys the real template (oc process --local) plus dummy workloads, then port-forwards
# each MCP server to localhost:18441-18443 (for test/e2e.py) and exposes it on <cluster>-control-plane:30443 (for LiteLLM) and writes tokens to test/.work/.
# kind has no service-ca and no Route, so the TLS Secret is made here with openssl.
set -euo pipefail
cd "$(dirname "$0")/../.."
CLUSTERS=(ocp-prod ocp-uat ocp-dev)
WORK=test/.work; mkdir -p "$WORK"

if [ ! -f "$WORK/ca.crt" ]; then
  # Python 3.13+ (LiteLLM) needs proper CA/leaf extensions (AKI, SKI, keyUsage), so set them explicitly.
  openssl req -x509 -newkey rsa:2048 -nodes -days 7 -subj "/CN=mlops-mcp-test-ca" \
    -addext "basicConstraints=critical,CA:TRUE" -addext "keyUsage=critical,keyCertSign,cRLSign" -addext "subjectKeyIdentifier=hash" \
    -keyout "$WORK/ca.key" -out "$WORK/ca.crt" 2>/dev/null
  openssl req -newkey rsa:2048 -nodes -subj "/CN=mlops-mcp" -keyout "$WORK/tls.key" -out "$WORK/tls.csr" 2>/dev/null
  cat > "$WORK/leaf.ext" <<'EXT'
basicConstraints=CA:FALSE
keyUsage=critical,digitalSignature,keyEncipherment
extendedKeyUsage=serverAuth
subjectKeyIdentifier=hash
authorityKeyIdentifier=keyid
subjectAltName=DNS:localhost,DNS:mlops-mcp.mlops-mcp.svc,DNS:ocp-prod-control-plane,DNS:ocp-uat-control-plane,DNS:ocp-dev-control-plane,IP:127.0.0.1
EXT
  openssl x509 -req -in "$WORK/tls.csr" -CA "$WORK/ca.crt" -CAkey "$WORK/ca.key" -CAcreateserial -days 7 \
    -extfile "$WORK/leaf.ext" -out "$WORK/tls.crt" 2>/dev/null
fi

port=18441
for c in "${CLUSTERS[@]}"; do
  k="kubectl --context kind-$c"
  kind get clusters | grep -qx "$c" || kind create cluster --name "$c" --wait 120s
  $k apply -f test/kind/custom-crd.yaml >/dev/null
  $k wait --for=condition=Established crd/modeldeployments.mlops.example.com >/dev/null
  $k apply -f test/kind/seed.yaml >/dev/null
  $k create namespace mlops-mcp --dry-run=client -o yaml | $k apply -f - >/dev/null
  $k -n mlops-mcp create secret tls mlops-mcp-tls --cert="$WORK/tls.crt" --key="$WORK/tls.key" \
    --dry-run=client -o yaml | $k apply -f - >/dev/null
  toolsets='"core"'
  if [ "$c" = ocp-prod ]; then
    # ocp-prod also gets the metrics toolset, against a Thanos stand-in (test/kind/monitoring.yaml).
    # Its TLS cert is signed by the kind cluster CA, which the MCP pod trusts like OpenShift's service CA.
    toolsets='"core", "observability/metrics"'
    if [ ! -f "$WORK/thanos.crt" ]; then
      docker exec ocp-prod-control-plane cat /etc/kubernetes/pki/ca.crt > "$WORK/kind-prod-ca.crt"
      docker exec ocp-prod-control-plane cat /etc/kubernetes/pki/ca.key > "$WORK/kind-prod-ca.key"
      openssl req -newkey rsa:2048 -nodes -subj "/CN=thanos-querier" -keyout "$WORK/thanos.key" -out "$WORK/thanos.csr" 2>/dev/null
      sed 's/^subjectAltName=.*/subjectAltName=DNS:thanos-querier.openshift-monitoring.svc/' "$WORK/leaf.ext" > "$WORK/thanos.ext"
      openssl x509 -req -in "$WORK/thanos.csr" -CA "$WORK/kind-prod-ca.crt" -CAkey "$WORK/kind-prod-ca.key" -CAcreateserial \
        -days 7 -extfile "$WORK/thanos.ext" -out "$WORK/thanos.crt" 2>/dev/null
    fi
    $k create namespace openshift-monitoring --dry-run=client -o yaml | $k apply -f - >/dev/null
    $k -n openshift-monitoring create secret tls thanos-querier-tls --cert="$WORK/thanos.crt" --key="$WORK/thanos.key" \
      --dry-run=client -o yaml | $k apply -f - >/dev/null
    $k apply -f test/kind/monitoring.yaml >/dev/null
    $k apply -f deploy/extra/read-metrics.yaml >/dev/null
    # A second reader-like identity without metrics access, to prove Thanos checks the caller's token.
    $k -n mlops-mcp create serviceaccount test-no-metrics --dry-run=client -o yaml | $k apply -f - >/dev/null
    $k create clusterrolebinding mlops-mcp-test-no-metrics --clusterrole=mlops-mcp-mlops-mcp-reader \
      --serviceaccount=mlops-mcp:test-no-metrics --dry-run=client -o yaml | $k apply -f - >/dev/null
  fi
  oc process --local -f deploy/mlops-mcp.template.yaml -p CLUSTER_NAME="$c" -p TOOLSETS="$toolsets" -o yaml | $k apply -f - >/dev/null
  $k apply -f deploy/extra/read-custom-resources.example.yaml >/dev/null   # extra read for the custom CRD
  # Test only: LiteLLM (docker, on the "kind" network) stands in for the router and reaches the pod
  # through a NodePort. The extra NetworkPolicy lets node IPs in but still not pod IPs (10.244.0.0/16).
  $k apply -f test/kind/nodeport.yaml >/dev/null
  # Test only: a cluster-admin token, to prove the server stays read-only even with full rights.
  $k -n mlops-mcp create serviceaccount test-admin --dry-run=client -o yaml | $k apply -f - >/dev/null
  $k create clusterrolebinding mlops-mcp-test-admin --clusterrole=cluster-admin \
    --serviceaccount=mlops-mcp:test-admin --dry-run=client -o yaml | $k apply -f - >/dev/null
  $k -n mlops-mcp rollout restart deploy/mlops-mcp >/dev/null
  $k -n mlops-mcp rollout status deploy/mlops-mcp --timeout=180s >/dev/null
  $k -n mlops-mcp create token mlops-mcp-reader --duration=24h > "$WORK/$c.reader.token"
  $k -n mlops-mcp create token test-admin --duration=24h > "$WORK/$c.admin.token"
  [ "$c" != ocp-prod ] || $k -n mlops-mcp create token test-no-metrics --duration=24h > "$WORK/$c.nometrics.token"
  pkill -f "port-forward.*$port:8443" 2>/dev/null || true
  nohup $k -n mlops-mcp port-forward svc/mlops-mcp "$port:8443" > "$WORK/$c.pf.log" 2>&1 &
  echo "$c -> https://localhost:$port/mcp"
  port=$((port+1))
done
sleep 2
