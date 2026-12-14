# ADR-0005: Serve Kokoro 82M TTS on the Tesla T4

## Status

Accepted

## Date

2026-12-14

## Deciders

Repo owner (JJGadgets / jj). Exact instruction: "I want it back on the Tesla T4, with as little system RAM used as possible (since the model is supposed to already be in VRAM and operate mostly from there)." This answers the CPU-vs-GPU confirmation that ADR-0004 left unanswered in its Follow-Ups. The agent documented the decision for traceability.

## Amends

Amends [ADR-0004](0004-serve-kokoro-tts-with-sherpa-onnx-openai-server.md) (Serve Kokoro 82M TTS with sherpa-onnx-openai-server). This record supersedes ONLY ADR-0004's hardware-placement decision — CPU + int8 — and the sizing/env details tied to it (image variant, model revision and quantization, GPU resources, CPU/memory sizing, provider/thread environment). Every other part of ADR-0004 remains valid: the server choice (wintbiit/sherpa-onnx-openai-server), the operator-managed prefetch/staging approach with globs and exclusions, the MODEL_ALIASES/router-rewrite fix (list kokoro,kokoro-82m,tts-1,tts-1-hd,gpt-4o-mini-tts, commit b370e47e0), port 8080, the two netpol port edits, the security posture, the preserved public interface, and the file-set exclusions. ADR-0004 is immutable and stays Accepted; its Follow-Ups explicitly anticipated this: "If the owner later chooses GPU, amend or supersede this record before/while switching the image and model."

## Context

ADR-0004 replaced kokoro-fastapi-gpu with sherpa-onnx-openai-server on CPU using int8 weights, freeing the shared Tesla T4 slot on sinon. The owner's CPU-vs-GPU confirmation timed out, so CPU + int8 was the implemented default rather than an owner-ratified choice, and ADR-0004's Follow-Ups recorded the GPU variant (`:cuda` image + fp32 model + `gpu: 1`) as fully specified but not implemented.

The owner has now answered (2026-12-14, exact words): "I want it back on the Tesla T4, with as little system RAM used as possible (since the model is supposed to already be in VRAM and operate mostly from there)."

Facts verified live by the agent on 2026-12-14 (see Links):

1. **CUDA image.** `ghcr.io/wintbiit/sherpa-onnx-openai-server:cuda@sha256:a2e191e1e74996740b2e35b00ac3ff9c4344dc950d6168057dc6c3291978d2e7` — the live GHCR docker-content-digest matches. The image is based on `nvidia/cuda:12.6.3-cudnn-runtime-ubuntu22.04` and links the official sherpa-onnx v1.13.2 CUDA 12.x + cuDNN 9.x shared GPU prebuilt libraries; the upstream README names this as the pairing for the `:cuda` image ("Use the normal precision package for the `:cuda` image unless image/disk size is the priority").
2. **Model.** fp32 `kokoro-multi-lang-v1_1` from HF `csukuangfj/kokoro-multi-lang-v1_1` @ revision `423bfb9ccd6a66115a76602a9630ffea265ae176` — the HF API confirms the revision is current. `model.onnx` is 325,561,476 bytes and IS the server default model filename, so ADR-0004's `KOKORO_MODEL_FILE=model.int8.onnx` override is removed. Same 378-file layout as the int8 package: the same staging globs and exclusions apply (256 staged files, ~380 MiB including the larger model).
3. **Hardware precedent.** The previous T4 deployment (kokoro-fastapi-gpu; commits `de61b16fc` "feat(llmkube): deploy Kokoro TTS on the Tesla T4" and `8014b63dd` "fix(kokoro): reduce RAM usage") used resources `{gpu: 1, cpu: "10m", memory: 200Mi, memoryLimit: 2Gi}` and env `NVIDIA_DRIVER_CAPABILITIES=compute,utility` + `CUDA_CACHE_PATH=/tmp/.nv`; `8014b63dd` added the repo's own RAM-reduction knobs (`MALLOC_ARENA_MAX=2`, `MALLOC_TRIM_THRESHOLD_=131072`, `OMP_NUM_THREADS=1`, plus MKL/OPENBLAS/TOKENIZERS vars for the PyTorch runtime).
4. **T4 compatibility and residual risk.** The cluster already runs CUDA 12.6 workloads on this T4 (the previous kokoro deployment); the T4 is compute capability 7.5 (Turing), within CUDA 12.x + cuDNN 9.x support. Residual risk: the compiled arch list of the k2-fsa sherpa-onnx CUDA prebuild is not documented in-repo. The upstream README documents the fallback check: if the CUDA image logs `Available providers: CPUExecutionProvider`, the binary is not linked against GPU sherpa-onnx libraries. This check is the primary runtime verification item (see Follow-Ups).

