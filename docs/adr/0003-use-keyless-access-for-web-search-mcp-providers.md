# ADR-0003: Use Keyless Access for the Six Web-Search MCP Providers

## Status

Accepted

## Date

2026-12-10

## Deciders

Repo owner (JJGadgets / jj). Verbatim instruction: "make all these unauthenticated, because the reason why these specific providers were chosen was because they allow unauthenticated web searches".

## Amends

Amends [ADR-0002](0002-integrate-hosted-web-search-mcp-providers.md) (Integrate Six Hosted Web-Search MCP Providers as Remote MCPServerEntries). This record supersedes ADR-0002's authentication model — 1Password-backed API keys delivered via ExternalSecret and `headerForward.addHeadersFromSecret` — for the six providers only. Every other part of ADR-0002 remains valid. ADR-0002 is immutable and stays Accepted; its Follow-Ups section explicitly anticipated "a different auth model is adopted ... amend or supersede this record via a new ADR".

## Context

ADR-0002 integrated Parallel, Exa, You.com, Firecrawl, Tavily, and AnySearch as remote `MCPServerEntry` resources with keyed auth: six API-key fields in 1Password item "ToolHive - biohazard", templated into Secret `toolhive-secrets`, injected as HTTP headers. The keyed implementation has landed in the repository.

The repo owner then amended the decision: these six providers were chosen precisely because they allow unauthenticated web searches, so the integrations should use each provider's documented keyless/anonymous mode. All six document a keyless path (verified against official documentation on 2026-12-10; see Links):

1. **Parallel** — no API key required at https://mcp.parallel.ai/mcp: `web_search`, `web_fetch`, `web_decisions`, and `image_search` (fast mode) are free at lower rate limits.
2. **Exa** — keyless at https://mcp.exa.ai/mcp: "Trying search and fetch at a free rate limit, without sign-in or API key. Agent tools are unavailable." Caveat: "Keyless access requires an IPv4 connection made directly to https://mcp.exa.ai/mcp. From IPv6 or a proxied network path, sign in with OAuth or add an API key" (HTTP 403 otherwise).
3. **You.com** — https://api.you.com/mcp?profile=free: no API key, no signup; the free profile exposes `you-search` and `you-discover`. The `?profile=free` query param is the documented keyless remote form.
4. **Firecrawl** — https://mcp.firecrawl.dev/v2/mcp without an API key: exposes 3 tools (`firecrawl_scrape`, `firecrawl_search`, `firecrawl_parse`), rate-limited.
5. **Tavily** — https://mcp.tavily.com/mcp/ with the required header `X-Tavily-Access-Mode: keyless` ("without it the server asks your client to sign in"); provides `tavily-search` and `tavily-extract`; free and rate-limited; "Keyless responses are identical to keyed responses".
6. **AnySearch** — anonymous access at https://api.anysearch.com/mcp: works without an API key, rate-limited per client IP (public free quota: 1,000 calls/day, up to 10 QPS). Official anonymous guidance: "remove only the Authorization entry and keep X-Anysearch-Client".

## What This Record Changes and What Stands

