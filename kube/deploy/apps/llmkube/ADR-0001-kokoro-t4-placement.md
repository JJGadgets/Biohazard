# ADR-0001: Place Kokoro on the Tesla T4

## Status

Proposed, 2026-12-02

## Context

Kokoro needs the NVIDIA Tesla T4 on `sinon`. The assumed NVIDIA inventory is one T4 and one GTX 1060. The GPU Operator currently advertises eight time-sliced `nvidia.com/gpu` resources per card. A generic one-slot request does not select a particular card. LLMKube v0.10.19 limits an InferenceService GPU count to eight.

This decision covers GPU placement for Kokoro. Deployment and cluster validation remain pending because no Kubernetes context is available.

## Decision

Keep the existing NVIDIA device plugin. Select a seven-replica time-slicing configuration for `sinon` alone using the `nvidia.com/device-plugin.config` node label, supplied through a node-specific Node Feature Discovery `NodeFeature`. Gate Kokoro placement on both the hostname and the GPU Feature Discovery seven-replica label. Request eight shared `nvidia.com/gpu` slots for Kokoro, with multi-slot requests permitted by the plugin. With exactly two healthy cards and seven slots per card, an allocation of eight must include both cards.

Before starting Kokoro, use `nvidia-smi` to identify exactly one Tesla T4 among the allocated devices and set `CUDA_VISIBLE_DEVICES` to its full UUID. Fail closed if identification is ambiguous, the T4 is missing, or its UUID is unavailable. Revalidate this placement if the inventory, replica count, plugin behavior, or LLMKube GPU limit changes.

## Rationale and consequences

This retains the existing plugin and uses its allocation to expose the T4 despite the CRD limit. Fourteen total slots leave six after Kokoro's allocation, including capacity for the three existing always-on single-slot NVIDIA services. Available capacity and successful allocation still depend on other workloads and device health. Changing the node configuration may disrupt GPU workloads and requires validation and a rollback path.

Time slicing provides shared access, not GPU memory or fault isolation. Eight slots do not reserve eight shares of compute, and Kokoro receives access to both cards even though CUDA selects the T4. `CUDA_VISIBLE_DEVICES` is application selection, not a security boundary. GPU contention can affect latency or cause out-of-memory failures. Validate the selected UUID, allocation, remaining capacity, and existing services before relying on this placement.

## Alternatives

- Keep eight slices and request one slot. This preserves current capacity but cannot guarantee the T4.
- Adopt NVIDIA Dynamic Resource Allocation. Device-specific selection is attractive, but coexistence with the current device plugin and a broader migration need investigation.
- Bypass plugin injection and grant devices manually. This could expose the T4 directly but bypasses normal allocation and requires manual device access management.

## References

- [Current time-slicing configuration](../../core/hardware/nvidia/app/time-slicing.yaml)
- [NVIDIA device plugin configuration and sharing](https://github.com/NVIDIA/k8s-device-plugin#shared-access-to-gpus)
- [NVIDIA CUDA device selection](https://docs.nvidia.com/cuda/cuda-programming-guide/05-appendices/environment-variables.html)
- [Node Feature Discovery customization](https://kubernetes-sigs.github.io/node-feature-discovery/stable/usage/customization-guide.html)
- [NVIDIA GPU Operator time slicing](https://docs.nvidia.com/datacenter/cloud-native/gpu-operator/latest/gpu-sharing.html)
- [LLMKube v0.10.19 InferenceService API](https://github.com/defilantech/llmkube/blob/v0.10.19/api/v1alpha1/inferenceservice_types.go)
