# LLMKube

Model manifests are grouped by responsibility: `models/common.yaml` holds shared storage, pool/router, and the HTTP port-80 alias; `models/qwen3.6-35b-a3b.yaml` is the llama.cpp backend, `models/qwen3.6-35b-a3b-vllm.yaml` is the GPTQ vLLM backend, `models/qwen3.6-35b-a3b-strata.yaml` is the Strata generic-runtime alternative reusing the same Qwen GGUF `Model`, and `models/embed.yaml` / `models/rerank.yaml` hold the embedding and reranking services, and `models/kokoro.yaml` holds the Kokoro TTS service.

LLMKube 0.10.13 is installed through its upstream OCI Helm chart and Flux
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

LLMKube 0.10.13 marks `cpuOffloadGB` with a `CPUOffloadUnverified` advisory:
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

The unified Cilium inference policy selects only LLMKube `llamacpp` and `generic` runtimes; model API ingress is L4-only from the router, controller, and explicitly opted-in callers, while L7 HTTP filtering remains limited to `GET /metrics`. The generic Strata backend is not exposed outside the cluster. Strata's API key is disabled because LLMKube ModelRouter does not forward backend keys, so the Host allowlist and Cilium restrictions are required.

The llama.cpp services use `--load-mode mlock` to keep model pages resident without mmap. This replaces deprecated `--mlock`; the service uses the narrowly required `IPC_LOCK` capability. The namespace's Pod Security `baseline` enforcement remains intact.

Strata runs as the non-root `APP_UID_LLMKUBE` UID/GID with `fsGroup` on writable volumes. Its pod uses a read-only root filesystem, RuntimeDefault seccomp, and no privilege escalation; it drops every capability except `IPC_LOCK`, needed for pinned host memory. The GPU device plugin and containerd provide GPU device permissions without running the engine as root.

`TUNE=quick` runs Strata's one-time hardware tuning and persists its results in `llmkube-strata-data`. `STRATA_SM75_PERF=1` enables its complete bitwise Turing/SM75 kernel series. `STRATA_PA_V2T=1` selects an alternative Turing prompt-attention path that Strata documents as not yet measured on a real SM75 card; `STRATA_SELECT_SIMT=1` and `STRATA_BF16_TC=1` with `STRATA_XN_F16=1` enable additional Turing prompt optimizations that can change floating-point rounding and may change replies. These experimental paths need benchmarking on the T4 before treating them as proven faster. The Q2_0-only fused prompt path is not applicable to `UD-Q4_K_XL`.

Strata deliberately has no Kubernetes memory limit: its upstream Docker documentation warns that the model planner uses host RAM information and the engine can be OOM-killed by an artificially tight cgroup cap. The `20Gi` memory request is scheduling metadata, not a cap.

## Kokoro TTS

`kokoro-82m` is the OpenAI-compatible text-to-speech service, built on
`wintbiit/sherpa-onnx-openai-server`, a Rust HTTP server around the
`sherpa-onnx` Kokoro `OfflineTts` runtime. It runs on the shared Tesla T4
on `sinon` with the fp32 Kokoro package. The weights live in VRAM
(~380 MiB on a 16 GB card), so the pod reserves little host RAM: a
200Mi request and a 2Gi cap.

The Model prefetches `csukuangfj/kokoro-multi-lang-v1_1`, the official
mirror of the k2-fsa `sherpa-onnx` tts-models release, at a pinned Hugging
Face revision into `llmkube-models`. The staged set is the fp32 ONNX model
(`model.onnx`), `voices.bin`, `tokens.txt`, the English and Chinese
lexicons, and the `espeak-ng-data` phonemization tree. The Chinese jieba
`dict/`, the `*-zh.fst` normalization rules, and `lexicon-gb-en.txt` are
not staged: the server does not reference them. The serving container
mounts the cache read-only and receives the staged directory through
`LLMKUBE_MODEL_DIR`.

