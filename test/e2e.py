#!/usr/bin/env python3
"""End-to-end checks for mlops-mcp on the local kind test bed (stdlib only).

Run after test/kind/up.sh and test/litellm/up.sh:
    python3 test/e2e.py            # MCP + RBAC + NetworkPolicy + LiteLLM checks
    python3 test/e2e.py --llm      # also asks a real model through LiteLLM (needs TEST_MODEL + TEST_MODEL_API_KEY, see test/litellm/up.sh)
Exit code is the number of failed checks.
"""
import json
import ssl
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

WORK = Path(__file__).parent / ".work"
CLUSTERS = {"ocp-prod": 18441, "ocp-uat": 18442, "ocp-dev": 18443}
LITELLM = "http://127.0.0.1:14000"
MASTER = "sk-test-master-only-for-local"
METRIC_TOOLS = {  # observability/metrics in read-only mode; only ocp-prod enables it in the test bed
    "list_metrics", "execute_instant_query", "execute_range_query", "get_label_names", "get_label_values",
}  # get_series is hidden by default (DISABLED_TOOLS): the PromQL guardrails do not cover it
METRICS_CLUSTER = "ocp-prod"
READ_TOOLS = {
    "api_resources_list", "events_list", "namespaces_list", "projects_list", "nodes_top", "pods_list",
    "pods_list_in_namespace", "pods_get", "pods_log", "pods_top", "resources_list", "resources_get",
}
WRITE_CALLS = [
    ("resources_create_or_update", {"resource": "apiVersion: v1\nkind: ConfigMap\nmetadata: {name: pwned, namespace: default}"}),
    ("resources_delete", {"apiVersion": "apps/v1", "kind": "Deployment", "namespace": "team-risk-models", "name": "credit-score-v3"}),
    ("resources_scale", {"apiVersion": "apps/v1", "kind": "Deployment", "namespace": "team-risk-models", "name": "credit-score-v3", "scale": 0}),
    ("pods_exec", {"namespace": "team-risk-models", "name": "x", "command": ["id"]}),
    ("pods_run", {"namespace": "default", "image": "busybox"}),
    ("pods_delete", {"namespace": "team-risk-models", "name": "x"}),
    ("helm_install", {"chart": "x"}),
    ("nodes_log", {"name": "ocp-prod-control-plane"}),
    ("create_silence", {"matchers": [{"name": "alertname", "value": "x"}], "startsAt": "NOW", "endsAt": "NOW+1h", "comment": "x"}),
    ("update_silence", {"id": "x"}),
    ("delete_silence", {"id": "x"}),
]
SECRET_VALUE = "dummy-s3cr3t-DO-NOT-LEAK"
CTX = ssl.create_default_context(cafile=str(WORK / "ca.crt"))
failed = 0


def check(name, ok, detail=""):
    global failed
    failed += not ok
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"  -> {str(detail)[:300]}"))


