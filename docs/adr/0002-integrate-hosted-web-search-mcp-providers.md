# ADR-0002: Integrate Six Hosted Web-Search MCP Providers as Remote MCPServerEntries

## Status

Accepted

## Date

2026-12-10

## Deciders

Repo owner (JJGadgets / jj) directed this feature. This record accompanies the implementation: the decision was made by the owner and documented here for traceability.

## Context

The biohazard cluster runs ToolHive operator 0.63.0 (`kube/deploy/apps/toolhive/app/chart.yaml`). Its VirtualMCPServer `mcp` (namespace `mcp`, `kube/deploy/apps/toolhive/mcp/mcp.yaml`) aggregates MCPGroup `mcp` and exposes MCP tools to AI assistants. The group already mixes containerized `MCPServer` workloads (sagemath, mindwtr: digest-pinned images on the gvisor runtime) with remote `MCPServerEntry` resources (kubesearch and wolfram-cloud are keyless; trilium forwards a bearer token from Secret `toolhive-secrets`).

The Flux Kustomization `toolhive-mcp` (`kube/deploy/apps/toolhive/ks.yaml`) reconciles `./kube/deploy/apps/toolhive/mcp` into namespace `mcp`. That directory intentionally has no `kustomization.yaml`: kustomize-controller auto-generates one from every YAML file in the directory (fluxcd/pkg/kustomize Generator). Adding providers is therefore additive: new files only, no wiring changes elsewhere.

The repo owner requested web-search MCP coverage from six providers: Parallel, Exa, You.com, Firecrawl, Tavily, and AnySearch. All six ship hosted streamable-HTTP MCP endpoints authenticated with API keys sent as HTTP headers (verified against official documentation on 2026-12-10; see Links). None of the six requires a container workload.

Two standing constraints shape the integration:

1. **Secret hygiene.** Secrets live in 1Password and reach the cluster only via ExternalSecret. The existing `toolhive-secrets` ExternalSecret (`kube/deploy/apps/toolhive/mcp/es.yaml`) extracts 1Password items "ToolHive - ${CLUSTER_NAME}" and "mindwtr-mcp - ${CLUSTER_NAME}" through ClusterSecretStore `1p` and templates Secret `toolhive-secrets` in namespace `mcp`. No plaintext secret may enter Git, and no API key may appear in a URL.
2. **Default-deny egress.** All network access is denied unless explicitly allowed (AGENTS.md "Security" and "Network Policies"; `.agents/security.md`; `.agents/networking.md`). The established pattern for a remote MCP host is a per-domain CiliumNetworkPolicy with `toFQDNs.matchName` targeting the VirtualMCPServer pod (see `kubesearch.yaml` and `wolfram-cloud.yaml` in the mcp directory).

**ADR convention.** This repo previously had no ADR directory. The only prior record, ADR-0001 (gVisor, 2026-11-29), is co-located at `kube/deploy/core/runtime/gvisor/0001-manage-gvisor-independently-of-talos.md`. This ADR establishes the minimal convention for future records: ADRs live in `docs/adr/`, filenames are `NNNN-<slug>.md`, titles are `ADR-NNNN: <title>`, and numbering is global, continuing from ADR-0001 (this record is ADR-0002). Future ADRs are written here regardless of which component they concern; co-located copies are not made. Status vocabulary: Proposed | Accepted | Rejected | Deprecated | Superseded.

## Decision Drivers

- Owner-requested coverage of all six providers with full, keyed capabilities.
- No plaintext secrets in Git; API keys never appear in URLs.
- Preserve the cluster default-deny egress posture with least-privilege, per-domain FQDN allowances.
- Minimize operational surface: no image pinning, patching, or sandbox runtime overhead for stateless hosted proxies.
- Consistency with existing repo patterns: remote `MCPServerEntry`, one shared ExternalSecret, per-domain FQDN netpols.
- Unattended operation: no interactive browser sign-in.
- Reversibility: adding or removing a provider must be a small, reviewable config change.

## Scope

In scope: the integration model for the six providers — remote `MCPServerEntry` resources, 1Password-backed header authentication, and per-provider FQDN egress policies.

Out of scope: implementation steps and file contents (tracked in the implementation plan), per-provider tool selection or tuning, VirtualMCPServer optimizer/embedding configuration, billing and quota management, and any change to existing providers.

## Considered Options

1. Status quo: no web-search MCPs.
2. Containerized `MCPServer` workloads, one image per provider (sagemath/mindwtr pattern).
3. Remote `MCPServerEntry` per provider with 1Password-backed header auth and per-domain FQDN netpols. **(Chosen.)**
4. Remote entries with API keys passed in URLs (query parameters).
5. Keyless/free-tier access for all six providers.
6. MCP OAuth flows (`?login` / mcp-oauth) for authentication.
7. Firecrawl search-only endpoint (`/v2/mcp-search`) instead of the full endpoint.

## Decision

We will integrate all six providers as remote `MCPServerEntry` resources (`toolhive.stacklok.dev/v1alpha1`) in MCPGroup `mcp`, each with `transport: streamable-http`, authenticated with the provider API key delivered as an HTTP header, and guarded by one per-domain FQDN egress CiliumNetworkPolicy on the VirtualMCPServer pod.

