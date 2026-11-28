# What a standing vCluster does not provide

Each gap below was checked from inside the standing vClusters with the bot. The runbook's "Standing vClusters" section says which ones have since been closed.

## The Dynamo operator is installed per vCluster, not copied from the host

CRDs are not copied from the host. Inside, `get crd` lists nothing until something installs one. A standing vCluster that runs DGDs has its own Dynamo platform release in the vCluster namespace `dynamo-system`. The runbook's table says which vClusters have one and its version. It is standing: do not uninstall it at the end of a task. Installing it where it is missing is allowed, inside the vCluster only: `helm install dynamo-platform <chart .tgz> -n dynamo-system --create-namespace`, with the chart's defaults (no NATS, etcd, Grove or KAI). Check the chart file's sha256 against the one the runbook records. See `SKILL.md`, "Run a DGD".

## The host model cache is not a PVC inside

The host's shared model cache PVC lives in the host namespace. A pod inside the vCluster cannot name it: vCluster syncs PVCs from the vCluster to the host, never the other way, and the host PV is already bound to the host claim. Never copy the weights into new storage. Which way works depends on the host PV:

- **NFS** (its PV has `spec.nfs`): mount the same export in the pod as an inline `nfs` volume with `readOnly: true`. This needs no vCluster setting.
- **CSI**, such as a managed Lustre service: clone the host PV inside the vCluster. This needs `sync.toHost.persistentVolumes` on that vCluster, which the runbook's table records. `references/shared-cache.md` has the steps, the safety check and the teardown.

Never mount the cache read-write from inside.

## No MNNVL

The vCluster serves the DRA APIs (`deviceclasses`, `resourceclaims`, `resourceclaimtemplates`, `resourceslices`), but lists no DeviceClasses. Syncing DeviceClasses from the host, ResourceClaims and ResourceClaimTemplates to the host, and ComputeDomains to the host is off. So an MNNVL ComputeDomain or an IMEX channel cannot be claimed from inside. None of these syncs is available on the stock vCluster pro image the standing vClusters run. The vCluster docs list them, and pod patches, as licensed features, and say a syncer configured with a licensed feature and no license refuses to start. The standing vClusters run without a license. A custom-built control-plane image is another route. Either change is the owner's decision, not the bot's.

## Batch scheduler queues are bypassed

The vCluster schedules its own pods and writes `spec.nodeName` before the pod reaches the host. A host policy that assigns GPU pods to a batch scheduler and its queue still labels the pod, but the batch scheduler never places it. The pod skips that scheduler's queueing and quotas. The runbook names the clusters where this applies. GPU use there needs its own test and record.

## The virtual scheduler cannot see other tenants' GPUs

The vCluster's scheduler sees the host's nodes and their allocatable GPUs, but not the pods other tenants run there. It can place a GPU pod on a node whose GPUs are already in use. The host kubelet then rejects the pod at admission (`UnexpectedAdmissionError: Requested: 4, Available: 1`). No GPU time is spent, but a Deployment would keep making new pods. Before you create a GPU pod, list running pods in all namespaces with the bot's kubeconfig, sum their `nvidia.com/gpu` limits per node, and pin the pod with a `kubernetes.io/hostname` nodeSelector to a node with enough free GPUs and no extra taints. If none is free, wait; do not take a reserved node.

Within one node, NVLink works without MNNVL. On a GB200 node, 4 GPUs in one pod had full peer access, NCCL used NVLS and P2P, and an all_reduce of 1 GiB reached a bus bandwidth of 629 GB/s.

## Host-side limits still apply

Synced pods are host pods in the host namespace. The host's admission policies, image pull rules, taints, the GPU reaper and any quota on the host namespace all apply to them.
