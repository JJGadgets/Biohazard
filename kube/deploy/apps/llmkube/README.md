# LLMKube

Model manifests are grouped by responsibility: `models/common.yaml` holds shared storage, pool/router, and the HTTP port-80 alias; `models/qwen3.6-35b-a3b.yaml` is the llama.cpp backend, `models/qwen3.6-35b-a3b-vllm.yaml` is the GPTQ vLLM backend, `models/qwen3.6-35b-a3b-strata.yaml` is the Strata generic-runtime alternative reusing the same Qwen GGUF `Model`, and `models/embed.yaml` / `models/rerank.yaml` hold the embedding and reranking services, `models/voice.yaml` holds the merged voice (TTS + ASR) service, and `models/radiance.yaml` holds the merged Radiance fleet service: three `Model` resources, one `radiance` InferenceService serving three model ids, and the `radiance` HTTPRoute. The three retired files (`qwen3.8-27b-radiance.yaml`, `qwen4-35b-a3b-radiance.yaml`, `muse-glimmer.yaml`) are gone; ADR-0011 (`docs/adr/0011-merge-radiance-inference-services-into-a-single-fleet-service.md`) records the merge.

LLMKube 0.11.4 is installed through its upstream OCI Helm chart and Flux
HelmRelease. The Qwen weights/projector, embedding and reranker GGUFs, and
chat template are fetched by LLMKube-managed prefetch Jobs at pinned Hugging
Face revisions before the serving pod is created. There is no app-owned download Job. The operator's
prefetch pods are labeled `app.kubernetes.io/component=model-prefetch`; the
app's Cilium policy allows that workload class only Hugging Face TCP/443 and
L7-filtered DNS queries for `huggingface.co` and `*.huggingface.co`. This
restriction is scoped to the prefetch pods; no shared cluster network policy is
modified by this app.

The app-owned PVCs in `models/common.yaml` are the intended workload storage:
`llmkube-models` is explicitly selected by the Qwen `InferenceService`,
`llmkube-templates` by the chat-template `Model`, `llmkube-runtime-data`
stores llama.cpp runtime state, and `llmkube-strata-data` stores Strata's own
prepared model state and tuning results. The PVC requests `1Mi` because the
`local` hostpath CSI backend does not enforce quotas. Model prefetch and serving
are pinned to `kubernetes.io/hostname=sinon`. The llama.cpp and Strata backends use the existing staged GGUF/projector set; Strata does not declare a duplicate model
source. The vLLM backend stages its pinned safetensors snapshot separately. The chart's
`modelCache.mode/size/storageClass` settings are fallback provisioning for
services without an explicit `spec.modelCache.claimName`.

## Metrics

Prometheus discovery is configured for all three LLMKube metric sources:

- The chart-managed `ServiceMonitor` scrapes controller-manager/operator
  metrics from the internal metrics Service on port 8443.
- The namespace-scoped `PodMonitor/llmkube-inference` scrapes each LLMKube
  inference runtime's `/metrics` endpoint on its `http` port. For llama.cpp,
  this includes the Prometheus metrics such as prompt/generation tokens,
  throughput, in-flight requests, and deferred requests.
- The namespace-scoped `PodMonitor/llmkube-router` scrapes router-proxy
  metrics on its dedicated `metrics` port (9090), including model-pool
  residency, swap, and request-hold metrics.

The monitors are labeled `prometheus: kps` for the cluster's KPS instance and
scrape every 60 seconds to match the Prometheus configuration. The inference
and router PodMonitors deliberately match only pods in namespace `llmkube`,
rather than using the upstream chart's any-namespace selector. The controller
metrics Service uses HTTP on its internal ClusterIP; Cilium permits port 8443
only from the Prometheus pods in namespace `monitoring`. Runtime scrapes are
limited to `GET /metrics`; the router is the only other allowed runtime caller.
The router proxy itself accepts model API ingress only from pods explicitly
labeled `ai.internal/llmkube=allow`. DNS egress for controller and router uses
the existing cluster default instead of duplicate app-local allow rules.

## vLLM GPTQ backend

The `qwen3.6-35b-a3b-vllm` Model and InferenceService use the pinned
`palmfuture/Qwen3.6-35B-A3B-GPTQ-Int4` Hugging Face revision and LLMKube's
operator-managed prefetch into `llmkube-models`. The model file set includes
all repository `*.safetensors` and `*.json` files. It reuses the already
prefetched `qwen-chat-template` Model on `llmkube-templates`; no additional
download Job or runtime Hugging Face access is required.