| Provider | Entry | remoteUrl | Auth header (secret value) |
|----------|-------|-----------|----------------------------|
| Parallel | `parallel` | https://mcp.parallel.ai/mcp | `x-api-key: <key>` (raw) |
| Exa | `exa` | https://mcp.exa.ai/mcp | `x-api-key: <key>` (raw) |
| You.com | `you` | https://api.you.com/mcp | `Authorization: Bearer <key>` |
| Firecrawl | `firecrawl` | https://mcp.firecrawl.dev/v2/mcp | `Authorization: Bearer <key>` |
| Tavily | `tavily` | https://mcp.tavily.com/mcp/ | `Authorization: Bearer <key>` |
| AnySearch | `anysearch` | https://api.anysearch.com/mcp | `Authorization: Bearer <key>` |

Secret flow (no secrets in Git):

1. 1Password item "ToolHive - biohazard" gains six fields — `parallel`, `exa`, `you`, `firecrawl`, `tavily`, `anysearch` — holding raw provider API keys.
2. The existing ExternalSecret `toolhive-secrets` template maps those fields into Secret `toolhive-secrets`: the `Bearer ` prefix is added in the template for you/firecrawl/tavily/anysearch; exa and parallel keep raw values because they authenticate with `x-api-key`.
3. Each `MCPServerEntry` injects its key via `headerForward.addHeadersFromSecret` referencing Secret `toolhive-secrets` (the trilium pattern).

Egress: following the kubesearch/wolfram-cloud pattern, each provider gets its own CiliumNetworkPolicy targeting the VirtualMCPServer pod (endpointSelector `app.kubernetes.io/name: virtualmcpserver`, `app.kubernetes.io/instance: mcp`) allowing exactly one `toFQDNs.matchName` host on 443 TCP and UDP: `mcp.parallel.ai`, `mcp.exa.ai`, `api.you.com`, `mcp.firecrawl.dev`, `mcp.tavily.com`, `api.anysearch.com`.

Tool-name collisions across the six new providers and existing entries are already handled by the VirtualMCPServer aggregation config (`conflictResolution: prefix`, `prefixFormat: "{workload}_" `); no change is required.

Documented prerequisite (accepted risk): the six 1Password fields must exist before the ExternalSecret template references them — see Consequences.

## Rationale

- All six vendors publish hosted streamable-HTTP MCP endpoints with documented header-based API-key auth, so `MCPServerEntry` — ToolHive's native abstraction for remotes — covers the requirement with zero cluster-side compute. Containerizing a stateless hosted proxy would add image supply chain, pinning, patching, and gvisor overhead for no functional gain.
- Header auth keeps keys out of URLs, where they would leak into logs, shell history, and error messages. Firecrawl's README states it explicitly: "Never put an API key in the server URL." All six support header auth, so there is no provider for which a URL key is the only option.
- Extending the single `toolhive-secrets` ExternalSecret reuses the proven trilium/mindwtr path (1Password → ClusterSecretStore `1p` → templated Secret → `headerForward`) and keeps secret management in one reviewable place.
- One netpol per provider domain preserves default-deny egress with the smallest possible allowance per host, matching how kubesearch and wolfram-cloud already opt in.
- Static API keys are the documented non-interactive auth path for all six; OAuth requires a browser sign-in that unattended cluster workloads cannot perform.
- The decision is reversible: each provider is an independent entry, netpol, and secret field; removing one is a delete of three small resources with no effect on the others.

## Consequences

Positive:

- Six web-search providers become available to every AI assistant consuming VirtualMCPServer `mcp`, with tool-name collisions resolved by the existing prefix aggregation.
- No new workloads, images, or runtime classes; the VMCP pod's resource envelope is unchanged.
- Secrets follow the existing 1Password → ExternalSecret → header-forward path; no plaintext keys in Git and no keys in URLs.
- Default-deny egress is preserved: each provider reaches exactly one FQDN on 443, and nothing else changes for the VMCP pod.

Negative:

- **ExternalSecret failure coupling (accepted risk).** ESO templating fails the entire `toolhive-secrets` sync if any referenced 1Password field is missing. Existing trilium and mindwtr keys keep working from the last successful sync, but the six new providers stay non-functional until the user creates the six 1Password fields in "ToolHive - biohazard". This is a deliberate, documented prerequisite gate rather than an oversight; per-provider ExternalSecrets were rejected to keep the established single-secret pattern (see Options).
- Six additional hosted third parties now receive query traffic from the cluster; provider outages or pricing changes affect available tools, and each vendor's data-handling terms apply to searches issued through it.
- Per-provider netpols add six small policies to maintain; a vendor domain change requires a coordinated update of the entry URL and its netpol.

Neutral or operational:

- Provider API keys are managed in 1Password like all other cluster secrets; rotation is a 1Password edit plus an ESO refresh, with no Git change.
- Tool sets and rate limits depend on each provider's paid tier; keyless fallbacks exist for several providers but are deliberately unused (see Options).
- Firecrawl could later switch to the search-only endpoint by changing one `remoteUrl` line; no structural change would be needed.

