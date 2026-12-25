# ADR-0014: Scale the Insurgency Sandstorm Server to Zero with a KEDA ScaledObject and a Cilium Zero-Backend Drop Signal

## Status

Proposed

## Date

2026-12-26

## Deciders

Repo owner (JJGadgets / jj) directed the goal, verbatim: "/manager create a PR to add working liveliness probes and autoscaling with scale to zero based on the Cilium loadbalancer service to Insurgency Sandstorm game server." This record is Proposed pending PR review; the design was directed by the owner and is documented here for traceability. Implementation follows separately.

## Context

The Insurgency Sandstorm UE4 dedicated server (`kube/deploy/apps/insurgency-sandstorm/app/hr.yaml`) is a single-Deployment workload fronted by a `type: LoadBalancer` Service whose VIP is a Cilium LB IPAM IP (`io.cilium/lb-ipam-ips: ${APP_IP_SANDSTORM:=127.0.0.1}` annotation) announced to the network via BGP (`kube/deploy/core/_networking/cilium/loadbalancer/BGP.yaml`; the L2 announcement backup is disabled — `l2announcements.enabled: false` in `kube/deploy/core/_networking/cilium/app/config/biohazard/helm-values.yaml`). ADR-0013 defines this app's A2S exec probes; its readiness gating (a pod is not a LoadBalancer endpoint until the server answers queries) is a load-bearing coupling for this record.

The current state of the autoscaling ask is a fully commented-out KEDA `ScaledObject` draft (`kube/deploy/apps/insurgency-sandstorm/app/keda.yaml`): `minReplicaCount: 0`, `maxReplicaCount: 1`, `cooldownPeriod: 0`, and a single `prometheus` trigger querying `irate(hubble_flows_processed_total{destination_workload="insurgency-sandstorm", source="reserved:world", source_pod!~"coredns.*"})>0` (threshold `1`, `serverAddress: http://vmsingle-victoria.monitoring.svc.cluster.local:8429`) with the note "TODO: disabled temporarily because there's no metrics for detecting Cilium LB traffic to scale back up". The TODO is accurate and identifies the core problem: **at 0 replicas there is no `destination_workload` series (no pods, no flows), so an activity-only trigger can never wake the server.**

Constraints and verified facts shaping the design (all source citations against Cilium tag `v1.19.10` unless noted; verified 2026-12-26):

1. **KEDA 2.19.0 is deployed cluster-wide** (`kube/deploy/core/monitoring/keda/app/hr.yaml`, chart 2.19.0; CRDs installed — chart default `crds.install: true`). KEDA 2.19 ships 79 scalers and **none** for Cilium, Hubble, or any load-balancer signal (verified against the 2.19 scalers index, Context link below). The `prometheus` trigger is therefore the only mechanism.

2. **At 0 replicas, Cilium today rejects — invisibly.** Packets to the announced VIP enter Cilium's LB datapath; backend selection fails because `svc->count == 0` (`bpf/lib/lb.h:2081,2137` -> `goto no_service` -> `DROP_NO_SERVICE`, `-158`, `bpf/lib/drop_reasons.h`). The agent default for the no-backend behavior is `"reject"` (`pkg/defaults/defaults.go`, `ServiceNoBackendResponse = "reject"`; introduced by PR #28157, "Respond with ICMP reply for traffic to services without backends"). In reject mode the `SERVICE_NO_BACKEND_RESPONSE` BPF macro is compiled in (`pkg/datapath/linux/config/config.go:232-234` — defined only when the option is `reject`), and `bpf/lib/nodeport.h:2817-2828` tail-calls `CILIUM_CALL_IPV4_NO_SERVICE` (`bpf/lib/lb.h:2202-2221`), which generates an ICMP port-unreachable reply (`generate_icmp4_reply(ICMP_DEST_UNREACH, ICMP_PORT_UNREACH)`) and redirects it. On success **no drop notification is emitted** — no `cilium_drop_count_total` increment, no `hubble_drop_total`, no Hubble flow. Nothing observable, nothing to scale on. (The chart default `enableNoServiceEndpointsRoutable: true` — `install/kubernetes/cilium/values.yaml` — keeps the VIP route announced at 0 endpoints, which is why packets arrive at all.)

