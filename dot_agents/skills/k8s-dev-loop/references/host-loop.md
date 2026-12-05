# Host loop: the controller binary against the vCluster API

The fastest loop. The controller runs as an ordinary process on the dev host and talks to the vCluster's API server through the port-forward. The controller needs no Docker, registry or pod. A warm rebuild plus a process restart is a 2-4 second cycle.

Use it for CRD discovery, object reconcile, manifest rendering, apply/prune behavior, RBAC failures and scale preconditions. Do not use it as the full controller test: a controller that calls a hub's Service DNS name or scrapes pod IPs cannot finish scale-down or ordered stop from the host, because API access alone provides neither cluster DNS nor pod-IP routing. For those, use the dev-pod variant in `image-loop.md`.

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

Use `localhost`, not `127.0.0.1`: the vCluster's server certificate names `localhost`. A restarted forward normally has a new port. If the kubeconfig keeps the old port, `vk` still works through its `--server` flag but the controller's next start fails with a connection error. The Secret's kubeconfig cannot carry the OS-assigned `$P`, so rewriting the server after every restart is mandatory. If the host controller is already running, restart it after the rewrite.

## 2. Check the prepared CRDs and the task namespace

The `k8s-vcluster` setup must already provide the controller's CRDs and required RBAC. This loop does not install CRDs or an operator. Verify each required CRD, then create the task namespace:

```bash
vk get crd <controller-crd-name>
vk create namespace <task>
```

If a required CRD is absent, stop. Use `k8s-vcluster` to prepare the CRDs or operator, then return to this loop.

Check for both an active operator and a workload that can restore one, including one left by the `k8s-vcluster` setup. For gdl-operator, copy this command verbatim:

```bash
rows=$(vk get pods,statefulsets --all-namespaces) || {
  echo "vk failed; stop" >&2
  exit 1
}
printf '%s\n' "$rows" | grep gdl-operator
```

This matches the object name instead of assuming a pod label. A failed `vk` stops the check with an error instead of looking like an empty `grep` result. Do not use `-l app=gdl-operator`: the pods carry `app.kubernetes.io/name=gdl-operator`, so that selector misses them. Query the controller's own workload kind (StatefulSet, Deployment, DaemonSet, Job, CronJob); if it is not in this command, add it, and replace `gdl-operator` with the exact object name.

Any pod or workload row is a stop. Remove the operator through the setup that owns it, or confirm that the setup will not restore it. A StatefulSet with zero replicas is still restorable. Do not start the host controller while a pod exists or a workload can recreate one.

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
# With the bot's kubeconfig and --context, check the host: no pod whose name
# contains -x-<task>-x- remains in the vCluster's host namespace.
kill "$PF"; rm -rf "$D"
```

Record the task's objects in the thread's ledger.
