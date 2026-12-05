# Host loop: the controller binary against the vCluster API

The fastest loop. The controller runs as an ordinary process on the dev host and talks to the vCluster's API server through the port-forward. The controller needs no Docker, registry or pod. A warm rebuild plus a process restart is a 2-4 second cycle.

Use it for CRD installation and discovery, object reconcile, manifest rendering, apply/prune behavior, RBAC failures and scale preconditions. Do not use it as the full controller test: a controller that calls a hub's Service DNS name or scrapes pod IPs cannot finish scale-down or ordered stop from the host, because API access alone provides neither cluster DNS nor pod-IP routing. For those, use the dev-pod variant in `image-loop.md`.

## 1. Connect

Follow the `k8s-vcluster` skill's `references/connect.md`. It gives you:

- `$D/vc.yaml` — the vCluster's kubeconfig, in a mode-0700 scratch directory;
- `$P` — the local port of the port-forward;
- `vk()` — a shell function that runs kubectl against the vCluster.

Keep the port-forward alive for the whole dev session. Before a batch of calls, check `kill -0 "$PF"` and restart the forward if it died, reading the new port.

The controller's Kubernetes client reads the kubeconfig's server URL, not a `--server` flag. Rewrite the copied kubeconfig's server before the first run and after every port-forward restart:

```bash
cluster_name=$(kubectl --kubeconfig "$D/vc.yaml" config view \
  --minify -o jsonpath='{.clusters[0].name}')
kubectl --kubeconfig "$D/vc.yaml" config set-cluster "$cluster_name" \
  --server="https://localhost:$P" >/dev/null
```

Use `localhost`, not `127.0.0.1`: the vCluster's server certificate names `localhost`. A restarted forward normally has a new port. If the kubeconfig keeps the old port, `vk` still works through its `--server` flag but the controller's next start fails with a connection error. Recreate the kubeconfig instead if that is simpler.

## 2. Install the CRDs and the task namespace

Create one task namespace inside the vCluster. Apply only the controller's CRDs and RBAC, not its in-cluster controller workload:

```bash
vk create namespace <task>
vk apply --server-side -f <controller-crd-manifest>
vk apply --server-side -f <controller-rbac-manifest>
```

Do not pipe a controller's full manifest stream into `vk apply`. That stream can include a one-replica StatefulSet. A placeholder image then creates a pull-error pod, while a usable image starts a second reconciler beside the host process.

If the task needs the full manifest set for another reason, scale the in-cluster controller to zero and wait for its pod to disappear before the host run:

```bash
vk -n <task> scale statefulset/<controller> --replicas=0
vk -n <task> get pods   # repeat until no controller pod remains
```

Exactly one reconciler may run against the task namespace: the host process or the in-cluster controller, never both.

## 3. Run the controller from the host

Build once in the repository checkout, then run with the vCluster kubeconfig. Do not build from a source copy under `/tmp`: a fixture outside its checkout can make repository tooling choose `/` as the build context. Follow the repository's gotchas rule for candidate paths. For gdl, see `docs/src/development/gotchas.md`, "A test must fail with the defect present".

```bash
# Rust example; use the repository's quiet-run wrapper on a shared host.
CARGO_PROFILE_DEV_DEBUG=0 cargo build -p <controller-crate> --bin <controller>

KUBECONFIG="$D/vc.yaml" ./target/debug/<controller> run --namespace <task>
```

The controller's client reads `KUBECONFIG` and uses the vCluster's cluster-admin credential. To test restricted rights instead, create a ServiceAccount, Role and RoleBinding inside the vCluster that match the controller's real permissions, and run with a token for that ServiceAccount rather than the admin kubeconfig.

## 4. The inner cycle

```bash
# Edit the controller source, then:
cargo build -p <controller-crate> --bin <controller>   # warm: under a second with a persistent target and sccache
# Stop the running controller (Ctrl-C) and start it again:
KUBECONFIG="$D/vc.yaml" ./target/debug/<controller> run --namespace <task>
```

Measured on one Rust controller on an arm64 dev host with sccache: warm debug build ~0.5 s, cold ~58 s; warm release ~1 s, cold ~270 s. Controller start adds 1-2 s. Budget 2-4 s per edit-rebuild-restart iteration; measure your own.

## 5. Teardown

```bash
vk delete namespace <task> --wait=true
# Delete CRDs and other cluster-scoped objects the task made inside the vCluster.
# Then, with the bot's kubeconfig and --context, check the host: no pod whose name
# contains -x-<task>-x- remains in the vCluster's host namespace.
kill "$PF"; rm -rf "$D"
```

Record the task's objects in the thread's ledger.
