# CPU-only fixture

A fixture is the smallest workload that makes the controller do its real work with zero GPU spend. It runs in the task namespace inside the vCluster, alongside the controller (host loop or dev pod).

## What a reconcile-and-scale fixture needs

For a controller that reconciles a pool CR and scales segments, the fixture's pods must:

- Start and become Ready, with `/live` and `/health` endpoints.
- Serve `/metrics` with the series the controller reads to decide a scale-down (for a request-driven pool: request totals, avoided-instance and leave-outcome series).
- For a hub-and-segment pool, the hub must serve the instances and metrics control routes the controller calls.

The pods do not run real inference. They only need to answer the controller's probes and hold a request open long enough for scale-down to observe a drain.

## Fixture variants

| Fixture | What it proves | Cost |
|---|---|---|
| Plain pool, frontend + engine, CPU-only | Deployment scaling, EndpointSlices, victim selection, retire hooks, ordered stop, load with no failed requests | A few pods, ~200m CPU and ~256 Mi each |
| Frontend-only deployment of the platform's own CR | Discovery, ownership, readiness of the platform integration | One pod; a minimal one reached Ready in about a minute on a standing vCluster |
| Platform CR with a scaling adapter and the multi-node scheduler disabled | The adapter's scale endpoint, propagation to a Deployment, deterministic victim removal | CPU-only |
| Platform CR with the multi-node scheduler enabled | Only the scheduler-backed deployment behavior the controller actually supports | CPU-only; cannot prove chosen-victim scale-down |

The last distinction matters: where the platform's multi-node scheduler creates no ReplicaSet, pod-deletion-cost cannot steer which pod it removes. If a test needs chosen-victim scale-down with that scheduler enabled, that is a controller or platform design question, not a fixture problem. Disable the scheduler for the segment the controller scales, and say so in the test.

## Images

Prefer the repository's own example images: a generated frontend segment, a hub, and an engine that paces its responses so scale-down has time to observe a drain. Add a small pinned curl image for a load generator. All CPU-only.

A fake segment image (a static binary or a tiny HTTP server that answers the three endpoints) is a valid shortcut for pure reconcile testing with no drain timing. It cannot test the drain and leave-hook ordering that scale-down depends on, so do not use it to claim scale-down correctness.

## Guardrails

- Every pod requests zero GPUs; refuse a rendered manifest with a non-zero `nvidia.com/gpu`.
- Requests and limits on every container; no `LoadBalancer` Service, no priority class, nothing cluster-scoped on the host.
- One task namespace; delete it with `--wait=true`, then verify on the host that no `-x-<task>-x-` pod remains.
- Give a load generator a deadline and an early exit, so a failed run cannot hold the namespace open.
- Make every TTL, settle timeout and request deadline outlast the drain or wait it bounds. A 30 s TTL can expire during a slow drain, and a 5 s settle timeout can end before drain hooks report. Size each limit for the slowest expected run, with margin.