## Pros and Cons of the Options

### 1. Status quo (no web-search MCPs)

- Pros: nothing to build, no new secrets, no new egress.
- Cons: does not satisfy the owner's explicit request for provider coverage.
- Rejected because the requirement is the coverage itself.

### 2. Containerized MCPServer workloads (image per provider)

- Pros: matches the sagemath/mindwtr pattern; full control over the proxy process; keys could be injected as env vars.
- Cons: all six vendors ship hosted endpoints, so containers would be pure proxies — adding image pinning, digest management, Renovate churn, and gvisor sandbox overhead for stateless pass-through; more YAML per provider than an entry plus netpol.
- Rejected: `MCPServerEntry` is ToolHive's native abstraction for remotes and strictly less operational surface.

### 3. Remote MCPServerEntries with 1P-backed header auth and FQDN netpols (chosen)

- Pros: zero new workloads; native CRD support for header auth (`headerForward.addHeadersFromSecret`); reuses the trilium secret path and the kubesearch netpol pattern; fully reversible per provider.
- Cons: depends on each vendor's hosted endpoint staying available and unchanged; six netpols to maintain.
- Chosen: best fit for every decision driver.

### 4. API keys in URLs (query parameters)

- Pros: no header configuration needed in some clients (e.g. Tavily documents `?tavilyApiKey=`).
- Cons: keys leak into access logs, proxy logs, shell history, and error messages; Firecrawl's README explicitly forbids it; all six support header auth, so the convenience buys nothing.
- Rejected on secret-hygiene grounds.

### 5. Keyless/free-tier access for all six

- Pros: no keys to manage; works immediately (Exa, Tavily, You.com `?profile=free`, AnySearch anonymous, Parallel no-key, Firecrawl keyless endpoint all offer rate-limited free access).
- Cons: rate-limited, reduced tool sets, no billing attribution; several free modes disable agent tools entirely. The owner wants full capabilities with keys wired for all six.
- Rejected: insufficient capabilities for the stated requirement.

### 6. MCP OAuth flows

- Pros: no static secrets; per-user attribution where clients support it.
- Cons: interactive browser sign-in is unsuitable for unattended cluster workloads; token refresh and client-side token storage fall outside this repo's control. Static API keys are the documented non-interactive path for all six.
- Rejected: incompatible with unattended operation.

### 7. Firecrawl search-only endpoint (`/v2/mcp-search`, 12 tools)

- Pros: smaller tool surface; search-focused.
- Cons: drops scrape/crawl/extract capabilities the owner may want; the full `/v2/mcp` (34 tools with default settings) includes search.
- Not chosen for now: the full endpoint was selected; switching later is a one-line `remoteUrl` change.

## Links

Provider documentation (all fetched and verified 2026-12-10):

- Parallel MCP quickstart: https://docs.parallel.ai/integrations/mcp/quickstart.md
- Exa MCP docs: https://exa.ai/docs/get-started/exa-mcp.md
- You.com MCP README: https://github.com/youdotcom-oss/mcp
- Firecrawl MCP server README: https://github.com/firecrawl/firecrawl-mcp-server
- Tavily MCP docs: https://docs.tavily.com/documentation/mcp
- AnySearch MCP server README: https://github.com/anysearch-ai/anysearch-mcp-server

Repository references:

- Flux Kustomization: `kube/deploy/apps/toolhive/ks.yaml`
- ToolHive operator 0.63.0: `kube/deploy/apps/toolhive/app/chart.yaml`
- MCPGroup / VirtualMCPServer: `kube/deploy/apps/toolhive/mcp/mcp.yaml`
- Remote entry pattern: `kube/deploy/apps/toolhive/mcp/kubesearch.yaml`, `kube/deploy/apps/toolhive/mcp/wolfram-cloud.yaml`
- Header-auth entry pattern: `kube/deploy/apps/toolhive/mcp/trilium.yaml`
- ExternalSecret pattern: `kube/deploy/apps/toolhive/mcp/es.yaml`
- VMCP network policies: `kube/deploy/apps/toolhive/mcp/netpol.yaml`
- Security posture: `AGENTS.md`, `.agents/security.md`, `.agents/networking.md`
- MCPServerEntry CRD schema: https://k8s-schemas.home-operations.com/toolhive.stacklok.dev/mcpserverentry_v1alpha1.json
- Flux auto-generated kustomizations: https://github.com/fluxcd/pkg (kustomize Generator)

Related ADRs:

- [ADR-0001: Manage gVisor independently of Talos images](../../kube/deploy/core/runtime/gvisor/0001-manage-gvisor-independently-of-talos.md) — no conflict; this ADR does not change runtime isolation for containerized MCP servers.

## Follow-Ups

- Implementation tracking lives outside this ADR (manifest files under `kube/deploy/apps/toolhive/mcp/` plus the 1Password prerequisite).
- No follow-up ADR is expected unless a provider is dropped, a different auth model is adopted, or the Firecrawl endpoint variant changes; any such change would amend or supersede this record via a new ADR.