The serving image is pinned to the user-selected vLLM nightly digest. Typed
LLMKube fields configure FP16 weights, the INT8 per-token/head KV cache,
185K context, three sequences, chunked prefill, prefix caching, GPU memory
utilization, CPU offload, and Qwen reasoning/tool parsers. The checkpoint is
GPTQ Int4; `--quantization humming` selects the requested Humming execution
backend. Humming-specific flags and template kwargs are passed through
`extraArgs`, with the input activation quantization JSON supplied through
`VLLM_HUMMING_INPUT_QUANT_CONFIG`.

LLMKube 0.11.2 marks `cpuOffloadGB` with a `CPUOffloadUnverified` advisory:
vLLM can accept `--cpu-offload-gb` without actually offloading weights in
some configurations. Confirm the server logs show the offloader and
offloaded-parameter counts (or that the model load footprint is reduced)
before relying on the 16GiB offload budget.

The service reserves both NVIDIA GPUs through the device plugin so it occupies
the same ModelPool allocation as the existing Qwen backend. It sets
`CUDA_DEVICE_ORDER=PCI_BUS_ID` and `CUDA_VISIBLE_DEVICES=0` to expose only
the first device to vLLM (the T4 under this node's existing PCI-order
convention), with tensor parallelism explicitly set to one. Validate that
device ordering and the expected T4 are still true after any device-plugin or
node hardware change. The 18Gi memory-backed `/dev/shm` volume mirrors the
container shared-memory size; only `IPC_LOCK` is retained to support the
requested pinned host-memory offload. The model cache is mounted read-only,
while the vLLM cache PVC is writable by UID/GID 2000.

Clients select this backend with model name
`qwen3.6-35b-a3b-vllm`. The router's internal backend identifier is
`qwen3-6-35b-a3b-vllm` because the LLMKube RouterBackend CRD restricts that
field to lowercase alphanumeric characters and hyphens; the public model name
and InferenceService reference retain the requested dotted identifier.

## Embedding and reranking

The Qwen3 Embedding and Qwen3 Reranker services share the existing
`llmkube-router` ModelPool with Qwen 3.6. Request model `qwen3-embedding-0.6b`
through `/v1/embeddings` and model `qwen3-reranker-0.6b` through `/v1/rerank`
using the shared base URL:

`http://llmkube-router-proxy.llmkube.svc.cluster.local/v1`

The app-owned `Service/llmkube-router-proxy` maps port 80 to the router pod's
port 8080. LLMKube's current ModelRouter API does not expose an independent
`targetPort`: the controller uses `spec.endpoint.port` for both the generated
Service port and targetPort, while the generated proxy Deployment binds to 8080.
Setting `endpoint.port: 80` would therefore point the Service at an unused port
inside the pod; the alias is retained until upstream adds separate target-port
support.

Both inference services are pinned to `sinon`, tolerate its
`llm.internal:NoSchedule` taint, and request both NVIDIA device-plugin GPUs so
CUDA device 1 remains visible in the pod. `CUDA_DEVICE_ORDER=PCI_BUS_ID` and
`LLAMA_ARG_DEVICE=CUDA1` select the GTX 1060 for inference. The ModelPool
serializes the services against the same two-GPU allocation.

The unified Cilium inference policy selects LLMKube `llamacpp`, `generic`, `vllm`, and `radiance` runtimes; model API ingress is L4-only from the router, controller, and explicitly opted-in callers, while L7 HTTP filtering remains limited to `GET /metrics`. The generic Strata backend is not exposed outside the cluster. Strata's API key is disabled because LLMKube ModelRouter does not forward backend keys, so the Host allowlist and Cilium restrictions are required.

The llama.cpp services use `--load-mode mlock` to keep model pages resident without mmap. This replaces deprecated `--mlock`; the service uses the narrowly required `IPC_LOCK` capability. The namespace's Pod Security `baseline` enforcement remains intact.

Strata runs as the non-root `APP_UID_LLMKUBE` UID/GID with `fsGroup` on writable volumes. Its pod uses a read-only root filesystem, RuntimeDefault seccomp, and no privilege escalation; it drops every capability except `IPC_LOCK`, needed for pinned host memory. The GPU device plugin and containerd provide GPU device permissions without running the engine as root.

