# ADR-0011: Merge the Four Radiance InferenceServices into a Single LLMKube-Native Fleet Service

## Status

Accepted

## Date

2026-12-24

## Deciders

Repo owner (JJGadgets / jj) directed the merge, the one-file requirement, the muse-glimmer model replacement, and the merged muse fleet knobs (recorded under Context). The image choice for the merged service was put to the owner via an interactive question and went unanswered within the wait window; the lead proceeded with the reversible default (keep the existing fork image) and flagged it prominently — see Considered Options 4-6 and Follow-Ups. The owner may revisit the image at any time; nothing in this record blocks that.

**Decision update (2026-12-24, same unmerged PR):** the owner answered the image question and directed two changes, amended into this record below: (1) run the fleet on upstream `docker.io/stilldeadcode/radiance:2.13.0` instead of the fork image — the fork-only `llm-embeddings` / `embedding-prompt-eol` feature is dropped with it (Considered Options 4-5, Decision items 1 and 10.10); (2) pin every Radiance Model to the `llmkube-model-cache` claim explicitly (Decision item 8).

This repo tolerates duplicate-numbered ADR files and never renumbers; 0011 is the next free number (docs/adr/ currently ends at 0010). Related records are referenced by exact filename.

## Context

The biohazard cluster serves AI inference through llmkube (operator chart pinned to 0.11.4, `kube/deploy/apps/llmkube/app/chart.yaml`, OCIRepository `oci://ghcr.io/defilantech/charts/llmkube` tag `0.11.4`): `Model` + `InferenceService` pairs under `kube/deploy/apps/llmkube/models/`, operator-managed prefetch into shared PVCs, and the `llmkube-router` ModelRouter (`kube/deploy/apps/llmkube/models/common.yaml`, `defaultRouteStrategy: BackendNameMatch`, `defaultRoute: qwen3-8-27b-radiance`). AMD GPU inference runs on node sinon with a single Radeon AI PRO R9700, allocated through DRA ResourceClaim `r9700` (`kube/deploy/apps/llmkube/models/resourceclaim-r9700.yaml`: `gpu.amd.com`, deviceID `0x7551`, namespace-scoped so shareable within `llmkube` only).

Current-state inventory (files, images, revisions, verified against the worktree on 2026-12-24):

1. **Four standalone Radiance InferenceServices**, all `runtime: generic` on the same claim, serialized to one resident pod by ModelPool `sinon-r9700` (`gpu: 1`, `swapPolicy: sticky`, `swapBudget: 900s`, `default: qwen4-35b-a3b-radiance`; members: the four services below plus `qwen3.8-flash-next-strata`):
   - `qwen3.8-27b-radiance` (`kube/deploy/apps/llmkube/models/qwen3.8-27b-radiance.yaml`): image `docker.io/stilldeadcode/radiance:2.2.0@sha256:a70008971617b615ab01cca61d856003160b52c1d73866b0b88420af634cefa2`, ConfigMap mode (`--config /config/config.yaml`), modelRef `qwen3.8-27b-iqr-v4-radiance` (`hf://StillDeadcode/qwen3.8-27b-iqr-v4@e5f1b3ef70741d705a64a28b852acf3fcefcead7`, stages `qwen3.8-27b-iq5r-v4.rad` + `qwen3.8-27b-iq4r-s-v4.rad`, cache key `914951ec7d617dec`), served id `qwen3.8-27b-radiance`, kv-cache-dtype i8, max-num-seqs 6, prefix-cache-mib 16384.
   - `qwen3.8-27b-context-radiance` (same file): image `docker.io/stilldeadcode/radiance:1.17.0@sha256:6fb0e99bfb862e17cc15cb7b2f116c7dbdc831df59f82456a0691122e6cf5330`, CLI-args mode, modelRef `qwen3.8-27b-radiance` (the Model above), served id `qwen3.8-27b-context-radiance`, kv-cache-dtype `k6_v4`, `--state-cache-dtype f16`, `--attn-prefill-fp8 both`, `--live`, gpu-headroom-mib 96, prefix-cache-mib 12288.
   - `qwen4-35b-a3b-radiance` (`kube/deploy/apps/llmkube/models/qwen4-35b-a3b-radiance.yaml`): image `ghcr.io/jjgadgets/radiance:llm-as-embeddings@sha256:5214f2d0ca62513393043570ef4e7f7dac025d41f292a7902bee6c8e6b244dde` (custom fork), ConfigMap mode, modelRef `qwen4-35b-a3b-iqr-v4-stilldeadcode-radiance` (`hf://StillDeadcode/qwen4-35b-a3b-iqr-v4@55a158458c48806f745b01dc5112ec418991bf88`, file `qwen4-35b-a3b-iq4r-v4-df2-1215.rad`, `prefetch: true`, cache key `d05da7dfcdf28a1e`), served id `qwen4-35b-a3b-radiance`, `llm-embeddings: true` + `embedding-prompt-eol: default`, max-model-len 850100, host-mib 22528, IPC_LOCK capability + container seccomp Localhost profile `radiance/deploy/compose/seccomp-radiance.json`, modelCache claim `llmkube-model-cache`. Its ConfigMap references a stale staged path `/models/babf2534c68650f1/qwen4-35b-a3b-iq4r-v4-df2.rad` — the cache key and filename of a superseded revision; the live Model revision stages under key `d05da7dfcdf28a1e` with the `-1215` filename (Context item 6).
   - `muse-glimmer-radiance` (`kube/deploy/apps/llmkube/models/muse-glimmer.yaml`): image `stilldeadcode/radiance:1.17.0` (same digest as above), CLI-args mode, model `hf://DustinEwan/muse-glimmer-30b-nvfp4-dflash-fp4@b437d2bcc7594e1d7ed5b30cbee8c505d176437a` (file `muse-glimmer-30b-nvfp4-dflash-fp4.rad`, quantization nvfp4-dflash-fp4), served id `muse-glimmer-radiance`, max-model-len 131072, kv-cache-dtype i8, top-k 64, prefix-cache-mib 12288, IPC_LOCK.