3. **`"drop"` mode makes zero-backend traffic observable.** With the agent option set to `drop`, the macro is not compiled in, `lb4_local` returns `DROP_NO_SERVICE`, and the host-program tail handler emits `send_drop_notify_error_ext` (`bpf/bpf_host.c`), i.e. `_send_drop_notify` (`bpf/lib/drop.h`): it updates `cilium_drop_count_total` directly via `_update_metrics` AND tail-calls `CILIUM_CALL_DROP_NOTIFY` to emit the Hubble drop event (the tail-call return is ignored — the counter is the always-updated backstop). Hubble relay renders it as `hubble_drop_total` with context labels plus `reason` and `protocol` labels (`pkg/hubble/metrics/drop/handler.go:40-56`; the upstream test asserts the `reason` label carries the proto enum name, e.g. `"POLICY_DENIED"` — `pkg/hubble/metrics/drop/handler_test.go`). The enum name for `-158` is `SERVICE_BACKEND_NOT_FOUND` (`api/v1/flow/flow.proto:462`; `pkg/monitor/api/drop.go:158`, "Service backend not found"). **Source-derived expectation, requires runtime verification:** the drop flow's labels resolve to `source="reserved:world"` and `destination=<the LB VIP>` (no DNAT occurs for a zero-backend service, so the destination is the packet's original VIP).

4. **The chart plumbing exists and is documented.** The Cilium chart (1.19.10) documents the top-level `serviceNoBackendResponse` value in `values.yaml` (lines 3074-3078: "Configure what the response should be to traffic for a service without backends. Possible values: reject (default), drop", default `reject`) and in `values.schema.json` (line 6252: `{"type": "string"}`); the chart template `templates/cilium-configmap.yaml` (lines 566-567) renders it into the agent config as `service-no-backend-response`. The agent accepts only `reject|drop` and defaults to `reject` (`pkg/option/config.go`). This repo previously relied on the default `reject` (the chart's default and the agent's default), which makes zero-backend drops invisible to metrics (Context item 2); `drop` is what makes them observable.

5. **The metrics pipeline to vmsingle already exists.** Hubble enables the `drop` metric type with source/destination context (`kube/deploy/core/_networking/cilium/app/hr.yaml:83`), the relay ServiceMonitor scrapes at 60s (`hr.yaml:89-91`), `dropEventEmitter` includes `service_backend_not_found` (`hr.yaml:118-120`), and VMAgent runs with `selectAllByDefault: true` remote-writing to `vmsingle-victoria.monitoring.svc.cluster.local:8429` (`kube/deploy/core/monitoring/victoria/cluster/vmagent.yaml`). KEDA operator egress to vmsingle is pre-wired by pod labels (`kube/deploy/core/monitoring/keda/app/hr.yaml:19-25`, `egress.home.arpa/kps: allow` -> the labelled victoria ingress netpol `kube/deploy/core/monitoring/victoria/cluster/netpol.yaml`). No netpol changes are needed.

6. **The two flags are coupled.** `enableNoServiceEndpointsRoutable` must stay `true`: with 0 endpoints, Cilium's service-route/BGP config withdraws the route when the flag is false (flag `enable-no-service-endpoints-routable`, default true — `pkg/svcrouteconfig/cell.go`; withdraw behavior from PR #40717, "bgp: withdraw route when svc has no endpoints"). If the route is withdrawn at 0 endpoints, packets never arrive and wake becomes impossible. (With the flag false and eTP=Cluster, `handle_nonroutable_endpoints_v4` — `bpf/lib/lb.h:2407-2417` — punts to the host stack instead of emitting a Cilium drop event, so the signal is still absent.)