`TUNE=quick` runs Strata's one-time hardware tuning and persists its results in `llmkube-strata-data`. `STRATA_SM75_PERF=1` enables its complete bitwise Turing/SM75 kernel series. `STRATA_PA_V2T=1` selects an alternative Turing prompt-attention path that Strata documents as not yet measured on a real SM75 card; `STRATA_SELECT_SIMT=1` and `STRATA_BF16_TC=1` with `STRATA_XN_F16=1` enable additional Turing prompt optimizations that can change floating-point rounding and may change replies. These experimental paths need benchmarking on the T4 before treating them as proven faster. The Q2_0-only fused prompt path is not applicable to `UD-Q4_K_XL`.

Strata deliberately has no Kubernetes memory limit: its upstream Docker documentation warns that the model planner uses host RAM information and the engine can be OOM-killed by an artificially tight cgroup cap. The `20Gi` memory request is scheduling metadata, not a cap.

## Voice service

`voice` is one OpenAI-compatible speech service: a single `Model` + `InferenceService` pair running one sherpa-onnx process that serves both Qwen3-ASR-1.7B (FP16 ONNX) speech recognition and Kokoro-82M (FP16) text-to-speech on the shared Tesla T4 on `sinon`. The server is the `ciel-shieru/sherpa-onnx-openai-server` fork of `wintbiit/sherpa-onnx-openai-server` (built from commit `d32b5241d7b31ff43f9f1983e38bd24791073df8`), pinned by image digest; Renovate bumps the digest. ADR-0009 records the design; the superseded Kokoro-only and sglang-omni ASR setups are replaced.

The Model stages two sources into `llmkube-models`, with every file pinned by `fileSha256`:

- ASR: `hf://luigi000/qwen3-asr-1.7b-onnx-fp16` at revision `90c70bc1dfce2456bc0bcdc286ffc2eaff2d7e8b` — `conv_frontend.onnx`, `encoder.onnx(.data)`, `decoder.onnx(.data)`, and the `tokenizer/` tree.
- TTS: one absolute URL entry for `Varossier/kokoro-multi-lang-v1_0-fp16` at revision `430179eab4a229a3a71ba18832f48740f1fa67cb` — the `kokoro-multi-lang-v1_0-fp16.tar.bz2` package (sha256 `09fdba58c33de5694d1346a4d9e2aee33678c6f3d3e8a56e4fb45fdef86ef0dc`), staged under its basename. It replaces the old fp32 `csukuangfj/kokoro-multi-lang-v1_1` package. The owner's original URL said `Vrossier`; the real repository is `Varossier`.

The container command extracts the tarball into `/tmp/kokoro` at startup behind an idempotency guard, then execs the server; `MODEL_DIR` points at the extracted tree and `ASR_MODEL_DIR` at the staged ONNX files. `/tmp` is a 1Gi writable emptyDir.

The server exposes `GET /healthz`, `GET /v1/models`, `POST /v1/audio/speech`, and `POST /v1/audio/transcriptions` on port 8080.

TTS keeps the router. Clients call `POST http://llmkube-router-proxy.llmkube.svc.cluster.local/v1/audio/speech` with `"model": "kokoro"`; the router backend `kokoro` points at the `voice` service and rewrites the model field to `kokoro-82m` via `backendModelID`, so `MODEL_ALIASES` stays byte-identical: `kokoro`, `kokoro-82m`, `tts-1`, `tts-1-hd`, and `gpt-4o-mini-tts`. Voices and formats are the server defaults (`mp3`, `wav`, `pcm`, `flac`).

ASR bypasses the router: it buffers and JSON-parses every request body, so multipart uploads fail before routing. Clients call `POST http://voice.llmkube.svc.cluster.local:8080/v1/audio/transcriptions` with multipart `file` and `model=qwen3-asr-1.7b` (`ASR_MODEL_ALIASES` also accepts `qwen3-asr`). Client pods opt in with the label `ai.internal/llmkube=allow`; the `llmkube-voice` policy then allows their ingress on 8080. Direct ASR clients carrying `ai.internal/llmkube=allow` also need their own narrow egress allowance to the voice service: the opt-in `llmkube-router-proxy-egress` CCNP only allows egress from labeled pods to the router pod, so direct egress to `voice.llmkube.svc.cluster.local:8080` is dropped without it; a shared narrow egress allowance for voice clients needs an owner decision (follow-up). `response_format` supports `json` and `text` only — `verbose_json`, `srt`, and `vtt` are rejected because sherpa-onnx emits no timestamps on this path. The `language` field is accepted and ignored. Uploads are capped at 25 MiB.