2. **Router surface.** All four are backends of ModelRouter `llmkube-router`: backends `qwen4-35b-a3b-radiance` (displayName `qwen4-35b-a3b`), `qwen3-8-27b-radiance` (`qwen3.8-27b`), `qwen3-8-27b-context-radiance` (`qwen3.8-27b-context`), `muse-glimmer-radiance` (`muse-glimmer`). Rules expose the public model ids: `qwen4-35b-a3b`; `qwen3.8-27b` + `qwen3.8-27b-pro` (route `IfIdle` over the 27b + context backends); `qwen3.8-27b-context` (Wait); `muse-glimmer` + `muse-glimmer-slot-0..2` (Wait); `auto` and `auto-vision` (IfIdle over the vision-capable set). `defaultRoute: qwen3-8-27b-radiance`. Proxy: 1 replica, `responseHeaderTimeout`/`streamIdleTimeout` 86400s; the router's `requestTimeout` is `0s` (BackendTrafficPolicy `llmkube-router`).
3. **HTTPRoute `radiance`** (host `${APP_DNS_RADIANCE:=radiance}`, parentRef envoy-internal) points at `qwen4-35b-a3b-radiance:8000` (defined in `qwen4-35b-a3b-radiance.yaml`).
4. **Network policy.** CNP `llmkube-models` selects serving pods by `inference.llmkube.dev/runtime In [llamacpp, generic, vllm]` with `egress: []` (serving pods have no egress at all). CNP `llmkube-router-proxy` egress carries one block per runtime (`llamacpp`, `generic`, `vllm`, plus the voice pod on 8080) — the router may only reach pods whose runtime label matches a listed block.
5. **Staging conventions.** Cache key = SHA256(spec.source)[:16], verified against three live paths (recomputed 2026-12-24): `914951ec7d617dec` (27b), `d05da7dfcdf28a1e` (qwen4 current revision), `46cf597960b5ad01` (new muse-glimmer-1.5 source). Chat templates stage into PVC `llmkube-templates` (see `models/qwen-chat-template.yaml`, whose comments document the same convention).
6. **The stale qwen4 cache path** (item 1, third bullet) is a real defect of the generic-runtime ConfigMap approach: the hand-written config hardcodes a staged path that no longer matches the Model. The LLMKube-native radiance runtime writes each served entry's `model:` path itself from the staged file, which removes the class of defect entirely.

Owner requirements (from the task brief; not quoted verbatim): merge the four standalone Radiance services into ONE InferenceService; keep every public model id working 1-to-1; all models and the InferenceService in ONE file (no file fragmentation); replace the muse-glimmer model with Muse-Glimmer-1.5; preserve the old muse tuning knobs unless Radiance 2.x forces a change; fleet entry knobs per owner spec (recorded under Decision item 4).

Upstream facts verified by the lead (LLMKube 0.11.4 source, Radiance 2.13.0 source/docs, HF API) and re-confirmed for this record on 2026-12-24:

1. **LLMKube 0.11.4 has a native `radiance` runtime.** CRD `InferenceService.spec.runtime` enum includes `radiance` ("Radiance AMD GPU server (ROCm/HIP) serving .rad files; needs spec.image, configured through spec.radianceConfig", `https://crds.jank.ing/inference.llmkube.dev/inferenceservice_v1alpha1.json`). `spec.radianceConfig` has `additionalModels` (array, maxItems 8, entries `{name, modelRef, file}`; name is "the model id requests use: the key under models:"), `config` (Radiance YAML — server, cards, memory, scheduler, defaults, groups, models — merged over the file LLMKube generates; LLMKube owns `server.port`, `server.host` (= `spec.bindAddress`) and the `model:` path of every served entry; `server.api-key` rejected), and `modelFile`. Source `internal/controller/runtime_radiance.go` (defilantech/LLMKube main): `radianceServedID(isvc) = isvc.Spec.ModelRef` — the primary served id is the referenced Model's name; `radianceOperatorNames` = primary + additionalModels names; `radianceServes` also answers ids that are `models:` keys or `aliases:` in the user config. The chart ships `config/samples/inferenceservice_radiance.yaml` demonstrating the per-Model `prefetch: true` + dedicated claim pattern and the rule that an RWO claim must be attachable on the serving node (pin the prefetch there).
2. **Radiance fleet/multi-model mode** (codeberg.org/StillDeadcode/radiance, `docs/MULTIMODEL.md`, fetched 2026-12-24): one process behind one port serves multiple models; models load on demand and are parked (weights to host RAM or disk-tier) or unloaded under card pressure; `groups: <name>: exclusive: [ids]` means "never resident at the same time"; `aliases:` route requests to a model; fault isolation per model; `GET /admin/fleet` inspects residency; `scheduler.load-timeout` defaults to 300s; flex KV is ON by default (`flex: true`), so without an exclusive group the fleet may co-reside models and grow each one's KV into the other's space.
3. **Muse-Glimmer-1.5 exists at the pinned revision.** `hf://freqmodn/Muse-Glimmer-1.5-30B-iq4r-v4-df2@b2b91650da83eed44b0220d4d219de6f0081925b` (HF API, fetched 2026-12-24: lastModified 2026-12-19T15:51:50Z) contains `muse-glimmer-1.5-30b-iq4r-v4-df2.rad` (26,207,633,408 B = 26.2 GB; IQ4R-V4 weights + DFlash2 drafter), `muse15.jinja` (17,210 B), `radiance-iq4r-v4.yaml`, LICENSE, README.
4. **Meta's stock chat template fails to compile in Radiance 2.9.0**, and muse chat completions return 501 without an `override-chat-template` — hence the separate `muse15.jinja` template Model (lead-verified; the template file ships in the same HF revision).
5. **The fork image carries a feature absent upstream.** `ghcr.io/jjgadgets/radiance:llm-as-embeddings` is the only image carrying the custom `llm-embeddings` / `embedding-prompt-eol` feature the live qwen4 service depends on; verified absent from upstream Radiance 2.13.0. The image was built 2026-12-09, i.e. a base between v2.7.0 and v2.8.0. Every requested muse-glimmer-1.5 option exists in that base, and the `.rad` container format (`RAD_FORMAT_VER` 2) is unchanged since 2.5.0 — but the freqmodn container was converted and smoke-tested with Radiance 2.9.0, so end-to-end loading on this base is UNVERIFIED (flagged under Consequences and Follow-Ups).

## Decision Drivers

- Owner requirements (Context): one InferenceService, one file, 1-to-1 public model ids, Muse-Glimmer-1.5 replacement, owner-specified fleet knobs.
- Preserve every public surface byte-for-byte: router backend names/displayNames, rules, `defaultRoute`, `defaultRouteStrategy`, proxy timeouts, HTTPRoute `radiance`, and the served model ids clients send.
- Prefer native operator features over hand-rolled configuration (AGENTS rules 12-13): the radiance runtime owns staging paths, ConfigMap rendering, and prefetch gating — eliminating the stale-path defect class (Context item 6).
- Preserve the old ModelPool one-model-resident semantics on the shared R9700: no double-residency, and no risk of the fleet loading the 27B weights twice under default flex KV.
- Keep the qwen4 embeddings path (`llm-embeddings: true`) working — it is a live dependency and exists only in the fork image.
- Security posture unchanged or stricter: deny-all egress for serving pods (prefetch-only staging), RuntimeDefault pod seccomp, the qwen4 container seccomp profile, non-root 65536, read-only rootfs.
- Pin everything (AGENTS rules 3-4): image digest, HF revision SHAs, file names.
- Reversibility: `git revert` restores the deleted manifests; the image choice is explicitly a reversible default because the owner's answer was not received.

## Scope

In scope: the merge into ONE InferenceService `radiance` using LLMKube 0.11.4's native radiance runtime; the fleet config (served ids, aliases, exclusive group, merged knobs); the muse-glimmer model replacement (Muse-Glimmer-1.5) and its new chat-template Model; the four router backends repointed with `backendModelID`; the HTTPRoute repoint; the two CNP edits (`llmkube-models` runtime list, `llmkube-router-proxy` egress); the ModelPool member edit; consolidation into `models/radiance.yaml` and deletion of the three old files; the image decision (reversible default).

Out of scope: the llmkube chart/operator version (unchanged at 0.11.4); `qwen3.8-flash-next-strata` and every non-Radiance service (embed, rerank, tts, vllm, strata, voice); the DRA claim and resourceclaim-r9700.yaml; the `llmkube-models` PVC itself (embed/tts/vllm/strata still use it); router rules, defaultRoute, proxy settings (unchanged); the davetha qwen4 Model's continued unreferenced state (carried forward for parity; removal is an optional cleanup); the pre-existing inaccurate claim-name wording in `kube/deploy/core/hardware/amd-gpu-operator/README.md` (out of scope); runtime verification results (Follow-Ups).

