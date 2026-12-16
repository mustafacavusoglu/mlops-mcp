#!/usr/bin/env bash
# Starts the test LiteLLM with the reader tokens that test/kind/up.sh wrote.
# For the LLM end-to-end check: TEST_MODEL=deepseek/deepseek-flash TEST_MODEL_API_KEY=... ./up.sh
set -euo pipefail
cd "$(dirname "$0")"
W=../.work
cat /etc/ssl/cert.pem "$W/ca.crt" > "$W/bundle.pem"
export MCP_TOKEN_OCP_PROD=$(cat $W/ocp-prod.reader.token) MCP_TOKEN_OCP_UAT=$(cat $W/ocp-uat.reader.token) MCP_TOKEN_OCP_DEV=$(cat $W/ocp-dev.reader.token)
docker compose up -d
until curl -sf http://127.0.0.1:14000/health/liveliness >/dev/null; do sleep 3; done
echo "LiteLLM ready on http://127.0.0.1:14000"