The public interface is unchanged: Model and InferenceService `kokoro-82m`,
router backend `kokoro`, and `/v1/audio/speech`. Clients call
`POST http://llmkube-router-proxy.llmkube.svc.cluster.local/v1/audio/speech`
with `"model": "kokoro"`; the router rewrites the model field to
`kokoro-82m`, and `MODEL_ALIASES` accepts `kokoro`, `kokoro-82m`, `tts-1`,
`tts-1-hd`, and `gpt-4o-mini-tts`. Voices are the server defaults
(`alloy`, `echo`, `fable`, `onyx`, `nova`, `shimmer`); `VOICE_MAP_JSON` is
the escape hatch for Kokoro voice names. The server exposes `mp3`
(default), `wav`, `pcm`, and `flac`; it does not support `opus`, `aac`,
streaming, or custom voice objects.

The server listens on its default port 8080 (`/healthz`, `/v1/models`,
`/v1/audio/speech`). The pod keeps the `ai.internal/kokoro` label, so the
dedicated `llmkube-kokoro` policy allows ingress only from the router on
8080 and denies all egress. The service sets no API key: LLMKube's router
does not forward backend keys, so isolation comes from Cilium. The pod runs
as `APP_UID_LLMKUBE` with a read-only root filesystem, dropped
capabilities, RuntimeDefault seccomp, and a writable `/tmp` emptyDir for
espeak-ng temporaries. The host-RAM knobs (`MALLOC_ARENA_MAX`,
`MALLOC_TRIM_THRESHOLD_`, `OMP_NUM_THREADS=1`, `SHERPA_ONNX_NUM_THREADS=1`)
keep the footprint small. The server log must show the CUDA provider; a
`CPUExecutionProvider` line means the GPU path failed.

## Qwen3-ASR realtime transcription

`qwen3-asr-1.7b` is the realtime streaming speech-recognition service, built
on sglang-omni v0.3.0 (`sgl-project/sglang-omni`). It runs on the shared
Tesla T4 on `sinon` and serves Qwen3-ASR-1.7B. The serving image is a custom
digest-pinned build made in the containers repo: it installs sglang-omni at
commit `178efb5ce091213cf11bd41a21aa1daebbe8876d` (tag `v0.3.0`) into the
official image's `/opt/sglang` venv at build time, then removes the base
image's unpinned auto-clone entrypoint. The manifest carries an all-zeros
placeholder digest until the owner builds the image: build
`ghcr.io/jjgadgets/sglang-omni:v0.3.0` in the containers repo, then replace
the digest in `models/qwen3-asr.yaml`. The pod stays in `ImagePullBackOff`
until then, by design.

The service exposes its surfaces on port 8000. The realtime WebSocket
`/v1/realtime?intent=transcription` streams transcriptions of mono 16 kHz
PCM16 audio; `--enable-realtime` mounts it. `POST /v1/audio/transcriptions`
is the HTTP multipart transcription path and supports `stream=true` SSE.
`GET /health` serves the probes and `GET /v1/models` lists the model.

Clients reach the service through its ClusterIP, not the ModelRouter. The
router reads every request body as JSON, so multipart
`/v1/audio/transcriptions` fails with HTTP 400 before routing, and the
router has no WebSocket handling for `/v1/realtime`. A commented backend and
rule block in `models/common.yaml` records the intended wiring for a future
upstream multipart/WebSocket passthrough. Client pods opt in with the label
`ai.internal/llmkube=allow`; the `llmkube-models` Cilium policy then allows
their L4 ingress to the ASR pod on any port, and its `egress: []` fits the
pre-staged weights. Direct WebSocket clients also need their own narrow
egress allowance: the opt-in `llmkube-router-proxy-egress` policy only
allows egress to the router pod.

The Model prefetches `Qwen/Qwen3-ASR-1.7B` at the pinned Hugging Face
revision `7278e1e70fe206f11671096ffdd38061171dd6e5` into `llmkube-models`.
The staged set is the two safetensors weight shards, the shard index, and
the config, tokenizer, and processor files; `README.md` and `.gitattributes`
are not staged. `fileSha256` pins both shards by their HF LFS oid (content
SHA256): `model-00001-of-00002.safetensors`
`a4cd1f1a04d90b757dc7f7dd26254e69a013b19e80efe590a83c6a3bde8608d6` and
`model-00002-of-00002.safetensors`
`6e0b9d9e09e2e0238e7ef3cc8a484ab387e91b90f1900bedf88bc92d7929ccfc`. The
prefetch verifies the hashes, and `modelCache.prefetch: true` holds the
rollout until staging completes.