## What This Record Changes and What Stands

Changes (supersedes ADR-0004 hardware placement):

- Hardware: GPU — one shared time-sliced Tesla T4 slot on sinon (`gpu: 1`) — instead of CPU-only. This re-occupies the slot ADR-0004's CPU rationale freed; NVIDIA consumers become embed + rerank + kokoro, while large LLMs stay on the AMD R9700.
- Image: `:cuda@sha256:a2e191e1...` instead of `:cpu@sha256:b8b41895...`.
- Model: fp32 `kokoro-multi-lang-v1_1` @ `423bfb9c...` instead of int8 @ `1355334b...`; `KOKORO_MODEL_FILE` removed (`model.onnx` is the server default and the fp32 package filename).
- Resources: `gpu: 1`, cpu request `"10m"`, memory request 200Mi, memoryLimit 2Gi — the tuned T4 precedent — instead of ADR-0004's cpu `"1"`, memory 512Mi / 1Gi.
- Env: adds `NVIDIA_DRIVER_CAPABILITIES=compute,utility`, `CUDA_CACHE_PATH=/tmp/.nv`, `MALLOC_ARENA_MAX=2`, `MALLOC_TRIM_THRESHOLD_=131072`, `OMP_NUM_THREADS=1`; `SHERPA_ONNX_NUM_THREADS=1` (GPU does the compute; ADR-0004 used 4); ADR-0004's `SHERPA_ONNX_PROVIDER=cpu` becomes `SHERPA_ONNX_PROVIDER=cuda`, stated explicitly on the manifest (the `:cuda` image bakes `ENV SHERPA_ONNX_PROVIDER=cuda` via its default build arg and config.rs defaults to `cuda`, so omission would also work — see Rationale). The `MKL_NUM_THREADS`/`OPENBLAS_NUM_THREADS`/`TOKENIZERS_PARALLELISM` knobs and `HF_HUB_OFFLINE` from the pre-replacement kokoro-fastapi-gpu manifest are not carried over: the Rust/ORT runtime does not link MKL/OpenBLAS, and the server does no Hugging Face access at serve time (staging happens in the prefetch job).

Stands (unchanged from ADR-0004):

