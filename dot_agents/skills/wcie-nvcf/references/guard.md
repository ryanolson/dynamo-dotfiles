# wcie-nvcf-guard reference

`wcie-nvcf-guard` is Python 3 standard library only. It is deliberately narrow: it inspects QA function versions and draft MRs, gracefully undeploys QA function versions, closes draft MRs, deletes `qa/...` branches, and appends thread-ledger records. It never prints a secret. The NGC key is passed to `ngc` only as the `NGC_CLI_API_KEY` environment variable.

## Inputs and validation

Defaults: org `1029856856099100`, team `wcie-dev`, GitLab project `593813` on `gitlab-master.nvidia.com`. Function and version IDs must be UUIDs; org, team, MR IID, branch, and project inputs are validated before use. Environment overrides exist only for tests: `WCIE_NVCF_API_BASE`, `WCIE_GITLAB_API_BASE`, `WCIE_FLEET_CMD`, `WCIE_NGC_CMD`, and `WCIE_BB_CMD`.

Secrets come from `fleet secret get <op-ref>`, with `op read <op-ref>` as fallback:

- NGC/WCIE: `op://Fleet/NGC WCIE API Token/credential`
- NVIDIA GitLab: `op://Fleet/NV Gitlab PAT/credential`

Errors name neither the secret nor its value.

## Commands

### `probe`

Checks both secrets, `ngc --version`, and the BB NVCF plugin (`bb k8s nvcf list --json`, falling back to `bb k8s leases --json`). Prints `{"ok":true,"ngc_version":"...","secrets_ok":true}` or a refusal.

### `inspect`

For `--function-id` plus `--version-id`, reads `GET {NVCF}/functions/{fn}/versions/{ver}`. The function response carries the name, status and `activeInstances` list; the reported active-instance count is that list's length. A missing function is `NOT_FOUND` with zero active instances. The personal WCIE key cannot read the separate deployment inspection endpoint, so the guard does not call it.

For `--mr-iid`, reads `GET {GITLAB}/projects/{project}/merge_requests/{iid}` and reports state, draft flag, and source branch. A missing MR is `not_found`.

### `down`

Requires either a function/version pair or an MR IID.

NVCF safety rules:

1. Inspect first. If the function has a name and it does not start `qa-`, refuse with `not_qa_function`. This protects production `internal-*` functions.
2. If the version is not already `INACTIVE` or `NOT_FOUND`, run `ngc cf function deploy remove <fn>:<ver> --graceful --org <org> --team <team>` with a 90-second timeout.
3. A 403/Forbidden/Unauthorized answer refuses with `undeploy_forbidden` and includes the function and version IDs for the BB plugin flag. This is expected when `launch_nvcf_test` deployed under the CI-owned key: either push `min_instances: 0` / `max_instances: 0` to the draft MR branch and play `launch_nvcf_test` (the next reconcile tick then sees `INACTIVE`, closes the MR, deletes the `qa/...` branch, and frees the lease), or ask a WCIE teammate to undeploy it.
4. Other CLI failures fall back to `DELETE {NVCF}/deployments/functions/{fn}/versions/{ver}?graceful=true`. HTTP 403 is the same refusal; HTTP 404 means already undeployed.
5. Inspect again. NVCF teardown is complete only when status is `INACTIVE` or `NOT_FOUND`; while it drains, `complete` remains false so the plugin retries on a later tick.

GitLab safety rules:

1. Inspect the MR. Only an `opened` **draft** MR may be closed; a non-draft MR refuses with `mr_not_draft`.
2. Close with `PUT .../merge_requests/{iid}` body `{"state_event":"close"}`.
3. If a supplied branch starts `qa/` and the MR is closed, delete the branch best-effort. HTTP 404 is ignored.
4. `closed`, `merged`, and `not_found` count as MR-complete. `--no-close-mr` counts as complete without touching the MR.

`down` exits 0 when accepted operations succeeded, even if NVCF is still draining. Read `complete` rather than treating exit 0 as full teardown.

### `ledger-append`

Appends one JSON line to `$BB_THREAD_STORAGE/nvcf-ledger.jsonl` when `BB_THREAD_STORAGE` is set, then prints the record. This is evidence for the BB lease lifecycle, not a substitute for the plugin's own state.