## Considered Options

Central decision — how to serve the four models on the one R9700:

1. **Status quo: keep four standalone generic-runtime services serialized by ModelPool.** Rejected: four image pins (2.2.0, 1.17.0 ×2, fork), four pods' worth of sizing/security surface for one resident pod anyway, hand-written ConfigMaps with hardcoded staged paths (the stale qwen4 path, Context item 6), and no native fleet lifecycle. Rejected by owner directive to merge.
2. **Merge under `runtime: generic` with a hand-written radiance.yaml ConfigMap.** Technically possible (Radiance takes `--config` only), but it re-implements by hand what the native runtime automates: rendered ConfigMap, operator-owned `server.port`/`server.host`/model paths, prefetch gating, and per-Model staging. Rejected in favour of the native runtime (AGENTS rules 12-13).
3. **Native `radiance` runtime fleet InferenceService `radiance`.** **(Chosen.)** One pod, one image, one process; LLMKube 0.11.4 renders and owns the config; fleet mode serves all four ids from one port with on-demand load and park/unload.

Image for the merged service:

4. **Keep `ghcr.io/jjgadgets/radiance:llm-as-embeddings@sha256:5214f2d0...`** — the only image with the `llm-embeddings`/`embedding-prompt-eol` feature the live qwen4 service depends on. **(Initially chosen as a reversible default while the owner's answer was pending; superseded by option 5 on 2026-12-24 by owner decision.)** Cost that led to the supersession: the base is between Radiance v2.7.0 and v2.8.0, so loading the newly converted Muse-Glimmer-1.5 container on this base is unverified (Context item 5).
5. **Upstream `stilldeadcode/radiance:2.13.0`.** Proven for Muse-Glimmer-1.5 (the container was converted/smoke-tested on 2.9.0, and 2.13.0 is newer). **(Chosen by owner decision 2026-12-24.)** Accepted cost: `llm-embeddings`/`embedding-prompt-eol` do not exist upstream and Radiance refuses unknown config keys at load (each YAML model key becomes a `--key` argument; an unknown option fails `config_parse`, core/fleet/config.cpp), so the qwen4 entry drops both keys and loses its embeddings mode; the qwen4 chat/completions path is unaffected.
6. **Rebuild the fork on a >= 2.9 base.** The clean long-term fix for the unverified-load risk, but it is a build + digest-pin step that cannot complete inside this change; recorded as a Follow-Up, not a blocker (the choice in 4 is reversible: swapping the image is a one-line edit).

Residency semantics on the shared card:

7. **`groups.radiance-fleet.exclusive` over the four served ids.** **(Chosen.)** Preserves the old ModelPool one-model-resident semantics inside the fleet: models are never resident simultaneously, so the 27B weights can never be loaded twice (both 27b served entries read the same `qwen3.8-27b-iq4r-s-v4.rad`) and no flex-KV co-residency surprises appear on a 32 GB card.
8. **Fleet default (flex KV, no group).** Rejected: `flex: true` is the fleet default and would allow co-residency with per-model KV growth; on this single card that changes the tuned, serialized behavior the cluster has run with, and risks double-loading the 27B weights.

File layout:

9. **One file `models/radiance.yaml`** holding all Models, the InferenceService, the HTTPRoute, and the chat-template Model. **(Chosen — owner requirement: no file fragmentation.)** The three old files (`qwen3.8-27b-radiance.yaml`, `qwen4-35b-a3b-radiance.yaml`, `muse-glimmer.yaml`) are deleted.

Router wiring:

10. **Keep the four backend names/displayNames; repoint `inferenceServiceRef` at `radiance`; pin `backendModelID` per backend** to the served id each backend selects. **(Chosen.)** Rules, `defaultRoute`, `defaultRouteStrategy`, and the proxy are untouched, so every public model id keeps working 1-to-1. The alternative (renaming backends to the new served ids) would churn the rules' backend lists for no client benefit.

## Decision

We will merge the four standalone Radiance InferenceServices into ONE LLMKube-native fleet InferenceService named `radiance`, replace `muse-glimmer-radiance`'s model with Muse-Glimmer-1.5, and keep every public model id working 1-to-1.

**1. One InferenceService, native runtime.** `radiance` (namespace llmkube): `runtime: radiance`, `spec.modelRef: qwen4-35b-a3b-iqr-v4-stilldeadcode-radiance` — which, per LLMKube 0.11.4 (`radianceServedID = spec.ModelRef`), makes `qwen4-35b-a3b-iqr-v4-stilldeadcode-radiance` the PRIMARY served id — plus `spec.radianceConfig.additionalModels`: `qwen3.8-27b-radiance` and `qwen3.8-27b-context-radiance` (both `modelRef: qwen3.8-27b-iqr-v4-radiance`, `file: qwen3.8-27b-iq4r-s-v4.rad`) and `muse-glimmer-radiance` (`modelRef: muse-glimmer-radiance`, no `file`: the Model stages exactly one file, so the primary file is served). `spec.radianceConfig.config` declares the primary entry's `aliases: [qwen4-35b-a3b-radiance]` so requests may use either the primary id or the old served id, and carries the fleet configuration (item 4). Pod: sinon nodeSelector + `llm.internal` toleration, `resources.gpu: 1`, port 8000, `spec.bindAddress: 0.0.0.0` (the operator owns `server.host` and its default is `::`; all four old services bound 0.0.0.0 explicitly). Image: `docker.io/stilldeadcode/radiance:2.13.0@sha256:0e00ca2f8243da7e35f79df0eb0a57f76e0d1370034456f96bfada9d5ca0c328` (owner decision 2026-12-24; Considered Options 4-5). The qwen4 entry's fork-only keys `llm-embeddings`/`embedding-prompt-eol` are removed with it (item 10.10). Probes `/health` mirror the old services. Security: qwen4's security context becomes global — IPC_LOCK capability added, ALL dropped otherwise, container seccomp Localhost profile `radiance/deploy/compose/seccomp-radiance.json`, pod-level RuntimeDefault, non-root `${APP_UID_LLMKUBE:=65536}`, read-only rootfs (muse already carried IPC_LOCK; the profile file must exist on the sinon image — a Follow-Up verification item).

**2. Fleet residency.** `radianceConfig.config` declares `groups.radiance-fleet.exclusive: [qwen4-35b-a3b-iqr-v4-stilldeadcode-radiance, qwen3.8-27b-radiance, qwen3.8-27b-context-radiance, muse-glimmer-radiance]`, preserving the old ModelPool one-model-resident semantics (Considered Options 7-8). `memory.gpu-headroom-mib: 96` unified (was 24/24/96/96 per service) and `memory.host-mib: 22528` (the qwen4 value) becomes global. Pod sizing merged: cpu 2, memory 26Gi request/limit (the max of the four: 24/24/24/26).

**3. ModelPool.** `sinon-r9700` members become `radiance` (default) + `qwen3.8-flash-next-strata`; the four old member entries are removed. The pool still governs the R9700 slot sharing between the fleet and strata; the four-model serialization that the pool used to perform is now performed in-process by the fleet scheduler (load/park/unload; Consequences).

**4. muse-glimmer replacement (explicit owner direction).** Model `muse-glimmer-radiance` updated in place: `source: hf://freqmodn/Muse-Glimmer-1.5-30B-iq4r-v4-df2@b2b91650da83eed44b0220d4d219de6f0081925b` (revision 2026-12-19), `files: [muse-glimmer-1.5-30b-iq4r-v4-df2.rad]` (26.2 GB), `format: custom`, `quantization: IQ4R-V4`, `reclaimPolicy: Delete`, `prefetch: true` into `llmkube-model-cache`. New chat-template Model `muse-glimmer-chat-template` stages `muse15.jinja` from the same repo revision into `llmkube-templates` (cache path `/chat-template/46cf597960b5ad01/muse15.jinja`; cache key = SHA256(source)[:16], recomputed and verified for this record) because Meta's stock template fails to compile in Radiance 2.9.0 and chat completions return 501 without the override. The fleet entry for `muse-glimmer-radiance` per owner spec: `kv-cache-dtype: i8`, `max-model-len: 800000`, `max-num-seqs: 10`, `max-num-batched-tokens: 4096`, `num-speculative-tokens: auto`, `draft-window: adaptive`, `draft-hybrid: on`, `prefix-resume: nearest`; preserved old knobs: `prefix-cache-mib: 12288`, `vision-tower-placement: ram`, `temp: 1.0`, `top-k: 64`, `top-p: 0.95`, `min-p: 0.0`, `presence-penalty: 0.0`, `repetition-penalty: 1.0`, `reasoning-effort: medium`. `chat-template-kwargs: {"preserve_thinking": true}` is DROPPED for muse (muse15.jinja never reads it); `override-chat-template` points at the staged muse15.jinja.

**5. Router.** The four backends keep their names and displayNames; each gets `inferenceServiceRef: radiance` and `backendModelID` set to the served id it selects: `qwen4-35b-a3b-radiance` (resolved via the primary entry's alias), `qwen3.8-27b-radiance`, `qwen3.8-27b-context-radiance`, `muse-glimmer-radiance`. Rules, `defaultRouteStrategy: BackendNameMatch`, `defaultRoute: qwen3-8-27b-radiance`, and the proxy section are unchanged — every public model id (`qwen4-35b-a3b`, `qwen3.8-27b`, `qwen3.8-27b-pro`, `qwen3.8-27b-context`, `muse-glimmer` + slots, `auto`, `auto-vision`) keeps working 1-to-1.

**6. HTTPRoute.** `radiance` repoints from `qwen4-35b-a3b-radiance:8000` to `radiance:8000`; hostname, parentRef, and port unchanged. It moves into `models/radiance.yaml`.

**7. Network policy.** CNP `llmkube-models`: add `radiance` to the `inference.llmkube.dev/runtime` In list (new pods carry `inference.llmkube.dev/runtime: radiance` and would otherwise fall out of the policy's selector). CNP `llmkube-router-proxy`: add a `radiance` egress block mirroring the existing per-runtime blocks — the router may only reach pods whose runtime label matches a listed block, and the merged pods would otherwise be unreachable. Egress for the serving pods stays `[]` (deny-all), consistent with the prefetch-only staging model.

**8. Staging.** Serving pods have `egress: []`, so no pod can download anything. Every Radiance Model declares `modelCache.claimName: llmkube-model-cache` explicitly (owner direction 2026-12-24): every additional Model carries `prefetch: true` + that claim (mounted read-only, gated on the prefetch Job succeeding — the pattern from the LLMKube chart sample); the primary Model stages via the InferenceService's own `modelCache: {claimName: llmkube-model-cache, prefetch: true}` and declares the same claim; the unreferenced davetha Model declares the claim as its staging target (no prefetch). The muse chat template stages into `llmkube-templates` per the template convention (a template, not a weight Model). Prefetches are pinned to sinon (`prefetchNodeSelector` + `llm.internal` toleration) because `llmkube-model-cache` is ReadWriteOnce and must be attachable on the serving node.

**9. Files.** Everything lives in ONE file `kube/deploy/apps/llmkube/models/radiance.yaml` (owner requirement): the qwen4 Models (stilldeadcode + davetha, the latter kept unreferenced for parity), the 27b Model, the muse-glimmer Model (updated), the `muse-glimmer-chat-template` Model, the InferenceService `radiance`, and the HTTPRoute `radiance`. Delete `models/qwen3.8-27b-radiance.yaml`, `models/qwen4-35b-a3b-radiance.yaml`, `models/muse-glimmer.yaml`. The `llmkube-models` PVC stays (embed/tts/vllm/strata use it).

**10. Radiance 2.x deviations forced on the merged config** (each recorded because it changes previously deployed behavior):

   1. The context entry's `kv-cache-dtype k6_v4` becomes `i8`: packed caches `fp8_v4`/`k6_v4` were removed in Radiance 2.0.0; Radiance's error message names `i8` (int8 K and V, scale per token/head) as the replacement.
   2. The context entry's `--attn-prefill-fp8 both` and `--state-cache-dtype f16` flags are dropped (the `attn-prefill-fp8` flag was removed in Radiance 2.0.0).
   3. `server.live` / `--live` is dropped (a 1.x flag; it was already off in 2 of the 4 services).
   4. The qwen4 ConfigMap's stale cache path (Context item 6: `/models/babf2534c68650f1/qwen4-35b-a3b-iq4r-v4-df2.rad`, the cache key of superseded revision `d9d4be8` and the old filename) is fixed implicitly: the native runtime writes the staged path itself (current revision `55a1584` -> key `d05da7dfcdf28a1e`, file `qwen4-35b-a3b-iq4r-v4-df2-1215.rad`).
   5. `gpu-headroom-mib` unified to 96 (was 24/24/96/96 per service); `host-mib: 22528` (qwen4's value) becomes global.
   6. Pod sizing merged: cpu 2, memory 26Gi request/limit (max of the four); security context = qwen4's (IPC_LOCK + Localhost seccomp profile on the container, RuntimeDefault at pod level), which muse also carried.
   7. `spec.bindAddress: 0.0.0.0` is set because the operator owns `server.host` (default `::`) and all four old services bound 0.0.0.0 explicitly.
   8. ModelPool pod-swapping becomes in-process fleet load/park/unload. The first request per model after process start pays a fleet load (default `scheduler.load-timeout` 300s); this is acceptable because the router's `requestTimeout` is already `0s` and its response/stream idle timeouts are 86400s.
   9. Orphaned cache files remain after the claim switch (the 27b `.rad` files and the DustinEwan muse dir on `llmkube-models`; the old qwen4 dir `babf2534c68650f1` on `llmkube-model-cache`) — manual cleanup is a Follow-Up; the `llmkube-models` PVC itself stays.
   10. The qwen4 entry's `llm-embeddings: true` and `embedding-prompt-eol: default` are dropped with the switch to upstream 2.13.0 (owner decision 2026-12-24): upstream has no such keys and Radiance refuses unknown model config keys at load (each YAML key becomes a `--key` argument; unknown options fail `config_parse`, core/fleet/config.cpp), so keeping them on the upstream image would make the qwen4 engine refuse to load. The qwen4 embeddings mode is gone; its chat/completions path is unchanged.
   11. All four Radiance Models now declare `modelCache.claimName: llmkube-model-cache` explicitly (davetha and stilldeadcode were implicit or absent before; 27b and muse already declared it).

## Consequences

Positive:

- One image pin, one pod, one ConfigMap (rendered by the operator) instead of four hand-written ones; the stale-path defect class (Context item 6) is eliminated because the runtime owns every served entry's model path.
- Every public model id, backend name, displayName, rule, defaultRoute, and the HTTPRoute hostname keep working 1-to-1; no client change is required.
- Fleet mode serves all four ids from one process behind one port with on-demand load and park/unload, replacing the pod-level ModelPool swap for the four models; fault isolation per model comes with it (a faulted model is unloaded while the others keep serving).
- Muse-Glimmer-1.5 replaces the nvfp4-dflash-fp4 build: IQ4R-V4 + DFlash2 drafter, 800k context, adaptive draft window, hybrid drafting, prefix-resume — all with a working chat template (muse15.jinja) instead of the 501-returning stock template.
- The exclusive group keeps the tuned one-resident behavior, so the 27B weights cannot be double-loaded and flex-KV co-residency cannot surprise the card budget.
- Deny-all egress for serving pods is preserved; staging stays operator-managed prefetch with hash-verified Jobs.

Negative or limiting:

- The fork-only qwen4 embeddings mode (`llm-embeddings` / `embedding-prompt-eol`) is gone with the switch to upstream 2.13.0 (owner decision 2026-12-24); the qwen4 chat/completions path is unchanged. Restoring the mode requires rebuilding the fork on a >= 2.9 base and re-adding the two keys (Follow-Ups).
- The earlier UNVERIFIED-LOAD RISK for Muse-Glimmer-1.5 on the fork base (v2.7.0-v2.8.0) is resolved by the same decision: upstream 2.13.0 is newer than the 2.9.0 base the freqmodn container was converted and smoke-tested on.
- One pod now fronts all four ids: a pod-level fault (OOM, node loss, crash before fault isolation kicks in) takes all four model ids down together, whereas previously the pool would swap to another resident pod. The exclusive-group serialization already limited effective concurrency to one model at a time, so the availability delta is limited to the failure domain, not throughput.
- First request per model after process start pays an in-process fleet load (default load-timeout 300s) instead of a pod swap; long loads are tolerated by the router's 0s request timeout and 86400s idle timeouts.
- Merged pod sizing (26Gi memory) applies to all four models; the per-model 24Gi sizing of the old services is gone (the max is used globally).
- Orphaned cache files remain on two PVCs until manual cleanup (Follow-Up).

Neutral or operational:

- Rollback is `git revert` of the manifest change; the staged Muse-Glimmer-1.5 bytes are inert without the service. The image swap is a one-line, independently revertable edit.
- ModelPool `sinon-r9700` remains for the fleet + strata slot sharing; `qwen3.8-flash-next-strata` is untouched.
- The davetha qwen4 Model (`qwen4-35b-a3b-iqr-v4-davetha-radiance`) stays unreferenced, carried forward into the new file for parity; removing it is an optional cleanup.
- `kube/deploy/core/hardware/amd-gpu-operator/README.md` carries pre-existing inaccurate claim-name wording; out of scope here.

## Links

Upstream sources (verified 2026-12-24 unless noted):

- LLMKube chart 0.11.4: `oci://ghcr.io/defilantech/charts/llmkube` (pinned in `kube/deploy/apps/llmkube/app/chart.yaml`; bumped 0.11.2 -> 0.11.4 in commit `90e9bcb6f`).
- LLMKube CRD schema: https://crds.jank.ing/inference.llmkube.dev/inferenceservice_v1alpha1.json (`runtime` enum incl. `radiance`; `radianceConfig.{additionalModels,config,modelFile}`; `spec.bindAddress` default `::`; `modelCache.{claimName,prefetch}`).
- LLMKube radiance runtime source: https://github.com/defilantech/LLMKube `internal/controller/runtime_radiance.go` (`radianceServedID = spec.ModelRef`; operator-owned `server.port`/`server.host`/model paths; aliases answered), `config/samples/inferenceservice_radiance.yaml` (per-Model prefetch + claim pattern; RWO claim attachability).
- Radiance fleet/multi-model docs: https://codeberg.org/StillDeadcode/radiance `docs/MULTIMODEL.md` (one process/one port; on-demand load; park/unload; `groups.exclusive`; `aliases`; `/admin/fleet`; `scheduler.load-timeout` 300s; flex default-on).
- Muse-Glimmer-1.5: https://huggingface.co/freqmodn/Muse-Glimmer-1.5-30B-iq4r-v4-df2 @ `b2b91650da83eed44b0220d4d219de6f0081925b` (lastModified 2026-12-19; `muse-glimmer-1.5-30b-iq4r-v4-df2.rad` 26,207,633,408 B; `muse15.jinja` 17,210 B).
- Merged image: `docker.io/stilldeadcode/radiance:2.13.0@sha256:0e00ca2f8243da7e35f79df0eb0a57f76e0d1370034456f96bfada9d5ca0c328` (linux/amd64, pushed 2026-12-23; the `latest` tag resolves to the same digest; Docker Hub API, fetched 2026-12-24). Superseded fork: `ghcr.io/jjgadgets/radiance:llm-as-embeddings@sha256:5214f2d0ca62513393043570ef4e7f7dac025d41f292a7902bee6c8e6b244dde` (built 2026-12-09; base between v2.7.0 and v2.8.0; sole carrier of `llm-embeddings`/`embedding-prompt-eol`, absent from upstream 2.13.0).

Repository references:

- Files being merged/replaced (all deleted by this record): `kube/deploy/apps/llmkube/models/qwen3.8-27b-radiance.yaml`, `kube/deploy/apps/llmkube/models/qwen4-35b-a3b-radiance.yaml`, `kube/deploy/apps/llmkube/models/muse-glimmer.yaml`; new single file: `kube/deploy/apps/llmkube/models/radiance.yaml`.
- Edits elsewhere: `kube/deploy/apps/llmkube/models/common.yaml` (ModelPool `sinon-r9700` members/default; four router backends repointed + `backendModelID`), `kube/deploy/apps/llmkube/app/netpol.yaml` (`llmkube-models` runtime list; `llmkube-router-proxy` egress radiance block).
- Unchanged but load-bearing: `kube/deploy/apps/llmkube/models/resourceclaim-r9700.yaml` (DRA claim), `kube/deploy/apps/llmkube/models/qwen-chat-template.yaml` (cache-key convention precedent), `kube/deploy/apps/llmkube/app/chart.yaml` (chart 0.11.4).
- Governance: `AGENTS.md` (rules 3-4, 12-15; rule 15 — cite only verified facts), `.agents/security.md`, `.agents/networking.md`.

Related ADRs (this repo has duplicate-numbered ADR files; referenced by exact filename, nothing renumbered):

- No prior ADR governs the Radiance services; this record is INITIAL for this topic. It follows the merge pattern and format of [ADR-0009](0009-merge-kokoro-and-qwen3-asr-into-a-single-voice-service.md) (merge Kokoro + Qwen3-ASR into one `voice` service), which it does not supersede or amend — different models, runtime, and GPU vendor.
- [ADR-0007](0007-serve-qwen3-asr-realtime-on-the-tesla-t4.md) and the voice ADRs' ModelRouter facts (router buffers bodies; multipart/WebSocket limits) are unaffected by this record.

## Follow-Ups

- Post-merge validation obligations (user/cluster step, after Flux reconciles):
  - prefetch Jobs succeed for all four served models + the chat template (hash-verified, pinned to sinon);
  - the rendered ConfigMap's model paths match the staged cache keys (`d05da7dfcdf28a1e` qwen4, `914951ec7d617dec` 27b, `46cf597960b5ad01` muse);
  - `GET /v1/models` lists the primary id, its alias `qwen4-35b-a3b-radiance`, and the three additional ids;
  - router dispatch returns 200 for every public id (`qwen4-35b-a3b`, `qwen3.8-27b`, `qwen3.8-27b-pro`, `qwen3.8-27b-context`, `muse-glimmer` + slots, `auto`, `auto-vision`);
  - muse chat returns 200, not 501 (muse15.jinja override) on upstream 2.13.0;
  - fleet exclusive residency confirmed via `GET /admin/fleet` (never two of the four resident simultaneously);
  - the seccomp profile file `radiance/deploy/compose/seccomp-radiance.json` is present on the sinon node image (otherwise the pod's container seccomp setup fails);
  - host RAM headroom under park/swap (host-mib 22528 budget) on sinon.
- The qwen4 embeddings mode can be restored only by rebuilding `ghcr.io/jjgadgets/radiance` on a >= 2.9 Radiance base (keeping `llm-embeddings`), re-pinning that image, and re-adding the `llm-embeddings`/`embedding-prompt-eol` keys — owner decision 2026-12-24 dropped them in favour of upstream 2.13.0.
- Manual cleanup of orphaned cache files: the 27b `.rad` files and the DustinEwan muse dir on `llmkube-models`; the old qwen4 dir `babf2534c68650f1` on `llmkube-model-cache`. The `llmkube-models` PVC itself stays (embed/tts/vllm/strata use it).
- Optional cleanup: remove the unreferenced davetha qwen4 Model (`qwen4-35b-a3b-iqr-v4-davetha-radiance`).
- Out of scope but noted: pre-existing inaccurate claim-name wording in `kube/deploy/core/hardware/amd-gpu-operator/README.md`.
- Implementation tracking lives outside this ADR (manifest changes under `kube/deploy/apps/llmkube/models/`, netpol edits in `kube/deploy/apps/llmkube/app/netpol.yaml`, router/pool edits in `models/common.yaml`).
- No follow-up ADR is expected unless the merge, the fleet config, the image, or the wiring changes; any such change supersedes or amends this record via a new ADR.
