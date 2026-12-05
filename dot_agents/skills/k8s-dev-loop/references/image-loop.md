# Image loop, and the dev-pod alternative

Two ways to run the controller inside the cluster. Prefer the dev pod for reconcile work; use the image only when the image itself is what changed.

## Dev pod: replace the binary inside a running pod (default full loop)

This gives real Service DNS, EndpointSlices and pod-IP access with no Docker rebuild, no registry push and no node pull. Warm cycle is roughly 3-15 seconds.

Run a small, long-lived development pod in the task namespace inside the vCluster:

- A Debian 12 base matching the controller's libc, with `tini` and a shell; the main container sleeps.
- The controller's ServiceAccount and RoleBinding, so it has its real permissions.
- CPU and memory requests and limits only. **Zero `nvidia.com/gpu`.**

Build the binary on the host (persistent target directory, sccache), matching the pod's architecture, then copy it in and restart the process:

```bash
vk -n <task> cp target/debug/<controller> <dev-pod>:/tmp/<controller>.new
vk -n <task> exec <dev-pod> -- \
  sh -c 'chmod 0755 /tmp/<controller>.new &&
         mv /tmp/<controller>.new /tmp/<controller> &&
         exec /tmp/<controller> run --namespace <task>'
```

Copy to a new filename and rename: overwriting a running executable fails. The harness or the operator owns the foreground `kubectl exec`, captures its output as the controller log, and stops the previous invocation before starting another. Guarantee exactly one active controller: scale any StatefulSet replica of it in the task namespace to zero first, and delete the dev pod if process ownership becomes uncertain.

If the harness detaches the controller, use `setsid` alone, no `nohup`. `nohup` sets `SIGHUP` to `SIG_IGN`, and children inherit it. A `SIGHUP` stop then leaves the old controller running after the next build: edits do not take effect, and a second start gives two reconcilers. Do not use `$!` for the stop: with job control, `setsid` can fork and `$!` is the wrapper. Have the child write its own PID file, stop that PID with `SIGTERM`, and wait with `kill -0` up to the controller's shutdown budget. Set `SHUTDOWN_BUDGET` longer than the slowest expected drain, with margin. If the budget expires, the stop exits 1 and keeps the PID file; do not start another:

```bash
set -e
controller_pid_file=$(mktemp)
setsid sh -c 'printf "%s\n" "$$" > "$1"; exec /tmp/<controller> run --namespace <task>' \
  _ "$controller_pid_file" </dev/null > /tmp/<controller>.log 2>&1 &
for _ in $(seq 1 50); do
  [ -s "$controller_pid_file" ] && break
  sleep 0.1
done
controller_pid=$(cat "$controller_pid_file")
test -n "$controller_pid"

kill -TERM "$controller_pid"
deadline=$(( $(date +%s) + ${SHUTDOWN_BUDGET:-30} ))
while kill -0 "$controller_pid" 2>/dev/null && [ "$(date +%s)" -lt "$deadline" ]; do
  sleep 1
done
if kill -0 "$controller_pid" 2>/dev/null; then
  echo "controller $controller_pid still running; PID file $controller_pid_file kept; not starting another" >&2
  exit 1
fi
rm -f "$controller_pid_file"
```

## Minimal prebuilt-binary image (when the image is under test)

Use this to test the entrypoint, the distroless runtime, the pull, or a StatefulSet restart handoff. Do not build the controller inside Docker on every edit: a one-line source change invalidates the build context and forces a full rebuild.

Build the binary on the host, then copy only that binary into a minimal runtime image:

```dockerfile
# Generated, not committed: the dev image is a build artifact.
FROM gcr.io/distroless/cc-debian12:nonroot
COPY target/<triple>/release/<controller> /usr/local/bin/<controller>
ENTRYPOINT ["/usr/local/bin/<controller>"]
```

The runtime base must match the build's libc: build in a Debian 12 (bookworm) stage or on a Debian 12 host for a `cc-debian12` runtime. The image build is then a single COPY layer, under a second.

```bash
tag="dev-$(git rev-parse --short HEAD)-$(date +%s)"   # unique per build; never latest
docker build -f Dockerfile.dev -t "<registry>/<team>/<controller>:$tag" .
docker push "<registry>/<team>/<controller>:$tag"
```

- Push to the org registry the runbook names, with its credential procedure (a throwaway `DOCKER_CONFIG`, the push credential piped to `docker login --password-stdin`, the directory deleted after). Never print or inline the credential.
- Tag with the source commit, never `latest`. A repeated deploy of the same commit can reuse the tag; the nodes cache it.
- Match the node architecture (see "Cluster selection by architecture" in `SKILL.md`). Prefer a native build; a cross-build needs the target's linker and a measured, acceptable build time.
- On a local disposable cluster, skip the registry: load the image directly (for kind, `kind load docker-image --name <cluster> <image>:<tag>`).

Measured on one small Rust controller: a ~49 MB image pushed and pulled in roughly 5-10 s each way, for a 12-22 s remote cycle. The equivalent build-inside-Docker cycle was ~155 s after a source change. Measure your own image size and registry latency before claiming these numbers.

## Comparison

| Path | Cold | Warm, no change | After a one-crate source change |
|---|---|---|---|
| Build inside Docker | ~155 s | ~1 s (cache hit) | ~155 s (context invalidated) |
| Host binary + minimal image | minutes (cold release) | ~1 s | seconds with warm sccache |
| Dev pod, binary copy | one-time pod start | — | ~3-15 s, no registry at all |
