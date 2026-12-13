# ADR-0004: Serve Kokoro 82M TTS with sherpa-onnx-openai-server

## Status

Accepted

## Date

2026-12-14

## Deciders

Repo owner (JJGadgets / jj) directed the replacement via the task objective: "deploy kokoro 82M TTS using https://github.com/wintbiit/sherpa-onnx-openai-server instead of the current kokoro 82M implementation in this repo". The agent documented the implementation decision for traceability. The CPU + int8 placement is the implemented default, not an owner-ratified hardware choice — the owner was asked to confirm CPU vs GPU and has not yet answered (see Follow-Ups).

## Context

The biohazard cluster serves Kokoro 82M text-to-speech from `kube/deploy/apps/llmkube/models/kokoro.yaml`: a llmkube `Model` + `InferenceService` named `kokoro-82m` running `ghcr.io/remsky/kokoro-fastapi-gpu:v0.10.0-cu126` (digest-pinned), a PyTorch/CUDA image with the Kokoro v1.0 weights baked in (`prefetch: false`, `DOWNLOAD_MODEL=false`), one shared Tesla T4 GPU on node sinon, container port 8880, endpoint `POST /v1/audio/speech`. ModelRouter `llmkube-router` (`kube/deploy/apps/llmkube/models/common.yaml`) exposes it as backend `kokoro` under `defaultRouteStrategy: BackendNameMatch`; clients send `model: "kokoro"` to the router, which matches backend `kokoro` and rewrites the request body's model field to the backend's outbound model (the InferenceService name `kokoro-82m` for generic runtimes) before forwarding.