- Server: wintbiit/sherpa-onnx-openai-server, runtime `generic`, image entrypoint only, `stageModel: true`.
- Staging: operator-managed prefetch from HF at the pinned revision into the shared `llmkube-models` PVC; globs and exclusions identical (`dict/`, `date-zh.fst`/`number-zh.fst`/`phone-zh.fst`, `lexicon-gb-en.txt`, espeak-ng demo voices, `LICENSE`/`README`/`.gitattributes`); pinning by full HF revision SHA.
- `MODEL_ALIASES=kokoro,kokoro-82m,tts-1,tts-1-hd,gpt-4o-mini-tts` (the router rewrites the request's model field to the backend's outbound model — `kokoro-82m` for this generic-runtime backend — and the server rejects unknown model names, so the alias list must include `kokoro-82m` and `kokoro`; this is ADR-0004's F-1 fix, commit b370e47e0).
- Port 8080 and the two Cilium port edits (`llmkube-router-proxy` egress rule, `llmkube-kokoro` CNP ingress rule).
- Public interface: `kokoro-82m`, backend `kokoro`, `/v1/audio/speech`, pod label `ai.internal/kokoro: "true"`; voices alloy/echo/fable/onyx/nova/shimmer with `VOICE_MAP_JSON` escape hatch; formats mp3/wav/pcm/flac (no opus/aac/streaming).
- Security posture: uid/gid/fsGroup `${APP_UID_LLMKUBE:=65536}`, runAsNonRoot, readOnlyRootFilesystem, drop ALL capabilities, RuntimeDefault seccomp, writable /tmp emptyDir, read-only model cache, deny-all-egress CNP, router-only ingress. No backend API key (the router does not forward keys; isolation is Cilium-only).

## Decision Drivers

- Owner directive (exact words quoted in Deciders): back on the Tesla T4, with system RAM minimized because the model should live in VRAM.
- Fastest synthesis path (GPU) and fp32 quality — the upstream-recommended pairing for the `:cuda` image.
- Preserve every ADR-0004 decision that is not tied to placement.
- Minimize host-RAM footprint using proven knobs: the tuned T4 precedent plus the repo's allocator/thread tuning.
- Honest accounting of GPU scarcity: the shared T4 slot is re-occupied; the owner chose this explicitly.
- Reversibility: `git revert` restores ADR-0004; int8/CPU remains the documented fallback.

## Considered Options

1. Keep ADR-0004's CPU + int8 placement (status quo before this record; the owner's answer rejects it).
2. GPU on the Tesla T4 with the fp32 model and RAM-minimized sizing/env. **(Chosen.)**
3. GPU with ADR-0004's sizing carried over (cpu `"1"`, memory 512Mi / 1Gi, 4 synthesis threads). Rejected: the owner asked for minimal system RAM; the tuned precedent (200Mi request / 2Gi cap, 1 thread) is proven on this exact GPU slot and reserves less host RAM.

## Decision

We will serve `kokoro-82m` from a GPU on the shared Tesla T4 on sinon using the fp32 model, with a host-RAM-minimized footprint:

- Image: `ghcr.io/wintbiit/sherpa-onnx-openai-server:cuda@sha256:a2e191e1e74996740b2e35b00ac3ff9c4344dc950d6168057dc6c3291978d2e7` (moving tag + digest, Renovate-advanceable, same convention as ADR-0004).
- Model: fp32 `kokoro-multi-lang-v1_1`, HF `csukuangfj/kokoro-multi-lang-v1_1` @ `423bfb9ccd6a66115a76602a9630ffea265ae176`; staged by the same prefetch (256 files, ~380 MiB); `KOKORO_MODEL_FILE` removed (`model.onnx` is the server default).
- Hardware: `hardware.accelerator: cuda`, `gpu: 1` — one shared time-sliced T4 slot on sinon (nodeSelector and tolerations unchanged).
- Resources: `gpu: 1`, cpu request `"10m"` (the engine runs on GPU; the llmkube CRD has no CPU-limit field), memory request 200Mi (scheduler reservation), memoryLimit 2Gi (a cap, not a reservation — kept from the tuned precedent so the load-time host buffer peak cannot OOM-kill the pod).
- Env: `MODEL_DIR=$(LLMKUBE_MODEL_DIR)`; `MODEL_ALIASES=kokoro,kokoro-82m,tts-1,tts-1-hd,gpt-4o-mini-tts`; `MAX_CONCURRENT_SYNTHESIS=1`; `SHERPA_ONNX_PROVIDER=cuda`; `SHERPA_ONNX_NUM_THREADS=1`; `HOME`/`XDG_CACHE_HOME`/`TMPDIR=/tmp`; `NVIDIA_DRIVER_CAPABILITIES=compute,utility`; `CUDA_CACHE_PATH=/tmp/.nv`; `MALLOC_ARENA_MAX=2`; `MALLOC_TRIM_THRESHOLD_=131072`; `OMP_NUM_THREADS=1`.

System-RAM rationale (owner requirement): the weights live in VRAM (~380 MiB for the fp32 model + voices + ORT overhead; the T4 has 16 GB), so the host-RAM footprint stays small: a 200Mi scheduler reservation, glibc allocator arenas capped (`MALLOC_ARENA_MAX=2`, `MALLOC_TRIM_THRESHOLD_=131072`), and CPU-side threads capped (`OMP_NUM_THREADS=1`, `SHERPA_ONNX_NUM_THREADS=1`).