The service requests both NVIDIA device-plugin GPUs (`hardware.gpu.count: 2`
and `resources.gpu: 2`) and sets `CUDA_DEVICE_ORDER=PCI_BUS_ID` and
`CUDA_VISIBLE_DEVICES=0` so the pod sees only the T4 under this node's
PCI-order convention. Time-slicing does not partition VRAM, so the server
caps its own static allocation: `--asr.engine.mem_fraction_static 0.5`
bounds static VRAM at roughly 8 GB of the 16 GB card, shared with kokoro and
any embed/rerank slots. `--asr.engine.max_running_requests 1` allows one
running request at a time. The checkpoint auto-resolves to BF16, and Turing
SM75 has no native BF16 tensor cores, so `--asr.factory.dtype float16` is
required. Validate the GPU identity in-container after any device-plugin or
hardware change.

The pod carries `prom.home.arpa/kps: allow`, so `PodMonitor/llmkube-inference`
scrapes `/metrics`. The server mounts `/metrics` only when engine metrics
are enabled, so the manifest passes `--asr.engine.enable_metrics true`. The
pod runs as `APP_UID_LLMKUBE` with a read-only root filesystem, dropped
capabilities, RuntimeDefault seccomp, a writable `/tmp` emptyDir for JIT and
CUDA caches, and a 1Gi memory-backed `/dev/shm` (the generic runtime gets no
operator-provided shm). `HF_HUB_OFFLINE=1` and `TRANSFORMERS_OFFLINE=1`
block any runtime HF access.

Verify at runtime:

1. `nvidia-smi` in the container shows only the Tesla T4.
2. The server log shows the float16 path and no BF16 errors.
3. FlashInfer loads its prebuilt providers or JIT-compiles SM75 kernels into
   `/tmp/flashinfer`; the first start can be slow while the kernels compile,
   and a JIT failure needs an attention-backend change.
4. WebSocket smoke test against `/v1/realtime?intent=transcription` with a
   16 kHz mono PCM16 WAV: expect the `session.update` ack, then
   `transcription.segment` events, then `transcription.completed`.
5. Multipart smoke: `curl -F model=qwen3-asr-1.7b -F file=@sample.wav
   http://qwen3-asr-1.7b.llmkube.svc.cluster.local:8000/v1/audio/transcriptions`.
6. The `/metrics` target is up in KPS/victoria.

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

## Qwen3.8-27B on Radiance / Radeon AI PRO R9700

`qwen3.8-27b-radiance` is an independent LLMKube `generic` runtime on
`sinon`; it **does not** join the `llmkube-llm` NVIDIA ModelPool. The
ModelRouter matches the public model ID `qwen3.8-27b` to this service, while
the former NVIDIA llama.cpp service remains accessible with the
`qwen3.8-27b-llamacpp` alias. The router backend identifier is
`qwen3-8-27b-radiance` because its CRD disallows dots.

The pinned, operator-prefetched
`StillDeadcode/qwen3.8-27b-mxfp4` Radiance container uses the original
`Qwen/Qwen3.8-27B` base model with AMD Quark MXFP4 quantization, **not** a
fine-tune. Its prepacked artifact contains a DFlash2 drafter, but speculative
decoding is explicitly disabled. Radiance 1.17.0 uses one R9700 (`--tp 1`),
200,000 maximum context tokens per request, 10 scheduling sequences, FP8 E4M3
KV with per-sequence/head scales, 96 MiB GPU headroom, and a 6 GiB host prefix
cache. These are **not** a promise that ten 200K requests can be resident at
once; inspect Radiance's startup capacity receipt and monitor preemptions.
The `--vision-tower-placement ram` option keeps the vision encoder weights in
host RAM but still runs its kernels on the GPU; Radiance does not expose a
CPU-only vision-kernel placement mode. The existing prefetched
`qwen-chat-template` Model/volume is mounted read-only; template kwargs enable
and preserve thinking.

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

The `llmkube/qwen3.8-27b-radiance` fixed DRA `ResourceClaim` is attached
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

The model and template PVCs remain node-local to `sinon`. The inference
server retains 200K context, 10 slots, FP8 KV, 6GiB host prefix cache,
26Gi memory request/limit, and a single dedicated R9700. Do not interpret
10 slots as ten fully resident 200K contexts or schedule competing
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
   kube-amd-gpu, and expand the abbreviated model revision `60bd413`
   to an independently verified complete SHA prior to production rollout.
