---
name: k8s-dev-loop
description: Iterate on a Kubernetes controller against an already available standing vCluster as the agents' bot. Run a 2-4 second host-binary loop, replace the binary in a dev pod, or build a minimal prebuilt-binary image. CPU-only. Use for repeated edit-build-test cycles after k8s-vcluster has established access and initial CRD or operator setup.
---

# k8s-dev-loop

Use this skill for repeated edit-build-test cycles after `k8s-vcluster` has made a standing vCluster available. VCluster creation and connection, and one-off CRD or operator installation, belong to `k8s-vcluster`. This skill covers only the iteration that follows.

This skill runs a controller against that vCluster with a fast development loop. The goal is to edit, rebuild and re-test in seconds without a Docker rebuild, a registry push, or any GPU spend.

Read the `k8s-clusters` and `k8s-vcluster` skills first. Their access rules hold here: the bot's kubeconfig only, `--context` on every host call, no writes on the host outside the vCluster's own namespace, and no `vcluster` CLI. The Linear runbook "Runbook: build and run on our Dynamo k8s clusters" is the source of truth for which clusters and vClusters we may use; when it and this skill disagree, the runbook wins.

This skill is repository-independent. It names the loops and the guardrails. A repository may ship a harness (a script that wraps these loops with its own build, fixtures and teardown); use it when present, and treat it as an accelerator, not a requirement.

## When to use which loop

| Loop | Cycle time | What it proves | What it cannot prove |
|---|---|---|---|
| Host binary against the vCluster API | 2-4 s | CRD discovery, object reconcile, rendering, apply/prune, RBAC failures, scale preconditions | Scale-down and ordered stop that need cluster DNS or pod-IP routing; in-pod behavior |
| Binary replacement inside a dev pod | ~3-15 s | Full reconcile: scale up/down, EndpointSlices, drain, retire hooks, ordered stop, with real Service DNS and pod-IP access | Image, entrypoint, distroless runtime, StatefulSet restart handoff |
| Minimal prebuilt-binary image | ~12-22 s remote | The image itself: entrypoint, distroless compatibility, pull, StatefulSet restart handoff | Nothing extra over the dev pod for reconcile logic; use only when the image is under test |

Start with the host loop. Move to the dev pod when the test needs cluster DNS or pod-IP routing (a controller that calls a hub Service or scrapes pod metrics does). Use the image loop only when the image, its entrypoint or its runtime is what changed.

## Prerequisites

- A host with the bot's kubeconfig and the cluster profiles file, as `k8s-clusters` describes.
- An available standing vCluster on the target cluster. The `k8s-vcluster` skill owns access and initial setup; follow its `references/connect.md`, then return with the vCluster kubeconfig file and local port.
- The controller's own build toolchain on the host (for a Rust controller: cargo, a persistent target directory, and sccache for warm rebuilds).
- Docker only for the image loop.

## Cluster selection by architecture

Build natively for the vCluster's node architecture. Cross-compiling is a fallback, not the default.

| Need | Target |
|---|---|
| arm64 controller, native build | An arm64 vCluster (the runbook's table lists which clusters are arm64), from an arm64 host |
| amd64 controller | An amd64 vCluster from an amd64 builder, or a measured cross-build from an arm64 host |

Measure a cross-build before relying on it: a cold cross release build can take minutes, and sccache may cache cross artifacts poorly. If the cross-build is slow or broken, switch to a vCluster that matches the host's architecture instead of fighting the toolchain.

## Guardrails

- **No GPU.** Every pod this loop creates requests zero `nvidia.com/gpu`. Refuse any rendered manifest with a non-zero GPU request. A GPU pod in a standing vCluster or its host namespace needs the owner's explicit go and a manual spend record, as the runbook says; this loop never creates one.
- **One task namespace per task.** Create it inside the vCluster, named for the task, and delete it with `--wait=true` at the end. Never remove a standing vCluster, a standing platform release, or anything the task did not create.
- **No host writes.** CRDs, RBAC, operators and namespaces go inside the vCluster only. Host reads follow `k8s-clusters`.
- **Teardown check.** After deleting the task namespace, confirm on the host that no pod whose name contains `-x-<task>-x-` remains in the vCluster's host namespace, and that no pod there requests a GPU.
- **Credentials.** The vCluster kubeconfig is a cluster-admin credential: keep it in a mode-0700 directory, mode-0600 file, never print or log it, and delete it with the port-forward when done. Use OS-assigned port-forward ports, never a fixed port.
- **Builds on a shared host.** Use the repository's quiet-run wrapper and `timeout` for builds and tests, as its agent guide says.

## The loops

- `references/host-loop.md` — connect, verify the prepared CRDs, run the controller binary from the host, and the 2-4 second edit-rebuild-restart cycle.
- `references/image-loop.md` — build the binary on the host, copy it into a minimal runtime image, tag by commit, push, and when the dev-pod binary-replacement variant is the better choice.
- `references/fixture.md` — a minimal CPU-only fixture that exercises reconcile, scale and stop without GPU spend, and what each fixture variant proves.

## Record and report

Record each task's objects in the thread's ledger, as the runbook asks. Report measured cycle times when you claim a speedup: the numbers above come from one controller on one host and are a budget, not a guarantee.
