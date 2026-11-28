# Mount the host's shared model cache from inside a vCluster

Use this when the host's shared model cache PV is a CSI volume and the vCluster has `sync.toHost.persistentVolumes` on (the runbook's table says which ones do). Inside, you create a PV that points at the same filesystem as the host namespace's cache PV, and a PVC that binds to it. vCluster syncs both to the host. No data is copied.

## Rules

- Clone only the cache PV that the host's policy made for the vCluster's own host namespace. Copy its `csi.driver`, `csi.volumeHandle`, `csi.volumeAttributes`, `capacity`, `accessModes` and `mountOptions`, and nothing else.
- Set `persistentVolumeReclaimPolicy: Retain` and `csi.readOnly: true`. Never set `Delete`, and never add a `pv.kubernetes.io/provisioned-by` annotation. A released PV with `Delete` and that annotation could make the CSI driver delete the shared filesystem for every namespace on the cluster.
- One clone per task namespace. Name it for the task, set `claimRef` to `<task>/<pvc name>`, and label it with the thread.
- Mount it read only in every pod.

## The host policy

A host policy may refuse PVCs whose names look like a private model cache, to stop duplicate copies of weights. Its denial message names two annotations that opt out: a flag and a reason. Put both on the PVC inside the vCluster. vCluster copies them to the host PVC. The reason must say what this is: not a copy, a read-only PV bound to the same shared filesystem. Do not rename the PVC to get past the policy's name filter.

## Check before any pod mounts it

With the bot's kubeconfig, find the host PV whose `claimRef` is `<pvc>-x-<task>-x-<vCluster name>` in the host namespace. It must be:

- `Bound`;
- `persistentVolumeReclaimPolicy: Retain`;
- without a `pv.kubernetes.io/provisioned-by` annotation.

If any check fails, delete the clone inside and stop.

## Teardown

1. `vk delete namespace <task> --wait=true`.
2. `vk delete pv <clone> --wait=true`. The namespace delete does not remove a PV.
3. On the host: no PV whose claim contains `-x-<task>-x-` remains, and the namespace's own cache PV is still `Bound`.

Measured on both CSI-backed clusters: the clone bound in seconds, and a CPU pod listed the cache root in 8 s.

## Use a model from the cache

On the CSI-backed caches measured so far, the cache root is a Hugging Face hub cache: weights live under `hub/models--<org>--<name>/`. Mount the cache read only at `/model-cache` and set:

- `HF_HUB_CACHE=/model-cache/hub`
- `HF_HUB_OFFLINE=1`, so a missing model fails fast instead of downloading into a read-only volume

Then name the model by its Hugging Face id, such as `--model Qwen/Qwen3-0.6B`. An NFS-backed cache may also hold plain directories; pass the path instead. List the cache before you plan a run. Each cluster has its own cache, so a model on one cluster is not on the others.

## Add a model to the cache

Never from inside the vCluster: its mount is read only, and it stays that way. Add a model from the host side, where the namespace's own cache PVC is writable:

1. Check that it is missing: list `hub/models--<org>--<name>` through a read-only pod.
2. Check its size against the free space. The cache is shared by every namespace on the cluster, so a very large model needs the owner's go.
3. For a gated model, the Hugging Face token comes from the secret the `k8s-clusters` skill names. Never print it.
4. Submit a CPU-only Job with `k8s-guard apply` in the bot's pre-made host namespace. It mounts that namespace's cache PVC read-write at `/model-cache` and runs `hf download <org>/<name>` with `HF_HUB_CACHE=/model-cache/hub`. Pin a revision with `--revision` when the run must be reproducible. The hub layout uses lock files, so a download running at the same time as someone else's is safe. Give the Job `activeDeadlineSeconds` and `ttlSecondsAfterFinished`.
5. Check: a read-only pod inside the vCluster lists the new `hub/models--<org>--<name>/snapshots/<revision>`.
6. Do not delete models you did not add. Removing a model you added needs the owner's go, because other teams may already use it.
