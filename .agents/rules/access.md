---
paths:
  - "kube/**"
---

# Changes to workload access

For changes to routes, labels or permissions, compare effective access before and after the change. Check rendered Pod labels against both ingress and egress policies. Prefer the existing destination-owned opt-in label. Check generated Jobs separately and keep app-specific DNS exceptions out of shared Cilium policy.

Trace an exposed route through its listener, backend and authentication policy. Check cross-namespace ReferenceGrants. Identify an allowed request and a request that should fail. An internal route still needs its intended access controls.

Check which containers can use each mounted token, Secret or writable volume. When a worker processes untrusted input, verify it cannot inherit a controller's privileges through a shared Pod or a namespace-wide allow rule.