7. **The Cilium release in use is chart 1.19.10** (`kube/deploy/core/_networking/cilium/app/hr.yaml:19`). (The `v1.19.4` schema comment at `kube/deploy/core/_networking/cilium/app/config/biohazard/helm-values.yaml:2` is stale.)

Assumptions that require runtime verification (not presented as fact): the live `hubble_drop_total` label values (Follow-Ups R4), the existence of `hubble_flows_processed_total{destination_workload="insurgency-sandstorm"}` while running, client-visible behavior at 0 replicas after the switch to drop mode, and AFK/idle traffic behavior.

## Decision Drivers

- Owner directive (quoted goal above): autoscaling with scale to zero based on the Cilium loadbalancer service.
- The wake signal must exist exactly in the 0/NotReady-endpoint state, where the activity metric cannot fire.
- One authoritative UE4 server: never scale out (`maxReplicaCount: 1`).
- A monitoring/metrics outage must never kill a running game server (fallback).
- No scale-down flapping during boot — coupling with ADR-0013's readiness gating.
- Minimal blast radius for the one required cluster-wide Cilium value; scoped to the biohazard values file.
- Reuse the existing metrics pipeline (Hubble drop metrics -> vmsingle -> KEDA); no new components or netpols (AGENTS.md rules 13/15).

## Scope

In scope: the KEDA `ScaledObject` replacing the commented draft in `kube/deploy/apps/insurgency-sandstorm/app/keda.yaml` (two triggers, replica bounds, polling interval, cooldown, fallback); one scoped Cilium value (`serviceNoBackendResponse: drop`) in `kube/deploy/core/_networking/cilium/app/config/biohazard/helm-values.yaml`.

Out of scope: probe design (ADR-0013 — unchanged, not re-decided here); other apps; other clusters (the value is scoped to the biohazard values file); netpol changes (pre-wired); BGP/L2 announcement configuration (unchanged); metrics-backend choice (vmsingle is given).

## Considered Options

1. The original commented draft: activity-only trigger + `cooldownPeriod: 0`.
2. Wake on an unscoped `cilium_drop_count_total{reason="Service backend not found"}` query (fallback query without destination scoping).
3. `enableNoServiceEndpointsRoutable: false`.
4. Always-on sentinel/beacon pod.
5. No scale-to-zero (`minReplicaCount: 1`, activity trigger only).
6. KEDA ScaledObject with two complementary Prometheus triggers (wake on scoped zero-backend drops + activity on external flows), `cooldownPeriod: 900`, fallback `replicas: 1`, plus one scoped Cilium value `serviceNoBackendResponse: drop` making zero-backend LB drops observable. **(Chosen.)**

## Decision

We will scale the Insurgency Sandstorm server to zero with a KEDA `ScaledObject` driven by two complementary Prometheus triggers, and make the zero-backend wake signal observable with one scoped Cilium value.

**1. Make zero-backend LB traffic observable (one scoped Cilium value).** Add top-level `serviceNoBackendResponse: drop` to `kube/deploy/core/_networking/cilium/app/config/biohazard/helm-values.yaml` (agent-global for cluster biohazard; other clusters keep the chart default `reject`). Keep `enableNoServiceEndpointsRoutable` at its default `true` — the two flags are coupled (Context item 6). The chart renders the value into the agent config (Context item 4); the agent roll-out is already enabled (`rollOutCiliumPods: true`).

**2. Replace the commented draft with a two-trigger ScaledObject** (`app/keda.yaml`):

