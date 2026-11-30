# What a standing vCluster does not provide

Each gap below was checked from inside the standing vClusters with the bot. The runbook's "Standing vClusters" section says which ones have since been closed.

## The Dynamo operator is installed per vCluster, not copied from the host

CRDs are not copied from the host. Inside, `get crd` lists nothing until something installs one. A standing vCluster that runs DGDs has its own Dynamo platform release in the vCluster namespace `dynamo-system`. The runbook's table says which vClusters have one and its version. It is standing: do not uninstall it at the end of a task. Installing it where it is missing is allowed, inside the vCluster only: `helm install dynamo-platform <chart .tgz> -n dynamo-system --create-namespace`, with the chart's defaults (no NATS, etcd, Grove or KAI). Check the chart file's sha256 against the one the runbook records. See `SKILL.md`, "Run a DGD".

## The host model cache is not a PVC inside

The host's shared model cache PVC lives in the host namespace. A pod inside the vCluster cannot name it: vCluster syncs PVCs from the vCluster to the host, never the other way, and the host PV is already bound to the host claim. Never copy the weights into new storage. Which way works depends on the host PV:

- **NFS** (its PV has `spec.nfs`): mount the same export in the pod as an inline `nfs` volume with `readOnly: true`. This needs no vCluster setting.
- **CSI**, such as a managed Lustre service: clone the host PV inside the vCluster. This needs `sync.toHost.persistentVolumes` on that vCluster, which the runbook's table records. `references/shared-cache.md` has the steps, the safety check and the teardown.

Never mount the cache read-write from inside.

## MNNVL needs the fork image and the host scheduler

The stock vCluster pro image does not sync DeviceClasses, ResourceClaims, ResourceClaimTemplates or ComputeDomains without a license, so on it an IMEX channel cannot be claimed from inside. A standing vCluster that runs the open-source fork image (`ghcr.io/ryanolson/vcluster`, branch `mnnvl`) has those syncs on, and needs no license. The runbook's table says which ones do. On those:

- `get deviceclasses` inside lists the host's classes, including `compute-domain-default-channel.nvidia.com`, and the `computedomains.resource.nvidia.com` CRD is served.
- Create a ComputeDomain inside, in the task's namespace, with `spec.channel.resourceClaimTemplate.name` set. It syncs to the host under a hashed name, and the host's driver makes the channel template, which appears inside under the name you gave.
- A pod names that template in `spec.resourceClaims` and lists the claim in `resources.claims`. The host generates the claim; its name shows in the pod's `status.resourceClaimStatuses`.
- Pods on different nodes that share one ComputeDomain get MNNVL when the nodes share an `nvidia.com/gpu.clique` label value. Check it in NCCL's log: `MNNVL 1` and `via P2P/MNNVL`.

The vCluster's own scheduler cannot place a pod with a claim: the vCluster has no ResourceSlices, so the pod stays Pending inside, never reaches the host and spends no GPU time. Claims work only where the vCluster runs with the virtual scheduler off, so the host scheduler places pods and allocates claims. The runbook's table says which standing vClusters run that way. Where a host policy sends GPU pods to a batch scheduler, that scheduler now places them, under its queue and quotas; one such scheduler (KAI) placed pods with claims correctly.

Delete the task's namespace at the end; the host ComputeDomain, channel template and claims go with it. Check on the host that none is left in the vCluster's host namespace.

## Batch scheduler queues are bypassed

This applies only where the vCluster runs its own scheduler. The vCluster schedules its own pods and writes `spec.nodeName` before the pod reaches the host. A host policy that assigns GPU pods to a batch scheduler and its queue still labels the pod, but the batch scheduler never places it. The pod skips that scheduler's queueing and quotas. The runbook names the clusters where this applies. GPU use there needs its own test and record.

## The virtual scheduler cannot see other tenants' GPUs

This applies only where the vCluster runs its own scheduler; with the host scheduler, the host places GPU pods and counts every tenant. The vCluster's scheduler sees the host's nodes and their allocatable GPUs, but not the pods other tenants run there. It can place a GPU pod on a node whose GPUs are already in use. The host kubelet then rejects the pod at admission (`UnexpectedAdmissionError: Requested: 4, Available: 1`). No GPU time is spent, but a Deployment would keep making new pods. Before you create a GPU pod, list running pods in all namespaces with the bot's kubeconfig, sum their `nvidia.com/gpu` limits per node, and pin the pod with a `kubernetes.io/hostname` nodeSelector to a node with enough free GPUs and no extra taints. If none is free, wait; do not take a reserved node.

Within one node, NVLink works without MNNVL. On a GB200 node, 4 GPUs in one pod had full peer access, NCCL used NVLS and P2P, and an all_reduce of 1 GiB reached a bus bandwidth of 629 GB/s.

## Host-side limits still apply

Synced pods are host pods in the host namespace. The host's admission policies, image pull rules, taints, the GPU reaper and any quota on the host namespace all apply to them.