The server exposes no `/metrics` endpoint, so the `PodMonitor/llmkube-inference` target for this pod shows down; the pod also carries no `prom.home.arpa/kps` label. This monitoring gap is documented in ADR-0009 Follow-Ups.

VRAM budget on the shared 16 GB T4: ~4.5-5 GB for the ASR FP16 model plus ~0.2 GB for Kokoro FP16, with inference serialized (`MAX_CONCURRENT_INFERENCE=1`). Time-slicing does not partition VRAM, so coexistence with the embed/rerank slots is a runtime watch item.

The pod keeps the kokoro security posture: non-root `APP_UID_LLMKUBE` UID/GID, read-only root filesystem, dropped capabilities, RuntimeDefault seccomp, no privilege escalation, and the dedicated `llmkube-voice` Cilium policy allows ingress only from the router and opted-in callers on 8080 and denies all egress. The host-RAM knobs (`MALLOC_ARENA_MAX`, `MALLOC_TRIM_THRESHOLD_`, `OMP_NUM_THREADS=1`, `SHERPA_ONNX_NUM_THREADS=1`) keep the footprint small. The server log must show the CUDA provider; a `CPUExecutionProvider` line means the GPU path failed.

Verify at runtime after Flux reconciles: the prefetch Job stages ~4.9 GB with sha256 verification; the pod lands on sinon; a TTS smoke through the router with model `kokoro`; an ASR multipart smoke through the ClusterIP with model `qwen3-asr-1.7b`; `/v1/models` lists both alias sets; negative tests (multipart via the router fails, unlabeled pods are denied, voice pod egress is denied). The full checklist is in ADR-0009 Follow-Ups.

## Adding another swappable model

Add a `Model` and `InferenceService`, include the service in the
`ModelPool.spec.members`, then add its backend and model-matching rule to the
`ModelRouter`. Keep `proxy.replicas: 1`: upstream serializes GPU-slot swaps
inside one router process. Cross-model requests to `/v1/chat/completions` are
held while the incumbent drains and the requested model loads, up to
`swapBudget`; an exhausted budget returns HTTP 503 with `Retry-After`.

## Upstream LLMKube limitations in v0.10.7

- The router-proxy registers `/v1/chat/completions`, `/v1/completions`,
  `/v1/embeddings`, and `/v1/rerank`, but does not register
  `/v1/responses`. Request-held swaps therefore work for Chat Completions but
  require an upstream change for the Responses API.
- The stock NVIDIA GPU Operator setup uses the legacy `nvidia.com/gpu`
  device-plugin resource, which allocates a number of devices but does not
  select an individual GPU UUID from an `InferenceService`. The Qwen service
  requests both NVIDIA GPUs present on `sinon`; `CUDA_DEVICE_ORDER=PCI_BUS_ID`
  and the existing `CUDA0`/`CUDA1` settings establish their logical order
  within the allocated devices. Pinning UUIDs on a node with additional GPUs
  would require enabling NVIDIA DRA with ResourceClaims or configuring
  per-device extended resources in the cluster's GPU device plugin.
- The generated ModelRouter proxy hard-codes UID 65532 and has no
  `runtimeClassName` setting in `ModelRouter.spec.proxy`. LLMKube's generated
  prefetch Job also has no CRD field to override its RuntimeClass or downloader
  UID, so its built-in downloader uses the upstream init-image defaults rather
  than `APP_UID_LLMKUBE`/gVisor.
- The prefetch Job includes an upstream `model-cache-prep` init container that
  runs as UID 0 with `CHOWN` and `FOWNER`. This is incompatible with Pod
  Security Admission's `restricted` enforcement. To keep operator-managed
  prefetch functional, this namespace enforces `baseline` and retains
  `restricted` audit/warn labels. The app-owned controller retains explicit
  hardening, and Cilium policies isolate model downloads from serving workloads.
  The generated prefetch init is not gVisor isolated until upstream exposes a
  runtime-class override.
- The app-owned controller uses the configured UID and gVisor. Both operator-
  generated model-prefetch jobs currently use the upstream downloader image and
  security settings because LLMKube does not expose per-prefetch UID or runtime
  overrides. The model-serving pod is intentionally not assigned gVisor because
  it requires NVIDIA device passthrough.

The router remains an internal ClusterIP service; no external route or
authentication policy is created here. Client Pods must be explicitly opted in
with the label `ai.internal/llmkube=allow`; without that label Cilium denies
access to the router API.

## Radiance fleet service on Radeon AI PRO R9700