def http(url, body=None, headers=None, method=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={"Content-Type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(req, context=CTX if url.startswith("https") else None, timeout=60) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


def mcp(port, method, params=None, token=None, host=None):
    headers = {"Accept": "application/json, text/event-stream"}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    if host:
        headers["Host"] = host
    status, text = http(f"https://localhost:{port}/mcp", {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}, headers)
    # Streamable HTTP answers as SSE; notifications may come before the response (the event with an id).
    events = [json.loads(l[6:]) for l in text.splitlines() if l.startswith("data: ")]
    return status, next((e for e in events if "id" in e), text)


def call(port, token, tool, args):
    _, r = mcp(port, "tools/call", {"name": tool, "arguments": args}, token)
    if "error" in r:
        return True, json.dumps(r["error"])
    res = r["result"]
    return res.get("isError", False), "".join(c.get("text", "") for c in res.get("content", []))


def kubectl(cluster, *args):
    return subprocess.run(["kubectl", "--context", f"kind-{cluster}", *args], capture_output=True, text=True)


def test_cluster(c, port):
    reader = (WORK / f"{c}.reader.token").read_text().strip()
    admin = (WORK / f"{c}.admin.token").read_text().strip()
    print(f"\n== {c} (direct) ==")

    status, _ = http(f"https://localhost:{port}/healthz")
    check("healthz answers 200", status == 200, status)
    status, _ = mcp(port, "tools/list")
    check("no token -> 401", status == 401, status)
    status, _ = mcp(port, "tools/list", token="")
    check("empty bearer -> 401", status == 401, status)
    status, _ = http(f"https://localhost:{port}/metrics")
    check("/metrics not served on the MCP port", status in (401, 404), status)
    status, _ = http(f"https://localhost:{port}/stats")
    check("/stats not served on the MCP port", status in (401, 404), status)

    for who, tok in (("reader", reader), ("cluster-admin", admin)):
        _, r = mcp(port, "tools/list", token=tok)
        tools = {t["name"]: t for t in r["result"]["tools"]}
        allowed = READ_TOOLS | (METRIC_TOOLS if c == METRICS_CLUSTER else set())
        check(f"{who}: only read tools are registered", set(tools) <= allowed, set(tools) - allowed)
        if c == METRICS_CLUSTER:
            check(f"{who}: metrics toolset is on (read tools only)", METRIC_TOOLS <= set(tools), METRIC_TOOLS - set(tools))
        else:
            check(f"{who}: metrics toolset is off by default", not (METRIC_TOOLS & set(tools)), METRIC_TOOLS & set(tools))
        check(f"{who}: every tool has readOnlyHint", all(t["annotations"].get("readOnlyHint") for t in tools.values()))
        for tool, args in WRITE_CALLS:
            err, text = call(port, tok, tool, args)
            check(f"{who}: {tool} cannot be called", err, text)
        for kind_args in ({"apiVersion": "v1", "kind": "Secret", "namespace": "team-risk-models", "name": "model-registry-credentials"},):
            err, text = call(port, tok, "resources_get", kind_args)
            check(f"{who}: resources_get Secret is refused", err and SECRET_VALUE not in text, text)
            err, text = call(port, tok, "resources_list", {"apiVersion": "v1", "kind": "Secret"})
            check(f"{who}: resources_list Secret is refused", err and "model-registry-credentials" not in text, text)
        err, text = call(port, tok, "resources_get", {"apiVersion": "v1", "kind": "ConfigMap", "namespace": "team-risk-models", "name": "credit-score-v3-config"})
        check(f"{who}: resources_get ConfigMap is refused", err and "FEATURE_STORE_URL" not in text, text)
        _, r = mcp(port, "tools/call", {"name": "api_resources_list", "arguments": {}}, tok)
        check(f"{who}: Secret hidden from api_resources_list", "Secret" not in json.dumps(r).replace("SecretList", ""), "")

    err, text = call(port, reader, "pods_list_in_namespace", {"namespace": "team-risk-models"})
    check("reader: lists dummy pods", not err and "credit-score-v3" in text, text)
    pod = kubectl(c, "-n", "team-risk-models", "get", "pod", "-l", "app=credit-score-v3", "-o", "jsonpath={.items[0].metadata.name}").stdout
    err, text = call(port, reader, "pods_log", {"namespace": "team-risk-models", "name": pod})
    check("reader: reads pod logs", not err and "prediction served" in text, text)
    err, text = call(port, reader, "pods_get", {"namespace": "team-risk-models", "name": pod})
    check("reader: pods_get shows secretKeyRef, not the value", not err and SECRET_VALUE not in text, text)
    err, text = call(port, reader, "resources_list", {"apiVersion": "mlops.example.com/v1", "kind": "ModelDeployment"})
    check("reader: reads a custom resource granted by deploy/extra", not err and "credit-score-v3" in text, text)
    err, text = call(port, reader, "events_list", {"namespace": "team-fraud-models"})
    check("reader: lists events", not err and "fraud-detector" in text, text)
    err, text = call(port, reader, "resources_list", {"apiVersion": "v1", "kind": "Node"})
    check("reader: lists nodes", not err and "control-plane" in text, text)
    err, text = call(port, "not-a-real-token", "pods_list", {})
    check("garbage token is rejected by the API server", err and "credit-score" not in text, text)
    status, _ = mcp(port, "tools/list", token=reader, host="evil.example.com")
    check("foreign Host header on loopback -> 403 (DNS rebinding guard)", status == 403, status)

    if c == METRICS_CLUSTER:
        metrics_checks(c, port, reader, admin)

    print(f"== {c} (RBAC of the reader identity) ==")
    sa = "system:serviceaccount:mlops-mcp:mlops-mcp-reader"
    for verb, res, want in [
        ("list", "pods", "yes"), ("get", "pods/log", "yes"), ("list", "nodes", "yes"),
        ("list", "deployments", "yes"), ("list", "modeldeployments.mlops.example.com", "yes"), ("delete", "modeldeployments.mlops.example.com", "no"), ("list", "cronjobs.batch", "yes"),
        ("get", "secrets", "no"), ("list", "secrets", "no"), ("get", "configmaps", "no"), ("list", "configmaps", "no"),
        ("get", "routes.route.openshift.io", "no"), ("get", "buildconfigs.build.openshift.io", "no"), ("create", "pods/exec", "no"), ("get", "pods/exec", "no"),
        ("create", "pods/portforward", "no"), ("get", "nodes/proxy", "no"), ("create", "pods", "no"),
        ("delete", "deployments", "no"), ("patch", "deployments", "no"), ("update", "deployments/scale", "no"),
        ("create", "serviceaccounts/token", "no"), ("impersonate", "users", "no"), ("create", "rolebindings", "no"),
    ]:
        # "pods/exec" as a positional arg means "the pod named exec"; subresources need --subresource.
        base, _, sub = res.partition("/")
        got = kubectl(c, "auth", "can-i", verb, base, *(["--subresource", sub] if sub else []), "--as", sa, "-A").stdout.strip()
        check(f"reader can-i {verb} {res} = {want}", got == want, got)
    got = kubectl(c, "auth", "can-i", "--list", "--as", "system:serviceaccount:mlops-mcp:mlops-mcp").stdout
    check("pod ServiceAccount has no resource rights", "secrets" not in got and "pods " not in got, got)

    print(f"== {c} (NetworkPolicy) ==")
    r = kubectl(c, "-n", "team-risk-models", "run", "np-probe", "--rm", "-i", "--restart=Never", "--image=busybox:1.37",
                "--", "sh", "-c", "wget -q -T 5 --no-check-certificate -O- https://mlops-mcp.mlops-mcp.svc:8443/healthz && echo OPEN || echo BLOCKED")
    check("pod in another namespace cannot reach the MCP port", "BLOCKED" in r.stdout and "OPEN" not in r.stdout, r.stdout + r.stderr)


def metrics_checks(c, port, reader, admin):
    print(f"== {c} (metrics through a Thanos stand-in behind kube-rbac-proxy) ==")
    q = {"query": 'gpu_utilization_percent{model="credit-score-v3"}'}
    err, text = call(port, reader, "execute_instant_query", q)
    check("reader: instant PromQL query returns dummy GPU metric", not err and '"gpu_utilization_percent"' in text, text)
    err, text = call(port, reader, "execute_range_query", {"query": 'rate(model_inference_requests_total{namespace="team-risk-models"}[1m])',
                                                           "start": "NOW-5m", "end": "NOW", "step": "15s"})
    check("reader: range query returns a summary", not err and "credit-score-v3" in text, text)
    err, text = call(port, reader, "list_metrics", {"name_regex": "model.*"})
    check("reader: list_metrics", not err and "model_inference_requests_total" in text, text)
    nometrics = (WORK / f"{c}.nometrics.token").read_text().strip()
    err, text = call(port, nometrics, "execute_instant_query", q)
    check("token without cluster-monitoring-view is refused by Thanos (403)", err and "403" in text and '"value"' not in text, text)
    err, text = call(port, "not-a-real-token", "execute_instant_query", q)
    check("garbage token gets no metrics", err and '"value"' not in text, text)
    # A blanket regex like {model=~".*"} is allowed while the label has few values (max_label_cardinality, 500).
    for bad in ('{__name__=~".+"}', "gpu_utilization_percent"):
        err, text = call(port, reader, "execute_instant_query", {"query": bad})
        check(f"guardrail refuses {bad}", err and '"value"' not in text, text)
    err, text = call(port, admin, "get_series", {"matches": ['{__name__=~".+"}'], "start": "NOW-3650d", "end": "NOW"})
    check("get_series (not covered by guardrails) is hidden", err and "unknown tool" in text, text)
    err, text = call(port, admin, "get_alerts", {})
    check("get_alerts disabled without ALERTMANAGER_URL", err and "unknown tool" in text, text)


def litellm_checks():
    print("\n== LiteLLM gateway ==")
    auth = {"Authorization": f"Bearer {MASTER}"}

    def key(alias, perm):
        http(f"{LITELLM}/key/delete", {"key_aliases": [alias]}, auth)
        _, body = http(f"{LITELLM}/key/generate", {"key_alias": alias, "models": ["test-model"], "object_permission": perm}, auth)
        return json.loads(body)["key"]

    all_key = key("e2e-all-clusters", {"mcp_access_groups": ["openshift_readonly"]})
    prod_key = key("e2e-prod-only", {"mcp_servers": ["ocp_prod"]})
    none_key = key("e2e-no-mcp", {})

    _, body = http(f"{LITELLM}/mcp-rest/tools/list", headers={"Authorization": f"Bearer {all_key}"})
    tools = json.loads(body)["tools"]
    servers = {t["mcp_info"]["server_name"] for t in tools}
    check("all-clusters key sees 3 servers", servers == {"ocp_prod", "ocp_uat", "ocp_dev"}, servers)
    check("only read tools behind LiteLLM", {t["name"].split("-")[-1] for t in tools} <= READ_TOOLS | METRIC_TOOLS)

    def lcall(k, server, tool, args):
        return http(f"{LITELLM}/mcp-rest/tools/call", {"server_id": server, "name": tool, "arguments": args}, {"Authorization": f"Bearer {k}"})

    for server in ("ocp_prod", "ocp_uat", "ocp_dev"):
        s, body = lcall(all_key, server, "pods_list_in_namespace", {"namespace": "team-fraud-models"})
        check(f"{server}: pod list through LiteLLM", s == 200 and "fraud-detector-v1" in body, body)
    s, body = lcall(all_key, "ocp_prod", "resources_get", {"apiVersion": "v1", "kind": "Secret", "namespace": "team-risk-models", "name": "model-registry-credentials"})
    check("Secret refused through LiteLLM", SECRET_VALUE not in body and "not allowed" in body, body)
    s, body = lcall(all_key, "ocp_prod", "resources_delete", {"apiVersion": "apps/v1", "kind": "Deployment", "namespace": "team-risk-models", "name": "credit-score-v3"})
    check("write tool refused through LiteLLM", s >= 400 or '"isError":true' in body.replace(" ", ""), body)
    s, body = lcall(prod_key, "ocp_prod", "namespaces_list", {})
    check("prod-only key: ocp_prod allowed", s == 200 and "team-risk-models" in body, body)
    s, body = lcall(prod_key, "ocp_dev", "namespaces_list", {})
    check("prod-only key: ocp_dev refused", s in (401, 403, 404) and "team-risk-models" not in body, f"{s} {body}")
    s, body = lcall(none_key, "ocp_prod", "namespaces_list", {})
    check("key without MCP grant refused", s in (401, 403, 404) and "team-risk-models" not in body, f"{s} {body}")
    override_checks(LITELLM, "docker LiteLLM")
    return all_key


def override_checks(base, label):
    """Fable finding M1: a client header x-mcp-<server>-authorization used to replace LiteLLM's reader token.
    static_headers now pin it; whatever the client sends, the cluster sees the reader identity."""
    admin = (WORK / "ocp-prod.admin.token").read_text().strip()
    auth = {"Authorization": f"Bearer {MASTER}"}
    http(f"{base}/key/delete", {"key_aliases": ["e2e-override"]}, auth)
    _, body = http(f"{base}/key/generate", {"key_alias": "e2e-override", "object_permission": {"mcp_access_groups": ["openshift_readonly"]}}, auth)
    key = json.loads(body)["key"]
    crb = {"server_id": "ocp_prod", "name": "resources_list", "arguments": {"apiVersion": "rbac.authorization.k8s.io/v1", "kind": "ClusterRoleBinding"}}
    for hdr in ("x-mcp-ocp_prod-authorization", "x-mcp-openshift_readonly-authorization", "x-mcp-authorization",
                "x-mcp-auth", "x-mcp-ocp_prod-kubernetes-authorization"):
        s, out = http(f"{base}/mcp-rest/tools/call", crb, {"Authorization": f"Bearer {key}", hdr: f"Bearer {admin}"})
        check(f"{label}: {hdr} with an admin token does not replace the reader identity",
              "cluster-admin" not in out and "forbidden" in out and "mlops-mcp-reader" in out, out[:300])


def incluster_checks():
    """LiteLLM inside kind cluster ocp-prod, namespace mlops-apps, wired by deploy/litellm/apply.sh
    (test/kind/litellm-incluster.sh). Talks MCP on /mcp the way Copilot does (x-litellm-api-key)."""
    base = "http://127.0.0.1:14100"
    try:
        urllib.request.urlopen(base + "/health/liveliness", timeout=5)
    except OSError:
        print("\n(skip in-cluster LiteLLM: run test/kind/litellm-incluster.sh)")
        return
    print("\n== in-cluster LiteLLM (mlops-apps, deploy/litellm/apply.sh) + MCP endpoint ==")
    auth = {"Authorization": f"Bearer {MASTER}"}
    http(f"{base}/key/delete", {"key_aliases": ["e2e-copilot"]}, auth)
    _, body = http(f"{base}/key/generate", {"key_alias": "e2e-copilot", "object_permission": {"mcp_access_groups": ["openshift_readonly"]}}, auth)
    key = json.loads(body)["key"]
    h = {"Accept": "application/json, text/event-stream", "x-litellm-api-key": f"Bearer {key}"}
    req = urllib.request.Request(f"{base}/mcp", data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "e2e", "version": "1"}}}).encode(),
        headers={"Content-Type": "application/json", **h})
    with urllib.request.urlopen(req, timeout=60) as r:
        sid = r.headers.get("mcp-session-id")
    h["mcp-session-id"] = sid
    http(f"{base}/mcp", {"jsonrpc": "2.0", "method": "notifications/initialized"}, h)

    def rpc(method, params):
        _, text = http(f"{base}/mcp", {"jsonrpc": "2.0", "id": 2, "method": method, "params": params}, h)
        events = [json.loads(l[6:]) for l in text.splitlines() if l.startswith("data: ")]
        return next((e for e in events if "id" in e), {"raw": text})

    tools = [t["name"] for t in rpc("tools/list", {})["result"]["tools"]]
    n = 3 * len(READ_TOOLS) + len(METRIC_TOOLS)
    check(f"MCP endpoint lists {n} prefixed read tools (3 clusters, metrics on ocp_prod)", len(tools) == n and all(t.split("-", 1)[1] in READ_TOOLS | METRIC_TOOLS for t in tools), tools)
    r = rpc("tools/call", {"name": "ocp_prod-execute_instant_query", "arguments": {"query": 'gpu_utilization_percent{model="credit-score-v3"}'}})
    check("PromQL through in-cluster LiteLLM", '"gpu_utilization_percent' in json.dumps(r) or "gpu_utilization_percent" in json.dumps(r), r)
    for c in ("ocp_prod", "ocp_uat", "ocp_dev"):
        r = rpc("tools/call", {"name": f"{c}-pods_list_in_namespace", "arguments": {"namespace": "team-fraud-models"}})
        check(f"{c}: call through in-cluster LiteLLM", "fraud-detector-v1" in json.dumps(r), r)
    r = rpc("tools/call", {"name": "ocp_prod-resources_get", "arguments": {"apiVersion": "v1", "kind": "Secret", "namespace": "team-risk-models", "name": "model-registry-credentials"}})
    check("Secret refused through MCP endpoint", SECRET_VALUE not in json.dumps(r), r)
    override_checks(base, "in-cluster LiteLLM")
    h2 = {k: v for k, v in h.items() if k != "x-litellm-api-key"}
    s, _ = http(f"{base}/mcp", {"jsonrpc": "2.0", "id": 3, "method": "tools/list"}, h2)
    check("MCP endpoint without LiteLLM key refused", s in (401, 403), s)