## Rationale

- The owner's answer resolves ADR-0004's outstanding Follow-Up. GPU is the fastest synthesis path, and fp32 is the upstream-recommended pairing for the `:cuda` image (README: "Use the normal precision package for the `:cuda` image unless image/disk size is the priority").
- RAM minimization is achieved by keeping the weights in VRAM and reusing proven repo knobs: the tuned 200Mi/2Gi sizing and the allocator/thread vars from `8014b63dd`. The MKL/OPENBLAS/TOKENIZERS vars are dropped because the Rust/ORT runtime does not link them; `HF_HUB_OFFLINE` is dropped because the server does no HF access at serve time (staging happens in the prefetch job).
- ADR-0004's explicit `SHERPA_ONNX_PROVIDER=cpu` becomes `SHERPA_ONNX_PROVIDER=cuda`, stated explicitly rather than omitted: the `:cuda` image bakes `ENV SHERPA_ONNX_PROVIDER=cuda` (Dockerfile default build arg `DEFAULT_PROVIDER=cuda`) and config.rs defaults to `cuda`, so omission would work, but an explicit entry matches ADR-0004's explicit-provider approach for the cpu variant, documents the GPU requirement on the manifest, and keeps the setting stable if the image ever changes its baked default. Keeping `cpu` would force CPU execution and defeat the decision. The runtime check that the log shows a CUDA provider, not `CPUExecutionProvider`, remains the primary verification.
- T4 compatibility: CUDA 12.6 already runs on this T4; Turing (capability 7.5) is within CUDA 12.x + cuDNN 9.x support. The residual risk — the prebuild's compiled arch list — is covered by the README's documented fallback check: the log must show a CUDA provider, not `CPUExecutionProvider`.
- Honest accounting: this re-occupies one shared T4 slot, reversing the slot freed by ADR-0004's CPU rationale. The owner chose this explicitly; the consequence is recorded rather than hidden.
- Reversible: `git revert` restores ADR-0004's CPU manifests; no PVC state must be unwound beyond the re-staged fp32 model under the new cache key. The int8/CPU variant remains the documented fallback.

## Consequences

Positive:

- Fastest synthesis path (GPU); fp32 quality, the upstream-recommended pairing for the `:cuda` image.
- Host-RAM footprint minimized per the owner's requirement: ~380 MiB of weights in VRAM (of 16 GB), a 200Mi scheduler reservation, allocator/thread knobs capped.
- Public interface and every ADR-0004 non-placement decision unchanged; zero client edits.
- Rollback is `git revert`; no PVC state to unwind beyond the re-staged fp32 model under the new cache key.

Negative or limiting:

- Re-occupies one shared Tesla T4 slot: embed + rerank + kokoro now share sinon's NVIDIA time-sliced slots (ADR-0004's CPU rationale had freed the slot; the owner explicitly chose GPU back). GPU slot contention under concurrent load is a watch item.
- ~380 MiB staged instead of ~185 MiB (larger fp32 weights).
- CUDA-provider fallback risk on Turing: if the prebuild lacks sm_75, ORT falls back to `CPUExecutionProvider`; the runtime check must confirm the CUDA provider, and if it does not, the T4 slot/CUDA path must be revisited.

Neutral or operational:

- The int8 model remains the documented CPU fallback if the owner ever wants the T4 slot back (ADR-0004 option 2): switching back is an image/model/resources/env change, no structural change.
- The security posture is unchanged from ADR-0004 and from the pre-replacement deployment.
- No backend API key; Cilium-only isolation.

## Pros and Cons of the Options

### 1. Keep CPU + int8 (ADR-0004's default)

- Pros: T4 slot stays free for embed + rerank; smaller staged footprint (~185 MiB); no CUDA-provider risk.
- Cons: contradicts the owner's explicit answer; slower synthesis path.
- Rejected by the owner's directive.

