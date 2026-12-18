# Instructions for GitHub Copilot in this repository

This repository deploys `containers/kubernetes-mcp-server` as a strictly **read-only** MCP server,
one per OpenShift cluster, behind a LiteLLM gateway. There is no server code here: only OpenShift
Templates, RBAC, LiteLLM wiring and tests. Read README.md ("Adım adım kurulum") before acting.

When you help install or change it:

- **Follow the README.** Follow the steps in "Adım adım kurulum" in order. Use the commands given there.
- **Show changes before applying.** Show the rendered `config.toml` with
  `oc process ... -o jsonpath='{.items[?(@.kind=="ConfigMap")].data.config\.toml}'` before every `oc apply` of the main template.
  Check that it contains `read_only = true`, `require_oauth = true` and the Secret entry in `denied_resources`.
- **Ask before cluster-wide changes.** Ask the user before every `oc apply`, `oc delete` or `oc patch`, and before anything
  that changes cluster-wide RBAC.

## Never do these

- **Never weaken the safety settings.** Do not set `read_only = false` or `require_oauth = false`. Do not remove the Secret entry from
  `denied_resources`. Do not set `METRICS_GUARDRAILS=none`.
- **Never widen the reader role.** Do not add write verbs, `secrets`, `configmaps`, `routes`, `buildconfigs`,
  `pods/exec`, `pods/attach`, `pods/portforward`, `*/proxy`, `serviceaccounts/token`, or `resources: ["*"]`.
  New resources go into `deploy/extra/` with `get, list, watch` only.
- **Never use test files on a real cluster.** Do not apply anything from `test/` (for example `test/kind/nodeport.yaml`)
  to a real cluster; those files are for the local kind test bed only.
- **Never commit or print secrets.** Do not commit tokens, `deploy/litellm/tokens.env` or `deploy/params/<cluster>.env`.
  Do not print token values in chat or logs.
- **Never remove the token pins.** Do not remove `static_headers` from `deploy/litellm/mcp_servers.yaml`. They keep clients from replacing
  the reader token.
- **Never disable TLS verification.** Do not use `insecure` or `ssl_verify: false`.

If a step fails, read the README section "Sorun giderme" (troubleshooting) first. Report the exact error message to the user.