The owner directed replacing this implementation with [wintbiit/sherpa-onnx-openai-server](https://github.com/wintbiit/sherpa-onnx-openai-server). Upstream facts (verified against the repository on 2026-12-14): the server is written in Rust on sherpa-onnx v1.13.2 Kokoro OfflineTts; it exposes `GET /healthz`, `GET /v1/models`, and `POST /v1/audio/speech` (OpenAI speech schema); it has no releases or tags, and its CI publishes `ghcr.io` images on every push to `main`; the `:latest` tag is stale (never updated by the current CI).

Three standing constraints shape the replacement:

1. **GPU scarcity.** The large LLMs already consolidated on the AMD R9700 via DRA resource claims (`kube/deploy/apps/llmkube/models/resourceclaim-r9700.yaml`, the radiance models). The shared Tesla T4 on sinon is the scarce accelerator, and Kokoro 82M is small enough to serve from CPU. Upstream recommends int8 for CPU deployments, and upstream RTF benchmarks (fp32 Kokoro multi-lang at RTF 3.2-7.6 on a Raspberry Pi 4 depending on thread count) show a server CPU handles int8 Kokoro 82M comfortably faster than real time.
2. **Default-deny egress.** The operator-managed prefetch Jobs run under the `llmkube-model-prefetch` CiliumNetworkPolicy (`kube/deploy/apps/llmkube/app/netpol.yaml`), whose egress allows only Hugging Face domains on 443. Staging weights from the k2-fsa sherpa-onnx GitHub release would be impossible without a netpol change, which was rejected.
3. **Renovate-managed pinning.** Repo convention pins app images with digests (`image.tag: version@sha256:...`) and Renovate advances them (`docker:pinDigests`, `:automergeDigest`); the precedent is `ghcr.io/ggml-org/llama.cpp:server-cuda12@sha256:...` in `kube/deploy/apps/llmkube/models/qwen3-tts.yaml`.

No prior ADR governs Kokoro TTS; this is the initial record for the topic.

## Decision Drivers

- Owner directive to replace the current kokoro-fastapi-gpu implementation with sherpa-onnx-openai-server.
- Free the shared Tesla T4 GPU slot for the workloads that need it; active NVIDIA consumers should drop to embed + rerank.
- Preserve the public interface for existing clients: router backend `kokoro`, `POST /v1/audio/speech`, Model/InferenceService name `kokoro-82m`.
- Supply-chain hygiene: digest-pinned image that Renovate can advance; model pinned by full HF revision SHA.
- Least-privilege network posture: no netpol changes beyond the two port edits; model staging only through the already-allowed HF domains.
- Minimal runtime footprint: no PyTorch/CUDA dependency for an 82M-parameter model.
- Reversibility: `git revert` must restore the previous manifests cleanly.

## Scope

In scope: the replacement server, image pin, model and quantization, model staging, serving environment, container port, the two Cilium port edits, and the preserved public interface.

Out of scope: ModelRouter backend configuration (unchanged), implementation of the GPU variant (documented below but not implemented), runtime verification results (tracked in Follow-Ups), and any change to other llmkube models.

## Considered Options

1. Status quo: keep `remsky/kokoro-fastapi-gpu` on the shared Tesla T4.
2. sherpa-onnx-openai-server on CPU with the int8 multi-lang model, prefetch-staged from Hugging Face. **(Chosen.)**
3. sherpa-onnx-openai-server on GPU with the fp32 multi-lang model (fully specified, not implemented — pending owner confirmation).
4. `:latest` image tag, or commit-pinned `cpu-<sha>` tags.
5. Model weights staged from the k2-fsa sherpa-onnx GitHub release assets.

## Decision

We will replace the kokoro-fastapi-gpu deployment with [wintbiit/sherpa-onnx-openai-server](https://github.com/wintbiit/sherpa-onnx-openai-server) at commit `933809c23bcc8388ca5eb1dff45b0f3daa6cdaae`, served on CPU with the int8 multi-lang Kokoro model, staged by operator-managed prefetch into the shared `llmkube-models` PVC.

**Image.** `ghcr.io/wintbiit/sherpa-onnx-openai-server:cpu@sha256:b8b41895cca25f3c2fbcc5250f5b1768162e65874b19748138de193525366df2` — moving tag plus digest, matching repo precedent and Renovate's `docker:pinDigests`/`:automergeDigest` behaviour. The `:cpu` image is debian bookworm-slim based with sherpa-onnx CPU shared libs; no CUDA/PyTorch.

**Model.** `kokoro-int8-multi-lang-v1_1` (int8, Chinese + English, 103 speakers) from HF `csukuangfj/kokoro-int8-multi-lang-v1_1` @ revision `1355334be009ccce397060ee639a874137a128fa` — the official mirror of the k2-fsa sherpa-onnx tts-models release, published by the sherpa-onnx maintainer. The `Model` stages 256 files (~185 MiB) via the `files` list: `model.int8.onnx`, `voices.bin`, `tokens.txt`, `lexicon-us-en.txt`, `lexicon-zh.txt`, plus the globs `espeak-ng-data/*`, `espeak-ng-data/lang/*`, `espeak-ng-data/lang/*/*`. Deliberately excluded: `dict/` (sherpa-onnx kokoro ignores `dict_dir` since v1.12.15), `date-zh.fst`/`number-zh.fst`/`phone-zh.fst` (the server never sets `rule_fsts`, so they cannot load), `lexicon-gb-en.txt` (never inferred), `espeak-ng-data/voices/!v/` (espeak-ng demo voices; one path contains a space that the generated curl downloader cannot fetch), and `LICENSE`/`README`/`.gitattributes`. Pinning is by full HF revision SHA: globs forbid `fileSha256` (the CRD rejects glob entries with a sha map at admission), following the radiance precedent of revision-only pinning.

**Serving.** llmkube runtime `generic`, image entrypoint only, `stageModel: true` (the operator injects `LLMKUBE_MODEL_DIR` before user env). Environment:

- `MODEL_DIR=$(LLMKUBE_MODEL_DIR)`
- `KOKORO_MODEL_FILE=model.int8.onnx` — the package names the int8 file differently from the server default `model.onnx`.
- `MODEL_ALIASES=kokoro,kokoro-82m,tts-1,tts-1-hd,gpt-4o-mini-tts` — the router rewrites the request's model field to `kokoro-82m` for this generic-runtime backend, and the server rejects unknown model names, so the alias list must include `kokoro-82m` (and `kokoro` for direct-name compatibility).
- `SHERPA_ONNX_PROVIDER=cpu`, `SHERPA_ONNX_NUM_THREADS=4`, `MAX_CONCURRENT_SYNTHESIS=1`.
- `HOME`, `XDG_CACHE_HOME`, `TMPDIR=/tmp` — read-only rootfs; espeak-ng temps.

No `OPENAI_API_KEY`: LLMKube's router does not forward backend API keys, so authentication is not available at the backend; isolation is Cilium-only (ingress only from the router, deny-all egress).

**Port.** 8080 — the server's default `BIND_ADDR`, the generic runtime `DefaultPort`, and the sibling `qwen3-tts` precedent. Moving from 8880 requires exactly two Cilium port edits in `kube/deploy/apps/llmkube/app/netpol.yaml`: the `llmkube-router-proxy` egress rule for `ai.internal/kokoro` pods, and the `llmkube-kokoro` CNP ingress rule.

**Hardware and resources.** CPU only. `cpu` request "1" (the llmkube CRD has no CPU-limit field), memory request 512Mi / limit 1Gi. The pod runs on node sinon with no GPU resources.

**Public interface preserved.** Model/InferenceService name `kokoro-82m`, router backend `kokoro`, endpoint path `/v1/audio/speech`, pod label `ai.internal/kokoro: "true"`. Voices: the server defaults to alloy/echo/fable/onyx/nova/shimmer (speaker ids 0-5); `VOICE_MAP_JSON` is the documented escape hatch for Kokoro-native voice names (`af_heart` etc.) if clients need them. Formats: mp3 (default), wav, pcm, flac; opus/aac/streaming/custom voices are unsupported.

**Security posture unchanged.** uid/gid/fsGroup `${APP_UID_LLMKUBE:=65536}`, `runAsNonRoot`, `readOnlyRootFilesystem`, drop ALL capabilities, RuntimeDefault seccomp, writable `/tmp` emptyDir, model cache mounted read-only, the dedicated deny-all-egress `llmkube-kokoro` CiliumNetworkPolicy, and ingress only from the router.

**GPU alternative (documented, not implemented).** `ghcr.io/wintbiit/sherpa-onnx-openai-server:cuda@sha256:a2e191e1e74996740b2e35b00ac3ff9c4344dc950d6168057dc6c3291978d2e7` + fp32 `kokoro-multi-lang-v1_1` @ `423bfb9ccd6a66115a76602a9630ffea265ae176` + `gpu: 1` hardware — re-occupies one shared T4 slot.

## Rationale

- The owner's directive names the server; the open question was how to place it. CPU placement frees the shared Tesla T4 slot, the scarcest accelerator in the cluster, with no expected quality loss for an 82M-parameter model: upstream recommends int8 for CPU deployments, and upstream RTF benchmarks (fp32 Kokoro multi-lang at RTF 3.2-7.6 on a Raspberry Pi 4 depending on thread count) leave large headroom for int8 on a server CPU. After the move, active NVIDIA consumers drop to embed + rerank.
- Moving tag + digest is the repo's established pinning convention (llama.cpp precedent) and the only scheme Renovate can advance: upstream has no releases or tags, so a commit-pinned `cpu-<sha>` tag would be immutable forever, and `:latest` is stale because the current CI never updates it. Both were rejected.
- The HF mirror is required, not optional: the prefetch netpol allows only HF domains, and a netpol change to reach GitHub release assets was rejected as unjustified scope. The mirror is authoritative (published by the sherpa-onnx maintainer) and pinning by full revision SHA matches the radiance precedent.
- Revision-SHA pinning rather than `fileSha256` is forced by the file list: the CRD rejects `fileSha256` entries for globs at admission, and the espeak-ng data tree needs globs.
- `MODEL_ALIASES` is required because the router rewrites the request's model field to the backend's outbound model (`kokoro-82m` for this generic-runtime backend) and the server rejects unknown model names; without `kokoro-82m` and `kokoro` in the alias list, every existing client request fails with 400.
- `KOKORO_MODEL_FILE` is required because the int8 package names its weight file `model.int8.onnx` while the server defaults to `model.onnx`.
- Preserving the public interface (names, backend, path, label) means zero client changes and exactly two netpol port edits.
- The decision is reversible: `git revert` restores the previous manifests, and the old model never staged anything into the PVC, so there is no cache state to unwind.

## Consequences

Positive:

- One shared Tesla T4 GPU slot freed; active NVIDIA consumers drop to embed + rerank.
- ~185 MiB int8 model footprint instead of a heavy CUDA/PyTorch image with baked-in weights.
- Lighter runtime: Rust + sherpa-onnx, no torch; faster cold start and smaller supply-chain surface.
- Image is digest-pinned and Renovate-advanceable under the existing `docker:pinDigests`/`:automergeDigest` rules.
- Public API unchanged: router backend `kokoro`, `/v1/audio/speech`, service names, and pod label all preserved; no client edits.

Negative or limiting:

- No opus/aac output, no streaming, no custom voices beyond the 6 default speakers (mitigation: `VOICE_MAP_JSON` escape hatch for Kokoro-native voice names).
- Chinese number/date/phone normalization is unavailable: the excluded `.fst` rule files cannot load because the server never sets `rule_fsts`.
- CPU synthesis latency is unverified until the runtime check in Follow-Ups; expected to be comfortably faster than real time based on upstream benchmarks, but not yet measured on this cluster.
- Brief TTS outage during rollout: the pod is recreated, and the model Kustomization and the app Kustomization reconcile independently, so ordering is not guaranteed.
- Prefetch of 256 small files takes minutes on first reconcile.

Neutral or operational:

- Rollback is `git revert`: the previous manifests come back cleanly; the old model never staged anything into the PVC, so no cache state to unwind.
- The security posture is unchanged from the current deployment (same uid, read-only rootfs, dropped capabilities, deny-all egress, router-only ingress).
- No backend API key exists or is needed; the router does not forward backend keys, and Cilium isolation is the only access control.
- Resources: cpu request "1" with no CPU limit (CRD has no CPU-limit field); memory 512Mi request / 1Gi limit; runtime RSS verification is a Follow-Up.

## Pros and Cons of the Options

### 1. Status quo: kokoro-fastapi-gpu on the Tesla T4

- Pros: no change; GPU acceleration already working.
- Cons: contradicts the owner's explicit directive; occupies a scarce shared T4 slot for an 82M model; heavy PyTorch/CUDA image with baked-in weights and no prefetch.
- Rejected: the requirement is the replacement itself.

### 2. sherpa-onnx-openai-server on CPU with int8 model (chosen)

- Pros: satisfies the directive; frees the T4 slot; ~185 MiB int8 footprint; Rust runtime; digest-pinned and Renovate-advanceable; staging works within the existing HF-only prefetch netpol; fully reversible.
- Cons: no opus/aac/streaming; 6 voices by default; no Chinese rule-fst normalization; CPU latency unverified until the runtime check.
- Chosen: best fit for every decision driver.

### 3. sherpa-onnx-openai-server on GPU with fp32 model

- Pros: maximum synthesis speed; fp32 quality; fully specified above (`:cuda` image digest + fp32 model revision + `gpu: 1`).
- Cons: re-occupies one shared Tesla T4 slot, which is the scarce resource this replacement is meant to relieve; larger image and weights.
- Not implemented: the owner was asked to confirm CPU vs GPU and has not answered (confirmation question timed out). CPU + int8 is the implemented default; if the owner later chooses GPU, this record must be amended or superseded before/while switching the image and model (see Follow-Ups).

### 4. `:latest` tag or commit-pinned `cpu-<sha>` tags

- Pros: `:latest` needs no digest maintenance; commit-pinned tags are immutable.
- Cons: `:latest` is stale (never updated by the current CI) so it silently regresses the supply chain; commit-pinned tags can never be advanced by Renovate because upstream publishes no versioned tags, breaking the repo digest-update convention.
- Rejected on supply-chain and Renovate-compatibility grounds.

### 5. Model weights from the k2-fsa GitHub release

- Pros: the canonical upstream release location.
- Cons: the `llmkube-model-prefetch` netpol allows only HF domains on 443, so GitHub release downloads are impossible without a netpol change; the csukuangfj HF mirror is the official mirror published by the sherpa-onnx maintainer.
- Rejected: a netpol change was not justified for this decision.

## Links

Upstream sources (verified 2026-12-14):

- Server: https://github.com/wintbiit/sherpa-onnx-openai-server (commit `933809c23bcc8388ca5eb1dff45b0f3daa6cdaae`; sherpa-onnx v1.13.2 Kokoro OfflineTts; no releases/tags; CI publishes ghcr.io images on main pushes)
- Model (int8, chosen): https://huggingface.co/csukuangfj/kokoro-int8-multi-lang-v1_1 @ `1355334be009ccce397060ee639a874137a128fa` (official mirror of the k2-fsa sherpa-onnx tts-models release)
- Model (fp32, GPU alternative): https://huggingface.co/csukuangfj/kokoro-multi-lang-v1_1 @ `423bfb9ccd6a66115a76602a9630ffea265ae176`
- Original release source: https://github.com/k2-fsa/sherpa-onnx/releases (tts-models)
- RTF benchmarks: sherpa-onnx TTS pre-trained-models RTF table, https://k2-fsa.github.io/sherpa/onnx/tts/pretrained_models/rtf.html (kokoro-multi-lang-v1_0 fp32: RTF 7.635/4.470/3.430/3.191 at 1/2/3/4 threads on a Raspberry Pi 4 Model B Rev 1.5)

Repository references:

- Current deployment being replaced: `kube/deploy/apps/llmkube/models/kokoro.yaml`
- ModelRouter backends and routing: `kube/deploy/apps/llmkube/models/common.yaml`
- Prefetch netpol (HF-only egress) and the two port edits: `kube/deploy/apps/llmkube/app/netpol.yaml`
- Sibling TTS precedent (port 8080, `/v1/audio/speech`, digest-pinned llama.cpp image): `kube/deploy/apps/llmkube/models/qwen3-tts.yaml`
- Revision-pinning precedent and shared model cache: `kube/deploy/apps/llmkube/models/qwen3.8-27b-radiance.yaml`, `kube/deploy/apps/llmkube/models/common.yaml` (`llmkube-models` PVC)
- GPU consolidation context (AMD R9700 DRA claims): `kube/deploy/apps/llmkube/models/resourceclaim-r9700.yaml`
- Security posture: `AGENTS.md`, `.agents/security.md`, `.agents/networking.md`

Related ADRs:

- No prior ADR governs Kokoro TTS; this is the initial record for the topic. ADR-0001 (gVisor), ADR-0002, and ADR-0003 (web-search MCP providers) are unaffected.

## Follow-Ups

- **Owner confirmation of CPU vs GPU placement is outstanding.** The confirmation question timed out without an answer. CPU + int8 is the implemented default and must not be treated as owner-ratified. The GPU variant is fully specified above. If the owner later chooses GPU, amend or supersede this record before/while switching the image (`:cuda` digest) and model (fp32 revision) — do not edit this record after the fact.
- Runtime verification after Flux reconciles: Model Ready and prefetch job logs clean; pod Running on sinon with no GPU resources; server log shows the CPU provider; end-to-end `POST /v1/audio/speech` with `model: kokoro`, voice alloy, from a pod labeled `ai.internal/llmkube=allow`; negative tests: unknown model/voice returns 400, unlabeled pod denied by Cilium; `kubectl top pod` RSS under 1Gi; `nvidia.com/gpu` consumers back to embed + rerank only.
- Implementation tracking lives outside this ADR (manifest changes under `kube/deploy/apps/llmkube/models/kokoro.yaml` and `kube/deploy/apps/llmkube/app/netpol.yaml`).
- No follow-up ADR is expected unless the hardware choice changes or the server is replaced; any such change would amend or supersede this record via a new ADR.
