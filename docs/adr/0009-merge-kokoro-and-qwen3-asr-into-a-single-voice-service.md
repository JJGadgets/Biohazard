# ADR-0009: Merge Kokoro and Qwen3-ASR into a Single Voice Service

## Status

Accepted

## Date

2026-12-23

## Deciders

Repo owner (JJGadgets / jj) directed the merge via the task objective (quoted verbatim in Context), and the agent documented the decision for traceability. The owner's second directive authorized switching the serving wrapper "if needed"; the research recorded under Considered Options found no mature alternative that serves Kokoro + Qwen3-ASR behind an OpenAI voice API on CUDA, so the switch clause was evaluated and did not apply — the decision is to extend the existing wrapper in a fork rather than replace it.

## Context

The biohazard cluster serves AI inference through llmkube (operator chart pinned to 0.11.2, `kube/deploy/apps/llmkube/app/chart.yaml`): `Model` + `InferenceService` pairs under `kube/deploy/apps/llmkube/models/`, operator-managed prefetch into the shared `llmkube-models` PVC, and the `llmkube-router` ModelRouter (`kube/deploy/apps/llmkube/models/common.yaml`, `defaultRouteStrategy: BackendNameMatch`). Voice serving currently runs as two separate services on the shared time-sliced Tesla T4 (node sinon), governed by three existing ADRs. This repo contains duplicate-numbered ADR files (three 0004 files, two 0005 files, three 0007 files); they are referenced by exact filename here and nothing is renumbered.

Current state inventory (files, images, revisions, verified against the worktree on 2026-12-23):

- **Kokoro TTS** — `kube/deploy/apps/llmkube/models/kokoro.yaml` (`Model`/`InferenceService` `kokoro-82m`): image `ghcr.io/wintbiit/sherpa-onnx-openai-server:cuda@sha256:a2e191e1e74996740b2e35b00ac3ff9c4344dc950d6168057dc6c3291978d2e7` (sherpa-onnx v1.13.2 CUDA build), serving fp32 `csukuangfj/kokoro-multi-lang-v1_1` @ revision `423bfb9ccd6a66115a76602a9630ffea265ae176`, port 8080, behind the ModelRouter (backend `kokoro`, pod label `ai.internal/kokoro: "true"`, dedicated CNP `llmkube-kokoro`). Governed by [ADR-0004](0004-serve-kokoro-tts-with-sherpa-onnx-openai-server.md) and [ADR-0005](0005-serve-kokoro-tts-on-the-tesla-t4.md).
- **Qwen3-ASR** — `kube/deploy/apps/llmkube/models/qwen3-asr.yaml` (`Model`/`InferenceService` `qwen3-asr-1.7b`): sglang-omni, image `ghcr.io/jjgadgets/sglang-omni:0.3.0@sha256:9ce79edacf9c4e54321e4714eccc635d220e608303b1a4b68c6f60c4b58f2da9`, currently scaled to `replicas: 0`. Governed by [ADR-0007](0007-serve-qwen3-asr-realtime-on-the-tesla-t4.md).

The owner's directives (verbatim):

> 1. "Deploy Qwen3-ASR 1.7B FP16 using sherpa-onnx. forget the sglang-omni, it is way too big and bloated for just an ASR model in my experience. merge it with the kokoro-82m sherpa-onnx inferenceservice (preserving the rust OpenAI wrapper) to become a single voice inferenceservice with a single sherpa-onnx process with that loads and serves both qwen3-asr-1.7b and kokoro-82m. use the https://huggingface.co/luigi000/qwen3-asr-1.7b-onnx-fp16 model for qwen3-asr and https://huggingface.co/Vrossier/kokoro-multi-lang-v1_0-fp16 for the kokoro-82m model (replace the existing one)."

> 2. "if needed, switch to a different wrapper that supports my Tesla T4 on sinon node, and implements OpenAI voice APIs."

Facts verified by the agent on 2026-12-23 (all sources under Links):

