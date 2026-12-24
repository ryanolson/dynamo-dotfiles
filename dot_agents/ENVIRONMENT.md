# Workstation environment

This guide serves Claude, Codex, and q. It describes capabilities provided by the dotfiles and separately installed tooling, and how to handle secrets. Availability depends on the host and execution shell.

## Discover before use

Read the section that applies to the current task. Read the relevant skill and command help. Use `command -v <name>` to check an executable on the host that will run it. Installed files and PATH entries do not establish authentication or service connectivity.

Shell aliases and Fish functions are not portable commands. Prefer the executable forms below in agent shells. Do not install or upgrade a missing tool merely to inspect its documentation. Report missing prerequisites when they block the task.

## Capabilities

| Task | Tool and entry point | Prerequisites and scope |
|---|---|---|
| Inspect or manage BB projects, machines, and conversations | Read the `bb-cli` skill. Use `bb --help`, `bb guide`, and `bb <group> --help`. | Requires an installed CLI. State queries also require the intended server and authentication. |
| Inject credentials into one process | `openv <command...>` or `openv-file <env-reference-file> <command...>` | `openv` reads `~/.config/dynamo/dev.env.fleet` on every machine: the fleet broker (through the `pylon` cache) first, then `op`. `openv-file` requires `op`. Never invoke an environment dump to check secrets. |
| Read or change Linear issues from Claude or Codex | The `linear` MCP server (`claude mcp list`, `codex mcp list`). It runs `linear-mcp`, which reads `op://Fleet/Linear Stargate Command/credential` through the same fleet-then-`op` path as `openv`. | Registered by `run_after_agent-mcp` on each apply. Needs `node` (for `npx mcp-remote`) and an enrolled machine or `op`. A session started before the registration needs a restart. Do not read or print the key. |
| Inspect and manage repository worktrees | `git worktree list`; `wt ls`; `wt path <name>` | `wt` manages `.claude/worktrees/`. `wt new <name> [base-ref]` creates a `wt/<name>` branch. Use explicit Git commands when a different branch or path is required. |
| Launch a terminal agent session | `agent-spawn claude` or `agent-spawn codex`; inspect the script usage for worktree and prompt arguments | Requires Zellij and the selected CLI. Launch only as part of authorized agent work. Autonomous modes change permission behavior; inspect them before use. |
| Inspect terminal agent/worktree status | `agent-status` | Scans the current repository and repositories under `~/src`. Process-name matches are hints, not proof of session health. Requires Bash with associative arrays. |
| Keep personal skills in step with a public team repository | Read the `repo-skills` skill. `python3 -I ~/.agents/skills/repo-skills/scripts/repo_skills.py status --repo <path>` | Status is read-only. Copying into a team repository goes through its PR process, with the owner's approval for each PR. `ryanolson` and `NVIDIA-dev` repositories use the personal skills directly. |
| Build, test, or run on a Slurm cluster | Read the `slurm` skill. `command -v sbatch`; `echo "arch=$(uname -m) job=${SLURM_JOB_ID:-none}"` | Applies on any host that has `sbatch`. A login node is for editing, submitting, and reading logs only; every build, test, and GPU run goes through `srun` or `sbatch`. Cluster facts (account, partitions, images, caches) live in the project's agent file, not in the skill. |
| Request an independent model check | Read the `phone-a-friend` skill and use its runner | Requires its runtime, adapter, and backend authentication. Its verification mode selects planning mode; this is not a strict filesystem write barrier. |
| Open a remote development session | `dev-remote [host] [session]`; `dev-remote refresh [host] [session]` | Uses SSH forwarding and the remote session helper. Can inject credentials and create or refresh a session. Read the source and README before changing remote state. |
| Read or write Linear without a Linear MCP (Pi, OpenCode) | `sgc-linear issue ID [--comments]`, `issues [--project] [--state] [--label]`, `comment ID --body-file F`, `update ID [--state] [--add-label] [--remove-label]`, `gql --file F` | The key comes from `fleet secret env` at run time; never print it or pass it on the command line. Writes act as Ryan: sign every comment. bb worker shells may lack `~/.local/bin` on PATH: run `export PATH="$HOME/.local/bin:$PATH"` before reporting it missing. |
| Inspect or renew this machine's fleet identity | `fleet status`; `fleet doctor` (state folder file system; `FLEET_STATE_DIR` moves the state folder); `fleet renew`; `fleet list` (laptops); `fleet agent` (remote ssh-agent); `fleet secret get NAME`, `fleet secret env VAR=NAME -- CMD`, `fleet claude`, `fleet codex` (broker secrets); `fleet --help` | Requires an enrolled machine and `step`. `enroll`, `login`, `invite`, `token`, `enroll-remote`, `onboard`, `revoke`, `kill`, and `uninstall` change CA state or need 1Password; use them only for an authorized enrollment. |
| Inspect fleet actl tasks and workers | `fleet worker status`; `fleet --help` | `fleet worker install`, `fleet worker refresh`, `fleet worker enroll`, `fleet task`, `fleet secret flush --all`, `fleet actl client-init`, and `fleet actl client-config` change worker services, actl configuration, controller enrollment, or run fleet-wide tasks; use them only when asked. The worker service runs `fleet worker refresh` itself before each start. Never run the `fleet` tests on a Linux host without the isolated environment that `test/test-fleet.py` builds (`clean_env`: no inherited socket variables, its own `XDG_RUNTIME_DIR` and `FLEET_RUNTIME_BASE`). |
| Run a bb server on an always-on Linux machine | `bb-server-service status`; `bb-server-service --help` | `install` and `remove` change a systemd user service, and `install --serve` changes Tailscale Serve. Use them only when asked to host the bb server. |
| Check the backups of the bb server | `bb-backup status`; `bb-backup check`; `bb-backup drive status`; `bb-backup --help` | `status` and `check` work only on the machine that keeps the copies. `install`, `remove`, and `drive watch` change launchd jobs, and `run` deletes old copies; use them and `drive upload` only when asked. A copy holds server credentials: never copy it elsewhere, and never start a server from it. `drive restore` needs the age identity, which only the user gives. |
| Reach Kubernetes clusters as the agents' Teleport bot | `export KUBECONFIG="$HOME/.local/share/tbot/<name>/kube/kubeconfig.yaml"`; `systemctl --user status tbot-k8s-agent.service` | Only on a host with a `k8s_tbot` block in its chezmoi config and `tbot` v18.7.6. Never use `~/.tsh` or `~/.kube/config` for agent work. Never copy the key directory, run a second `tbot` on it, or run `tbot keypair create --overwrite`. Follow the cluster runbook for which commands are allowed. See "Kubernetes bot for agents" in the source README. |
| Check read-only access to a shared Kubernetes cluster, or list the cluster profiles | Read the `k8s-clusters` skill. `~/.agents/skills/k8s-clusters/scripts/k8s-check <cluster>`; `k8s-check --list` | Needs the bot kubeconfig in `KUBECONFIG` and an uncommitted `~/.config/k8s-clusters/profiles.toml`. `k8s-check --list` makes no cluster call; `k8s-check <cluster>` contacts the cluster, read only, and only when the cluster runbook allows it. |
| Run a WCIE/NVCF GB300 QA deployment lifecycle | Read the `wcie-nvcf` skill. `~/.agents/skills/wcie-nvcf/scripts/wcie-nvcf-guard probe`; the lifecycle uses `ngc` CLI v5.1.10, `helm` v3.22.1, and the `loki-mcp`/`thanos-mcp` HTTP MCP servers. | Guarded QA deployments only on cluster `nvcf-dgxc-k8s-oci-jbp-prd19`, org `1029856856099100`, team `wcie-dev`. The guard never prints secrets; register and release GPU leases through the BB NVCF plugin. Never undeploy or mutate production `internal-*` functions, and never un-draft or merge the QA MR. |
| Write to a shared Kubernetes cluster: namespace, lease, secret, apply, delete, teardown | Read the `k8s-clusters` skill and `references/k8s-guard.md`. `~/.agents/skills/k8s-clusters/scripts/k8s-guard --context <context> ...` | The only write path on a host cluster; never write there with plain `kubectl`. Inside a standing vCluster, use the `k8s-vcluster` skill instead. Needs the bot kubeconfig in `KUBECONFIG`, the profiles file, and `BB_THREAD_ID` and `BB_THREAD_STORAGE` for writes a thread owns. Every command except `inspect` writes to the cluster: run it only when the cluster runbook allows it. |
| Work inside a standing vCluster: CRDs, operators, RBAC, namespaces | Read the `k8s-vcluster` skill and its `references/connect.md` | Needs the bot kubeconfig and the profiles file. Only clusters the cluster runbook lists under "Standing vClusters" have one. The bot never creates or deletes a vCluster, and runs no GPU pod in one until the runbook opens GPU use. |
| Iterate on a controller against a standing vCluster (fast dev loop) | Read the `k8s-dev-loop` skill and its `references/`: host-binary loop (2-4 s), dev-pod binary replacement, minimal prebuilt-binary image | Needs the bot kubeconfig, the profiles file, and the `k8s-vcluster` connection. CPU-only: every pod requests zero GPUs. Build natively for the vCluster's architecture. A repository may ship a harness script as an accelerator. |
| Check GitHub access and signing configuration | `gh auth status`; `git-signing-status` | Use `gh` for GitHub credentials. Signing status checks configuration, including the fleet agent; a successful commit verifies signing. |
| Install or update an agent CLI | `iou_claude`, `iou_codex`, `iou_cursor`, `iou_devin`, `iou_antigravity`, `iou_antigravity_acp`, `iou_pi`, `iou_relay`, `iou_q` | These change installed software. Use only for an authorized install or update. See the source README's Updating section. |
| Run Antigravity (Gemini 4 Argon) as a bb agent | `agy-acp` is the command in the bb agent entry. `iou_antigravity_acp` installs the server it runs. | `iou_antigravity_acp` downloads the server for this platform from the ACP registry and does not sign in. `agy-acp login` signs the server in with Google and needs a person to open the link. The bb entry is bb server state: see "Antigravity in bb" in the source README. New sessions start on `gemini-4-argon-high`. |
| Install or remove the Codex plugin; list or set its stop-time review gate | `codex-review-gate list [--enabled \| --disabled]`; `codex-review-gate enable\|disable PATH...`; `codex-review-gate disable-all`; `codex-review-gate install\|uninstall` | `list`, `enable`, `disable`, and `disable-all` require the `codex@openai-codex` plugin and `node`. `install` and `uninstall` need `claude` and change installed software; `uninstall` also deletes the gate state. Use `install`, `uninstall`, and `disable-all` only when asked. Leave the gate off unless the user asks; see the Review cadence section of `WORKFLOWS.md`. |
| Update the dotfiles without a terminal | `chezmoi-headless-update` | Changes deployed files and can run install scripts. Use only for an authorized update. A call with no arguments starts the update; `--help` prints the usage. Exit status 0 is complete, 1 is a failed pull with nothing applied, and 2 needs a person. Read the JSON report on stdout. See the source README's Headless update section. |