ADR-0011 (`docs/adr/0011-merge-radiance-inference-services-into-a-single-fleet-service.md`)
records this design. The four former standalone Radiance InferenceServices are
merged into ONE LLMKube-native fleet service, `radiance`, in
`models/radiance.yaml`: `runtime: radiance` (LLMKube 0.11.4's native AMD
runtime), one pod on `sinon`, one image, one process serving three model ids
behind one port with on-demand load and park/unload. It **does not** join the
`llmkube-llm` NVIDIA ModelPool.

The served ids:

- `qwen4-35b-a3b-iqr-v4-stilldeadcode-radiance` — the primary id
  (LLMKube resolves the served id from `spec.modelRef`), with the alias
  `qwen4-35b-a3b-radiance` so the old served id keeps working.
- `qwen3.8-27b-radiance` — additional model from the same
  `qwen3.8-27b-iqr-v4-radiance` Model (`file: qwen3.8-27b-iq4r-s-v4.rad`).
- `muse-glimmer-1.5-30b` — additional model from the `muse-glimmer-1.5-30b`
  Model, renamed from `muse-glimmer-radiance` (owner direction 2026-12-24).

ModelRouter wiring: three backends keep their names (`qwen4-35b-a3b-radiance`,
`qwen3-8-27b-radiance`, `muse-glimmer-radiance`) and displayNames; each
points its `inferenceServiceRef` at `radiance` and carries a
`backendModelID` set to the served id it selects. The muse backend's
`backendModelID` is `muse-glimmer-1.5-30b` (the renamed served id); the
backend name keeps the old form because the ModelRouter CRD forbids dots in
backend names. The `qwen3-8-27b-context-radiance` backend and its
`qwen3-8-27b-context` rule are removed (owner direction 2026-12-24): the
public id `qwen3.8-27b-context` now falls through to `defaultRoute`
(`qwen3-8-27b-radiance`) under `defaultRouteStrategy: BackendNameMatch`.
The other rules, `defaultRouteStrategy`, `defaultRoute`, and the proxy
section are unchanged, so every other public model id keeps working 1-to-1.
The HTTPRoute `radiance` now points at `radiance:8000`.

Muse-Glimmer-1.5 replaces the old DustinEwan nvfp4 build: the
`muse-glimmer-1.5-30b` Model (renamed from `muse-glimmer-radiance`, owner
direction 2026-12-24) stages
`hf://freqmodn/Muse-Glimmer-1.5-30B-iq4r-v4-df2` at revision
`b2b91650da83eed44b0220d4d219de6f0081925b` (IQ4R-V4 + DFlash2 drafter,
26.2 GB). The `muse-glimmer-chat-template` Model and the
`override-chat-template` knob are removed (owner direction 2026-12-24):
Radiance 2.13.0 carries first-class Muse-Glimmer support (Muse chatparse
channel, golden tests), so the fleet uses the stock chat template.
Validation dependency: muse `/v1/chat/completions` must return 200 on
2.13.0; on a 501, re-add the template Model and override (pattern preserved
in git history and ADR-0011).

Residency: `groups.radiance-fleet.exclusive` lists the three served ids, so
never two of them are resident at the same time — the old ModelPool
one-model-resident semantics, now enforced in-process by the fleet scheduler.
`memory.gpu-headroom-mib: 24` (the old qwen4 value; owner direction
2026-12-24) and `memory.host-mib: 22528` are global. The two qwen fleet
entries share the 22 common tuning keys through one YAML anchor
(`&qwen_shared`), per AGENTS rule 10; the LLMKube operator expands anchors
and merge keys before it renders the ConfigMap.

Radiance 2.x deviations from the old per-service configs: `--live` is dropped
(a 1.x flag); the stale hardcoded cache path in the old qwen4 ConfigMap is
gone because the runtime writes each served entry's model path itself;
`spec.bindAddress: 0.0.0.0` is set because the operator owns `server.host`
and all four old services bound 0.0.0.0. The removed context entry's
`k6_v4` cache dtype and `--attn-prefill-fp8 both` flag leave with it (packed
caches and that flag were removed in Radiance 2.0.0).

Image: upstream `docker.io/stilldeadcode/radiance:2.13.0@sha256:0e00ca2f8243da7e35f79df0eb0a57f76e0d1370034456f96bfada9d5ca0c328`
(owner decision 2026-12-24; `latest` resolves to the same digest). 2.13.0 is
newer than the 2.9.0 base the Muse-Glimmer-1.5 container was converted and
smoke-tested on, so that load risk is gone. Upstream has no
`llm-embeddings` / `embedding-prompt-eol` (Radiance refuses unknown config
keys at load), so the qwen4 entry drops both keys and loses its embeddings
mode; chat/completions are unchanged. The fork
`ghcr.io/jjgadgets/radiance:llm-as-embeddings` remains the only path back to
that mode (rebuild on a >= 2.9 base — ADR-0011 Follow-Ups).

