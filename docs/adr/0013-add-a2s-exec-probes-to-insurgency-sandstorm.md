# ADR-0013: Probe the Insurgency Sandstorm Game Server with an A2S Query Exec Probe

## Status

Proposed

## Date

2026-12-26

## Deciders

Repo owner (JJGadgets / jj) directed the goal, verbatim: "/manager create a PR to add working liveliness probes and autoscaling with scale to zero based on the Cilium loadbalancer service to Insurgency Sandstorm game server." This record is Proposed pending PR review; the design was directed by the owner and is documented here for traceability. Implementation follows separately.

## Context

The Insurgency Sandstorm UE4 dedicated server (`kube/deploy/apps/insurgency-sandstorm/app/hr.yaml`, app-template 4.6.2, image `p.jank.me/andrewmhub/insurgency-sandstorm:lite`) currently runs with NO probes: the `probes:` block is commented out with `# TODO: figure out UDP probes` (hr.yaml lines 60-64), and `.agents/app-deployment.md` ("Insurgency Sandstorm" section) documents "No probes (UDP probes don't work)".

Constraints that shaped the problem:

1. **UDP-only workload.** The Service exposes exactly two ports, both UDP: `game` 27102 and `query` 27131 (hr.yaml `service.app.ports`). The server listens on no TCP or HTTP port.
2. **No UDP probe handler exists.** Kubernetes container probes support only `exec`, `tcpSocket`, `httpGet`, and `grpc` (https://kubernetes.io/docs/concepts/workloads/pods/). The app-template chart's probe shortcut enum matches (`TCP|HTTP|HTTPS|GRPC|AUTO`, no UDP — verified in the chart schema below). So a socket-level probe cannot speak UDP at all.
3. **A "process alive" check is near-tautological.** The HelmRelease overrides the image ENTRYPOINT with `command: [".../InsurgencyServer-Linux-Shipping"]` (hr.yaml line 29; the upstream image's ENTRYPOINT is a wrapper script, verified in the upstream Dockerfile), so PID 1 IS the server process. If PID 1 dies the container exits and kubelet restarts it on its own. The real failure mode a probe must catch is a **deadlocked-but-alive** UE4 server: the process stays up, the container stays running, and the server stops answering — with no probe, it stays in the LoadBalancer endpoints forever and players blackhole into it.
4. **The Steam A2S query port is a usable liveness signal.** Sandstorm's UE4 server answers Steam A2S queries on its `-QueryPort` (27131 here, the `$QUERYPORT` env var). An `A2S_INFO` request (bytes `FF FF FF FF 'T'` + `"Source Engine Query\0"`) gets a response whose first byte is `I` (0x49, direct) or `A` (0x41, challenge) — https://developer.valvesoftware.com/wiki/Server_queries. Third-party hosting docs confirm Sandstorm server lists populate only once the query port answers (https://watchfor.io/insurgency-sandstorm-server-status, https://mygamehost.net/en/wiki/sandstorm-server-getting-started-ports-settings), i.e., query responsiveness tracks whether the server is actually reachable and functional.
5. **The pod is hardened, and the image is tool-poor.** hr.yaml runs the pod without a special runtimeClass (kata was removed upstream — `runtimeClassName` is commented out in hr.yaml) but with the same hardening: uid 1001 (`steam`), `readOnlyRootFilesystem: true`, `seccompProfile: RuntimeDefault`, `hostUsers: false`, all capabilities dropped. The upstream image (https://github.com/AndrewMarchukov/insurgency-sandstorm-server-dockerize, `Dockerfile.lite`, base `ubuntu:noble`; verified 2026-12-26) ships bash, coreutils `timeout`, curl, and jq, but NO netcat and NO python. Any probe must work inside that image and without writing to the filesystem, gaining capabilities, or touching the network beyond loopback.
6. **Boot is slow.** UE boot involves a mod.io sync plus map load and can take minutes. A liveness probe with a naive budget would kill a healthy slow boot.
7. **Chart support and in-repo precedent exist.** app-template 4.6.2 supports container-level `probes.<liveness|readiness|startup> = {enabled, custom: true, spec: <raw core.v1.Probe>}` (schema verified: `values.schema.json` -> common-4.6.2 `schemas/containers.json`). The repo precedent is `kube/deploy/apps/minecraft/app/hr.yaml` lines 76-90: an exec probe shared across liveness/readiness/startup via YAML anchors (that app runs app-template 5.0.1; the 4.6.2 schema is identical in shape).

The owner's goal also asks for autoscaling with scale to zero. That decision is **out of scope here** and is documented as ADR-0014 in this same change (the commented-out KEDA `ScaledObject` draft lives at `kube/deploy/apps/insurgency-sandstorm/app/keda.yaml`). This record only fixes the probe design the autoscaling design depends on.

## Decision Drivers

- Owner directive (quoted goal above): working liveness probes; probes must be real and functional, not decorative.
- The probe must reflect actual server functionality — the workload is UDP-only, so no TCP/HTTP check exists.
- A slow boot (mod.io sync + map load, minutes) must never be killed by liveness; readiness must gate traffic until the server answers.
- A deadlocked-but-alive server must be restarted (the only functional recovery for a UE deadlock).
- The probe must fit the hardened pod (uid 1001, read-only rootfs, seccomp RuntimeDefault, caps dropped; no runtimeClass): no filesystem writes, no capabilities, no network beyond loopback.
- Native chart features and repo convention only: no sidecars, no custom scripts, no shared infrastructure (AGENTS.md rules 13/15); prefer YAML anchors for DRY (AGENTS.md rule 10).
- Atomicity: the autoscaling/scale-to-zero decision is recorded separately (ADR-0014).

## Scope

In scope: the liveness, readiness, and startup probes for the `app` controller in `kube/deploy/apps/insurgency-sandstorm/app/hr.yaml` — an exec probe that sends a Steam A2S query over loopback, the shared-command YAML anchor, and the per-probe timing. The stale "No probes" sentence in `.agents/app-deployment.md` is updated as part of the implementation.

Out of scope: the autoscaling/scale-to-zero design (ADR-0014), the commented-out KEDA `ScaledObject`, netpol changes (`app/netpol.yaml` is egress-only and loopback traffic is unaffected by it), image changes, and any other app.

## Considered Options

1. Status quo — no probes (keep the commented TODO).
2. `tcpSocket` or `httpGet` probe.
3. Exec "process alive" check (e.g. inspect `/proc/1` state).
4. External blackbox exporter with a UDP module.
5. Add a gRPC/TCP health endpoint to the game server (sidecar).
6. Exec probe sending a Steam A2S query to `127.0.0.1:$QUERYPORT` over a bash `/dev/udp` socket, shared by all three probe types via a YAML anchor. **(Chosen.)**

## Decision

We will serve liveness, readiness, and startup probes for the Insurgency Sandstorm server as **exec probes that send a Steam A2S query** and require a non-empty response byte.

**1. Probe mechanism.** All three probes share ONE exec command, defined once as a YAML anchor and referenced by each probe (minecraft hr.yaml precedent). The command sends an `A2S_INFO` request — the bytes `FF FF FF FF 'T'` followed by `"Source Engine Query\0"` — over a bash `/dev/udp` socket to `127.0.0.1:$QUERYPORT` (the `QUERYPORT: 27131` env var already defined in hr.yaml), bounded by the bash `read -t` timeout (the probe's `timeoutSeconds: 5` bounds the whole probe), and exits 0 only when at least one response byte was received (first byte `I` 0x49 or `A` 0x41 per the A2S protocol). The command tolerates `read`'s non-zero exit code: bash assigns the bytes it received before the timeout, and binary A2S responses need not contain the newline delimiter that `read` waits for. The exact command shape is an implementation detail; the decision is the mechanism and semantics.

**2. Timing split (one budget per probe role):**

- **startup**: `initialDelaySeconds: 30`, `periodSeconds: 10`, `timeoutSeconds: 5`, `failureThreshold: 180` — a 30-minute boot ceiling. UE boot is a mod.io sync plus map load and can take minutes; while the startup probe runs, Kubernetes suppresses liveness and readiness, so a slow boot is never killed.
- **readiness**: `initialDelaySeconds: 10`, `periodSeconds: 15`, `timeoutSeconds: 5`, `failureThreshold: 4` — a ~1-minute budget. Failure only removes the pod from the LoadBalancer endpoints (harmless) and gates traffic until the server answers queries, so players fail fast instead of hitting a half-initialized server.
- **liveness**: `initialDelaySeconds: 30`, `periodSeconds: 30`, `timeoutSeconds: 5`, `failureThreshold: 6` — 3 minutes of continuous non-response. This tolerates map transitions and query bursts, and makes a restart the only functional recovery for a deadlocked-but-alive server.

**3. Security fit.** The probe runs in-container as uid 1001 against loopback only. Bash's `/dev/udp` is a kernel facility, so nothing is written to the read-only rootfs; no capabilities, no service-account token, and no netpol interaction are needed (loopback is not policy-filtered). No sidecar, script, or shared infrastructure is introduced.

## Rationale

- The query port is the only functionality signal that is UDP-native, meaningful, and reachable in-container: server lists populate only once the query port answers (Context item 4), so query responsiveness is a faithful proxy for "players can reach this server". It is reachable via loopback without touching any restricted surface (Context item 5).
- Exec is the only probe handler that can speak UDP: `tcpSocket`/`httpGet` are impossible (no TCP/HTTP listener), and `grpc` does not apply. The chart's own probe shortcut enum (`TCP|HTTP|HTTPS|GRPC|AUTO`) confirms there is no UDP shortcut — a `custom: true` exec spec is the native app-template path (Context item 7).
- A "process alive" check is rejected as near-tautological: PID 1 is the server (Context item 3), kubelet already restarts the container when it exits, and such a check is blind to the deadlock failure mode the probe exists to catch.
- Timing budgets are sized to the failure modes: the startup ceiling (30 min) covers the worst realistic boot; the readiness budget is short because its failure is cheap (endpoint removal only) and its success is what gates player traffic; the liveness budget (3 min) is long enough to survive map transitions and query bursts but short enough that a true deadlock is recovered promptly.
- The app-template `custom` probe + YAML anchor follows the in-repo minecraft precedent and AGENTS.md rules 10/13: native chart feature, DRY manifest, no new infrastructure.

## Consequences

Positive:

- A deadlocked-but-alive server is detected and restarted by kubelet — the only functional recovery available for a UE deadlock; players stop blackholing into a zombie server.
- Players never reach a half-initialized server: readiness gates LoadBalancer endpoints until the server answers A2S queries.
- Slow boots (mod.io sync + map load) are never killed: the startup probe suppresses liveness/readiness for up to 30 minutes.
- Server-list visibility matches reality: the query port only answers when the server is genuinely up.
- The design unblocks the separately documented scale-to-zero feature: readiness gates endpoint membership, which is the signal the autoscaling design keys on (documented in ADR-0014, not here).
- Zero new surface: no sidecar, no custom script, no shared infrastructure, no netpol change; loopback-only, no filesystem writes, no capabilities (AGENTS.md rules 13/15).

Negative or accepted risks:

- **R1 (assumption — must be verified at runtime before merge).** The bash technique of `read -t` with a timeout against a `/dev/udp` file descriptor inside the noble image is the standard approach, with `read`'s non-zero exit code tolerated (bash keeps the bytes received before the timeout; binary A2S responses carry no newline delimiter), but it was only write-verified locally, not run in the actual image. A runtime smoke test of the exact exec command in the pod is required before merge (see Follow-Ups).
- **R2 (assumption).** The probe assumes the server binds its query port on an address reachable from `127.0.0.1` (i.e., `0.0.0.0`). UE4's default bind is `0.0.0.0`, but this was not verified at runtime; the smoke test must confirm it.
- **False-positive ceiling.** A non-empty response byte proves the query thread answers, not full gameplay health (e.g., a server could answer queries while a map is broken). Accepted: without modifying the stock game server, query response is the strongest available signal, and it matches what server lists and players actually observe.
- **Exec probe overhead.** Each probe spawns a short-lived process in the container (bounded by `timeoutSeconds: 5`); cost is negligible at these periods.
- **Liveness failure restarts the container.** Game state lives on the PVC and survives, but connected players are dropped — acceptable and intended for a deadlock.

Neutral or operational:

- The probes depend on the `$QUERYPORT` env var (27131) already defined in hr.yaml; no new env plumbing.
- `.agents/app-deployment.md` currently says "No probes (UDP probes don't work)"; that sentence becomes stale and is updated in the implementation PR.
- Readiness gating interacts with the scale-from-zero design: during boot the LoadBalancer has no ready endpoints, which is also what keeps the zero-backend drop signal firing. That coupling is documented in ADR-0014, not here.

## Pros and Cons of the Options

### 1. Status quo — no probes

- Pros: zero change.
- Cons: a deadlocked UE server stays in the LoadBalancer endpoints forever and players blackhole into it; there is no signal to distinguish a booting server from a dead one; and it blocks the scale-to-zero feature, whose endpoint/drop logic depends on readiness.
- Rejected: leaves the owner's core ask ("working liveliness probes") unmet.

### 2. tcpSocket or httpGet probe

- Pros: native, zero-effort probe types.
- Cons: impossible — the server listens on UDP 27102/27131 only; there is no TCP or HTTP listener to connect to.
- Rejected: not viable.

### 3. Exec "process alive" check (e.g. /proc/1 state)

- Pros: trivial to write; works inside any image.
- Cons: near-tautological — PID 1 is the server (the HR overrides the image ENTRYPOINT), so kubelet already restarts on exit; and it is blind to the deadlock failure mode (process alive, server unresponsive), which is exactly what the probe must catch.
- Rejected: adds no detection value over the kubelet's own restart behavior.

### 4. External blackbox exporter with a UDP module

- Pros: probes the server from outside; no in-container tooling needed.
- Cons: adds cluster-wide monitoring infrastructure for one app (AGENTS.md rule 13); and an external prober cannot gate kubelet endpoint membership — readiness must be a kubelet probe, not an outside observation.
- Rejected: wrong tool for the requirement; infrastructure cost without endpoint control.

### 5. gRPC/TCP health endpoint added to the game server (sidecar)

- Pros: standard probe types; rich health semantics.
- Cons: the stock UE4 server binary exposes no such endpoint, and adding a sidecar violates AGENTS.md rule 13 (no sidecars without demonstrated need) and enlarges the hardened pod's attack surface.
- Rejected: not possible without modifying the game server; sidecar disallowed by repo rules.

### 6. A2S query exec probe shared across all three probe types (chosen)

- Pros: speaks the protocol the server actually implements (UDP A2S on the query port); checks real functionality; loopback-only and fits every hardening constraint (read-only rootfs, uid 1001, seccomp, no caps); native app-template `custom` probe support with an in-repo anchor precedent; startup budget protects slow boots; readiness gates traffic; liveness recovers deadlocks.
- Cons: the bash `/dev/udp` + `read -t` technique is write-verified but not yet runtime-verified in the image (R1 — mandatory smoke test before merge); assumes a `0.0.0.0` query bind (R2); a response byte is a proxy for, not a proof of, full gameplay health.
- Chosen: the only option that satisfies the owner's goal within the repo's rules and the pod's security posture.

## Links

Upstream sources:

- Kubernetes probe handlers (exec/tcpSocket/httpGet/grpc; no UDP handler): https://kubernetes.io/docs/concepts/workloads/pods/
- Steam A2S query protocol (A2S_INFO request format; response first byte `I` 0x49 direct / `A` 0x41 challenge): https://developer.valvesoftware.com/wiki/Server_queries (verified by the research planner; the page is bot-gated to automated fetchers)
- Sandstorm server lists populate only once the query port answers: https://watchfor.io/insurgency-sandstorm-server-status and https://mygamehost.net/en/wiki/sandstorm-server-getting-started-ports-settings (verified by the research planner)
- Upstream image capabilities (base `ubuntu:noble`; curl/jq installed; no netcat, no python; `USER steam`; ENTRYPOINT wrapper overridden by the HR `command`): https://github.com/AndrewMarchukov/insurgency-sandstorm-server-dockerize, `Dockerfile.lite` (verified 2026-12-26)
- app-template 4.6.2 probe schema (`probes.<type>` = `{enabled, custom, spec: core.v1.Probe, type: TCP|HTTP|HTTPS|GRPC|AUTO}`): https://raw.githubusercontent.com/bjw-s/helm-charts/app-template-4.6.2/charts/other/app-template/values.schema.json -> common-4.6.2 `charts/library/common/schemas/containers.json` (verified 2026-12-26)

Repository references:

- Target: `kube/deploy/apps/insurgency-sandstorm/app/hr.yaml` (commented probes + TODO, lines 60-64; UDP ports 27102/27131; `QUERYPORT` env; ENTRYPOINT-overriding `command`; hardened security contexts)
- Scale-to-zero manifest (commented, out of scope here): `kube/deploy/apps/insurgency-sandstorm/app/keda.yaml`
- Netpol (egress-only; loopback unaffected): `kube/deploy/apps/insurgency-sandstorm/app/netpol.yaml`
- Exec-probe anchor precedent: `kube/deploy/apps/minecraft/app/hr.yaml` lines 76-90
- Docs to update at implementation time: `.agents/app-deployment.md` (probes guidance; "No probes (UDP probes don't work)" sentence)
- Governance: `AGENTS.md` (rules 10, 13, 15)

Related ADRs:

- ADR-0014 — the autoscaling/scale-to-zero decision for this app (documented in this same change), which builds on this probe design (readiness gating / zero-backend drop signal). This record does not decide it.
- No existing ADR is superseded or amended; this is the initial probe decision for this app.

## Follow-Ups

- Mandatory runtime smoke test in the pod before merge (risks R1/R2): run the exact exec command as uid 1001 against the running server; confirm a non-empty A2S response, the query-port bind address, and that actual boot duration fits within the 30-minute startup ceiling.
- ADR-0014 documents the autoscaling/scale-to-zero design in this same change, including the coupling to this probe design's readiness gating.
- Update `.agents/app-deployment.md` in the implementation PR (the "No probes" sentence becomes stale).
- Implementation tracking lives outside this ADR.
- If the probe mechanism, timing, or target port changes later, amend or supersede this record via a new ADR (immutability rule).