### 2. GPU on the Tesla T4 with fp32 + RAM-minimized sizing/env (chosen)

- Pros: fastest synthesis; fp32 quality; host RAM minimized per the owner's requirement; proven tuning precedent on this exact GPU slot; fully reversible; int8/CPU remains the documented fallback.
- Cons: re-occupies one shared T4 slot; ~380 MiB staged; Turing CUDA-provider risk needs the runtime check.
- Chosen: satisfies the owner's directive and best fits the decision drivers.

### 3. GPU with ADR-0004's sizing carried over

- Pros: no new sizing decisions.
- Cons: cpu `"1"` and 512Mi/1Gi reserve more host RAM than the owner's minimal-RAM requirement allows; the tuned 200Mi/2Gi precedent is proven on this slot, and 4 threads assume CPU compute.
- Rejected: contradicts the owner's RAM-minimization requirement.

## Links

- Amended record: [ADR-0004](0004-serve-kokoro-tts-with-sherpa-onnx-openai-server.md) — Accepted, immutable; only its hardware placement and the tied sizing/env are superseded by this record.

Upstream sources (verified 2026-12-14):

- Server: https://github.com/wintbiit/sherpa-onnx-openai-server (README: `:cuda` image links sherpa-onnx CUDA 12.x + cuDNN 9.x prebuilts on `nvidia/cuda:12.6.3-cudnn-runtime-ubuntu22.04`; fp32 package recommended for `:cuda`; `SHERPA_ONNX_PROVIDER` default `cuda`; the `Available providers: CPUExecutionProvider` fallback check)
- Image digest: GHCR live docker-content-digest for `ghcr.io/wintbiit/sherpa-onnx-openai-server:cuda` matches `sha256:a2e191e1e74996740b2e35b00ac3ff9c4344dc950d6168057dc6c3291978d2e7`
- Model: https://huggingface.co/csukuangfj/kokoro-multi-lang-v1_1 @ `423bfb9ccd6a66115a76602a9630ffea265ae176` (HF API confirms the revision is current; `model.onnx` is 325,561,476 bytes)
- Original release source: https://github.com/k2-fsa/sherpa-onnx/releases (tts-models)

Repository references:

- Deployment being amended: `kube/deploy/apps/llmkube/models/kokoro.yaml`
- ModelRouter backend (unchanged): `kube/deploy/apps/llmkube/models/common.yaml`
- Netpol (the two port edits from ADR-0004, unchanged): `kube/deploy/apps/llmkube/app/netpol.yaml`
- Previous T4 tuning precedent: commits `de61b16fc` ("feat(llmkube): deploy Kokoro TTS on the Tesla T4") and `8014b63dd` ("fix(kokoro): reduce RAM usage")
- Security posture: `AGENTS.md`, `.agents/security.md`, `.agents/networking.md`

Related ADRs:

- [ADR-0004](0004-serve-kokoro-tts-with-sherpa-onnx-openai-server.md) — amended by this record (hardware placement only).
- ADR-0001 (gVisor), ADR-0002, ADR-0003 unaffected.

## Follow-Ups

- Runtime verification after Flux reconciles: the prefetch job stages the fp32 set; the pod is scheduled on sinon with `nvidia.com/gpu: 1`; the server log shows the CUDA provider — NOT `CPUExecutionProvider`; if it logs `Available providers: CPUExecutionProvider`, the T4 slot/CUDA path must be revisited (the upstream README's documented failure mode: the Rust binary is not linked against GPU sherpa-onnx libraries). End-to-end `POST /v1/audio/speech` with model kokoro from an `ai.internal/llmkube=allow` pod; `kubectl top pod` shows host RSS small (weights in VRAM); negative tests unchanged (unknown model/voice returns 400; unlabeled pod denied by Cilium).
- GPU slot contention with embed/rerank under concurrent load is a watch item.
- The git push of the branch is still pending owner confirmation.
- ADR-0004 remains Accepted and unchanged. If the owner later returns to CPU, reactivate the int8/CPU fallback (ADR-0004 option 2) via a new amending ADR rather than editing this record.