Fish provides convenience functions such as `cc`, `cx`, `ws`, `wnew`, `wrm`, `wcd`, `as`, and `ast`. `wt cd` is also a Fish function. In other shells, use the executable or change directory to the result of `wt path <name>`.

The `nosudo` machine class excludes `wt`, `agent-spawn`, `agent-status`, and the related Fish shortcuts. Shared instructions and skills still deploy. No-sudo installations can use architecture-specific directories under `~/.local/<arch>/`; do not hardcode one machine's PATH into another.

## Prompting and effort

Keep shared startup instructions for rules that apply across tasks. Put procedures in the workflow guide, skills, or repository docs. In a task brief, state the outcome, constraints, completion criteria, and evidence needed, and leave the method to the agent.

- [Claude Opus 5.6](https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/prompting-claude-opus-5-6): start at `medium` effort and raise it only for a measured gain. It follows style rules literally, and it can treat a side note or another agent's warning as a rule.
- [Claude Fable 5.2](https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/prompting-claude-fable-5-2): completion, approval boundaries, and delegation.
- [GPT-6.3 Astra](https://developers.openai.com/api/docs/guides/latest-model?model=gpt-6.3-astra): say how to verify the work and when to stop. [Skills and prompts for GPT-6 Astra](https://developers.openai.com/blog/rethinking-skills-and-prompts-for-gpt-6-astra): short skills, no recipes, no blanket reading lists.

## Model routing

Updated: 2026-12-22. This is the only table of models; other guides point here. A model the user names wins. If a named model is gone, use the newest one in the same family and say so.

| Work | Model | Provider | Effort | Evidence |
|---|---|---|---|---|
| Design, hard implementation, orchestration | Opus 5.6 | claude-code, on spark-d only | high | Owner, 2026-12-21: use it heavily, and in place of Opus 5.5 everywhere. |
| Design and hard implementation, the other half | `gpt-6.3-astra` | codex, as a bb thread | max | Owner, 2026-12-21: use it heavily. The live threads run it at max. |
| Primary reviewer, for work by either family | Gemini 4 Carbon (`gemini-4-carbon-medium`) | acp-devin, as a bb thread | high | Owner, 2026-12-21. "Medium" is part of the model ID; effort is set apart from it. |
| Second reviewer, when the change needs one | Opus 5.6 for Codex-authored work; `gpt-6.3-astra` for Claude-authored work | as above | high; max | Owner, 2026-12-21: Opus 5.6, not 5.5, for reviews. |
| Coordinating threads; writing and revising docs | Sonnet 5.6 | claude-code, on spark-d only | high | Owner, 2026-12-21 and 2026-12-22: the more concise writer. |
| Lookups, surveys, and mechanical work with a checkable answer | Sonnet 5.6 | claude-code, on spark-d only | medium | Vendor default; not compared on our tasks. |

- Opus 5.6 and Sonnet 5.6 run on spark-d only (owner, 2026-12-21). Other machines can list a model that their account cannot use. For work that must stay on another machine, use `gpt-6.3-astra` or Opus 5.5 there. To move work, push a branch and start the thread on spark-d.
- No effort level has been compared on our own tasks. The vendor starts Opus 5.6 at `medium`; the table keeps the owner's `high`. To make a step cheaper or faster, lower its effort: an instruction to think less does not work.
- A Claude thread can stop with a refusal that names a category (`cyber`, `bio`, `frontier_llm`, `reasoning_extraction`). Report the category and continue any permitted work. For a review of our own communication or security code, say in the brief that the goal is to harden our own system.
- A change to an instruction file, a skill, or a memory reaches new sessions only. Start a fresh thread to check one.
- `phone-a-friend` has no Codex backend. Reach Codex through a bb thread, or the Codex plugin outside bb.
- Read-only Codex runs fail on hosts where bubblewrap cannot create a network namespace (`bwrap: loopback: Failed RTM_NEWADDR`). Pass the files in the prompt, or run Codex with full access in a disposable worktree.

### Accounts by machine

Each machine signs in to different accounts, so plan features differ by host. The owner confirmed these on 2026-10-25:

| Machines | Claude | Codex |
|---|---|---|
| spark-d (hostname `spark-e504`), mba15, mac-mini-m6 (personal) | Max | Pro |
| spark-p, gb300 (enterprise) | Enterprise | Enterprise |

Check the host you run on rather than trusting the list: `hostname`, the `organizationType` field of `oauthAccount` in `~/.claude.json` (for example `claude_max`), and `codex login status`. Read only that field; the file holds account details, and `~/.codex/auth.json` holds credentials.

What the review features cost (checked 2026-10-25 against the Claude Code docs):

- The built-in `/code-review` uses normal plan usage on every plan.
- `/code-review ultra` on Max: 3 free runs per account that do not refresh, then about $5 to $25 per run in usage credits, which must be turned on. On Enterprise: billing not checked; ask before the first run.
- The managed Claude GitHub Code Review exists only for Team and Enterprise organizations, and an admin must turn it on. Personal machines cannot use it. Whether the enterprise organization has it on is not checked.

To refresh a row: list the models each provider offers (`bb provider models <provider>`, Claude's model list, the Codex models cache), read the vendor release notes, and, for a new candidate, run a small bake-off on the owner's own tasks with fixed briefs and a blinded cross-family reviewer. Record the result and the date in the row.

## Fleet and secrets

`fleet` enrolls my machines with my own CA. On an enrolled machine (`fleet status` succeeds), a broker serves secrets, SSH signing, and tunnels without 1Password. Read `fleet --help` before use.

Secrets live in 1Password and are injected on demand: `openv <cmd>` runs a command with the variables in `~/.config/dynamo/dev.env.fleet`, from the fleet broker first and from `op run --env-file` when the broker fails. Never inline a secret, never echo one into a transcript or a log, and never write one to disk except as below. If a command needs a credential, wrap it in `openv` rather than exporting the value into the shell.

**A command that prints a secret.** When a doc says to pipe in a token (for example `<command that prints your token> | tool login --stdin`), pipe `fleet secret get "<op ref>"`. If fleet returns 404 and `op` is installed, pipe `op read "<op ref>"`. Take the reference from the known items below. If none fits, find candidates with `op item list` and ask me which one to use.

**The one on-disk exception: a rendered `.env`.** A tool that must run without prompts (an MCP server, a daemon) may read a `.env` that is gitignored, mode 600, and generated from a mapping of `op://` references kept outside the repo, at the path the repo names (else `~/.config/<repo>/<name>.env.tpl`; wcep-experiments uses `~/.config/wcep/mcp.env.tpl`): the repo's `.env.example` with each secret value replaced by `{{ op://<vault>/<item>/<field> }}`. Render with the repo's render script if it has one, else `op inject -i <mapping> -o <.env>` and `chmod 600`. Because 1Password is my store, build and maintain the mapping yourself rather than asking me for values: find items by title (`op item list`) and fields by label (`op item get <item> --format json`), never print a value, and ask only when the right item is ambiguous. Known items:

- NGC personal key, NIM Operations (`goirlvsxnepa`): `op://Development/NGC NIM Operations PAT/credential`. An `nvapi-` key; works for the API gateway and the `ngc` CLI in that org. The `Fleet` vault has a copy: `op://Fleet/NGC NIM Operations PAT/credential`.
- GitLab PAT for `gitlab-master.nvidia.com`: `op://Fleet/NV Gitlab PAT/credential`. Log in with `<command that prints the secret> | glab auth login --hostname gitlab-master.nvidia.com --git-protocol ssh --stdin`.
- NGC WCIE API token: `op://Fleet/NGC WCIE API Token/credential`. An `nvapi-` key for WCIE/NVCF org `1029856856099100`, team `wcie-dev`; used by the `wcie-nvcf` guard and `ngc` CLI. Never print it or pass it on a command line.
- Fleet machines read `op://Fleet/...` references through `fleet secret get`. An item needs an entry in `broker/secrets.json` of fleet-config. A 404 means that it has none, or that the entry leaves out this machine.
- `Development/NGC` and `Corp/NGC` are legacy NGC keys: the API gateway rejects them (401).

## q environment context

q reads this guide through its client configuration:

```toml
[context]
files = ["~/.agents/ENVIRONMENT.md"]
```

The source is `dot_agents/ENVIRONMENT.md` in the chezmoi repository. New q requests reload the deployed guide. Jev, the answer model, local actions, and new agent sessions receive it as shared context. Resumed agent sessions retain their saved context.

The guide describes capabilities, not authorization or current service access. q's action tools remain limited by its configured file roots and fixed command list. Local file results reach the configured model. The `iou_q` helper builds q and runs `iou_relay` to install the latest stable NeMo Relay release. `iou_relay` uses authenticated `gh` access and checks the downloaded SHA-256 before installation. These helpers do not change the client configuration.

## BB: use and ownership

The `bb-cli` skill describes BB workflows; the installed CLI's help describes its current interface. Start a state task with `bb status --json` when context is not established. Use the relevant list command to check actual access. Help output alone does not prove connectivity.

Managed shells set `BB_SERVER_URL` to the shared server, `https://bb.<tailnet>.ts.net`, when it is not already set. See the bb server section of the source README. Common read commands are `bb project list --json`, `bb machine list --json`, and `bb thread list --json`. Read live help for filters and selectors. Resolve IDs before mutations. Preserve the established server and machine selection; do not switch targets to bypass a connection error.

BB owns its CLI launcher and the installed `bb-cli` skill. They are not part of the chezmoi skill roster. In a BB source checkout, the skill lives at `plugins/bb-guide/skills/bb-cli/`. Find that checkout instead of assuming it is under `~/repos`.

For skill deployment, inspect `bb skill cli-skills-status --help` and `bb skill install-cli-skills --help`. Select the intended machine explicitly for installation. Update the owning source and release first; reinstalling from an unchanged server does not publish local edits. Check the installed result against the intended version. The checkout and installed release can differ.

## Source ownership

Discover the active dotfiles source with `chezmoi source-path`. Resolve symlinks before calling `chezmoi source-path <target>`: the linker-created agent-home paths are not directly tracked targets.

| Installed surface | Editable source or owner |
|---|---|
| `~/.agents/AGENTS.md`, `~/.agents/ENVIRONMENT.md` | `dot_agents/AGENTS.md`, `dot_agents/ENVIRONMENT.md` in the chezmoi repository |
| `~/.agents/WORKFLOWS.md` | `dot_agents/WORKFLOWS.md` in the chezmoi repository |
| Rostered `~/.agents/skills/<name>/` | `dot_agents/skills/<name>/`; roster in `.chezmoidata/agent_skills.yaml` |
| `~/.claude/CLAUDE.md`, `~/.codex/AGENTS.md`, rostered agent-home skill links | `run_after_link-agent-scaffold.sh.tmpl` creates links to the deployed `~/.agents` tree on every apply |
| The `attribution` key in `~/.claude/settings.json` | `dot_claude/modify_private_settings.json`; Claude Code owns every other key |
| Managed `~/.local/bin` commands | `dot_local/bin/executable_<name>` or its `.tmpl` form; confirm with `chezmoi source-path` |
| Managed shell configuration | `dot_config/fish/` and `dot_profile.tmpl`; confirm each target's mapping |
| BB launcher and `bb-cli` skill | BB project and installer; see the BB section |
| Plugin cache, bundled system skills, credentials, session history | Owning application or plugin manager. Do not patch caches or commit runtime state. |
| Other files or plugins | Determine the actual owner. A failed chezmoi lookup does not identify an alternative source. |

```mermaid
flowchart LR
    Source[Chezmoi repository] -->|apply copies| Shared[Deployed ~/.agents files]
    Shared -->|links| Claude[Claude discovery paths]
    Shared -->|direct discovery and links| Codex[Codex discovery paths]
    Source -->|commit and push| Remote[Repository remote]
```

Codex can discover user skills directly under `~/.agents/skills`. The scaffold also maintains per-skill links for both agents. Preserve those links until the supported launch paths are tested. A skill catalog exposes descriptions; read the relevant `SKILL.md` for the procedure.

## Update a managed capability

1. Find the owner and source mapping. Read the source repository's instructions, Git status, worktrees, and relevant documentation.
2. Inspect target drift with scoped `chezmoi status <target>`. Preserve user edits. Do not run a broad apply to clear unrelated differences.
3. Edit source files. Keep `.tmpl`, `executable_`, and other chezmoi attributes in source names. For behavior changes, write the failing test before the fix.
4. Update this capability guide when the user-facing workflow changes. Keep skill references, metadata, and source README consistent.
5. Run relevant checks under `timeout`, sized as the Bounded test runs section of `WORKFLOWS.md` says. For scripts, use test fixtures rather than real credentials or services where possible.
6. Preview with `chezmoi diff --recursive <target>...` and `chezmoi apply --dry-run <target>...`. Inspect any scheduled scripts. If using a separate worktree, pass `--source <worktree>` to every chezmoi preview and apply command.
7. Apply the same explicit targets. Check scoped status, deployed contents, executable modes, and relevant links. For templates, compare against rendered output rather than raw source.
8. Check discovery and use in fresh Claude and Codex sessions. Distinguish startup context, on-demand file reads, successful commands, and service access.
9. Commit only the intended source changes and push to `main`. Open a pull request only when the user asks for one. See `AGENTS.md` in the source repository. Report the commit, branch, deployment result, and any unfinished step.

A content-only skill edit needs an apply but no relink. To add a shared skill, create its source directory and add its name to the roster. Roster changes also require the linker script to run; file-only applies do not establish link installation. Preview that script explicitly before running it. To remove a skill, inspect both deployed files and links; removing a roster entry only prunes scaffold-owned links.

## Deeper references

The source repository's `README.md` covers installation, profiles, credentials, remote sessions, and updates. `agent-docs/` holds design and evaluation evidence. Those files stay in the source repository; they are not deployed into the home directory.

Read the relevant source in `dot_local/bin/` before using a helper whose interface has no help flag. Read `dot_config/fish/conf.d/agent-aliases.fish` for shortcut definitions. Use plugin-specific skills and supported manager commands for plugin operations.