1. **The existing wrapper is TTS-only.** [wintbiit/sherpa-onnx-openai-server](https://github.com/wintbiit/sherpa-onnx-openai-server) is a Rust axum server exposing exactly three routes: `GET /healthz`, `GET /v1/models`, `POST /v1/audio/speech`. HEAD at research time: `933809c23bcc8388ca5eb1dff45b0f3daa6cdaae`; it has no forks; it depends on the sherpa-onnx crate 1.13.2. This is the wrapper the owner asked to preserve ("preserving the rust OpenAI wrapper") and the one the current kokoro service already runs.
2. **sherpa-onnx v2.0.4 is the first confirmed Qwen3-ASR support line in Rust.** The `OfflineQwen3ASRModelConfig` config type is re-exported by the sherpa-onnx crate at v2.0.4, and the upstream repo ships a Rust example at `rust-api-examples/examples/qwen3_asr.rs`. The fork therefore bumps the crate 1.13.2 -> 2.0.4.
3. **A Qwen3-ASR FP16 ONNX export packaged for sherpa-onnx exists.** [luigi000/qwen3-asr-1.7b-onnx-fp16](https://huggingface.co/luigi000/qwen3-asr-1.7b-onnx-fp16) @ revision `90c70bc1dfce2456bc0bcdc286ffc2eaff2d7e8b` (`library_name: sherpa-onnx`, Apache-2.0, ~4.7 GB): `conv_frontend.onnx` (fp32) + `encoder.onnx`/`encoder.onnx.data` (fp16) + `decoder.onnx`/`decoder.onnx.data` (fp16) + `tokenizer/`, intended for the CUDA execution provider and loaded via `OfflineRecognizer.from_qwen3_asr`. The model README states that int8 quantization severely degrades this model (FLEURS Vietnamese WER 5.9 -> 18.3), hence FP16 — matching the owner's "FP16" directive.
4. **The Kokoro FP16 package exists; the owner's URL contained a repo-name typo.** The owner's URL `Vrossier/kokoro-multi-lang-v1_0-fp16` 404s; the real repository is [Varossier/kokoro-multi-lang-v1_0-fp16](https://huggingface.co/Varossier/kokoro-multi-lang-v1_0-fp16) @ revision `430179eab4a229a3a71ba18832f48740f1fa67cb` — a single `kokoro-multi-lang-v1_0-fp16.tar.bz2` (186,759,983 B; sha256 `09fdba58c33de5694d1346a4d9e2aee33678c6f3d3e8a56e4fb45fdef86ef0dc`): the sherpa-onnx kokoro-multi-lang-v1_0 package with `model.onnx` converted fp32->fp16 (`model.onnx`, `voices.bin`, `tokens.txt`, `lexicon-us-en.txt`, `lexicon-gb-en.txt`, `lexicon-zh.txt`, `date-zh.fst`, `number-zh.fst`, `phone-zh.fst`, `dict/`, `espeak-ng-data/`). Per the owner's "(replace the existing one)" this REPLACES the current fp32 v1_1 package. Correction recorded: Vrossier -> Varossier.
5. **One Model CR can stage files from two HF repositories.** LLMKube 0.11.2, verified from source: the `generic` runtime with `stageModel: true` mounts the whole cache claim read-only at `/models` and injects `LLMKUBE_MODEL_DIR=/models/<cacheKey>`; the `files` list accepts repo-relative entries from `spec.source` plus one absolute `https://` URL entry, staged under its basename; `fileSha256` pins content. `InferenceService` has no `initContainers` field, and `draftModelRef` is llama.cpp/tensorfold/dluth-only — so an init container is not expressible and any tarball extraction must be expressed in the container command.
6. **The ModelRouter cannot carry multipart ASR traffic.** The router proxy buffers and JSON-parses every request body, so multipart `POST /v1/audio/transcriptions` fails before routing (the same limit recorded in ADR-0007's Context item 4), and WebSocket traffic cannot route either. ASR is therefore served direct via ClusterIP (`voice.llmkube.svc.cluster.local:8080`); TTS keeps the router with `backendModelID: kokoro-82m` pinning the outbound model id (field verified in the 0.11.2 CRD).
7. **VRAM budget on the shared 16 GB T4.** ASR fp16 ~4.5-5 GB + Kokoro fp16 ~0.2 GB + ONNX Runtime overhead; inference serialized (`MAX_CONCURRENT_INFERENCE=1`). Time-slicing does not partition VRAM; coexistence with the embed-0.6b/embed-4b/rerank-0.6b slots is a runtime watch item (the abandoned sglang-omni ASR used a ~5.6 GB ceiling, ADR-0007).

## Decision Drivers

- Owner requirement (quoted verbatim in Context): a single voice InferenceService with a single sherpa-onnx process serving both qwen3-asr-1.7b and kokoro-82m; Qwen3-ASR 1.7B FP16 via sherpa-onnx; both model repositories as given (with the verified repo-name correction); the Rust OpenAI wrapper preserved; sglang-omni abandoned ("way too big and bloated").
- Preserve the public TTS interface so existing clients are untouched: router backend `kokoro`, `POST /v1/audio/speech`, and the `MODEL_ALIASES` list from ADR-0004/ADR-0005.
- Add an OpenAI-compatible ASR surface (`POST /v1/audio/transcriptions`) on the same process.
- Pin everything (AGENTS rules 3-4): image digest, fork commit, HF revision SHAs, per-file sha256, the sherpa-onnx prebuilt tarball sha256, and the CUDA base image digest.
- Security first: keep the kokoro security posture exactly (non-root 65536, read-only rootfs, drop ALL capabilities, RuntimeDefault seccomp), keep deny-all egress via the renamed dedicated CNP, no runtime network access.
- No new shared infrastructure: reuse the operator prefetch/staging, the `llmkube-models` PVC, the netpol machinery, and the existing router (AGENTS rules 12-13).
- Bounded VRAM on the shared T4 with serialized inference.
- Reversibility: `git revert` restores the two deleted manifests and the renamed netpol label.

## Scope

In scope: the merge into a single `voice` `Model` + `InferenceService`; the wrapper fork (sherpa-onnx crate bump, new `/v1/audio/transcriptions` endpoint, shared serialization, CUDA image build); the model replacements (fp16 kokoro-multi-lang-v1_0 tarball replacing the fp32 v1_1 package; the luigi000 Qwen3-ASR ONNX export replacing the sglang safetensors path); the netpol label rename; deletion of `models/kokoro.yaml` and `models/qwen3-asr.yaml`; the router `backendModelID` pin; and the supersede/amend relationships to ADR-0004/0005/0007.

Out of scope: llmkube chart/operator version (unchanged at 0.11.2); realtime WebSocket streaming (dropped with sglang-omni — the merged service serves offline transcription only); monitoring beyond documenting the `/metrics` gap; other models, pools, or router backends; client-app wiring; runtime verification results (Follow-Ups).

## Considered Options

Central decision — the serving wrapper (the owner authorized switching "if needed"):

1. Status quo: keep the wintbiit upstream TTS-only server for kokoro and keep sglang-omni for ASR. Rejected by owner directive ("forget the sglang-omni, it is way too big and bloated for just an ASR model"), and two services cannot become the single process the owner asked for.
2. Switch to a different wrapper implementing OpenAI voice APIs. Researched candidates: `prabinlamichhane-cell/voice-service` (Piper+OmniASR, 0 stars, wrong models), `difey/audio_server` (0 stars, unmaintained), `IodeSystems/oidio` (Go, STT-only, CPU-only, TTS planned but not shipped), `anatolykoptev/ox-whisper` (Parakeet-only, CPU-only). k2-fsa publishes no official OpenAI server. None serves Kokoro + Qwen3-ASR behind an OpenAI voice API on CUDA. The switch clause was evaluated and did not apply.
3. Extend the existing wintbiit wrapper in a fork (`ciel-shieru/sherpa-onnx-openai-server`). **(Chosen.)** The only option that preserves the already-deployed Rust OpenAI wrapper and the public TTS interface while adding Qwen3-ASR.

Model staging:

4. Single combined `voice` `Model` with per-file URL origin — repo-relative ASR files from the ASR repo plus one absolute https URL entry for the Kokoro tarball, all sha256-pinned. **(Chosen.)**
5. Two `Model` CRs plus a hardcoded cache-key subpath via `extraVolumes`. Rejected: the cacheKey is the first 16 hex chars of SHA-256(canonical source), so the subpath is fragile across source edits and not declarative.
6. `oci://` pre-staged weights image. Rejected: extra build step with no benefit; the prefetch Job already stages with hash verification and `modelCache.prefetch` gating.

Kokoro tarball extraction:

7. `sh -c` startup wrapper in the InferenceService command. **(Chosen.)** Declarative, auditable, idempotent guard, runs in ~seconds.
8. Rust-side tarball extraction inside the fork. Rejected: re-implements tar/bzip2 in Rust and is harder to audit. Kept as the documented fallback if the image cannot carry tar+bzip2 — it can: the runtime stage adds both.

Router outbound model id for the merged backend:

9. `backendModelID: kokoro-82m` pinning the outbound model id. **(Chosen.)** Keeps `MODEL_ALIASES` byte-identical; TTS clients unchanged.
10. Default outbound = the InferenceService name `voice`. Rejected: would silently change the model id the backend sees and force alias-list churn.

## Decision

We will merge Kokoro TTS and Qwen3-ASR into a single voice service: one llmkube `Model` + `InferenceService` pair named `voice` running a single sherpa-onnx process that serves both Qwen3-ASR-1.7B (FP16 ONNX) and Kokoro-82M (FP16) on the shared Tesla T4 on node sinon. This record SUPERSEDES [ADR-0007](0007-serve-qwen3-asr-realtime-on-the-tesla-t4.md) in its entirety and AMENDS [ADR-0004](0004-serve-kokoro-tts-with-sherpa-onnx-openai-server.md) and [ADR-0005](0005-serve-kokoro-tts-on-the-tesla-t4.md) only in the three areas listed under Related ADRs.

**1. Wrapper (Phase A).** Fork [wintbiit/sherpa-onnx-openai-server](https://github.com/wintbiit/sherpa-onnx-openai-server) (HEAD `933809c23bcc8388ca5eb1dff45b0f3daa6cdaae`; Rust axum; TTS-only: `/healthz`, `/v1/models`, `/v1/audio/speech`) as `ciel-shieru/sherpa-onnx-openai-server` and extend it:

- Bump the sherpa-onnx crate to 2.0.4 (first confirmed Qwen3-ASR support line; Rust `OfflineQwen3ASRModelConfig` re-exported at v2.0.4; example `rust-api-examples/examples/qwen3_asr.rs`).
- Add OpenAI-compatible `POST /v1/audio/transcriptions`: multipart file upload -> ffmpeg decode to 16 kHz mono f32 -> `OfflineRecognizer` decode; `response_format` `json`/`text`; `verbose_json`/`srt`/`vtt` rejected (sherpa-onnx emits no timestamps on this path).
- Share one serialization semaphore between TTS and ASR (one GPU, one process; `MAX_CONCURRENT_INFERENCE=1`), replacing the TTS-only synthesis knob so a long synthesis and a long transcription cannot contend for the T4.
- `/v1/models` lists both alias sets (kokoro aliases + ASR aliases).
- ASR configuration via environment: `ASR_MODEL_DIR`, `ASR_MODEL_ALIASES` (default `qwen3-asr-1.7b,qwen3-asr`), `ASR_MAX_TOTAL_LEN=4096` (overriding the sherpa default of 512, which truncates long turns), `ASR_MAX_NEW_TOKENS=1024` (overriding the default of 128).
- Image `ghcr.io/ciel-shieru/sherpa-onnx-openai-server-image:cuda`, built by the GitHub Actions pipeline in the separate repository `ciel-shieru/sherpa-onnx-openai-server-image` (mirrors the jjgadgets/containers conventions; the owner will copy it into jjgadgets/containers later; per the owner's directive the pipeline lives in a separate repo, not the fork, and the fork's own CI no longer publishes images) against the sherpa-onnx v2.0.4 CUDA 12.x + cuDNN 9.x prebuilt (`sherpa-onnx-v2.0.4-cuda-12.x-cudnn-9.x-onnxruntime1.28.2-linux-x64-gpu.tar.bz2`, sha256-pinned in the Dockerfile), FROM `nvidia/cuda:12.6.3-cudnn-runtime-ubuntu22.04` digest-pinned; the runtime stage adds `tar` + `bzip2` for the Kokoro tarball extraction.

Note: `ciel-shieru` has NO push access to JJGadgets repositories (verified via the GitHub API), so the fork lives under the `ciel-shieru` account; the contribution flow is recorded under Implementation.

**2. Model (Phase B).** One combined `Model` `voice`: `source: hf://luigi000/qwen3-asr-1.7b-onnx-fp16@90c70bc1dfce2456bc0bcdc286ffc2eaff2d7e8b` for the repo-relative ASR files, plus one absolute `https://` URL entry for the Varossier tarball (staged under its basename `kokoro-multi-lang-v1_0-fp16.tar.bz2`), with every LFS file pinned via `fileSha256` — including the tarball sha256 `09fdba58c33de5694d1346a4d9e2aee33678c6f3d3e8a56e4fb45fdef86ef0dc`. Prefetch stages ~4.9 GB total (ASR repo 4,726,697,773 B + tarball 186,759,983 B = 4,913,457,756 B) into the shared `llmkube-models` PVC, pinned to sinon (`prefetchNodeSelector` + `llm.internal` toleration) with `modelCache.prefetch: true` gating the rollout.

**3. InferenceService (Phase B).** `voice`: `runtime: generic`, `stageModel: true`, `replicas: 1`, sinon `nodeSelector` + `llm.internal` toleration, `gpu: 1`, container/service port 8080. The command is an `sh -c` startup wrapper that extracts the Kokoro tarball from the staged cache into `/tmp` (emptyDir, 1Gi) behind an idempotency guard, then `exec`s the server with the TTS model dir pointed at the extracted Kokoro package and `ASR_MODEL_DIR=$(LLMKUBE_MODEL_DIR)`. `MODEL_ALIASES` stays byte-identical: `kokoro,kokoro-82m,tts-1,tts-1-hd,gpt-4o-mini-tts`. Probes mirror kokoro (`GET /healthz` on 8080 for startup/readiness/liveness). Security mirrors kokoro exactly: uid/gid/fsGroup `${APP_UID_LLMKUBE:=65536}`, `runAsNonRoot`, `readOnlyRootFilesystem: true`, `drop: [ALL]`, `allowPrivilegeEscalation: false`, RuntimeDefault seccomp, writable `/tmp` emptyDir, read-only model cache. No `prom.home.arpa/kps` label is set: the server exposes no `/metrics`, so the `llmkube-inference` PodMonitor target for this pod will show down — documented here rather than silently ignored (an optional `/metrics` endpoint is a Follow-Up).

**4. Wiring.** TTS keeps the ModelRouter: the existing `kokoro` backend's `inferenceServiceRef` points at `voice` with `backendModelID: kokoro-82m` pinning the outbound model id (Considered Options 9-10), so `MODEL_ALIASES` stays byte-identical and TTS clients are unchanged. ASR is served direct via ClusterIP `voice.llmkube.svc.cluster.local:8080` (Context item 6: the router cannot proxy multipart). No ModelPool membership (the kokoro pool-less precedent on the T4, ADR-0005).

**5. Network policy.** Rename the pod label `ai.internal/kokoro` -> `ai.internal/voice` across the three places that select it: the `llmkube-router-proxy` egress rule (port 8080), the `llmkube-models` CNP exclusion (`NotIn`), and the dedicated CNP, renamed `llmkube-kokoro` -> `llmkube-voice`, which keeps deny-all egress.

**6. Deletions.** Delete `kube/deploy/apps/llmkube/models/kokoro.yaml` and `kube/deploy/apps/llmkube/models/qwen3-asr.yaml`; the sglang-omni ASR deployment is abandoned per owner directive.

## Implementation

Phase A (fork + image) lands before Phase B (manifests), because the manifests pin the fork image digest that Phase A produces:

1. **Phase A — fork + image.** Create `ciel-shieru/sherpa-onnx-openai-server` from wintbiit HEAD `933809c2...`; implement the ASR endpoint, crate bump to 2.0.4, shared serialization, and `/v1/models` union; build `ghcr.io/ciel-shieru/sherpa-onnx-openai-server-image:cuda` via the GitHub Actions pipeline in the separate repository `ciel-shieru/sherpa-onnx-openai-server-image` (the fork holds the Rust source; the fork's own CI no longer publishes images) against the sha256-pinned sherpa-onnx v2.0.4 CUDA prebuilt on the digest-pinned `nvidia/cuda:12.6.3-cudnn-runtime-ubuntu22.04` base; record the built image digest.
2. **Phase B — manifests.** Add `kube/deploy/apps/llmkube/models/voice.yaml` (combined `Model` + `InferenceService`) with the Phase-A image digest pinned; rename the netpol label `ai.internal/kokoro` -> `ai.internal/voice` (router-proxy egress, `llmkube-models` exclusion, dedicated CNP renamed `llmkube-voice`); point the router `kokoro` backend at `voice` with `backendModelID: kokoro-82m`; delete `models/kokoro.yaml` and `models/qwen3-asr.yaml`.

Push policy: owner confirmation is required before any git push. Biohazard changes push to the `ciel-shieru` fork with a PR against JJGadgets/Biohazard (`ciel-shieru` has no push access to JJGadgets repos — verified via the GitHub API).

## Consequences

Positive:

- One process, one service, one digest pin serving both voice models; one T4 slot instead of two; the sglang-omni image and its ~5.6 GB VRAM ceiling go away.
- The public TTS interface is unchanged (router backend `kokoro`, `/v1/audio/speech`, unchanged `MODEL_ALIASES` via `backendModelID: kokoro-82m`) — TTS clients need no changes.
- A new OpenAI-compatible `POST /v1/audio/transcriptions` surface rides on the same process and the same staging/security machinery.
- Both models run FP16, reducing VRAM versus the previous fp32 Kokoro / BF16-converted ASR paths.
- Everything stays pinned (image digest, fork commit, HF revisions, per-file sha256, sherpa-onnx prebuilt tarball sha256, base image digest); the prefetch Job verifies hashes; the security posture is unchanged from kokoro.

Negative or limiting:

- Realtime WebSocket streaming (`/v1/realtime`) is dropped: the merged service serves offline transcription only (sherpa-onnx `OfflineRecognizer`). This supersedes ADR-0007's realtime surface.
- The fork carries maintenance burden: upstream wintbiit is TTS-only with no other forks, and the crate bump 1.13.2 -> 2.0.4 is a major-version jump to absorb.
- Multipart ASR cannot route through the ModelRouter; ASR clients must use the ClusterIP directly. `verbose_json`/`srt`/`vtt` response formats are unsupported (sherpa-onnx emits no timestamps on this path).
- No `/metrics` endpoint: the `llmkube-inference` PodMonitor target for the voice pod will show down — a documented monitoring gap until an optional `/metrics` endpoint is added (Follow-Up).
- Tarball extraction adds a few seconds of startup and a 1Gi `/tmp` emptyDir dependency; the Kokoro package version changes (v1_1 -> v1_0) and precision changes (fp32 -> fp16) per owner directive.
- Shared 16 GB T4: ~4.5-5 GB ASR + ~0.2 GB Kokoro + ORT overhead, with inference serialized (`MAX_CONCURRENT_INFERENCE=1`); coexistence with embed/rerank slots is a runtime watch item (time-slicing does not partition VRAM).
- Orphaned model cache dirs remain on sinon (~5.1 GB: sglang shards 4,220,320,824 + 478,200,688 B + old kokoro repo 426,586,433 B = 5,125,107,945 B); cleanup is a manual Follow-Up.

Neutral or operational:

- Rollback is `git revert`; the staged model under the new cache key is inert without the service.
- The `voice` service holds one shared T4 slot while running (no pool membership, same as the kokoro precedent).
- The new `Model` source changes the cache key, so the old cache dirs are orphaned rather than reused.

## Links

Upstream sources (verified 2026-12-23):

- Wrapper: https://github.com/wintbiit/sherpa-onnx-openai-server (HEAD `933809c23bcc8388ca5eb1dff45b0f3daa6cdaae`; Rust axum; `/healthz`, `/v1/models`, `/v1/audio/speech`; no forks; sherpa-onnx crate 1.13.2)
- Fork: https://github.com/ciel-shieru/sherpa-onnx-openai-server (Rust source; Qwen3-ASR extension; its own CI no longer publishes images)
- Image pipeline: https://github.com/ciel-shieru/sherpa-onnx-openai-server-image (builds `ghcr.io/ciel-shieru/sherpa-onnx-openai-server-image:cuda`; mirrors jjgadgets/containers conventions, to be copied into jjgadgets/containers by the owner)
- sherpa-onnx v2.0.4 Qwen3-ASR support: Rust `OfflineQwen3ASRModelConfig` re-export; example `rust-api-examples/examples/qwen3_asr.rs`; CUDA prebuilt `sherpa-onnx-v2.0.4-cuda-12.x-cudnn-9.x-onnxruntime1.28.2-linux-x64-gpu.tar.bz2` (sha256-pinned in the Dockerfile)
- ASR model: https://huggingface.co/luigi000/qwen3-asr-1.7b-onnx-fp16 @ `90c70bc1dfce2456bc0bcdc286ffc2eaff2d7e8b` (~4.7 GB; fp32 conv_frontend + fp16 encoder/decoder + tokenizer; Apache-2.0; int8 degradation note: FLEURS Vietnamese WER 5.9 -> 18.3)
- TTS model: https://huggingface.co/Varossier/kokoro-multi-lang-v1_0-fp16 @ `430179eab4a229a3a71ba18832f48740f1fa67cb` (`kokoro-multi-lang-v1_0-fp16.tar.bz2`, 186,759,983 B, sha256 `09fdba58c33de5694d1346a4d9e2aee33678c6f3d3e8a56e4fb45fdef86ef0dc`); owner's `Vrossier/...` URL 404s — repo-name correction Vrossier -> Varossier
- Base image: `nvidia/cuda:12.6.3-cudnn-runtime-ubuntu22.04` (digest-pinned in the fork Dockerfile)
- LLMKube operator mechanics: defilantech/LLMKube chart 0.11.2, verified from source (generic runtime + `stageModel` read-only cache mount at `/models`; `LLMKUBE_MODEL_DIR=/models/<cacheKey>`; two-repo staging with one absolute https URL entry staged under its basename; `fileSha256` pinning; no `initContainers` field; `draftModelRef` llama.cpp/tensorfold/dluth-only; router buffers + JSON-parses bodies; `backendModelID` field in the 0.11.2 CRD)

Repository references:

- Current manifests being merged/replaced: `kube/deploy/apps/llmkube/models/kokoro.yaml`, `kube/deploy/apps/llmkube/models/qwen3-asr.yaml` (both deleted by this record)
- Netpol to rename: `kube/deploy/apps/llmkube/app/netpol.yaml` (`llmkube-router-proxy` egress rule, `llmkube-models` exclusion, `llmkube-kokoro` -> `llmkube-voice` dedicated CNP)
- Router backend to retarget: `kube/deploy/apps/llmkube/models/common.yaml` (`kokoro` backend; `defaultRouteStrategy: BackendNameMatch`)
- Security/staging precedent: `kube/deploy/apps/llmkube/models/kokoro.yaml` (security context, `stageModel`, `$(LLMKUBE_MODEL_DIR)`, probes, deny-all-egress CNP)
- Governance: `AGENTS.md` (rules 3-4, 12-13; Network Policies), `.agents/security.md`, `.agents/networking.md`, `.agents/app-deployment.md`

Related ADRs (this repo has duplicate-numbered ADR files; they are referenced by exact filename and nothing is renumbered):

- SUPERSEDES [ADR-0007](0007-serve-qwen3-asr-realtime-on-the-tesla-t4.md) (Serve Qwen3-ASR-1.7B Realtime Streaming ASR on the Tesla T4) in its entirety: the sglang-omni serving approach, image, packaging, flags, and wiring are abandoned per owner directive. That ADR remains Accepted and untouched; its verified facts about the ModelRouter's multipart/WebSocket limits and the shared-T4 VRAM mechanics still inform this record. The realtime WebSocket surface is replaced by offline multipart transcription.
- AMENDS [ADR-0004](0004-serve-kokoro-tts-with-sherpa-onnx-openai-server.md) (Serve Kokoro 82M TTS with sherpa-onnx-openai-server) and [ADR-0005](0005-serve-kokoro-tts-on-the-tesla-t4.md) (Serve Kokoro 82M TTS on the Tesla T4) ONLY in: (a) the model package — fp32 kokoro-multi-lang-v1_1 (`csukuangfj/kokoro-multi-lang-v1_1`) -> fp16 kokoro-multi-lang-v1_0 (`Varossier/kokoro-multi-lang-v1_0-fp16` tarball); (b) service/Model naming — `kokoro-82m` -> `voice`; (c) the image — wintbiit upstream -> `ciel-shieru` fork with ASR. Everything else in 0004/0005 remains valid: the server choice lineage (wintbiit/sherpa-onnx-openai-server, Rust, generic runtime), the prefetch/staging approach, the MODEL_ALIASES fix, port 8080, the security posture, and the public TTS interface. Both files stay untouched.
- The other numbered ADRs (0002, 0003, 0004-deploy-paca-app, 0004-migrate-flux-local-ci-to-konflate, 0005-expose-github-webhooks-via-envoy-external, 0006, 0007-deploy-caldav-mcp, 0007-rework-paca-deploy, 0008) are unaffected.

## Follow-Ups

- Runtime verification after Flux reconciles (user/cluster step): the prefetch Job stages ~4.9 GB with sha256 verification; the pod lands on sinon; the server log shows the CUDA provider, NOT `CPUExecutionProvider` (the ADR-0004/0005 fallback check); TTS smoke via the router with model `kokoro`; ASR multipart smoke via the ClusterIP with model `qwen3-asr-1.7b`; `/v1/models` lists both alias sets; negative tests: multipart via the router -> 400, unlabeled pod denied, voice pod egress denied; `nvidia-smi` VRAM headroom versus the embed/rerank slots.
- Direct ASR clients carrying `ai.internal/llmkube=allow` also need a narrow egress allowance to the voice service: the opt-in `llmkube-router-proxy-egress` CCNP restricts labeled-pod egress to the router pod only, so egress to `voice.llmkube.svc.cluster.local:8080` is dropped without it. A shared narrow egress allowance for voice clients is an owner decision.
- Manual cleanup of orphaned cache dirs on sinon (old fp32 kokoro + sglang safetensors, ~5.1 GB).
- Optional future `/metrics` endpoint in the wrapper to restore the PodMonitor scrape.
- Upstream PR candidates to wintbiit/sherpa-onnx-openai-server: the ASR endpoint and the tar+bzip2 runtime stage.
- Implementation tracking lives outside this ADR (manifest changes under `kube/deploy/apps/llmkube/models/`, netpol edits in `kube/deploy/apps/llmkube/app/netpol.yaml`, router backend edit in `kube/deploy/apps/llmkube/models/common.yaml`).
- No follow-up ADR is expected unless the merge, the wrapper, or the wiring changes; any such change would supersede or amend this record via a new ADR.
