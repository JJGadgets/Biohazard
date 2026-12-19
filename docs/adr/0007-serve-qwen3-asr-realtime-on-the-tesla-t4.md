# ADR-0007: Serve Qwen3-ASR-1.7B Realtime Streaming ASR on the Tesla T4

## Status

Accepted

## Date

2026-12-19

## Deciders

Repo owner (JJGadgets / jj) directed the service via the task objective: serve Qwen3-ASR-1.7B for realtime streaming ASR on the shared NVIDIA Tesla T4 (node sinon) through the llmkube operator, using sglang-omni v0.3.0. The owner also made two explicit sub-decisions recorded here: `--asr.engine.max_running_requests 1` (only one running request is needed at a time), and the pinned serving image is to be built in the owner's separate containers repo (JJGadgets/containers pattern: `apps/<name>/Dockerfile` + `metadata.yaml`, pushed to `ghcr.io/<owner>/`) rather than in this repo. The agent documented the decision for traceability. One owner expectation did not survive verification and is recorded as a deviation: the owner expected the llmkube ModelRouter in front of the service, but the router cannot carry ASR traffic (Context item 4); clients will reach the service's ClusterIP directly instead.

## Context

The biohazard cluster serves AI inference through llmkube (operator chart pinned to 0.11.2, `kube/deploy/apps/llmkube/app/chart.yaml`): `Model` + `InferenceService` pairs under `kube/deploy/apps/llmkube/models/`, operator-managed prefetch into the shared `llmkube-models` PVC, and the `llmkube-router` ModelRouter (`kube/deploy/apps/llmkube/models/common.yaml:218`, `defaultRouteStrategy: BackendNameMatch`). Kokoro 82M TTS already runs on the shared time-sliced Tesla T4 on sinon under ADR-0004/ADR-0005, which established the T4 serving pattern this record follows: `generic` runtime, `stageModel: true`, uid `${APP_UID_LLMKUBE:=65536}`, read-only rootfs, deny-all-egress CNP, no pool membership.

The owner now wants realtime streaming automatic speech recognition — the OpenAI-compatible Realtime API surface over WebSocket — served from the same T4. sglang-omni v0.3.0 (`sgl-project/sglang-omni`; `__version__ = "0.3.0"` at `sglang_omni/__init__.py:15`) serves Qwen3-ASR-1.7B and exposes `GET /health`, `GET /v1/models`, multipart-only `POST /v1/audio/transcriptions`, and — with `--enable-realtime` — the WebSocket `/v1/realtime` (`sglang_omni/serve/openai_api.py:786`, `:804`, `:1926`).

Facts verified live by the agent on 2026-12-19 (upstream clones defilantech/LLMKube HEAD `f2b34cb` and sgl-project/sglang-omni main `b72a459`; full sources in Links):