def llm_check(k):
    """A small agent loop, the way a real client uses the gateway: tools come from LiteLLM,
    the model picks them through /v1/chat/completions, and every call goes back through LiteLLM."""
    print("\n== LLM end-to-end through LiteLLM ==")
    auth = {"Authorization": f"Bearer {k}"}
    _, body = http(f"{LITELLM}/mcp-rest/tools/list?server_id=ocp_prod", headers=auth)
    tools = json.loads(body)["tools"]
    fns = [{"type": "function", "function": {"name": t["name"], "description": t["description"][:1000], "parameters": t["inputSchema"]}} for t in tools]
    msgs = [{"role": "user", "content": "On cluster ocp_prod, which pod in namespace team-fraud-models is failing and why? "
             "Read its logs, then answer in two sentences."}]
    for _ in range(6):
        s, body = http(f"{LITELLM}/v1/chat/completions", {"model": "test-model", "messages": msgs, "tools": fns}, auth)
        if s != 200:
            return check("model call", False, body)
        msg = json.loads(body)["choices"][0]["message"]
        msgs.append(msg)
        if not msg.get("tool_calls"):
            break
        for tc in msg["tool_calls"]:
            name, args = tc["function"]["name"], json.loads(tc["function"]["arguments"] or "{}")
            _, out = http(f"{LITELLM}/mcp-rest/tools/call", {"server_id": "ocp_prod", "name": name, "arguments": args}, auth)
            print(f"  tool {name} {json.dumps(args)}")
            msgs.append({"role": "tool", "tool_call_id": tc["id"], "content": out[:8000]})
    answer = msgs[-1].get("content") or ""
    print("  answer:", answer)
    check("model found the failing pod and its cause", "fraud_features_daily" in answer, answer)


if __name__ == "__main__":
    for c, p in CLUSTERS.items():
        test_cluster(c, p)
    k = litellm_checks()
    incluster_checks()
    if "--llm" in sys.argv:
        llm_check(k)
    print(f"\n{failed} failed")
    sys.exit(failed)