- `scaleTargetRef`: Deployment `insurgency-sandstorm`; `minReplicaCount: 0`; `maxReplicaCount: 1` (one authoritative UE4 server, never scale out); `pollingInterval: 30` (0->1 latency, and polling continues at zero replicas); `cooldownPeriod: 900` (15 min idle before scale to zero — the draft's `cooldownPeriod: 0` was dangerous: it scaled down the instant the metric dipped); `fallback: { failureThreshold: 3, replicas: 1 }` (a monitoring outage must not kill the game server).
- Trigger **wake** (valid only at 0/NotReady endpoints): `sum(increase(hubble_drop_total{reason="SERVICE_BACKEND_NOT_FOUND",source="reserved:world",protocol="UDP",destination="<the APP_IP_SANDSTORM var>"}[5m]))`, threshold `"1"`. The destination matcher uses the Flux postBuild-substituted `${APP_IP_SANDSTORM}` var (`kube/deploy/apps/insurgency-sandstorm/vars.yaml`, same mechanism as the hr.yaml Service annotation; per the ADR-0010 fail-closed convention, no `:=` default — a missing value must fail the Kustomization, not silently keep the server dead).
- Trigger **activity** (valid while pods exist): `sum(irate(hubble_flows_processed_total{destination_workload="insurgency-sandstorm",source="reserved:world"}[5m]))`, threshold `"1"`. Both triggers use `serverAddress: http://vmsingle-victoria.monitoring.svc.cluster.local:8429` and leave `ignoreNullValues` at its default `true` (empty series => metric 0 — needed at 0 replicas before any series exists; KEDA 2.19 prometheus scaler docs).

**3. Handoff semantics.** At 0 replicas only the wake trigger can fire. During boot the pod is NotReady, so it is still not a ready endpoint (ADR-0013 readiness gating) and zero-backend drops keep firing — KEDA holds replicas at 1 until Ready, so there is no scale-down flap mid-boot (this is the documented coupling with ADR-0013). Once Ready, the activity trigger takes over. Both zero for 15 minutes => scale to 0. KEDA drives an HPA and does not wait for readiness; the readiness gating is what keeps the wake signal alive during boot.

**4. Operational expectations.** Cold wake = KEDA poll (<=30s) + vmagent scrape (60s) + scale-up + pod boot + UE init (mod.io sync + map load, minutes) => players should expect up to ~10-15 minutes on a cold wake; the first joiner's packets are what wake it. Any UDP packet to the announced VIP at 0 replicas wakes the server (internet-reachable LB IP by design; scanner noise inherent to scale-to-zero). AFK caveat: if connected-but-idle clients generate no inbound packets, the server sleeps after cooldown and drops AFK players — Sandstorm keepalive behavior unknown; tune `cooldownPeriod` after observation (runtime verification). First-apply transient: KEDA scales toward the metric-driven target at ScaledObject creation; apply during a quiet window.

**5. Security posture.** The wake signal is driven by internet-origin UDP packets to an announced LB IP — inherently internet-reachable by design (`ingress.home.arpa/world: allow` label). Scale-to-zero therefore exposes a remote "wake the server" side effect: scanner noise causes unnecessary boots; the resource-DoS vector is bounded because `maxReplicaCount: 1` and the server itself is internet-facing anyway. No new attack surface is introduced by the ADR-0013 probes (loopback) or by the ScaledObject (the in-cluster metrics path is pre-wired; no new netpol, no new credentials).

## Rationale

- The wake signal must exist exactly when 0 replicas, and the only packet-visible event in that state is the zero-backend drop. Making it observable is the minimal change that creates the signal: one scoped value on an existing cluster component (AGENTS.md rules 13/15 — no new component). Reject mode is invisible by construction (Context items 2-3), so drop is the only mode that can produce a metric.
- Two triggers with disjoint validity domains (wake: no endpoints; activity: endpoints exist) give a clean handoff with no flapping window; ADR-0013's readiness gating keeps drops firing during boot, preventing scale-down mid-boot.
- `cooldownPeriod: 900` replaces the draft's dangerous `0` (any metric gap — scrape failure, momentary idle — would scale to 0 mid-session); the `fallback` block ensures a monitoring outage cannot kill the server.
- `maxReplicaCount: 1` preserves the single authoritative UE4 server (the game does not shard); `pollingInterval: 30` bounds wake latency and keeps polling alive at zero replicas.
- Scoping the wake query by destination = the app's own VIP keeps the blast radius to this service; the unscoped `cilium_drop_count_total` alternative false-wakes on any zero-backend service cluster-wide (option 2, degraded mode only).
- The destination value reuses the existing `${APP_IP_SANDSTORM}` var rather than hardcoding an IP: the VIP already flows through vars.yaml/postBuild substitution for the Service annotation, so there is one source of truth.

## Consequences

Positive:

- Scale-to-zero becomes possible: the server sleeps after 15 min idle and wakes on the first joiner's packets (or any scanner packet).
- The wake signal is service-scoped (destination = this app's VIP) and source-scoped (`reserved:world` external traffic) — no cross-service false wakes.
- The whole metrics path is pre-wired (Hubble drop metrics + `dropEventEmitter` + relay ServiceMonitor + VMAgent + KEDA egress netpol): zero new infrastructure, zero netpol changes.
- `cilium_drop_count_total` remains an always-updated backstop (`bpf/lib/drop.h` updates it before the Hubble tail call).
- A monitoring outage cannot scale the server down (fallback) and cannot keep it up spuriously (metric 0 on empty series).

Negative or accepted risks:

- **Blast radius (honest):** the value is agent-global for cluster biohazard. Every zero-backend LB/ClusterIP/NodePort service in the cluster switches from BPF-generated ICMP port-unreachable to drop + event. Client-visible behavior may become silence (UDP) or kernel-generated ICMP instead of Cilium's reject — runtime verification item. Drop Events/k8s events for `service_backend_not_found` start appearing.
- **Wake side effect from the internet:** any internet-origin UDP packet to the announced VIP boots the server (by design; the IP is internet-reachable). Scanner noise => unnecessary boots; bounded by `maxReplicaCount: 1` and the server being internet-facing anyway.
- **Label values are source-derived, not runtime-verified:** `hubble_drop_total{source="reserved:world",destination=<VIP>}` must be confirmed live (Follow-Ups R4). If the scoped wake query cannot be satisfied, fall back to the degraded unscoped query (option 2) or re-scope the matcher.
- **`hubble_drop_total` depends on the drop-notify tail call succeeding** (R10); `cilium_drop_count_total` is the backstop but carries no destination label.
- **AFK players may be dropped:** if connected-but-idle clients generate no inbound packets, the server sleeps after cooldown (Sandstorm keepalive behavior unknown — runtime verification; tune `cooldownPeriod` accordingly).
- **Cold-wake latency:** ~10-15 min worst case; the first joiner waits.
- **First-apply transient:** KEDA scales toward the metric-driven target at ScaledObject creation; apply during a quiet window.

Neutral or operational:

- The loopback A2S probes (ADR-0013) do not source `reserved:world` traffic, so they do not by themselves keep the server awake (expectation — verify alongside R4/R7).
- The stale `v1.19.4` schema comment in `helm-values.yaml` can be corrected in the implementation PR (housekeeping).
- No new attack surface: probes are loopback; the ScaledObject uses the pre-wired in-cluster metrics path.

## Pros and Cons of the Options

### 1. Original commented draft (activity-only trigger, cooldownPeriod 0)

- Pros: already sketched in-repo; no cluster change.
- Cons: no wake signal at 0 replicas (its own TODO — the `destination_workload` series does not exist without pods); `cooldownPeriod: 0` scales to zero the instant the metric dips (any scrape gap or momentary idle drops the server mid-session).
- Rejected: cannot wake, and dangerous once running.

### 2. Wake on unscoped cilium_drop_count_total

- Pros: `cilium_drop_count_total` increments via direct map update even if the Hubble tail call fails (`bpf/lib/drop.h`), so it is the robust backstop; no dependency on label resolution.
- Cons: the metric has NO destination/service label — any zero-backend service anywhere in the cluster (or an endpoint-rollout drain of any service) false-wakes this server.
- Rejected as primary; kept as degraded mode only if the scoped `hubble_drop_total` series cannot be verified at runtime (R4/R10).

### 3. enableNoServiceEndpointsRoutable: false

- Pros: superficially "more correct" for zero-endpoint semantics.
- Cons: with eTP=Cluster it still emits nothing (packet punted to the host stack, `bpf/lib/lb.h:2407-2417`); with eTP=Local it breaks reachability (BGP withdraws the LB route at 0 endpoints, PR #40717), making wake impossible — packets never arrive.
- Rejected: does not produce the signal and risks removing reachability.

### 4. Always-on sentinel/beacon pod

- Pros: keeps something always running to answer probes.
- Cons: AGENTS.md rule 13 (no demonstrated need for new infrastructure); technically useless — a sentinel cannot intercept VIP traffic when the game Service has 0 endpoints, and synthetic probe traffic would keep the server permanently awake, defeating scale-to-zero.
- Rejected: rule violation plus technically incoherent.

### 5. No scale-to-zero (minReplicaCount: 1, activity trigger only)

- Pros: zero cluster-wide change; simple; no wake-latency UX.
- Cons: contradicts the explicit owner objective (scale to zero); the server runs 24/7.
- Rejected: owner directive; kept as the safe fallback if review vetoes the Cilium change (the ScaledObject then only ever scales down to 1).

### 6. Two-trigger ScaledObject + scoped Cilium serviceNoBackendResponse: drop (chosen)

- Pros: satisfies every decision driver — a service-scoped wake signal that exists exactly at 0 replicas; clean wake/activity handoff coupled to ADR-0013 readiness; monitoring-outage safe (fallback); single authoritative server (max 1); reuses the fully pre-wired metrics pipeline; one scoped cluster value instead of new infrastructure; fully reversible (one values line + one manifest).
- Cons: agent-global blast radius within biohazard (zero-backend behavior changes cluster-wide for this cluster); label values source-derived pending runtime verification; internet-origin wake side effect; cold-wake latency; AFK caveat.
- Chosen: the only option that satisfies the owner's goal end to end.

## Links

Upstream sources (verified 2026-12-26 against Cilium tag `v1.19.10` unless noted):

- Cilium https://github.com/cilium/cilium — `bpf/lib/lb.h` (`svc->count == 0` -> `no_service`; `tail_no_service_ipv4` ICMP reject handler; `handle_nonroutable_endpoints_v4` eTP punt), `bpf/lib/nodeport.h` (reject-vs-drop branch, `SERVICE_NO_BACKEND_RESPONSE`), `bpf/lib/drop_reasons.h` (`DROP_NO_SERVICE` -158), `bpf/lib/drop.h` (`_send_drop_notify`: `_update_metrics` + `CILIUM_CALL_DROP_NOTIFY` tail call), `bpf/bpf_host.c` (tail handlers emit `send_drop_notify_error_ext`), `pkg/datapath/linux/config/config.go:232` (macro defined only for `reject`), `pkg/defaults/defaults.go` (default `reject`), `pkg/option/config.go` (`reject|drop` validation), `pkg/hubble/metrics/drop/handler.go` + `handler_test.go` (`hubble_drop_total` labels incl. `reason`/`protocol`), `api/v1/flow/flow.proto:462` + `pkg/monitor/api/drop.go:158` (`SERVICE_BACKEND_NOT_FOUND` / "Service backend not found"), `pkg/svcrouteconfig/cell.go` (`enable-no-service-endpoints-routable`, default true), `install/kubernetes/cilium/templates/cilium-configmap.yaml` (`serviceNoBackendResponse` -> agent config, lines 566-567), `install/kubernetes/cilium/values.yaml` (`serviceNoBackendResponse` documented at lines 3074-3078, default `reject`; `enableNoServiceEndpointsRoutable: true` default), `install/kubernetes/cilium/values.schema.json` (`serviceNoBackendResponse`, line 6252)
- Cilium PRs: https://github.com/cilium/cilium/pull/28157 (ICMP reply for services without backends — the `reject` default), https://github.com/cilium/cilium/pull/40717 (BGP withdraws the route when a service has no endpoints)
- KEDA 2.19: https://keda.sh/docs/2.19/scalers (no Cilium/Hubble/LB scaler among the 79 scalers), https://keda.sh/docs/2.19/scalers/prometheus/ (`ignoreNullValues` default `true`), https://keda.sh/docs/2.19/reference/scaledobject-spec/ (`pollingInterval`, `cooldownPeriod`, `fallback`)

Repository references:

- Target manifests: `kube/deploy/apps/insurgency-sandstorm/app/keda.yaml` (commented draft), `kube/deploy/apps/insurgency-sandstorm/app/hr.yaml` (Service annotation `io.cilium/lb-ipam-ips: ${APP_IP_SANDSTORM:=127.0.0.1}`; `ingress.home.arpa/world: allow` label), `kube/deploy/apps/insurgency-sandstorm/vars.yaml` (`APP_IP_SANDSTORM` template line)
- Cilium: `kube/deploy/core/_networking/cilium/app/hr.yaml` (chart 1.19.10; hubble metrics incl. `drop` type, relay ServiceMonitor 60s, `dropEventEmitter` with `service_backend_not_found`, `rollOutCiliumPods: true`), `kube/deploy/core/_networking/cilium/app/config/biohazard/helm-values.yaml` (change target), `kube/deploy/core/_networking/cilium/loadbalancer/BGP.yaml`, `kube/deploy/core/_networking/cilium/loadbalancer/L2.yaml` (disabled)
- Monitoring: `kube/deploy/core/monitoring/keda/app/hr.yaml` (2.19.0; egress pod labels), `kube/deploy/core/monitoring/victoria/cluster/vmagent.yaml` (`selectAllByDefault`, remoteWrite vmsingle:8429), `kube/deploy/core/monitoring/victoria/cluster/netpol.yaml` (labelled victoria ingress)
- BIRD: `kube/deploy/core/_networking/bird/app/config/bird.conf` (LB route injection — route-loop check item)
- Governance: `AGENTS.md` (rules 13/15 — no new infrastructure, cluster-wide defaults), ADR-0013 (probes; readiness coupling)

Related ADRs:

- [ADR-0013](0013-add-a2s-exec-probes-to-insurgency-sandstorm.md) — the A2S exec probes for this app; its readiness gating keeps the zero-backend drop signal firing during boot (handoff coupling, Decision item 3). Unchanged; this record does not re-decide probe design.
- No existing ADR is superseded or amended; this is the initial autoscaling/scale-to-zero decision for this app.

## Follow-Ups

- Runtime verification checklist (after the Cilium change is applied, before/with enabling the ScaledObject):
  - **R4:** confirm live `hubble_drop_total` series labels — `reason="SERVICE_BACKEND_NOT_FOUND"`, `source="reserved:world"`, `destination=<the LB VIP>` — and that `hubble_flows_processed_total{destination_workload="insurgency-sandstorm",source="reserved:world"}` exists while the server runs. If the scoped wake query cannot be satisfied, use the degraded unscoped `cilium_drop_count_total` query (option 2) or re-scope the matcher.
  - **R6:** client-visible behavior at 0 replicas after drop mode (silence vs kernel ICMP); `cilium_drop_count_total` and Hubble/k8s drop events for `service_backend_not_found` appear; no route loop (BIRD injects the LB routes — `kube/deploy/core/_networking/bird/app/config/bird.conf`).
  - **R7:** idle/AFK traffic observation to tune `cooldownPeriod` (does a connected-but-idle client keep generating inbound packets?).
  - **R9:** the `enableNoServiceEndpointsRoutable` coupling — confirm the VIP route stays announced at 0 endpoints with the flag at its default `true`.
  - **R10:** `hubble_drop_total` depends on the drop-notify tail call succeeding; `cilium_drop_count_total` is the always-updated backstop.
- Apply the ScaledObject during a quiet window (first-apply transient scales toward the metric-driven target).
- Fix the stale `v1.19.4` schema comment in `kube/deploy/core/_networking/cilium/app/config/biohazard/helm-values.yaml` (housekeeping, implementation PR).
- Implementation tracking lives outside this ADR.
- If the trigger design, the Cilium value, or the cooldown semantics change later, amend or supersede this record via a new ADR (immutability rule).