Changes (supersedes ADR-0002's auth model for these six):

- All six integrations use their documented keyless/anonymous access modes; no provider API keys are stored or injected.
- Secret `toolhive-secrets` and ExternalSecret `es.yaml` revert to their prior content (trilium + mindwtr keys only); the six template entries and the six `headerForward` secret references are removed.
- No 1Password fields are created for these providers.

Stands (unchanged from ADR-0002):

- Six remote `MCPServerEntry` resources (`toolhive.stacklok.dev/v1alpha1`, `transport: streamable-http`) in MCPGroup `mcp`.
- Per-provider FQDN egress CiliumNetworkPolicies on the VirtualMCPServer pod, preserving the cluster default-deny egress posture.
- No credentials in URLs: You.com's `?profile=free` is a documented profile selector, not a credential.
- Tool-name collision handling via the VirtualMCPServer prefix aggregation (`{workload}_`).
- The single-ExternalSecret pattern for the remaining (trilium/mindwtr) secrets.

## Decision Drivers

- Owner selection rationale: these six providers were chosen because they allow unauthenticated web searches.
- Zero-secret posture for these integrations: no 1Password fields, no ExternalSecret template entries, no secret-sync coupling risk.
- Smaller attack surface and no key-rotation burden for six vendors.
- Preserve everything else ADR-0002 decided (entry model, netpols, default-deny egress).
- Keep the keyed upgrade path documented and cheap (one line per provider).

## Considered Options

1. Keyless/anonymous access for all six. **(Chosen.)**
2. Keyed API access via 1Password (ADR-0002's model — superseded for these six by owner decision).
3. MCP OAuth flows (unchanged rejection: interactive browser sign-in is unsuitable for unattended cluster workloads).
4. Per-provider keys in URLs (unchanged rejection: keys leak into logs, history, and error messages; Firecrawl's README explicitly forbids it; moot for these six since no keys exist).

## Decision

All six providers will use their documented keyless access modes. No provider API keys are stored in 1Password, the cluster, or Git for these integrations.

| Provider | remoteUrl | Keyless mechanism | Documented access without a key |
|----------|-----------|-------------------|--------------------------------|
| Parallel | https://mcp.parallel.ai/mcp | no credentials | web_search, web_fetch, web_decisions, image_search (fast mode); lower rate limits |
| Exa | https://mcp.exa.ai/mcp | no credentials | search + fetch at free rate limit; agent tools unavailable; requires direct IPv4 egress |
| You.com | https://api.you.com/mcp?profile=free | `?profile=free` query param | you-search, you-discover; no key, no signup |
| Firecrawl | https://mcp.firecrawl.dev/v2/mcp | no API key | 3 tools: firecrawl_scrape, firecrawl_search, firecrawl_parse; rate-limited |
| Tavily | https://mcp.tavily.com/mcp/ | required header `X-Tavily-Access-Mode: keyless` (not a secret) | tavily-search, tavily-extract; free, rate-limited; responses identical to keyed |
| AnySearch | https://api.anysearch.com/mcp | no Authorization header; keep `X-Anysearch-Client: mcp/1.0.0` | anonymous, rate-limited per client IP (free 1,000 calls/day, up to 10 QPS) |

Non-secret header/URL mechanics:

- Tavily: add the non-secret header `X-Tavily-Access-Mode: keyless`. It is a plaintext mode selector, not a credential.
- AnySearch: keep the provider-recommended client-identification header `X-Anysearch-Client: mcp/1.0.0`, which appears in the provider's official anonymous configurations. It is not a secret.
- You.com: use the documented `?profile=free` query parameter as the keyless remote form.
- Parallel, Exa, and Firecrawl need no headers or parameters.
- The non-secret headers use the existing plaintext-header mechanism (`headerForward.addPlaintextHeaders`, already used for X-Anysearch-Client in the repository).

Secret flow: ExternalSecret `toolhive-secrets` (`es.yaml`) reverts to its pre-ADR-0002 content (trilium + mindwtr keys). The six 1Password fields are not created, and the six `MCPServerEntry` resources drop their `headerForward.addHeadersFromSecret` references.

## Rationale

- The owner's stated selection rationale is keyless access itself; keyed integrations would contradict why these providers were chosen.
- Zero secrets removes ADR-0002's documented failure coupling: the risk that a missing 1Password field fails the entire `toolhive-secrets` sync becomes moot for these six, and `es.yaml` returns to its simpler prior content.
- All six keyless modes are documented, stable vendor features with identical response semantics where stated (Tavily explicitly guarantees keyless responses are identical to keyed responses), so tooling consuming VirtualMCPServer `mcp` sees normal tool behavior within rate limits.
- The change is narrowly scoped and reversible: only auth wiring changes; entries, netpols, and aggregation config are untouched.

## Consequences

Positive:

- Zero secrets for these six integrations: no 1Password fields, no ExternalSecret template entries, no secret-sync coupling risk.
- Smaller attack surface: no provider credentials exist in the cluster to leak, rotate, or audit.
- Matches the provider selection rationale and keeps the repo's secret footprint minimal.

Negative or limiting:

- Reduced tool sets and rate limits per provider: Exa has no agent tools; Firecrawl exposes 3 tools; You.com exposes 2 tools; Tavily provides search + extract; Parallel is limited to fast-mode tools at lower rate limits; AnySearch is limited to a shared per-IP quota (public free tier: 1,000 calls/day, up to 10 QPS).
- **Exa keyless requires direct IPv4 egress.** Cluster nodes are on a flat L2 VLAN; if VMCP egress to mcp.exa.ai resolves or routes via IPv6 or traverses a proxy, Exa returns 403 for keyless requests. This is an operational watch item; the documented fallback is OAuth or an API key.
- Tavily requires the non-secret `X-Tavily-Access-Mode: keyless` header; without it the server prompts for sign-in. You.com requires the `?profile=free` query parameter.

Neutral or operational:

- The keyed path remains a documented upgrade: add one 1Password field, one ExternalSecret template line, and one `headerForward` secret reference per provider if rate limits are ever hit.
- ADR-0002's other decisions (remote entries, FQDN netpols, no keys in URLs, prefix conflict resolution) are unchanged.

## Pros and Cons of the Options

### 1. Keyless/anonymous access for all six (chosen)

- Pros: zero secrets; matches owner rationale; no secret-sync coupling; smaller attack surface; all six modes are vendor-documented.
- Cons: reduced tool sets and rate limits; Exa IPv4 caveat; two providers need non-secret header/param configuration.
- Chosen by owner decision; best fit for the stated rationale.

### 2. Keyed API access via 1Password (ADR-0002's model)

- Pros: full tool sets and provider-plan limits; billing attribution.
- Cons: six secrets to provision, rotate, and audit; the ExternalSecret failure-coupling risk ADR-0002 accepted; contradicts the reason these providers were selected.
- Superseded for these six by owner decision. Remains the documented upgrade path.

### 3. MCP OAuth flows

- Pros: no static secrets; per-user attribution.
- Cons: interactive browser sign-in is unsuitable for unattended cluster workloads.
- Rejected (unchanged from ADR-0002).

### 4. Per-provider keys in URLs

- Pros: none remaining (no keys exist under keyless access).
- Cons: keys leak into logs, history, and error messages; Firecrawl's README explicitly forbids it.
- Rejected (unchanged from ADR-0002; moot under this decision).

## Links

- Amended record: [ADR-0002](0002-integrate-hosted-web-search-mcp-providers.md)
- Provider keyless documentation (all fetched and verified 2026-12-10):
  - Parallel MCP quickstart (no-key tier): https://docs.parallel.ai/integrations/mcp/quickstart.md
  - Exa MCP docs (keyless mode + IPv4 caveat): https://exa.ai/docs/get-started/exa-mcp.md
  - You.com MCP README (free profile): https://github.com/youdotcom-oss/mcp
  - Firecrawl MCP server README (keyless hosted endpoint): https://github.com/firecrawl/firecrawl-mcp-server
  - Tavily keyless docs: https://docs.tavily.com/documentation/keyless.md
  - AnySearch MCP server README (anonymous access + quotas): https://github.com/anysearch-ai/anysearch-mcp-server
- Repository references:
  - Entries, netpols, and ExternalSecret: `kube/deploy/apps/toolhive/mcp/` (`parallel.yaml`, `exa.yaml`, `you.yaml`, `firecrawl.yaml`, `tavily.yaml`, `anysearch.yaml`, `es.yaml`)
  - Security posture: `AGENTS.md`, `.agents/security.md`, `.agents/networking.md`

## Follow-Ups

- Implementation tracking lives outside this ADR: revert `es.yaml`, remove `headerForward` secret references from the six entries, add the non-secret Tavily/AnySearch headers and the You.com profile param, and do not create the six 1Password fields.
- ADR-0002 remains Accepted and unchanged; only its auth model for these six providers is superseded by this record.
- If the Exa IPv4 caveat proves unworkable in production, revisit with a new ADR (keyed fallback or drop Exa) rather than editing this record.