1. **The typed `sglang` runtime cannot serve sglang-omni.** It builds `python3 -m sglang.launch_server` (`internal/controller/runtime_sglang.go:294`), probes `/health_generate` (`:298-327`), which sglang-omni does not expose, and cannot express sglang-omni's pipeline flags (`--asr.*`, `--enable-realtime`). The `generic` runtime is the only viable runtime: it generates no CLI and passes `spec.args` through verbatim (`internal/controller/runtime_generic.go:37-40`; `api/v1alpha1/inferenceservice_types.go:1073-1092`).
2. **Operator staging works with `generic` + `stageModel: true`.** The operator injects `LLMKUBE_MODEL_PATH` and `LLMKUBE_MODEL_DIR` (`internal/controller/deployment_builder.go:613-627`; staging trigger `internal/controller/runtime_hf_mirror.go:41`), mounts the cache PVC read-only at `/models` (`internal/controller/model_storage.go:2193`, `:2240`; multi-file layout `/models/<ns>-<model>` at `:2326`), and Kubernetes expands `$(LLMKUBE_MODEL_DIR)` in `spec.args` from the container env — the operator comment at `deployment_builder.go:616` states this explicitly ("Kubernetes expands $(VAR) in args from the container's env"); in-repo precedent: `kube/deploy/apps/llmkube/models/qwen3.8-flash-next-strata.yaml:92`.
3. **No published image contains a pinned sglang-omni.** The official `zhaochenyang20/sglang-omni:dev` image (digest `sha256:d4ed7e54a7a2c8a0055c2febc473879b973a9073215032f3a95eaa687a3468ef`, ~19.0 GB) installs its dependency stack into the `/opt/sglang` venv but not the sglang-omni package; its entrypoint clones UNPINNED `main` from GitHub and `pip install -e`s it on every container start (`SGLANG_OMNI_AUTO_CLONE` default 1). That violates the repo's pinning rules (AGENTS rules 3-4) and requires GitHub egress from the serving pod, which the `llmkube-models` CNP forbids (`kube/deploy/apps/llmkube/app/netpol.yaml:235`, `egress: []`).
4. **The ModelRouter cannot carry ASR traffic.** `extractFeatures` json.Unmarshal's every request body (`internal/router/proxy.go:854-866`, reached from the catch-all `POST /v1/` at `:234`), so multipart `POST /v1/audio/transcriptions` — including its `stream=true` SSE mode — fails with HTTP 400 before routing. There is zero WebSocket/Upgrade handling anywhere in `internal/router/`, so `/v1/realtime` cannot be proxied. Kokoro works through the router only because `/v1/audio/speech` takes a JSON body.
5. **GPU allocation is count-based, not UUID-based.** `GPUCount` prefers `Model.spec.hardware.gpu.count` over `InferenceService.spec.resources.gpu` (`pkg/apiutil/gpu.go:87-95`). The stock NVIDIA device plugin allocates counts, not device UUIDs, and DRA/per-device resources are out of scope here (README). The repo's only deterministic mechanism to land on the T4 is to request both NVIDIA slots plus `CUDA_DEVICE_ORDER=PCI_BUS_ID` + `CUDA_VISIBLE_DEVICES=0` (`kube/deploy/apps/llmkube/README.md:77`, `:185`; vllm `CUDA_VISIBLE_DEVICES=0` precedent).
6. **The T4's 16 GB is shared, and time-slicing does not partition VRAM** (`time-slicing-config-all`, replicas: 8). Kokoro holds ~380 MiB today; embed/rerank slots may also land on this card. Static VRAM must therefore be bounded by server configuration, not by slot accounting.
7. **The checkpoint is BF16; Turing SM75 has no native BF16 tensor cores.** The HF `config.json` carries no top-level `torch_dtype`; BF16 appears as nested `"dtype": "bfloat16"` (thinker/text config) and upstream auto dtype resolves to BF16 for this checkpoint — so `--asr.factory.dtype float16` is required on the T4.
8. **The model is HF-pinnable at a full revision SHA with content hashes.** `Qwen/Qwen3-ASR-1.7B` at revision `7278e1e70fe206f11671096ffdd38061171dd6e5` has 12 files (Apache-2.0); the two safetensors shards carry HF LFS oids (SHA256 of file content): `model-00001-of-00002.safetensors` `a4cd1f1a04d90b757dc7f7dd26254e69a013b19e80efe590a83c6a3bde8608d6` (4,220,320,824 B) and `model-00002-of-00002.safetensors` `6e0b9d9e09e2e0238e7ef3cc8a484ab387e91b90f1900bedf88bc92d7929ccfc` (478,200,688 B). The `Model` CR's `fileSha256` accepts these values (an HF LFS oid is the content SHA256; the CRD CEL rules require concrete `files` keys when the map is set, no globs); `format: safetensors` is valid "with the generic runtime" (`api/v1alpha1/model_types.go:291-294`). Precedent: `kube/deploy/apps/llmkube/models/qwen3-tts.yaml:8-12`.
9. **sglang-omni v0.3.0 is a normal stable PyPI release, pinned at commit `178efb5ce091213cf11bd41a21aa1daebbe8876d`.** The shallow clone carries no tags; the GitHub API resolves tag `v0.3.0` (tag object `31d90c0885ded1c42d16636270db51570d9ca31c`, tagged 2026-12-15, unsigned) to that commit. The upstream docs' `uv pip install --prerelease=allow` note is a uv quirk; plain `pip install` needs no flag (`requires_python >=3.11,<3.13`).
10. **Metrics mounting is server-side opt-in.** `/metrics` is served only when some stage sets `engine.enable_metrics` (`sglang_omni/serve/launcher.py:805-815`; `sglang_omni/config/runtime.py:303`), so `--asr.engine.enable_metrics true` is required or the `llmkube-inference` PodMonitor target (`kube/deploy/apps/llmkube/app/monitoring.yaml:3-21`, selector `inference.llmkube.dev/service` Exists + port `http`) never comes up. The operator supplies both the pod label (`deployment_builder.go:687-692`) and the port name `http` (`:748`) automatically.
11. **The `generic` runtime gets no operator-provided `/dev/shm`.** The TGI/vLLM/SGLang/TensorFold backends implement `SharedMemoryRequirer`; the pod needs its own `emptyDir` (Memory) mount (vllm precedent mounts 18Gi; sglang-omni's docker docs suggest `--shm-size 32g` for the full pipeline, `docs/get_started/installation.md:47` — a single ASR stage needs less).
12. **Operator 0.11.2 is sufficient.** Every mechanism used here (generic args passthrough, `stageModel`, `fileSha256`, `safetensors` format, `probeOverrides`) exists in 0.11.2. The 0.11.3 release (2026-12-15) adds controller-managed network-policy isolation (#2696), which is opt-in per service and unused here (operator default mode empty → Disabled, `internal/controller/network_isolation.go`) — no chart/operator bump (AGENTS rule 13).

## Decision Drivers

- Owner requirement: realtime streaming ASR (WebSocket Realtime API) plus HTTP transcription, served on the shared Tesla T4 on sinon via llmkube and sglang-omni v0.3.0.
- Pin everything (AGENTS rules 3-4): one registry digest for the serving image; the sglang-omni source pinned at a full commit SHA; the model pinned at a full HF revision SHA with content hashes on both weight shards.
- Security first: the serving pod keeps `egress: []`; no git clone, no pip install, no third-party code execution at container start; the image is immutable and scannable.
- No new shared infrastructure in this repo: reuse the existing `llmkube-models` PVC, `llmkube-models` CNP, PodMonitor, and Kustomization path (AGENTS rules 12-13).
- Deterministic GPU landing on the T4 despite count-based device-plugin allocation.
- Bounded VRAM on a shared card: time-slicing does not partition memory, so the server must cap its own static allocation.
- Honest recording: the owner's ModelRouter expectation must be documented as a deviation with verified evidence, not silently dropped.
- Reversibility: `git revert` removes the service; nothing runs until the built image digest replaces the placeholder.

## Scope

In scope: the new `kube/deploy/apps/llmkube/models/qwen3-asr.yaml` (`Model` + `InferenceService` `qwen3-asr-1.7b`); the packaging decision for the serving image (custom digest-pinned image built in the owner's containers repo) and its rejected alternatives; the runtime choice (`generic`); model staging and pinning; server flags for the T4; GPU selection; probe, writable-path, shm, and offline configuration; the security posture; the router/pool wiring deviation; the commented-out router block added to `models/common.yaml`.

Out of scope: llmkube chart/operator version (unchanged at 0.11.2); netpol changes (the existing CNP auto-selects the pod); monitoring changes (the PodMonitor auto-selects via pod labels and port name `http`, `deployment_builder.go:687-692`, `:748`); other models, pools, or the active router backends; the image-build pipeline internals (they live in the containers repo); DRA/per-device GPU isolation; runtime verification results (Follow-Ups); client-app wiring beyond the documented opt-in labels (a follow-up once a consumer exists).

## Considered Options

Central decision — packaging the sglang-omni runtime:

1. Official `zhaochenyang20/sglang-omni:dev` image with the entrypoint's auto-clone (Option A).
2. Custom digest-pinned image built FROM the digest-pinned official base, in the owner's containers repo (Option B). **(Chosen.)**
3. In-repo Job stages a pinned source tarball to a new PVC; the serving pod `pip install --target`s it at startup (Option C).
4. Serving pod fetches the pinned source tarball at startup (Option C-variant).
5. Init container clones the pinned SHA into an emptyDir (Option E).

Wiring decisions forced by verified router/pool limits:

6. Put the service behind the `llmkube-router` ModelRouter (the owner's initial expectation). Rejected: the router cannot proxy multipart bodies or WebSockets (Context item 4); a rule would advertise a capability the proxy cannot deliver, and under `defaultRouteStrategy: BackendNameMatch` a backend without a rule misroutes requests to `defaultRoute`.
7. Add the service to a ModelPool. Rejected: realtime streaming must not be subject to pool swap eviction; kokoro already runs pool-less on the T4 (ADR-0005); the `sinon-tesla-t4` pool is commented out and the active pool (`sinon-r9700`, `models/common.yaml:186-214`) is the wrong vendor.

The typed `sglang` runtime is not an option but an impossibility (Context item 1); the `generic` runtime is forced.

## Decision

We will serve Qwen3-ASR-1.7B for realtime streaming ASR from the shared Tesla T4 on node sinon, as a new llmkube `Model` + `InferenceService` pair named `qwen3-asr-1.7b` in `kube/deploy/apps/llmkube/models/qwen3-asr.yaml`, running sglang-omni v0.3.0.

**1. Runtime.** `runtime: generic` with `stageModel: true` and `command: ["/opt/nvidia/nvidia_entrypoint.sh"]` (the base image's GPU-init chain, which execs args). `spec.args` passes through verbatim:

- `/opt/sglang/bin/sgl-omni serve` (console script, `pyproject.toml:169-170`)
- `--model-path $(LLMKUBE_MODEL_DIR)` — operator-injected staged dir; Kubernetes expands the placeholder in args (Context item 2)
- `--model-name qwen3-asr-1.7b`
- `--enable-realtime` — mounts the WebSocket `/v1/realtime?intent=transcription` (mono 16 kHz PCM16), the realtime streaming surface
- `--host 0.0.0.0 --port 8000` (sglang-omni defaults; the `llmkube-models` CNP metrics rule already covers 8000)
- `--asr.factory.dtype float16` — Turing SM75 has no native BF16 tensor cores (Context item 7)
- `--asr.engine.mem_fraction_static 0.5` — ~8 GB static ceiling on the shared 16 GB T4 (Context item 6)
- `--asr.engine.max_running_requests 1` — owner decision: only one running request is needed at a time
- `--asr.engine.disable_speculative_decoding true` — explicit; no DFlash draft fetch (a local staged dir loads as local weights and leaves the draft engine off anyway, but the explicit flag removes doubt and matches validated profiles)
- `--asr.engine.enable_metrics true` — required or `/metrics` never mounts (Context item 10)

**2. Packaging (central decision).** A custom digest-pinned image, referenced in-repo as `ghcr.io/jjgadgets/sglang-omni:v0.3.0@sha256:<digest>`, built in the owner's separate containers repo (JJGadgets/containers pattern: `apps/<name>/Dockerfile` + `metadata.yaml`, pushed to `ghcr.io/<owner>/`):

- `FROM zhaochenyang20/sglang-omni:dev@sha256:d4ed7e54a7a2c8a0055c2febc473879b973a9073215032f3a95eaa687a3468ef` (digest-pinned base).
- Build-time fetch of sglang-omni at commit `178efb5ce091213cf11bd41a21aa1daebbe8876d` (tag `v0.3.0`; Context item 9), non-editable `pip install` into the `/opt/sglang` venv (the dependency stack is already present in the base), then deletion of the checkout — no git, no PyPI, no mutable code at runtime.
- The auto-clone entrypoint is replaced with the base image's entrypoint; `FLASHINFER_WORKSPACE_BASE` is moved off `/root` (the pod's rootfs is read-only).
- The built digest does not exist until the owner builds the image. Until then the manifest carries a documented all-zeros placeholder digest (`sha256:` + 64 zeros) that MUST be replaced with the built digest before the service can run; the pod fails loud with `ImagePullBackOff` until then. Renovate manages the digest afterwards (repo convention).
- Rebuild triggers (new sglang-omni release tag; base `:dev` digest change) are handled in the containers repo; the digest lands in this repo via Renovate/manual PR only.

**3. Model staging.** `Model` `qwen3-asr-1.7b`: `source: hf://Qwen/Qwen3-ASR-1.7B@7278e1e70fe206f11671096ffdd38061171dd6e5` (cookbook-pinned revision, full 40-char SHA), `format: safetensors`, 10 concrete `files` entries (README.md and .gitattributes excluded — not referenced at runtime; kokoro precedent), and `fileSha256` on both safetensors shards using their HF LFS oids (Context item 8). Operator-managed prefetch into the shared `llmkube-models` PVC, pinned to sinon via `prefetchNodeSelector: kubernetes.io/hostname: sinon` and the `llm.internal` toleration; `modelCache.prefetch: true` holds the rollout until staging completes.

**4. Hardware.** `hardware.accelerator: cuda`, `hardware.gpu.vendor: nvidia`, `count: 2`, and `resources.gpu: 2` — both NVIDIA slots on sinon (the Model count wins per `pkg/apiutil/gpu.go:87`; requesting both slots is what makes the selection deterministic), with `CUDA_DEVICE_ORDER=PCI_BUS_ID` + `CUDA_VISIBLE_DEVICES=0` pinning the pod to the T4 (Context item 5; the T4 is CUDA0 by the established PCI-order convention — re-verified at runtime, Follow-Ups). DRA/per-device isolation is out of scope.

**5. Probes.** `probeOverrides` on `GET /health` for startup, readiness, and liveness; startup budget `failureThreshold: 180` x `periodSeconds: 10` = 30 min for model load plus possible FlashInfer SM75 JIT. `startupTimeout` is deliberately not used: `probeOverrides.startup` replaces the startup probe outright (`api/v1alpha1/inferenceservice_types.go:1137-1151`), and the explicit threshold is clearer.

**6. Read-only rootfs and writable paths.** Pod/container security mirrors kokoro exactly (`kube/deploy/apps/llmkube/models/kokoro.yaml:106-119`): uid/gid/fsGroup `${APP_UID_LLMKUBE:=65536}`, `runAsNonRoot`, `readOnlyRootFilesystem: true`, `drop: [ALL]`, RuntimeDefault seccomp, no privilege escalation. Every writable path the server needs is redirected under `/tmp` via env: `FLASHINFER_WORKSPACE_BASE`, `TRITON_CACHE_DIR`, `TORCHINDUCTOR_CACHE_DIR`, `CUDA_CACHE_PATH`, `HOME`, `XDG_CACHE_HOME`, `TMPDIR`; `/dev/shm` via `emptyDir` (Memory, 4Gi); `HF_HUB_OFFLINE=1` and `TRANSFORMERS_OFFLINE=1` (weights pre-staged; no HF egress); `NVIDIA_DRIVER_CAPABILITIES=compute,utility`; `TZ=Asia/Singapore`.

**7. Wiring — direct ClusterIP, no router, no pool.** No active ModelRouter backend/rule and no ModelPool membership (Considered Options 6-7). Clients reach the service via its ClusterIP — precedent: Strata is "not exposed outside the cluster" (`kube/deploy/apps/llmkube/README.md:115`). The existing `llmkube-models` CNP auto-selects the pod (selector `inference.llmkube.dev/runtime: In [llamacpp, generic, vllm]` AND NOT `ai.internal/kokoro=true`; `kube/deploy/apps/llmkube/app/netpol.yaml:188-200`); its inference ingress is L4-only and port-agnostic — deliberately so, per the policy's own comment, "so Cilium Envoy cannot interfere with long-running HTTP requests, streaming, or application timeouts" (`:202-203`) — which is why the WebSocket works; `egress: []` (`:235`) fits pre-staged weights. No netpol change. The pod carries `prom.home.arpa/kps: allow` for the monitoring scrape pair. A commented-out ModelRouter backend+rule block with an explanatory comment is added to `models/common.yaml` so the wiring is ready if/when upstream llmkube adds multipart/WebSocket support; the future router backend name cannot contain dots (CRD pattern `^[a-z0-9][a-z0-9-]{0,62}$`), so it would be `qwen3-asr-1-7b`. Direct-WebSocket clients additionally need their own narrow egress allowance: the opt-in CCNP `llmkube-router-proxy-egress` (`app/netpol.yaml:135`) only permits egress TO the router.

**8. Scope discipline.** No llmkube chart/operator bump (0.11.2 sufficient; Context item 12), no netpol changes, no monitoring changes, no changes to other models or pools, no new shared infrastructure in this repo. The only new artifact outside this repo is the app-scoped image build in the containers repo.

## Rationale

- `generic` is forced, not preferred: the typed `sglang` runtime builds a different server, probes an endpoint sglang-omni lacks, and cannot express the pipeline flags (Context item 1). `stageModel: true` + verbatim args + `$(LLMKUBE_MODEL_DIR)` is the operator's documented generic-runtime path (Context item 2).
- The custom image is the only packaging that satisfies pinning AND the network posture simultaneously: the official image's auto-clone executes mutable `main` at every start and needs GitHub egress the serving pod does not have (Context item 3; AGENTS rules 3-6). Baking commit `178efb5c...` at build time keeps one registry digest as the single pin — the same posture as every other app image — with Renovate advanceable afterwards. The ~19 GB base is a one-time pull; the derived layer is the pure-Python package only.
- Build-home choice: this repo has no container-image build infrastructure and is YAML-only (AGENTS rule 13); the owner's containers repo already exists for exactly this pattern (owner-directed). Build-time git/pip happen in CI with network; the serving pod never touches the network at runtime (`egress: []`).
- The placeholder digest is fail-loud by design: an all-zeros digest cannot pull, so the service cannot silently run with unverified provenance; the manifest documents the replacement step. This is recorded deliberately so nobody "fixes" it by loosening the pin.
- `float16` is required, not stylistic: the checkpoint auto-resolves to BF16, and Turing SM75 has no native BF16 tensor cores (Context item 7). `mem_fraction_static 0.5` bounds the static ceiling because time-slicing replicas do not partition VRAM (Context item 6); `max_running_requests 1` is the owner's capacity decision and the tightest concurrency cap for a shared card.
- `disable_speculative_decoding true` and `enable_metrics true` are explicit for auditability: the draft engine stays off for local staged weights anyway, but the flag documents intent; metrics are server-side opt-in (Context item 10) and the PodMonitor depends on them.
- Requesting both GPU slots + `CUDA_VISIBLE_DEVICES=0` is the repo's only deterministic T4 mechanism under count-based allocation (Context item 5); slot accounting stays sane (kokoro 1 + embed-0.6b 1 + embed-4b 1 + rerank 2 + ASR 2 = 7 of 16 used).
- The router deviation is recorded honestly: the owner expected router-fronted serving; the router's JSON-only body parsing and absent WebSocket handling make that impossible today (Context item 4). Direct ClusterIP follows the Strata precedent and keeps the security posture intact (L4 ingress only from opted-in callers; egress deny-all). The commented-out router block keeps the future path cheap.
- The security posture is unchanged from kokoro/qwen3-tts: non-root 65536, read-only rootfs with enumerated writable paths, dropped capabilities, RuntimeDefault seccomp, offline HF env, image digest-pinned.
- Reversible: `git revert` removes the two resources; the staged model under its cache key is inert without the service; nothing runs until the digest is replaced.

## Consequences

Positive:

- Realtime streaming ASR (WebSocket `/v1/realtime?intent=transcription`) plus HTTP multipart transcription on the shared T4, behind the operator's prefetch/staging, metrics, and netpol machinery — no new cluster infrastructure in this repo.
- One digest pin, Renovate-managed; the serving pod keeps `egress: []`; no runtime code execution; the image is immutable and scannable.
- Model content-pinned: full revision SHA plus LFS-oid SHA256 on both weight shards; the prefetch verifies the hashes.
- Metrics flow through the existing `llmkube-inference` PodMonitor with no monitoring changes.
- The commented-out router block shortens the future re-route once upstream supports multipart/WebSocket.

Negative or limiting:

- The service cannot run until the owner builds the image and replaces the all-zeros placeholder digest; until then the pod is in `ImagePullBackOff` by design.
- ~19 GB base image pull on sinon for the first pod.
- FlashInfer SM75 is the main runtime risk: the base Dockerfile's `CMAKE_CUDA_ARCHITECTURES=89;90;100;120` excludes SM75 (it feeds the ggml/llama.cpp TTS components, not the sglang/FlashInfer ASR path), so first start may JIT-compile SM75 kernels into `/tmp/flashinfer` — slower startup (covered by the 30-min budget) or, if JIT fails in the image, the attention backend must be revisited.
- Shared 16 GB T4: `mem_fraction_static 0.5` (~8 GB ceiling) plus `max_running_requests 1` limits throughput, and coexistence with kokoro/embed/rerank must be observed; tuning down after first observation is expected. Time-slicing does not partition VRAM.
- Direct-ClusterIP clients need the opt-in label `ai.internal/llmkube=allow` plus their own narrow egress allowance (the existing opt-in CCNP only allows egress TO the router); no router fallback until upstream adds multipart/WS support.
- No pool membership means no swap-eviction-based GPU sharing for this service; it holds its 2 slots while running.

Neutral or operational:

- Offline verification on this machine (no kubeconfig): synthesized kustomize render of `models/` (38 resources today, 40 after) plus `.github/scripts/check-app-conformance.py`; runtime verification is a user/cluster step (Follow-Ups).
- Image rebuild triggers (new release tag, base digest change) are handled in the containers repo; digest updates land here via Renovate/manual PR only.
- Rollback is `git revert`; the placeholder digest also acts as a kill switch (an unreplaced digest cannot run).
- T4 slot accounting after deployment: 7 of 16 NVIDIA slots used (kokoro 1, embed-0.6b 1, embed-4b 1, rerank 2, ASR 2).

## Pros and Cons of the Options

### 1. Official image + entrypoint auto-clone (Option A)

- Pros: zero build maintenance; upstream keeps the image current; no custom Dockerfile.
- Cons: clones and `pip install -e`s UNPINNED `main` at every container start — violates pinning rules (AGENTS rules 3-4); needs GitHub egress from the serving pod, contradicting the `llmkube-models` CNP `egress: []` and the cluster's opt-in egress model; executes third-party code at runtime (supply-chain exposure); non-reproducible.
- Rejected: fails pinning, supply chain, and network posture simultaneously.

### 2. Custom digest-pinned image from the digest-pinned base, built in the containers repo (Option B, chosen)

- Pros: one registry digest pin, Renovate-advanceable — the repo's established posture; the serving pod keeps `egress: []` with zero exceptions; no runtime git/pip/code-exec; the source commit is baked at build time and recorded in the build repo; app-scoped pipeline, no shared infra in this repo.
- Cons: the image must be built and the digest replaced before the service runs (the placeholder fail-louds until then); ~19 GB base; the rebuild-trigger workflow lives in the containers repo.
- Chosen: best fit for every decision driver.

### 3. In-repo Job stages pinned tarball to a new PVC; pip --target at startup (Option C)

- Pros: keeps everything in this repo; a codeload tarball at the full SHA is immutable; the serving-pod no-egress invariant survives.
- Cons: still new infra — a new app-owned PVC and a new Job with its own narrow egress CNP (codeload.github.com:443 + L7 DNS), undercutting its "stay in-repo" appeal; awkward immutable-Job versioning (name-per-version Jobs, no GC); pip execution plus seconds of install on EVERY pod start, on top of model load and possible FlashInfer JIT; offline `--no-build-isolation` would need setuptools>=77 present in `/opt/sglang` (unverified).
- Rejected in favor of Option B; kept as the documented fallback if the owner forbids any image-build pipeline.

### 4. Serving pod fetches the pinned tarball at startup (Option C-variant)

- Pros: no Job, no new PVC.
- Cons: strictly worse than Option C — weakens the serving-pod no-egress invariant (codeload egress from the serving pod), re-downloads on every restart, and adds GitHub availability to the serving path.
- Rejected.

### 5. Init container clones the pinned SHA into an emptyDir (Option E)

- Pros: self-contained per pod; no PVC.
- Cons: same runtime-execution and egress problems as Option C-variant; `.agents/app-deployment.md` discourages init containers "unless the required behavior cannot be achieved with existing features"; the llmkube CRD has no init-container field anyway.
- Rejected.

### 6. ModelRouter-fronted serving (owner's initial expectation)

- Pros: uniform client surface (one router endpoint, model-name routing — the pattern every other backend uses).
- Cons: impossible today — `extractFeatures` json.Unmarshal's every body (multipart `/v1/audio/transcriptions`, including `stream=true` SSE, 400s before routing, `internal/router/proxy.go:854-866`), and `internal/router/` has zero WebSocket/Upgrade handling, so `/v1/realtime` cannot be proxied; a rule would advertise an undeliverable capability, and `BackendNameMatch` would misroute unmatched model names to `defaultRoute`.
- Rejected by verified router behavior; recorded as a deviation from the owner's expectation (Deciders). The commented-out block in `models/common.yaml` readies the future path.

### 7. ModelPool membership

- Pros: pool swap semantics could free the T4 slots when idle (reclaim policy).
- Cons: realtime streaming sessions must not be swap-evictable mid-stream; kokoro already runs pool-less on the T4 (ADR-0005); the `sinon-tesla-t4` pool is commented out and the active `sinon-r9700` pool is the wrong vendor.
- Rejected: a dedicated `replicas: 1` service instead.

## Links

Upstream sources (verified 2026-12-19 against clones /tmp/upstream/llmkube — defilantech/LLMKube HEAD `f2b34cb`, chart main 0.11.3 — and /tmp/upstream/sglang-omni — main `b72a459`, `__version__=0.3.0` — plus live PyPI/GitHub/Docker Hub/HF APIs):

- sglang-omni v0.3.0: https://github.com/sgl-project/sglang-omni (tag `v0.3.0` via GitHub API: tag object `31d90c0885ded1c42d16636270db51570d9ca31c` -> commit `178efb5ce091213cf11bd41a21aa1daebbe8876d`, tagged 2026-12-15, unsigned; `sglang_omni/__init__.py:15`)
- Endpoints: `sglang_omni/serve/openai_api.py:786` (`GET /health`), `:804` (`GET /v1/models`), `:1926` (`@app.websocket("/v1/realtime")`, mounted with `--enable-realtime`); multipart-only transcriptions `sglang_omni/serve/speech_to_text.py:80-82`
- Metrics gate: `sglang_omni/serve/launcher.py:805-815`, `sglang_omni/config/runtime.py:303`
- CLI flags: `sglang_omni/cli/serve.py` (`--model-path` :62, `--mem-fraction-static` :578 broadcast, `--enable-realtime` :602-606); `sglang_omni/config/schema.py:263` (`FactoryArgs.dtype`); console script `pyproject.toml:169-170`
- Docker base: `zhaochenyang20/sglang-omni:dev@sha256:d4ed7e54a7a2c8a0055c2febc473879b973a9073215032f3a95eaa687a3468ef` (Docker Hub, ~19.0 GB, pushed 2026-12-07; entrypoint `SGLANG_OMNI_AUTO_CLONE` default 1 -> `git clone --depth 1 --branch main` + `pip install -e`)
- Docs: `docs/get_started/installation.md:47` (`--shm-size 32g` docker recommendation); README news (uv `--prerelease=allow` quirk; 0.3.0 is a normal stable PyPI release, `requires_python >=3.11,<3.13`)
- Model: https://huggingface.co/Qwen/Qwen3-ASR-1.7B @ `7278e1e70fe206f11671096ffdd38061171dd6e5` (12 files, Apache-2.0; LFS oids `a4cd1f1a04d90b757dc7f7dd26254e69a013b19e80efe590a83c6a3bde8608d6`, `6e0b9d9e09e2e0238e7ef3cc8a484ab387e91b90f1900bedf88bc92d7929ccfc`)
- llmkube 0.11.3 changelog (network isolation #2696 opt-in; CHANGELOG.md:8-25): https://github.com/defilantech/LLMKube/releases

Repository references:

- Security/staging precedent: `kube/deploy/apps/llmkube/models/kokoro.yaml` (security context :106-119, `stageModel` :45, `$(LLMKUBE_MODEL_DIR)` :69)
- `fileSha256` precedent: `kube/deploy/apps/llmkube/models/qwen3-tts.yaml:8-12`
- Router/pools/common wiring: `kube/deploy/apps/llmkube/models/common.yaml` (llmkube-models PVC :5, commented `sinon-tesla-t4` pool :153-179, active `sinon-r9700` pool :186-214, ModelRouter :218)
- Netpol: `kube/deploy/apps/llmkube/app/netpol.yaml` (`llmkube-models` CNP :185-235, `llmkube-router-proxy-egress` :135, `llmkube-kokoro` :240-255)
- Monitoring: `kube/deploy/apps/llmkube/app/monitoring.yaml` (PodMonitor `llmkube-inference` :3-21)
- Chart pin: `kube/deploy/apps/llmkube/app/chart.yaml` (0.11.2)
- GPU convention and Strata precedent: `kube/deploy/apps/llmkube/README.md:77`, `:111-115`, `:185`
- Governance: `AGENTS.md` (rules 3-4, 12-13; Network Policies), `.agents/security.md`, `.agents/networking.md`, `.agents/app-deployment.md` (init-container guidance)

Related ADRs:

- [ADR-0004](0004-serve-kokoro-tts-with-sherpa-onnx-openai-server.md) and [ADR-0005](0005-serve-kokoro-tts-on-the-tesla-t4.md) (the repo contains two files numbered 0004 and two numbered 0005; this record references the kokoro-TTS pair by filename and does not renumber anything). They establish the T4 serving pattern, the security posture, and the pool-less kokoro precedent this record follows for a different model; both are unchanged.
- ADR-0006 (mindwtr MCP) and ADR-0001/0002/0003 are unaffected.

## Follow-Ups

- **Owner build step (gates deployment):** build `ghcr.io/jjgadgets/sglang-omni:v0.3.0` in the containers repo from commit `178efb5c...` on the digest-pinned base; replace the all-zeros placeholder digest in `kube/deploy/apps/llmkube/models/qwen3-asr.yaml` with the built digest. Until then the pod fails loud with `ImagePullBackOff`.
- Runtime verification after Flux reconciles (user/cluster step — this machine has no kubeconfig): the prefetch Job stages the 10 files with sha256 verification of both shards; the pod lands on sinon and `nvidia-smi` shows ONLY the Tesla T4 (confirms `CUDA_VISIBLE_DEVICES=0` + the PCI-order convention); the server log shows the float16 path and FlashInfer loads AOT providers or JIT-compiles SM75 kernels into `/tmp/flashinfer` (main runtime risk; escalate to sglang attention-backend alternatives if JIT fails); `GET /health` + `GET /v1/models` from an opted-in caller; multipart smoke (`curl -F model=qwen3-asr-1.7b -F file=@sample.wav http://<svc>:8000/v1/audio/transcriptions`); WS smoke against `/v1/realtime?intent=transcription` with 16 kHz mono PCM16 (expect `session.update` ack -> `transcription.segment` -> `transcription.completed`); `/metrics` scraped by KPS/victoria; Cilium verdicts clean and serving-pod egress still fully denied; VRAM headroom vs kokoro/embed/rerank; GPU slot accounting 7 of 16 used.
- Client wiring: direct-WS clients need `ai.internal/llmkube=allow` plus their own narrow egress allowance; when a concrete consumer app is known, add its app-owned egress rule (follow-up, not shared infra).
- Tune `mem_fraction_static` / concurrency after observing first-start VRAM and latency on the shared T4.
- Implementation tracking lives outside this ADR (manifest changes under `kube/deploy/apps/llmkube/models/qwen3-asr.yaml` and the commented router block in `models/common.yaml`).
- No follow-up ADR is expected unless the placement, packaging, or wiring changes; any such change would supersede or amend this record via a new ADR.
