# Kubesearch via ToolHive MCP

[Kubesearch](https://kubesearch.dev) crawls public Flux `HelmRelease` and Argo `HelmApplication` manifests and their parsed Helm values from public GitOps repositories and exposes them as search and inspection tools. The cluster runs the crawler as a keyless remote MCP server (`kube/deploy/apps/toolhive/mcp/kubesearch.yaml`) aggregated into the toolhive `mcp` VirtualMCPServer (`kube/deploy/apps/toolhive/mcp/mcp.yaml`), so every kubesearch tool is available through the toolhive MCP with the `kubesearch_` prefix.

Use kubesearch to find how other homelab and production users deploy and configure a chart before writing manifests: community values patterns, image repositories with digest-pinned tags, and full manifests from indexed repositories.

## Calling rules

- Call kubesearch tools directly through the toolhive MCP tool-calling interface. The names in this document are the exact MCP tool names.
- Use the MCP's `find_tool` only when a tool is not listed here and must be discovered, or when a call needs its full parameter schema. The workflow below covers most operations without `find_tool`.
- All tools read from the crawler's local index; nothing is cloned from Git at query time, and `repo_clone` handles are the only stateful operation.
- Results are ranked by distinct source repositories, then repository stars.

## Tools

### `kubesearch_search_releases` (find charts and releases)

Search crawled releases by release name, chart name, or chart source URL (case-insensitive substring).

- `query` (required): substring to match against release names, chart names, or chart sources.
- `limit` (default 25, max 100) and `offset`: pagination over ranked results; follow `has_more`.
- Returns chart groups: `id` (required by `get_release`), chart name, canonical chart source URL, deployment count, top deploying repositories (repo, stars, chart version, namespace, manifest file URL), and the site URL.
- Groups are per chart source: the same chart name from different sources, or with unresolved sources, appears as separate groups. Unresolved sources are labelled `unresolved:...`.

### `kubesearch_get_release` (inspect one release)

Inspect a single release by `id` from `search_releases`.

- `view: "summary"` (default): community configuration digest. `common_settings` lists value paths with the share of deployments that set them; `examples` includes full example values files from top repositories (`top` and `examples` control counts).
- `view: "deployments"`: paginated list of the repositories deploying this chart (`limit`/`offset`).
- `view: "values"`: full parsed configuration drill-down. Narrow with `repo` (one repository from the deployments view) and `value_paths` (value-path subtrees; paths from the summary view's `common_settings` work as-is, including array forms).
- Responses include a `next_step` hint for the natural follow-up call and `kubesearch_url` for the site release page.

### `kubesearch_grep_values` (search Helm values across repos)

Grep the crawler's local values index for a literal substring in Helm values keys or values.

- `query` (required): literal substring. `case_sensitive` (default false) for case-sensitive matching.
- `limit` (default 30, max 200) and `offset`.
- Returns matching source files with the located key (`matched_key`), snippet, repository, chart, stars, and file URL.
- Only searches values stored by the crawler; external `valuesFrom` references and Argo value files are not fetched.

### `kubesearch_search_images` (image and tag research)

Search container image repositories found in stored Helm values (case-insensitive substring), including nested image objects and strings.

- `query` (required): image repository substring (registry path or repository name).
- `limit` (default 25, max 100) and `offset`.
- Returns observed tags (including digest-pinned tags), distinct usage counts, and sample repositories. Use it to verify which image and tag/digest the community runs before pinning.

### `kubesearch_repo_clone` (open a repo snapshot)

Open a temporary review snapshot of an indexed repository's stored release manifests.

- `repo` (required): indexed `owner/repo` or its indexed HTTPS URL. Repositories never crawled must be crawled on kubesearch.dev first.
- Returns a `handle`, resolved URL, branch, file count, and a curated tree of up to 200 file paths. This is not a Git clone: only files persisted by the crawler are available.
- Reads stay stable until `repo_clone` is called again. Unused temporary handles expire after 30 minutes.

### `kubesearch_repo_list_files` (browse a snapshot)

List files and directories inside a `repo_clone` snapshot.

- `handle` (required). `path`: relative sub-path to scope the listing (default repo root). `glob`: optional path filter.
- Returns at most 1000 entries with path, type, and size.

### `kubesearch_repo_read_file` (read a manifest)

Read one stored UTF-8 manifest from a snapshot.

- `handle` (required), `path` (relative path from the snapshot tree), `max_bytes` (default 262144, max 4194304).
- Binary files are refused; large files are truncated at a UTF-8 boundary (`truncated` flag). Reading a path absent from the snapshot errors — list files first.

### `kubesearch_repo_cleanup` (release a handle)

Release a temporary handle early (`handle`). Unused handles also expire after 30 minutes; pinned top-repository pool handles cannot be removed. Call it when a review session is done.

## Standard workflow

1. Find the chart with `search_releases` (app name or chart/source substring) and pick the group whose chart source matches the chart you plan to use.
2. Digest community configuration with `get_release` `view: "summary"`: read `common_settings` and `examples` for the shape of working values files.
3. Drill into a specific deployment with `get_release` `view: "values"` using `repo` and `value_paths` from `common_settings`.
4. Ask cross-repo questions about a single setting with `grep_values` (literal substring).
5. Research images and tags with `search_images` (registry path or repository name); prefer observed digest-pinned tags.
6. Read an indexed repo's full stored manifests with `repo_clone` → `repo_list_files` (scope with `path`/`glob`) → `repo_read_file` → `repo_cleanup`.
7. Use the returned site, file, and repository URLs to jump to the source on GitHub when more context is needed.

## Limits and pitfalls

- The index covers crawled public GitOps repos only. If a query returns nothing, or you need upstream documentation, chart schema, CRDs, or an uncrawled repo, fall back to web search/fetch and GitHub (AGENTS.md rule 1).
- `resolved_chart` is null when the crawler has not resolved an OCI chart name yet, and `chart_source_url` can be `unresolved:...` when the crawler could not canonicalize the source.
- `valuesFrom` references and Argo value files are not fetched; values views show only what the crawler stored.
- Snapshot trees are curated (release manifests), not the full repository — do not assume arbitrary repo files exist.
- Values can be large; prefer `value_paths` drill-downs and bounded `max_bytes` over reading everything.
