---
name: wcie-nvcf
description: Run the guarded WCIE/NVCF GB300 QA deployment lifecycle, including draft-MR setup, BB lease registration, invocation, Loki/Thanos debugging, and teardown. Use for any WCIE internal-endpoints QA function on the PRD19 GB300 NVCF cluster.
---

# wcie-nvcf

Use this skill for a temporary QA deployment on WCIE/NVCF GB300. The only state-changing NVCF and GitLab API path is `scripts/wcie-nvcf-guard`; read `references/guard.md` before using it. Never touch a production `internal-*` function. Never un-draft or merge the configuration MR.

## Fixed target

- Cluster: `nvcf-dgxc-k8s-oci-jbp-prd19`
- GPU/platform: `GB300`, `OCI.GPU.GB300_1x`, `linux/arm64`
- NVCF org `1029856856099100`, team `wcie-dev`
- GitLab project: `gitlab-master.nvidia.com/world-class-endpoints/internal-endpoints-config` (project `593813`)

Secrets stay in the secret store. The guard reads `op://Fleet/NGC WCIE API Token/credential` and `op://Fleet/NV Gitlab PAT/credential` through `fleet secret get` with an `op read` fallback. Never print either value. For manual commands that need the NGC key, inject it only into the child process, for example `fleet secret env NGC_API_KEY=op://Fleet/NGC\ WCIE\ API\ Token/credential -- <command>`; for `curl`, pass the header through `curl --config -` rather than argv.

## Good-citizen lifecycle

1. Build and push a `linux/arm64` image with `--provenance=false` to `nvcr.io/1029856856099100/wcie-dev/<name>:<tag>`. Package and push the Helm chart with explicit GPU and host RAM limits; host RAM must be greater than 512 MiB.
2. In `gitlab-master.nvidia.com/world-class-endpoints/internal-endpoints-config`, create branch `qa/<name>`. Add `nvidia/<name>/nvcf-conf.yaml` with **zero comments in the YAML**, add the `.models` entry in `.gitlab-ci.yml`, and open a **draft** MR. Never un-draft or merge it.
3. Register with the BB plugin before triggering GPU allocation:

   ```bash
   bb k8s nvcf register --cluster nvcf-dgxc-k8s-oci-jbp-prd19 \
     --org 1029856856099100 --team wcie-dev --name <name> --gpu-type gb300 --gpus 1 \
     --hours <h> --mr-iid <iid> --mr-url <url> --branch qa/<name>
   ```

4. Trigger `launch_nvcf_test` on the draft MR pipeline. Capture `FUNCTION_ID` and `VERSION_ID`, then immediately bind them:

   ```bash
   bb k8s nvcf bind <nvcf_id> --function-id <fn> --version-id <ver>
   ```

5. Wait for `ACTIVE`. Invoke `https://<fn>.invocation.api.nvcf.nvidia.com/<path>` with the Bearer token supplied through `curl --config -`, never on the command line.
6. PRD19 rejects `ngc cf function instance logs`. Read workload logs through the WCIE Loki MCP server (`loki-mcp`, tenant `manage-nats`) with a selector like:

   ```text
   {source="nvcf-workerpod-helm",cluster_name="nvcf-dgxc-k8s-oci-jbp-prd19",function_id="...",function_version_id="...",container_name="..."}
   ```

   Read restarts and OOMs through the Thanos MCP server (`thanos-mcp`), especially `kube_pod_container_status_last_terminated_reason`.
7. Tear down with `bb k8s nvcf release <nvcf_id>`. The plugin calls `wcie-nvcf-guard down` to undeploy gracefully, confirm `INACTIVE`, close the draft MR, and delete the `qa/...` branch.
   - **Expected 403 on personal keys:** Because `launch_nvcf_test` deploys under the CI-owned `INTERNAL_NVCF_SERVICE_KEY`, a personal `NGC WCIE API Token` gets HTTP 403 (`undeploy_forbidden`) on direct `ngc cf function deploy remove`. The plugin keeps GPUs charged and raises `nvcf_undeploy_forbidden`.
   - **Self-service 0/0 teardown (verified):** Push a commit to the same draft MR branch setting `min_instances: 0` and `max_instances: 0` in `nvidia/<name>/nvcf-conf.yaml`, and play `launch_nvcf_test`. Once that job reports `INACTIVE`, the plugin's next 1-minute reconcile tick automatically confirms `INACTIVE`, closes the draft MR, deletes the `qa/...` branch, and transitions the row to `released`. If `0/0` fails too, give the function and version IDs from the flag to a WCIE teammate to undeploy.

## Guard commands

```bash
scripts/wcie-nvcf-guard probe
scripts/wcie-nvcf-guard inspect --function-id <uuid> --version-id <uuid> [--mr-iid <iid>]
scripts/wcie-nvcf-guard down --function-id <uuid> --version-id <uuid> [--mr-iid <iid>] [--branch qa/<name>]
scripts/wcie-nvcf-guard ledger-append --action up|down --deployment-id <id> --cluster <cluster> --name <name> --gpus <n> [--function-id <fn>] [--version-id <ver>] [--mr-iid <iid>]
```

Every command prints one JSON object. A refusal exits 1 with `error` and `code`; `down` exits 0 when its operations are accepted, and its `complete` field tells the BB plugin whether teardown is finished or must be retried while NVCF drains.