Network policy: CNP `llmkube-models` adds `radiance` to its
`inference.llmkube.dev/runtime` list, and CNP `llmkube-router-proxy` gains
a `radiance` egress block, so the router can reach the merged pod. Serving
pods keep `egress: []`.

Staging: serving pods have no egress, so staging is operator-managed prefetch
only. Every Radiance Model declares `modelCache.claimName:
llmkube-model-cache` (owner direction 2026-12-24): the service's own
`modelCache: {claimName: llmkube-model-cache, prefetch: true}` stages the
primary Model, and the additional Models mount the claim read-only gated on
their prefetch Job. Prefetches are pinned to `sinon` (`prefetchNodeSelector`
+ `llm.internal` toleration) because the claims are ReadWriteOnce. The
`llmkube-templates` PVC stays for the Qwen chat template the 27b entry
overrides.

### AMD GPU Operator and DRA

The `amd-gpu-operator` Flux component replaces `squat/generic-device-plugin`.
It deploys AMD GPU Operator **v1.5.1** and the AMD DRA driver **v1.0.1**
(not `amd.com/gpu` device-plugin scheduling), with pinned SHA-256 container
digests and the AMD metrics exporter. The operator's NodeFeatureRule labels
R9700/R9700S (PCI `1002:7551`); `sinon` is the only managed GPU node.
Talos remains in control of AMDGPU drivers: KMM, operator-managed driver
installation/upgrades, auto-remediation, and hardware partition management
are disabled. Existing NFD is reused. No host DRM render alias is needed.

Only the dedicated `kube-amd-gpu` namespace permits privileged operator
operands. **Radiance itself remains non-root**, with dropped Linux capabilities,
read-only root filesystem, no privilege escalation and RuntimeDefault seccomp.
Verify ROCm 7.13+, amdgpu 6.19+, CDI-enabled containerd and the existing
`device_ownership_from_security_context=true` setting.

The `llmkube/r9700` fixed DRA `ResourceClaim` is attached
to Radiance via `Model.spec.hardware.gpu.resourceClaims`; multiple trusted
pods **in llmkube** may reference it to access the same R9700. The GPU
is **not** partitioned or memory/compute-isolated. Because Kubernetes
ResourceClaims are namespace-scoped, other namespaces **cannot directly
reference this claim**. AMD DRA v1.0.1 does not publish unpartitioned R9700
devices with `allowMultipleAllocations`, so separate claims in different
namespaces cannot allocate this single full GPU simultaneously. Thus direct
cross-namespace device-sharing remains **unsupported** by this operator
configuration; accessing the shared Radiance service through LLMKube's router
from other namespaces is supported with the existing Cilium policies.
AMD's R9700 release support explicitly lists device-plugin scheduling
and metrics, **not hardware-validated DRA**.

The model and template PVCs remain node-local to `sinon`. The fleet pod
retains 10 parallel slots, 24Gi memory request/limit (the old qwen4 value), and a single dedicated
R9700; the exclusive group keeps one model resident at a time. Do not
interpret 10 slots as ten fully resident contexts or schedule competing
memory-intensive workloads.

### Validation before production

1. Verify `sinon` has PCI `1002:7551`, ROCm 7.13+, amdgpu 6.19+, the
   device files, 32 GiB VRAM and 32 GiB host RAM.
2. Verify `gpu.amd.com` DeviceClass and `ResourceSlices` are published
   for the R9700; confirm the `llmkube` ResourceClaim gets allocated
   and `amd.com/gpu` device plugin is not deployed.
3. Test two trusted **llmkube-namespace** Pods using the same named
   claim, and non-root ROCm device access. Do not claim this works across
   namespaces without a compatible future driver.
4. Test RuntimeDefault seccomp with Radiance's io_uring/NUMA calls,
   probes, chat template and preserve_thinking, vision, ModelRouter
   qwen3.8-27b dispatch, GPU memory pressure and ten-way parallelism.
5. Verify AMDGPU is Talos-managed, privileged access is confined to
   kube-amd-gpu, and the Hugging Face revisions pinned in
   `models/radiance.yaml` are independently verified prior to production
   rollout.
