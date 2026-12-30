# Dynamo Development Environment

A modern, cross-platform development environment using native package managers and dotfile management.

[Kubernetes, Tailscale, and ephemeral worker provisioning](agent-docs/service-and-worker-provisioning.md) records the shared provisioning requirements and pending work.

[Worker client certificates](agent-docs/worker-certificates.md) describes `bb-worker-cert`, SSH renewal, and the copy/paste signing flow. Signing profiles and deployment configuration stay outside this repository.

## 🚀 Quick Start

**One-command installation:**
```bash
curl -fsSL https://raw.githubusercontent.com/ryanolson/dynamo-dotfiles/main/bootstrap.sh | bash
```

**No-sudo (SLURM login node / shared HPC):** everything installs into `$HOME`.
```bash
curl -fsSL https://raw.githubusercontent.com/ryanolson/dynamo-dotfiles/main/bootstrap.sh | bash -s -- --no-sudo
```
(`--no-sudo` is auto-detected when `sudo` is absent.)

### Machine classes

`chezmoi init` prompts for a **machine class** that selects the install path:

| Class    | Install path                | Sudo | Agent infra |
|----------|-----------------------------|------|-------------|
| `sudo`   | apt + pixi                  | yes  | yes         |
| `nosudo` | `~/.local/<arch>/` via pixi | no   | no          |

`chezmoi init` also asks once whether the machine has the 1Password CLI and administers the fleet. The answer sets `onepassword.enabled`, and later runs of `chezmoi init` keep it. It turns on the 1Password CLI, `openv`, and commit signing with a 1Password key. On a fleet machine, the fleet agent signs commits instead (see Fleet certificates). If the saved class is not `sudo` or `nosudo`, `chezmoi init` asks for it again.

On `nosudo` the install is **pixi-centric**: nearly the whole toolset
(`fish`, `node`, `git`, `gh`, `bat`, `ripgrep`, `fd`, `helix`, `zellij`, `lazygit`,
`starship`, `uv`, …) comes from [pixi](https://pixi.sh)/conda-forge — glibc-independent
and arch-aware. Only `claude` (native installer) and `codex` (npm) are separate.

On the sudo classes, the command-line tools also come from pixi, in `~/.pixi/bin`: `gh`, `bat`, `eza`, `ripgrep`, `fd`, `zoxide`, `dust`, `procs`, `helix`, `zellij`, `lazygit`, `yazi`, `broot`, `just`, `watchexec`, `hyperfine`, `tokei`, `starship`, `glab`, `git-lfs`, and `rclone`. apt provides the login shell `fish`, the build dependencies, and small system tools. `kubectl` comes from the official download, `uv` and `rustup` from their own installers, and the 1Password CLI from its apt repository.

- The install script links each tool into `~/.local/bin`. Services, cron jobs, and the agents that a bb server starts often have `~/.local/bin` but not `~/.pixi/bin` in `PATH`, and git's HTTPS credential helper runs `gh`.
- After the link exists, the script removes the tool's copy from `/usr/local/bin`, and the apt packages of `gh` and `rclone`. Copies that you installed elsewhere, for example with `cargo install`, stay. In fish, `~/.pixi/bin` comes before them in `PATH`.
- `gh`, `zellij`, and `rclone` are critical tools. `PIXI_TOOLS` pins each one to a version, and each machine installs that version. To update a critical tool, change its version in `PIXI_TOOLS`; each machine installs the new version on its next `chezmoi update`.
- If a pixi install, a link, or a removal fails, the tool keeps its old copy. For a critical tool, the script also exits with an error, and chezmoi runs it again on the next `chezmoi apply` or `chezmoi-headless-update`. For the other tools, the script only warns.
- `run_after_update-pixi-tools` runs `pixi global update` at most once per 7 days, on each `chezmoi apply` or `chezmoi update`. It updates the other tools and keeps the pins. A failed update only warns, and the next apply tries again.

**Multi-architecture shared `$HOME`** (e.g. an x86_64 SLURM login node with aarch64
GB200 compute nodes mounting the same home): everything installs under an
**arch-namespaced root** `~/.local/<uname -m>/` (`bin`, `pixi`, `npm`), and the
shell rc selects the right one via `uname -m` at startup. Run bootstrap **once per
architecture** (on the login node and on one compute node); the shared dotfiles are
arch-aware, so both just work. `chezmoi` itself is installed per-arch. If `$HOME` is
quota-capped, set `PIXI_HOME` to scratch before running.

There is no `chsh` on a login node, so bootstrap appends a hard-guarded, arch-aware
`exec fish` to `~/.bashrc` (interactive shells only — `scp`, non-interactive ssh,
and `#!/bin/bash -l` SLURM batch scripts are unaffected).

## 📦 What's Included

### Core Tools
- **Editor**: [Helix](https://helix-editor.com/) - Modern modal text editor
- **Shell**: [Fish](https://fishshell.com/) - User-friendly command line shell
- **Prompt**: [Starship](https://starship.rs/) - Fast, customizable prompt with 🦄
- **Multiplexer**: [Zellij](https://zellij.dev/) - Modern terminal workspace

### Modern CLI Replacements
- **`bat`** → enhanced `cat` with syntax highlighting
- **`eza`** → enhanced `ls` with colors and icons
- **`ripgrep`** → blazingly fast `grep` replacement
- **`fd`** → simple and fast `find` replacement  
- **`zoxide`** → smart `cd` with frecency
- **`dust`** → intuitive `du` replacement

### Language Runtimes
- **Rust** stable toolchain (via [rustup](https://rustup.rs/), installed automatically)
- **Python** via [uv](https://github.com/astral-sh/uv) (installed automatically)

### Backup tools

`chezmoi apply` installs `rclone`, `age`, and `zstd` through Homebrew, apt, or pixi. These tools transfer, encrypt, and compress backups. Backup credentials, service data paths, schedules, and retention policies are configured separately. No Google account credentials belong in this repository.

### AI Development Tools
- **claude** - Claude Code CLI (installed via [native installer](https://claude.ai/install.sh), auto-updates)
- **codex** - OpenAI Codex CLI (`npm i -g @openai/codex`; run `codex login` to authenticate)

> **Codex Claude Code plugin** ([openai/codex-plugin-cc](https://github.com/openai/codex-plugin-cc))
> is a separate step that bootstrap does not run. Install it with `codex-review-gate install`, which runs
> `claude plugin install codex --marketplace openai/codex-plugin-cc`. Then run `/codex:setup` inside Claude Code:
> ```
> codex-review-gate install
> /codex:setup
> ```
>
> Leave the stop-time review gate off. `/codex:setup --enable-review-gate` makes Codex review each Claude turn when the turn stops. Instead, the agent runs the review that its work calls for, or suggests one for untracked work. See the "Review cadence" section of `dot_agents/WORKFLOWS.md`.
>
> `codex-review-gate` installs the plugin and sets the gate for each workspace:
> ```
> codex-review-gate install
> codex-review-gate uninstall
> codex-review-gate list [--enabled | --disabled] [--root DIR] [--depth N] [--json]
> codex-review-gate disable PATH...
> codex-review-gate disable-all [--root DIR] [--depth N]
> codex-review-gate enable PATH...
> ```
> `install` does nothing if the plugin is installed. `uninstall` does nothing if it is not installed. `uninstall` runs `claude plugin uninstall`, which deletes the gate state of every workspace. Both commands need the `claude` command.
>
> `list` scans the home folder two levels deep and the worktrees of each repository that it finds. A gate whose workspace was not found shows as `(no workspace found: NAME)`. Such a gate cannot run until a repository is created at the same path again. `enable` and `disable` run the plugin's own `setup` command and need `node`.
>
> `disable-all` runs `disable` in each workspace that `list --enabled` shows, and takes the same `--root` and `--depth` options. If a gate is on in a workspace that the scan did not find, `disable-all` leaves it on, names it on stderr, and exits with status 1. Scan more folders with `--root`.

## 🤖 Shared agent scaffold

One set of instructions and skills, used by both Claude Code and Codex.

`dot_agents/` in the repository returned by `chezmoi source-path` is the editable source. `~/.agents/` contains deployed copies:

```
~/.agents/AGENTS.md              global instructions
~/.agents/WORKFLOWS.md           on-demand procedures for tests, reviews, and delivery
~/.agents/ENVIRONMENT.md         capabilities, discovery, and source-update procedures
~/.agents/skills/<name>/SKILL.md a skill
              .../agents/openai.yaml   Codex UI metadata (display name, default prompt)
              .../scripts/, references/, LICENSE
```

The scaffold uses `run_after_link-agent-scaffold.sh.tmpl` to link instructions and rostered skills into both agent homes on every apply, so a missing link comes back on the next apply. Codex also discovers user skills directly under `~/.agents/skills`:

| Link | Target |
|---|---|
| `~/.claude/CLAUDE.md` | `~/.agents/AGENTS.md` |
| `~/.codex/AGENTS.md` | `~/.agents/AGENTS.md` |
| `~/.claude/skills/<name>` | `~/.agents/skills/<name>` |
| `~/.codex/skills/<name>` | `~/.agents/skills/<name>` |

The roster lives in `.chezmoidata/agent_skills.yaml`. To add a skill, create `dot_agents/skills/<name>/SKILL.md` and add its name to the roster. Follow the environment guide for validation, scoped deployment, linker execution, commit, and push. Content-only edits still need an apply but do not need relinking.

Removing a roster entry prunes scaffold-owned agent-home links. Inspect the deployed `~/.agents/skills/<name>` directory separately; roster removal does not delete it. Other entries, including bundled system skills and BB-installed skills, have separate owners.

Installed skills:

| Skill | What it does |
|---|---|
| `review` | One pass over a plan, design, document, or code change; only findings with a concrete failure case; Rust rules and review areas as references |
| `strict-review` | One strict pass for risky changes: correctness, hot-path cost, structure, file growth |
| `review-loop` | Optional "mega review". Bounded loop of cross-family reviews that commit a failing test per finding for the implementer to cherry-pick; judged fixes; at most three passes, then commit or tag the PR `human-review` |
| `phone-a-friend` | Independent second opinion from Claude / Cursor / Devin over ACP |
| `gh-comment-ledger` | Triages PR feedback into an actionable table before editing |
| `gh-pr-description` | Managed-block PR bodies that never clobber existing content |
| `pr-babysitter` | Drives CI green and adjudicates AI reviewers adversarially |
| `docs-sweep` | Repo-wide documentation drift ledger across `agent-docs/`, comments, and docs |
| `simple-english` | Short, plain text for commits, PRs, docs, reports, and comments: budgets, answer first, padding checklist, STE rules on demand |
| `hot-paths` | Profile-backed register of hot code paths: a guard benchmark and noise band per path, markers in the code, speedups from the register |
| `repo-skills` | Copies personal skills into public `ai-dynamo` repos and reports drift both ways; skips `ryanolson` and `NVIDIA-dev` repos |
| `k8s-clusters` | Points to the Linear cluster runbook; cluster profiles in an uncommitted `~/.config/k8s-clusters/profiles.toml`; `k8s-check`, a read-only access check as the agents' bot that prints JSON |
| `k8s-vcluster` | Works inside the owner's standing vClusters as the agents' bot: reads the vCluster's kubeconfig Secret, port-forwards to its API, and applies CRDs and operators there without touching the host |
| `sgc-thread` | Starts a Stargate Command thread: work from a Linear issue if one exists, report on it, ask for decisions, and end each turn with the next step |

Sources: [`ai-dynamo/rhino`](https://github.com/ai-dynamo/rhino),
[`ishandhanani/dotfiles`](https://github.com/ishandhanani/dotfiles), plus practice distilled from
`ryanolson/kvbm`, `ai-dynamo/velo`, and `ryanolson/roundhouse`. Each `SKILL.md` names its upstream.

### Agent plugins

`agent_plugins` in `.chezmoidata/team.yaml` lists plugin marketplaces on GitHub. On each `chezmoi apply`, `run_after_agent-plugins` uses the `claude` and `codex` CLIs to add each marketplace, install its plugins, and update them. It does this when the list changed or at most once per 7 days. The CLIs own `~/.claude/settings.json` and `~/.codex/config.toml`, so chezmoi does not manage those files.

- A tool that is not on `PATH` is skipped.
- A private marketplace repository needs a git credential for github.com: run `gh auth login` and `gh auth setup-git`. Without one, the clone fails and does not wait at a prompt.
- A failure only warns, and the next apply tries again.
- To opt out on a machine, set `agent_plugins: []` in `~/.config/chezmoi/chezmoi.yaml`.

```bash
timeout 300 python3 test/agent-plugins.py
```

### Agent MCP servers: Linear

`agent_mcp_servers` in `.chezmoidata/team.yaml` lists MCP servers that `run_after_agent-mcp` registers with `claude` (user scope) and `codex`. Today it holds one: Linear. A tool that is not on `PATH` is skipped, and a server that the tool already lists is left alone. The script runs again only when the list changes. A failure only warns, and the next apply tries again. To opt out on a machine, set `agent_mcp_servers: []` in `~/.config/chezmoi/chezmoi.yaml`.

`linear-mcp` is the command that both tools run. It reads the API key from `op://Fleet/Linear Stargate Command/credential` with `fleet secret get`, and with `op read` when the machine is not enrolled or the broker fails. Then it runs `npx mcp-remote` (version pinned in the script) against `https://mcp.linear.app/mcp`. The key reaches only that process, in the `LINEAR_AUTH` variable. It is not in a config file or on a command line, and the agent does not need to start through `openv` or `fleet claude`. It needs `node` on the machine.

To rotate the key, change the 1Password item, run `fleet secret flush --all`, and restart the agent session.

```bash
timeout 300 python3 test/test-linear-mcp.py
timeout 300 python3 test/agent-mcp.py
```

chezmoi sets one key in `~/.claude/settings.json`: an empty `attribution`, so Claude Code adds no `Co-Authored-By` trailer or PR attribution line. Claude Code owns the rest of that file.

The global instructions point both agents to [workflow procedures](dot_agents/WORKFLOWS.md) and the [environment guide](dot_agents/ENVIRONMENT.md). Agents read the sections their task needs. Shared changes must work in both agents. See [the evaluation protocol](agent-docs/environment-evaluation.md) for behavioral checks.

Verify a machine after the intended scoped apply:

```bash
ls -la ~/.claude/skills ~/.codex/skills   # symlinks into ~/.agents/skills
chezmoi status ~/.agents/AGENTS.md ~/.agents/WORKFLOWS.md ~/.agents/ENVIRONMENT.md ~/.agents/skills
# Start fresh sessions in both agents and follow the evaluation protocol.
```

### Development Environment
- **Version Control**: Git with team-standard configuration
- **File Management**: yazi (terminal file manager), broot (tree view)
- **Task Runner**: just (modern make alternative)

## 🏗️ Architecture

### Layered Configuration System

1. **Team Core** (this repo) - Shared tools, configs, and standards
2. **User Overrides** (local config) - Personal preferences and secrets  
3. **Machine-Specific** (templates) - OS/hardware specific settings

### Tool Stack
- **chezmoi** - Dotfiles and configuration management
- **rustup** - Rust toolchain management
- **uv** - Python package and project management
- **Homebrew** (macOS) / **apt** (Linux) - System package management
- **Fish + Starship** - Modern shell experience

## 📋 Requirements

- **macOS**: 10.15+ with Xcode command line tools
- **Linux (sudo)**: Ubuntu 20.04+ or equivalent with apt
- **Linux (no sudo / SLURM login node)**: just `git` + `curl` on PATH; everything else lands in `$HOME` (`--no-sudo`)

## 🔧 Customization

### Personal Configuration

Create `~/.config/chezmoi/chezmoi.yaml`:

```yaml
data:
  # Personal information
  name: "Your Name"
  email: "your.email@company.com"
  github_user: "yourusername"
  
  # Custom aliases (in addition to team aliases)
  custom_aliases:
    k: "kubectl"
    d: "docker"
    
  # Work directories for quick navigation
  work_dirs:
    - name: "work"
      path: "~/work"
    - name: "projects"  
      path: "~/projects"
```

### Secrets Management (1Password)

API keys and tokens are managed via 1Password CLI (`op`) with on-demand injection. Secrets stay in 1Password and are only resolved into the subprocess that needs them.

**Setup:**

1. Install and sign in to 1Password CLI:
   ```bash
   op account add    # first time
   op signin         # subsequent times
   ```

2. Ensure these items exist in your 1Password vault (`Development` by default; the
   `credentials_profile` in your local chezmoi config selects it):
   - `Anthropic API` (credential field = API key)
   - `HuggingFace` (credential field = HF token)

   There is deliberately no GitHub item — see [GitHub auth policy](#github-auth-policy).

3. Enable in your local chezmoi config (`~/.config/chezmoi/chezmoi.yaml`):
   ```yaml
   data:
     name: "Your Name"
     email: "your.email@company.com"
     onepassword:
       enabled: true
       ssh_agent: true
       signing_public_key: "ssh-ed25519 AAAA..."
   ```
   Get the signing public key from 1Password once:
   ```bash
   op item get "Git Signing Key" --vault Development --fields "public key"
   ```

4. Apply and restart your shell:
   ```bash
   chezmoi apply
   exec fish
   ```

**How it works:**
- Chezmoi writes `~/.config/dynamo/dev.env.op` with 1Password secret references only
- Every machine gets `~/.config/dynamo/dev.env.fleet`, with one `VAR=op://Fleet/...` line for each entry in `fleet_secrets` (`.chezmoidata/team.yaml`).
- `openv <cmd...>` asks `fleet secret get` for each reference on an enrolled machine. `fleet` asks the local `pylon` cache, then the fleet broker. If any value fails, or the machine is not enrolled, `openv` runs `op run --env-file ~/.config/dynamo/dev.env.fleet` instead. A command never gets values from both.
- `fleet secret flush` empties the `pylon` cache, for example after a rotation in 1Password. On the admin laptop, `fleet secret flush --all` empties it on every enrolled machine through actl (`fleet task secrets-flush --all`; see Fleet tasks through actl).
- `openv-file <env-file> <cmd...>` does the same for an alternate env-reference file
- `openrouter-key` prints the OpenRouter key from `op://Fleet/OpenRouter-WCIE-Limited/credential`: `fleet secret get` first, then `op read` when the machine is not enrolled or the broker fails. `openrouter-key CMD [ARGS...]` runs `CMD` with only `OPENROUTER_API_KEY` added. Unlike `openv`, no other fleet secret reaches the command.
  - OpenCode and Pi serve the OpenRouter models. They replace the WCIE Codex profile, which is gone. The models are `moonshotai/kimi-k3.1-pro`, `deepseek/deepseek-v4.1-flash-1017` and `z-ai/glm-5.3`. Each has a 1,048,576-token context window and `reasoning.effort` levels from OpenRouter's model list: Kimi K3.1 Pro `none`, `low`, `high`, `max` (default `max`); DeepSeek V4.1 Flash `none`, `low`, `high`, `max` (default `high`); GLM 5.3 `low`, `high`, `max` (default `max`; its reasoning cannot be turned off). OpenRouter has no `medium` or `xhigh` for them. Requests are pinned to the `nvidia` provider with no fallbacks, because the key is a BYOK key for that endpoint.
  - OpenCode reads `~/.config/opencode/opencode.jsonc` (`dot_config/opencode/`). It enables only the `openrouter` provider and lists only the three models, with the efforts as variants. It takes the key from `OPENROUTER_API_KEY`. Run it as `openrouter-key opencode`.
  - Pi reads `~/.pi/agent/models.json` (`dot_pi/agent/models.json.tmpl`). It adds the provider `wcie` with the same models. Its `apiKey` is `!<home>/.local/bin/openrouter-key`, which Pi runs on each request, so no environment setup is needed and Pi finds the key through the absolute path. Pi's `/thinking` levels map to the OpenRouter efforts; `minimal`, `medium` and `xhigh` are off. Pi writes `settings.json` itself, so chezmoi does not manage it.
  - bb shows OpenCode as "OpenCode" (provider `acp-opencode`) and Pi as `pi`. The OpenCode entry is bb server state, not a file in this repository. It replaces the OpenCode that bb finds on its own, so every host runs it through `openrouter-key`. The launch command must end in `acp`: bb starts a thread in `accept-edits` mode only then. To add the entry, run this command once in bash. It keeps the other custom agents:

    ```bash
    bb plugin config provider-acp --json | python3 -c '
    import json, subprocess, sys
    current = json.load(sys.stdin)["values"]["customAgents"]
    agents = [a for a in json.loads(current or "[]") if a["id"] != "opencode"]
    script = """p=$("${SHELL:-/bin/sh}" -lc env 2>/dev/null | sed -n '"'"'s/^PATH=//p'"'"' | head -n 1); export PATH="${p:+$p:}$PATH"; exec openrouter-key opencode "$@\""""
    agents.append({"id": "opencode", "displayName": "OpenCode", "command": "sh", "args": ["-c", script, "sh", "acp"], "dialect": "opencode", "supportsManualCompaction": True})
    subprocess.run(["bb", "plugin", "config", "provider-acp", "set", "customAgents", json.dumps(agents)], check=True)
    '
    ```

    The `sh -c` wrapper takes `PATH` from the login shell, because the `PATH` of the bb host daemon does not have `~/.local/bin`. `bb provider models acp-opencode --selected-model openrouter/<model> --json` shows the efforts of one model. bb caches the model list, so a host may show old OpenCode models until the catalog refreshes.
- No service-account token is stored in `chezmoi` config or auto-exported into every shell

**SSH Agent (1Password):**
- When `onepassword.ssh_agent` is `true`, SSH config points to the 1Password SSH agent
- Git is configured for SSH commit signing using your stored public key plus the 1Password SSH agent on macOS
- GitHub HTTPS URLs are rewritten to SSH automatically, so no HTTPS credential is ever requested
- Use `gh auth login -p ssh` to authenticate the GitHub CLI

### Fleet certificates

`fleet` gives each machine its own short-lived identity from a [step-ca](https://smallstep.com/docs/step-ca) certificate authority. A machine with an identity can SSH to other enrolled machines without a password and without a 1Password approval. The design is in `agent-docs/fleet-identity.md`. The CA address, the root fingerprint, and the 1Password item are deployment values. They are not in this repository.

Each machine makes its own private keys, and the keys do not leave the machine. A person approves the first certificate with a one-time token from a laptop that has 1Password.

On macOS, `chezmoi apply` installs `step` with Homebrew. A laptop that shares your 1Password needs one command:

```bash
fleet login
```

`fleet login` reads the deployment values from the 1Password item `op://Personal/Fleet config` (fields `ca_url`, `fingerprint`, `broker_url`, `enroll_item`, `admin_item`). Set `FLEET_CONFIG_ITEM` to use another item. Then it enrolls the laptop as an admin with the hostname as its name, and it schedules renewal. Pass a name to override the hostname. Without 1Password, record the values with `fleet init --ca-url ... --fingerprint ... --enroll-item ... --admin-item ... --broker-url ...`.

To enroll a new machine, print a join command on the laptop:

```bash
fleet invite NAME [--san NAME]... [--dotfiles] [--no-trust]
```

Run the printed command on the new machine within 15 minutes. It works in bash, zsh, and fish. It downloads `join.sh` and `fleet` from GitHub at the commit that the laptop has checked out, so push that commit first. The token in the command works only once.

- Without options, `join.sh` installs `fleet` if it is missing, enrolls, and runs `fleet timer install`.
- `--dotfiles` first runs `bootstrap.sh`, which installs these dotfiles at the same commit (`DOTFILES_REF`). It stops when the machine has local changes or newer commits in its dotfiles source.

The token is on the command line of the new machine for the duration of `join.sh`. To keep it off the command line, use `fleet enroll-remote HOST NAME` for a machine that you can reach with SSH. That command sends the token on stdin. If the laptop cannot reach the machine, run `fleet token NAME` on the laptop. Then run `fleet enroll NAME --ca-url https://CA --fingerprint ROOT_SHA256` on the machine and paste the token. After `enroll-remote` or a manual `enroll`, run `fleet timer install` on the machine.

To put a machine that you reach with SSH into the fleet in one command, use `fleet onboard` on the laptop:

```bash
fleet onboard [USER@]HOST NAME [--jump ALIAS] [--fleet-config PATH] [--no-alias] [--no-bb] [--host-key SHA256:FINGERPRINT]
              [--account USER [--sudo]] [--bb-door HOST:PORT --bb-peer NAME]
```

It runs these steps. Each step checks first, so a failed run is repaired by running the same command again.

1. The host key, with `--jump` as an SSH jump host. When ssh does not know the key, `fleet onboard` shows its fingerprint and asks. Compare it with the console of the provider, or with `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` on the machine. Without a terminal, pass the fingerprint with `--host-key`. A changed key always stops it. Nothing goes to the machine before this step passes. `fleet host-key [USER@]HOST [--jump ALIAS]` prints `known`, or the fingerprint of an unknown key.
   - With `--account USER`, the login `[USER@]HOST` only creates the Linux account `USER` with sudo, and every later step uses that account. The account has no password and accepts fleet SSH certificates only. Its home is next to the home of the admin, because `/home` can be a network mount. `--sudo` adds sudo without a password and the `docker` group, which both give root to every program of that account. An account that exists without a fleet login is left alone, because it can belong to someone else. When ssh or sudo needs a password, it asks in the terminal.
2. Unless the machine is already enrolled, it sends the `fleet invite NAME --dotfiles` command to the machine on standard input. That installs the dotfiles, installs `fleet`, enrolls, and installs the renew timer. `bootstrap.sh` has no terminal there, so `fleet onboard` sends your name and email from chezmoi (or `DOTFILES_NAME` and `DOTFILES_EMAIL`).
3. `fleet agent install` on the machine.
4. The short SSH name. It updates the fleet-config checkout (`--fleet-config`, or `FLEET_CONFIG_REPO`, default `~/repos/fleet-config`; it clones `fleet-config` from the same GitHub account as the dotfiles when the folder is missing), adds `NAME` to `broker/ssh-hosts.json` with the host name and user that `ssh -G` reports, commits that file, and pushes. Then deploy the broker: copy `broker/` to the CA host and run `sudo broker/install.sh`. The broker reads the file only when it starts, and it refuses to start when a `jump` names an alias that is not listed earlier, so `fleet onboard` checks that. Other machines get the name on their next renew. `--no-alias` skips this step. `NAME` must then be lowercase letters, digits, and hyphens, and `--jump` must be a short SSH name. The entry holds the address that `ssh -G` reports, so an EC2 public DNS name changes when the instance stops and starts.
5. The bb machine. `fleet onboard` reads the address from the enrollment command that `bb machine create --provider manual` prints, and checks that the machine reaches it before it sends the command. When the address is `http://127.0.0.1:38900`, it first copies the laptop's own `bb` fleet tunnel to the machine. With `--bb-door HOST:PORT --bb-peer NAME`, the machine reaches bb through a fleet tunnel on `127.0.0.1:38900` to that [fleet door](#fleet-door), and it keeps that address. Use this for a machine on the network of the bb server but not in the tailnet. Any user of the machine can connect to the tunnel, so turn on **Require sign-in** in bb. The command that `bb machine reconnect` prints has the other address, so bb refuses it on such a machine. The command goes to the machine on standard input and is never shown. The bb machine takes the name `NAME`. If anything fails after bb made the host, `fleet onboard` removes that pending host. It reports `bb machine provider-cli status`, and it installs no agent CLI. It does nothing when a bb machine named `NAME` exists. `--no-bb` skips this step. Without `--no-bb`, `fleet onboard` stops before step 1 when bb does not answer on the laptop.
6. `fleet status` on the machine must show `NAME`.

The enrollment token and the invite command go to the machine on standard input. `fleet onboard` does not join Tailscale.

For a machine that you rent, share, or keep for a few days, use `fleet bootstrap`. It installs the dotfiles and the tools, and nothing that works elsewhere: no certificate, no secrets, no bb.

```bash
fleet bootstrap [USER@]HOST [--jump ALIAS] [--host-key SHA256:FINGERPRINT] [--account USER [--sudo]]
```

Two variables let another program run these commands. The Fleet app uses them.

| Variable | Use |
|---|---|
| `FLEET_ASKPASS` | A program that ssh and `fleet` run to ask for a password. It gets the question as its argument and prints the answer. A failure stops the run. |
| `FLEET_PROGRESS` | A file that gets the `== step` headings, the open tasks (`next: `), and the reason of a failure (`fleet: `). The machine can print the same words on the terminal, but not to this file. |

The `OnboardAccount` tests run the account step as root in a container. They need Linux and docker:

```bash
printf 'FROM ubuntu:26.04\nRUN apt-get update && apt-get install -y openssh-server sudo\n' |
  docker build -t fleet-account-test:26.04 -
FLEET_ACCOUNT_IMAGE=fleet-account-test:26.04 timeout 120 python3 test/test-fleet.py OnboardAccount
```


`fleet login` mints its own token through 1Password with the admin provisioner, and it does not add login trust. A laptop that sleeps longer than 24 hours has an expired certificate. Run `fleet login` again.

`fleet list` shows each active machine: its expiry, its last issue or renewal, its public address as the CA saw it, its Tailscale address, and its serial. `fleet list -a` adds machines whose latest certificate is expired or revoked. The broker drops such a machine from its inventory 7 days after the expiry or revocation. Add `--json` for scripts, for example `fleet list --json | jq -r '.machines[].name'`. The Tailscale address is empty for a machine that is offline on the tailnet, or whose name, or a name in its certificate, does not match a tailnet device. The command asks the fleet broker, an mTLS service on the CA host. The broker accepts only certificates from the fleet CA that are not on the CA's revocation list. It lists machines only for a certificate from the admin provisioner, that is, a laptop after `fleet login`.

The timer is a launchd agent on macOS, a systemd user timer on Linux, or a crontab entry when systemd is not available. In a container without a scheduler, run `fleet renew --loop` under the container supervisor. When `pylon` has the `renew` command, `fleet renew` runs `pylon renew` for both certificates and uses `step` only to write the SSH configuration. On Linux, `fleet` installs a pinned `step` release into `~/.local/bin` if `step` is missing. On a no-sudo host, where `~/.local/<arch>` exists, it uses `~/.local/<arch>/bin`. The shell profiles turn on the no-sudo layout when `~/.local/<arch>` exists, so `fleet` does not make that folder. It checks the download against a SHA-256 value in the script.

| Item | Lifetime | Location |
|---|---|---|
| Client certificate and key | 24 hours, renewed over mTLS | `~/.local/state/fleet/node.crt`, `node.key` |
| SSH key and user certificate | 16 hours | `~/.local/state/fleet/id_fleet`, `id_fleet-cert.pub` |
| SSH client settings and host CA | Rewritten at enrollment | `~/.ssh/fleet/config`, `~/.ssh/fleet/known_hosts` |
| Login trust | Until `fleet untrust` | A `# BEGIN fleet` block in `~/.ssh/authorized_keys` |

The state folder is `~/.local/state/fleet` (under `XDG_STATE_HOME`). Set `FLEET_STATE_DIR` to an absolute path to move it, for example to node-local disk on a Slurm cluster where the home folder is shared (agentic-control task 032, part 2). The path can hold only letters, digits, and `/._-`. When it is set, `fleet timer install`, `fleet agent install`, `fleet tunnel add`, and `fleet worker install` write it into the service files and the worker's executor environment, so the services use the same folder. `fleet doctor` prints the state folder and its file system type, and warns, without failing, when it is on a network file system such as NFS, Lustre, GPFS, SMB, or BeeGFS. On Linux it reads the type with `findmnt`, else `stat -f`; on macOS it reads `df` and `mount`.

Chezmoi includes `~/.ssh/fleet/config` first in `~/.ssh/config`. The fleet file sets an agent only for `github.com`, so the agent settings after it still apply to other hosts. The next block in `~/.ssh/config` stops agent forwarding to every machine except the ones in `AGENT_HOSTS` in `private_dot_ssh/modify_private_config.tmpl`. For one login to another machine, use `ssh -A HOST`. By default, enrollment adds a `cert-authority` line to `~/.ssh/authorized_keys` for the principal `ryan`. Use `--principal NAME` to accept a different principal. Use `--no-trust` on a machine that must not accept fleet logins, for example the CA host. Other lines in `authorized_keys` do not change.

No `sshd` presents a fleet host certificate yet, so the fleet file trusts fleet hosts on first use. For the broker's aliases, tailnet addresses (`100.64.0.0/10`), and `*.ts.net` names, it sets `StrictHostKeyChecking accept-new`: ssh records a new host key without asking and still refuses a changed one. Other hosts, such as GitHub, keep the normal prompt. When `tailscale status` reports a MagicDNS suffix, the file also makes ssh expand a bare name such as `mac-mini-m6` to its `ts.net` name, so bare tailnet names get the same rule. Names that do not resolve in the tailnet fall back to normal lookup.

`fleet status` shows the name, the serial number, and the expiry times. Serials are base62 (`0-9A-Za-z`). `fleet list --json` also gives `serial_decimal`, which is the form that `step` uses. `fleet revoke SERIAL` on a laptop takes the base62 serial and revokes that one certificate.

CAUTION: Revocation does not end access immediately. The broker refuses a revoked certificate within about a minute. The machine keeps its SSH certificates until they expire, up to 24 hours.

`fleet revoke` stops one certificate, and a machine has several: each renewal leaves the old one valid until it expires. To cut off a lost or stolen machine, run this on a laptop:

```bash
fleet kill NAME
```

It revokes every live certificate of the machine, also one that the machine renews at that moment. Then it removes the machine from bb and waits until bb no longer lists it. It ends with the list of logins that only you can end, such as GitHub, Claude, and Tailscale. It exits with an error when a part did not finish. Run it again until it succeeds.

`fleet agent` gives an enrolled machine an ssh-agent whose private keys stay in the CA's KMS. It connects a local socket to the broker's agent service over mTLS with the machine certificate. It runs `pylon` when `pylon` is on `PATH` or in `~/.local/bin` (`~/.local/<arch>/bin` on a no-sudo host), and `socat` otherwise. `fleet install-pylon` downloads the pinned `pylon` build for the machine from the broker (`/v1/artifacts/pylon/VERSION/TARGET`), checks its SHA-256 against the value in the script, installs it, and restarts the agent. It downloads nothing when the installed binary already matches, but it still restarts the agent, because an earlier install can have replaced the file without a restart. It fails when the restart fails or takes more than 120 seconds (`FLEET_RESTART_WAIT`), for example when `fleet agent install` has not run. To release a new `pylon`, build it on each target, run `artifacts/publish` in fleet-config, and update `PYLON_VERSION` and the `PYLON_SHA256_*` values in `fleet`. `pylon` keeps a warm connection and caches the key list. `socat` opens a new connection for each agent client. `fleet agent install` runs it as a launchd agent or a systemd user service. The socket is `$XDG_RUNTIME_DIR/fleet-agent.sock` on Linux and `~/.ssh/fleet/agent.sock` otherwise. Use it with `SSH_AUTH_SOCK`:

```bash
fleet agent install
SSH_AUTH_SOCK=~/.ssh/fleet/agent.sock ssh-add -L
```

The agent lists the keys that the broker policy allows for this machine, and it only signs. `fleet agent install` also connects Git and GitHub to it, without a 1Password approval:

- `~/.ssh/fleet/gitconfig` sets the signing key to the agent's `fleet agent-signing` key and `gpg.ssh.program` to `fleet-ssh-keygen`. That wrapper signs through the fleet agent, whatever `SSH_AUTH_SOCK` the shell has. `~/.gitconfig` includes the file last, so it overrides the 1Password signing settings. Git skips the include when the file is missing.
- `~/.ssh/fleet/allowed_signers` holds the lines of `~/.ssh/allowed_signers` and the agent key, so `git log --show-signature` verifies both.
- `~/.ssh/fleet/config` gets a `Host github.com` block with `IdentityAgent` set to the fleet agent. Other hosts keep their agent.

`fleet agent remove` deletes these files, and Git and SSH return to the previous settings. `git-signing-status` reports whether the fleet agent holds the signing key. Each signature is a request to the CA host. From a laptop in the measured test, a signature took about 0.15 seconds through `pylon` and about 0.5 seconds through `socat`. If the CA host is down, signing with these keys stops; fleet certificates still work for SSH between fleet machines.

When the 1Password agent is active, OpenSSH offers the agent keys before the fleet certificate. A server that accepts one of those keys can still cause a 1Password approval.

Verification:

```bash
timeout 300 python3 test/test-fleet.py
timeout 300 python3 test/test-join.py
```

The tests do not pass the parent environment to `fleet`. They pass only `PATH`, `LANG`, `LC_*`, `TMPDIR`, `USER`, and `LOGNAME`, and set their own `HOME`, `XDG_RUNTIME_DIR`, and `FLEET_RUNTIME_BASE` (the folder that replaces `/run/user` when `XDG_RUNTIME_DIR` is unset). An inherited `FLEET_AGENT_SOCK`, `FLEET_SECRETS_SOCK`, or `SSH_AUTH_SOCK` would point a test at the live sockets, and some tests remove their socket.

### Remove a machine from the fleet

`fleet uninstall` (or `fleet remove`) revokes the machine's certificate, stops the renew timer, the agent, the actl worker, and every tunnel, removes the CA line from `~/.ssh/authorized_keys`, and deletes `~/.ssh/fleet`, the fleet state, and the fleet settings. It asks first; pass `--yes` when there is no terminal. `--keep-cert` skips the revocation. It does not remove `pylon`, `actl`, or a bb host daemon.

### Fleet SSH names

`fleet renew` also writes short SSH names from the broker into `~/.ssh/fleet/config`, for example `ssh bb`. The broker holds the list, so host names stay out of this repository. If the broker does not answer, `fleet` keeps the last list.

### Fleet secrets

The broker serves named secrets to fleet machines. A policy on the CA host decides which machine names can read each secret. Values are not printed by `fleet secret env`, `fleet claude`, or `fleet codex`.

```bash
fleet secret get NAME                          # print the value
fleet secret env VAR=NAME... -- CMD...         # run CMD with the values in its environment
fleet claude [ARGS...]                         # run claude with CLAUDE_CODE_OAUTH_TOKEN from the secret claude-oauth-token
fleet codex [ARGS...]                          # run codex with CODEX_ACCESS_TOKEN from the secret codex-access-token
```

The broker URL defaults to port 8443 on the CA host. `fleet init --broker-url` overrides it.

### Fleet tasks through actl

Fleet maintenance runs as [actl](https://github.com/ryanolson/agentic-control) tasks (agentic-control task 029). One controller runs on brev-x86-cpu. Each fleet machine runs one worker as the user. The broker serves the NATS addresses (`servers`), `tls_first`, the deployment CA, and the list of enrolled workers at `GET /v1/actl`, so the controller's name stays out of this repository. The commands need `python3`.

`actl` and `actl-supervisor` are pinned in `fleet` as one pair (`ACTL_VERSION`, `ACTL_SHA256_*`, `ACTL_SUPERVISOR_SHA256_*`), and the broker serves them at `/v1/artifacts/actl/VERSION/TARGET` and `/v1/artifacts/actl-supervisor/VERSION/TARGET`. `fleet-config/artifacts/release actl` adds the pins. Until the first release, the commands below that need actl stop with `actl is not pinned`. For the laptop commands, `FLEET_ACTL=/path/to/actl` uses a local build instead.

On a worker machine:

```bash
fleet worker install [--timeout S] [--server URL|default]   # prints ID=OS:PUBLIC_KEY
fleet worker status
fleet worker refresh                                         # the service runs this before each start
```

`fleet worker install` installs the pinned pair into `~/.local/bin` (`~/.local/<arch>/bin` on a no-sudo host) after it checks both checksums. It creates the worker seed once with `actl keygen`, and refuses an existing seed that is not a regular file with mode 600, one link, and the user as owner, in a mode-700 folder. Only the public key leaves the machine. It writes the configuration from `/v1/actl` and starts the service:

| Path | Content |
| --- | --- |
| `~/.config/fleet/actl/worker.toml`, `ca.pem` | The `[connection]` section has every URL of `servers` from `/v1/actl`, in order, and `ca.pem` is the deployment CA, which checks the NATS server. With actl 0.3.0 or later it also has `client_certificate` and `client_key`, this machine's fleet certificate `~/.local/state/fleet/node.crt` and `node.key`, and `tls_first` from `/v1/actl` (agentic-control task 030). An older actl refuses these settings, so fleet writes them only when the actl that reads the file reports 0.3.0 or later. Principal `worker.ID`, where ID is the fleet name (`fleet status`), not an SSH alias. Capabilities `host-ID` and `os-linux` or `os-macos`. Repository `dotfiles` is this repository over HTTPS. Executors `fleet-apply`, `pylon-install`, `secrets-flush`, and `fleet-probe`: each runs `/usr/bin/env`, which removes the worker's Git variables and sets `HOME`, `USER`, `LOGNAME`, `LANG`, `XDG_CONFIG_HOME`, `XDG_STATE_HOME`, `FLEET_STATE_DIR` (only when set at install), `XDG_RUNTIME_DIR` (Linux: the folder of the shell that ran install, else `/run/user/UID`), and a fixed `PATH`, then `/bin/bash dot_local/bin/executable_fleet` from the task's checkout. `systemctl --user` reaches the user manager through `XDG_RUNTIME_DIR`, so no D-Bus address is set. |
| `~/.local/state/fleet/actl/worker.seed`, `worker.pub` | The seed and its public key. |
| `~/.local/state/fleet/actl-worker` | The worker root, with the drain files. |
| `fleet-worker.service` (Linux) | systemd user service with linger, `Restart=always`, `RestartSec=30`, `TimeoutStopSec=90`. `ExecStartPre=-fleet worker refresh`; the `-` lets the worker start when the refresh fails. |
| `dev.fleet.worker` (macOS) | launchd agent in the GUI domain, `ExitTimeOut` 60, log `~/Library/Logs/fleet-worker.log`. `KeepAlive` restarts it only after a failure, because launchd would start it again at once after a drain and replace its acknowledgement. Its program is `fleet worker run`: it runs the refresh, then `exec`s `actl worker`, so the worker keeps the process ID that launchd and the drain check see. |

Before each start, the service runs `fleet worker refresh`. It reads `/v1/actl` again and rewrites the `[connection]` section of `worker.toml` and `ca.pem`; the rest of `worker.toml` stays as install wrote it. So a changed NATS address reaches every worker on its next restart (a reboot, `systemctl --user restart fleet-worker`, or a crash), without SSH to each machine. The new files are checked first: the data from the broker, then the whole new `worker.toml` with the installed `actl doctor --offline`. When the broker cannot be reached, returns invalid data, or actl refuses the new file, both files stay as they were, the refresh exits with an error that says so, and the worker starts with them. Each file is replaced atomically and keeps its mode. A refresh does not change the actl binary or the service; that is `fleet worker install`.

`--server tls://HOST:PORT` writes that NATS URL instead of the URLs from `/v1/actl`, for a machine that reaches NATS through a fleet tunnel. gb300 uses `--server tls://127.0.0.1:38910`, the client end of its `bb-nats` tunnel through spark-p. The fleet NATS certificate names `127.0.0.1`, so TLS checks pass. Install saves the URL as `actl_server` in `~/.config/fleet/config` and uses it for later installs and for each refresh, so an actl update or a restart keeps the tunnel. `--server default` removes it and returns to the broker's URLs. Task 030 removes this option with the gb300 tunnel.

With nothing changed, install changes nothing, but it starts a stopped service. To change a running worker, install drains it first. It creates `<root>/drain` and waits up to `--timeout` seconds (default 600) for `<root>/drained` from the service's main process, which the worker writes when no attempt runs. Then it stops the service, replaces the files, removes both drain files, and starts the service. If the worker exits without the acknowledgement, or the service fails, install stops, keeps the drain file, and prints the worker log: inspect the worker as the actl operations guide requires. If the time runs out, install removes the drain file, so the worker keeps working. While `<root>/unsafe-exit` exists, install refuses to run.

Each executor runs the `fleet` script of the task's commit, so it uses that commit's pins:

- `fleet-apply` (`fleet executor apply`) installs `fleet` and `fleet-ssh-keygen` from the checkout into `~/.local/bin`, mode 755. A file that is already the same is not written. Each file is staged as `~/.local/bin/.fleet-apply.XXXXXX` and checked with `bash -n` first, so a missing file or a script that does not parse changes nothing and fails the task. An apply that was killed can leave these staged files; the next apply removes them while it holds the fence lock. Neither file is a template, so the copy is what `chezmoi apply` would write, and a machine that joined with `join.sh` needs no chezmoi.
- `pylon-install` (`fleet executor pylon-install`) runs `install-pylon` and then checks the running agent. Within 30 seconds (`FLEET_PYLON_WAIT`), `GET /v1/status` on the secrets socket must report the pinned `PYLON_VERSION`. A status without a version fails. Then a secret reference must arrive, not empty, through the same secrets socket that `openv` uses, with no fallback to the broker. The reference is `op://Fleet/HuggingFace/credential`, or `FLEET_SELFTEST_REF` when it is set. Only the length of the value is checked; the value is not printed or saved. Last, the agent must list keys, within its own `FLEET_PYLON_WAIT` after the secret arrives. Every wait has a limit: the fence lock 600 seconds (`FLEET_FENCE_WAIT`), the download 300, the agent restart 120 (`FLEET_RESTART_WAIT`), the secret 30, and each `ssh-add -L` the time left of the key check's `FLEET_PYLON_WAIT`. The restart and `ssh-add` run with `timeout`, or `perl` where there is no `timeout`, so a hung command fails the executor and no process outlives it. Each wait setting must be a whole number of seconds more than 0. An executor that the actl worker runs gets a scrubbed environment, so it uses the default limits. The settings take effect when you run `fleet install-pylon` or `fleet executor` from a shell.
- `secrets-flush` runs `fleet secret flush`.
- `fleet-probe` prints the machine name and the task ID.

`fleet-apply` and `pylon-install` keep a freshness fence in `~/.local/state/fleet/applied`, one line for each executor: `EXECUTOR COMMIT COMMITTER_TIME`. The line is written atomically after the executor succeeds. A commit with an older committer time than the recorded one is refused, and nothing changes. The same commit again does not install or restart pylon again, but it still checks the running agent as above and fails when that check fails. For `fleet-apply` it compares the files again and puts back a file that was changed or removed by hand since, without a new record. This includes a newer `fleet` that `chezmoi apply` installed outside the executor: the record is the source of truth for the files the executor manages, so to move forward, run `fleet-apply` at the newer commit. actl delivers a task at least once, and an abandoned task can be admitted late, after a newer one ran, so a repeated or late task is harmless. The checkout is one commit deep, so the fence reads only that commit. Each executor has its own line, because they change different files: a `fleet-apply` of a newer commit must not refuse a release's `pylon-install` of its pin commit.

To roll back, commit a revert of the bad change (a newer commit), push it, and run the task at that commit: `fleet task fleet-apply --all --commit SHA`, or `pylon-install` for a pylon pin. The fence lets it through because its committer time is newer. Do not edit `~/.local/state/fleet/applied` by hand to roll back: a lower record lets every older task that is still queued apply again, and a late one can put the bad version back.

On the admin laptop:

```bash
fleet actl client-init        # once, before the deployment: prints the client.cli public key
fleet actl client-config      # after /v1/actl is published, and after it changes: writes client.toml and ca.pem
fleet worker enroll HOST [--controller fleet-command] [--provisioner '~/repos/agentic-control-fleet'] [--fleet-config ~/repos/fleet-config] [--timeout 120]
fleet task NAME --host ID... | --all [--commit SHA] [--timeout 600]
fleet task --resume RUN [--timeout 600]
fleet secret flush --all [--commit SHA] [--timeout 600]   # fleet task secrets-flush --all
```

`fleet actl client-config` writes `client.toml` (principal `client.cli`, seed `~/.local/state/fleet/actl/client.seed`) with the same `[connection]` settings as a worker, for the actl that the laptop commands use. It writes the file again on each run, so run it after `/v1/actl` changes, for example to move to a new address. Each file is replaced atomically and keeps its mode. When this machine also runs a worker and the deployment CA changed, it stops and asks for `fleet worker install` first. Other laptop commands write `client.toml` only when it is missing.

`fleet worker enroll HOST` runs `fleet worker install` on HOST over SSH and reads its `ID=OS:KEY` line. Next, it runs `sudo -n PROVISIONER/scripts/provision.py --config /etc/actl-fleet/deployment.json --environment prod --add-worker ID=OS:KEY` on the controller host. Then it adds `{"id": ID, "os": OS}` to `broker/actl.json` in the fleet-config checkout, once. Last, it waits until `actl workers` lists the worker. The provisioner path is on the controller host. It is a clean checkout of agentic-control at the deployed commit, apart from the working copy there. Quote a path that starts with `~`, or your local shell expands it, and `sudo -n` fails. `FLEET_ACTL_CONTROLLER`, `FLEET_ACTL_PROVISIONER`, and `FLEET_CONFIG_REPO` change the defaults. It does not commit or deploy fleet-config. Commit the roster and deploy the broker yourself, as the fleet-config README describes. Each step is safe to repeat, so after a failure, run the same command again.

`fleet task` sends one task for each machine, `actl submit --requires host-ID`, at an explicit commit of this repository. The default is `main` on GitHub. `--all` uses the workers from `/v1/actl`. An offline machine stays on the list, and its task waits in the queue. The run folder `~/.local/state/fleet/tasks/RUN` gets the run specification first, written atomically. Then each machine's task document is saved (`actl submit --save-task`) before it is sent. The command polls with backoff until each task ends or `--timeout` passes, and prints one line for each machine: `ID STATE DETAIL TASK_ID`. An unfinished machine is listed with the resume command. It exits 0 only when every task completed with exit status 0.

`fleet task --resume RUN` holds a lock on the run folder. For each machine, it keeps a task that `actl status` knows. Otherwise it sends the saved document again (`--task-file`), and the controller deduplicates it. If the controller refuses that document, or no complete document was saved, it sends a new task with a new ID. The old task can still be admitted late. Then the machine runs the task twice. This is allowed, because every fleet executor is idempotent and refuses a stale commit. If the controller cannot be reached, resume creates no new task.

The contract tests run these commands with the real actl and a real NATS broker on Linux. See the comment at the start of `test/test-fleet-actl-contract.py`.

### bb server

`bb-server-service` runs a bb server as a systemd user service on an always-on Linux machine. It needs Node.js 22.19, 24, or 26, which `chezmoi apply` installs through pixi.

```bash
bb-server-service install            # bb-app at the exact version that "latest" names now
bb-server-service install --serve    # also publish it on the tailnet with Tailscale Serve
bb-server-service status
bb-server-service remove             # keeps ~/.bb and the install
```

The script installs `bb-app` under `~/.local/share/bb-server` and writes `bb-server.service`. The server listens on `127.0.0.1:38886`. `--serve` publishes it at `https://<machine>.<tailnet>.ts.net` and sets `BB_APP_URL` to that address. npm 11 refuses `--allow-scripts` for a `--prefix` install, so the script writes the setting to `.npmrc` in the install directory.

The shared bb server is also the Tailscale Service `svc:bb`, at `https://bb.<tailnet>.ts.net`. `bb-server-service` does not set this up: the service is configured with `tailscale serve --service=svc:bb`, and the server's `BB_APP_URL` is that address. On every machine, `chezmoi apply` writes this URL to `~/.config/bb/server-url`. It reads the tailnet suffix from `tailscale status`, so no tailnet name is in this repository. fish (`conf.d/bb-server-url.fish`) and `~/.profile` export the URL as `BB_SERVER_URL`, so the standalone `bb` CLI reaches the shared server from any machine on the tailnet. They keep a value that is already set, because bb sets `BB_SERVER_URL` in the shells of its own threads. Without tailscale, the file is not written and the CLI uses its default, `http://127.0.0.1:38886`. Run `chezmoi apply` again if the tailnet changes.

`bb-backup` keeps daily copies of the shared server's data on another machine with an encrypted disk:

```bash
bb-backup install https://bb.<tailnet>.ts.net   # macOS: each day at 04:23
bb-backup status                                # fails when the newest copy is older than 30 hours
bb-backup check                                 # restores the newest copy to a temporary folder and opens its database
```

Each run restores the new copy before it deletes an old one, and it keeps 14 copies in `~/.local/share/bb-backup`. A copy is not encrypted and holds the credentials of the server. It does not hold thread files or worktrees. The server needs the `serverMove` experiment. When the server requires sign-in, first run `bb access login --code CODE` on the machine that keeps the copies. To restore for real, stop the old server, run `bb server import FILE`, and start the new one. Two running copies of a server would both run its automations.

`~/.config/bb-backup/drive.conf` turns on a second copy, on Google Drive or another rclone remote. Then each run also encrypts the new copy with `age`, uploads it, reads it back, and compares the checksums. The remote keeps the same number of copies.

```
remote=drive:bb-backup
recipients=~/.config/bb-backup/recipients.txt
rclone_config=~/.config/bb-backup/rclone.conf
rclone_password_command=COMMAND THAT PRINTS THE PASSWORD OF THE RCLONE CONFIGURATION
```

Only `remote` and `recipients` are required. Give the remote the Drive scope `drive.file`, so that its token reaches only files that rclone made. Keep the age identity in a password manager, not on the machine that uploads. That machine can delete the uploads but cannot read them. Google ends the sign-in of an external app in "Testing" after seven days, so use an app in Personal mode or a published one.

```bash
bb-backup drive status                          # fails when the newest upload is older than 30 hours
bb-backup drive watch                           # on another Mac: check each day and notify about a problem
COMMAND THAT PRINTS THE IDENTITY | bb-backup drive restore   # download, decrypt, and check the newest upload
```

`drive restore -o FILE` keeps the decrypted copy for `bb server import`.

Verification:

```bash
timeout 300 python3 test/bb-server-url.py
timeout 300 python3 test/test-bb-backup.py
```

### Kubernetes bot for agents (tbot)

Agents reach Kubernetes clusters through their own Teleport bot identity, never through your `tsh` login. `tbot` holds the bot's key and keeps a short-lived kubeconfig fresh. This repository manages two files for it:

- `~/.config/tbot/k8s-agent.yaml`: the tbot config. It joins with `bound_keypair`, renews 1-hour certificates every 20 minutes, and writes a kubeconfig for clusters that match the selector labels. It sets `disable_exec_plugin: false`, because with `true` DGD creates through the Python Kubernetes client fail with 403.
- `~/.config/systemd/user/tbot-k8s-agent.service`: a user unit that runs `tbot start --config ~/.config/tbot/k8s-agent.yaml`. It finds `tbot` in `~/.local/bin` or `/usr/local/bin`, and it does not start until the key exists.

The repository is public, so it holds no internal names. Both files deploy only on a host whose `~/.config/chezmoi/chezmoi.yaml` has a `k8s_tbot` block, and every internal value comes from that block. `chezmoi init` keeps the block:

```yaml
data:
  k8s_tbot:
    name: <directory under ~/.local/share/tbot>
    proxy_server: <teleport proxy host>:443
    token: <bot join token name>
    selector_labels:        # required; an empty selector matches every cluster
      <label>: <value>
```

Prerequisites:

- `tbot` v18.7.6, the same version on every host. Install it from the official Teleport tarball and check its SHA-256. A system install puts it in `/usr/local/bin`; a user install puts it in `~/.local/bin`.
- Lingering, so the unit runs without a login session: `loginctl enable-linger $USER`.
- A key, made once by hand on each host. Run `tbot keypair create --storage=file://$HOME/.local/share/tbot/<name>/storage --proxy-server=<proxy>` with that directory at mode 700, and give only the public key to the bot's owner. Never use `--overwrite` on a working key.

The key directory `~/.local/share/tbot/<name>` is never managed by chezmoi. Never copy it to another host, and never run two `tbot` on one directory: a renewal race can lock the bot's join token. `chezmoi apply` does not enable or start the unit. After the bot is registered:

```bash
systemctl --user daemon-reload
systemctl --user enable --now tbot-k8s-agent.service
export KUBECONFIG="$HOME/.local/share/tbot/<name>/kube/kubeconfig.yaml"
```

Verification:

```bash
timeout 300 python3 test/test-k8s-tbot.py
```

The `k8s-clusters` skill builds on the bot. Its cluster profiles live in an uncommitted `~/.config/k8s-clusters/profiles.toml`, written from the Linear runbook; the schema is `dot_agents/skills/k8s-clusters/references/profiles.md`. Its `k8s-check <cluster>` is read only: it refuses an unknown or `never` cluster, any `KUBECONFIG` but the bot's, and any identity but the bot, then prints what the bot can do on the cluster as JSON. The tests replay made-up `kubectl` output and never contact a cluster:

```bash
timeout 120 python3 test/test-k8s-check.py </dev/null
timeout 60 python3 test/test-k8s-render.py </dev/null
```

On clusters without an enforced fence, the [bot runbook](dot_agents/skills/k8s-clusters/references/bot.md#the-namespace) describes the RBAC path in the pre-made namespace. An approved GPU Job on that path carries a [spend record](dot_agents/skills/k8s-clusters/references/k8s-guard.md#gpu-spend-without-a-lease-fence). The guard checks the record before submission. The sweep checks it on Jobs and Pods, including those submitted through the RBAC path.

`k8s-guard` checks the namespace, resource kind and GPU budget. It records writes in a ledger. It records each leased write as an attempt in `k8s-leases` before sending it and carries ownership checks to the server (create-only POST, JSON Patch tests or delete preconditions). `ns claim` claims the profiles' pre-made namespace. Teardown uses the lease label to select the claim's objects and leaves the namespace in place. Two Kyverno policies fence each claim (`agent-lease-fence` and `agent-lease-fence-canary`, rendered by `k8s-guard fence render`). The gate ConfigMap names the lease under which the namespace admits Pods. Claims stay off until the fence enforces. Claimed teardown completes while `fence probe` shows the fence armed. The rules are in `dot_agents/skills/k8s-clusters/references/k8s-guard.md`. The guard tests use a fake `kubectl`, `bb`, `fleet`, `tbot` and `tsh`. The policies' CLI tests need Kyverno CLI v1.15.2. The kind fixture runs on the dev host:

```bash
timeout 600 python3 test/test-k8s-guard.py </dev/null
timeout 120 python3 test/test-k8s-first-build.py </dev/null
timeout 60 uv run --no-project --with pyyaml python test/test-k8s-smoke.py </dev/null
KYVERNO_CLI=~/.local/bin/kyverno timeout 300 python3 test/test-k8s-fence.py </dev/null
timeout 2400 bash test/kind-fence.sh </dev/null
```

`k8s-sweep` checks the leases against what the clusters run. It is read only: it flags GPUs with no active lease, more GPUs than the lease, a GPU pod that no DGD owns, and a lease whose namespace is gone. It also lists ledger entries that no `down` closed, and writes one table for the steward's digest to `~/.local/state/k8s-sweep/digest.md`. Its one write is `--enforce`, the backstop for when bb is down: after a namespace's expiry it runs `k8s-guard expire`, and after the one-hour grace period `k8s-guard down`, with the UID the ledger recorded. The same `k8s_tbot` block deploys two user units, `k8s-sweep.timer` (hourly) and `k8s-sweep-enforce.timer` (every 15 minutes). As with tbot, `chezmoi apply` never enables them; `systemctl --user enable --now k8s-sweep.timer k8s-sweep-enforce.timer` does. It also deploys `k8s-fence-record@.timer`, the lease fence's recorder, enabled per enrolled cluster as `k8s-fence-record@<kube context>.timer`. The rules are in `dot_agents/skills/k8s-clusters/references/k8s-sweep.md`:

```bash
timeout 300 python3 test/test-k8s-sweep.py </dev/null
```

### Antigravity in bb

`iou_antigravity_acp` installs the Antigravity ACP server from the ACP registry. Google publishes one archive for each platform. The command installs the archive for this machine in `~/.local/share/agy-acp-server/<version>`. It writes `launch.json` there with the command and arguments from the registry (Linux needs `--uid=`). Then it points `current` at that version and removes the other versions. A run that finds the version installed downloads nothing. The command does not sign in.

`agy-acp` runs the server for bb. The server chooses the starting model of a session and has no setting for it. After each `session/new`, `agy-acp` sends `session/set_model`, so a new session starts on `gemini-4-argon-high`. bb can still choose another model. If the server rejects the model or does not answer in 10 seconds, the session keeps the server default. All other messages pass through unchanged. `AGY_ACP_DEFAULT_MODEL` selects another model, and an empty value turns the default off.

bb shows the agent as "Antigravity" (provider `acp-antigravity`). The entry is bb server state, not a file in this repository. The `customAgents` setting holds every custom agent, and `set` replaces the whole list. This command adds or replaces the `antigravity` entry and keeps the other entries:

```bash
bb plugin config provider-acp --json | python3 -c '
import json, subprocess, sys
current = json.load(sys.stdin)["values"]["customAgents"]
agents = [a for a in json.loads(current or "[]") if a["id"] != "antigravity"]
script = """p=$("${SHELL:-/bin/sh}" -lc env 2>/dev/null | sed -n '"'"'s/^PATH=//p'"'"' | head -n 1); export PATH="${p:+$p:}$PATH"; exec agy-acp"""
agents.append({"id": "antigravity", "displayName": "Antigravity", "command": "sh", "args": ["-c", script]})
subprocess.run(["bb", "plugin", "config", "provider-acp", "set", "customAgents", json.dumps(agents)], check=True)
'
```

The `sh -c` wrapper takes `PATH` from the login shell, because the `PATH` of the bb host daemon does not have `~/.local/bin`.

Run `agy-acp login` once on each machine to sign the server in with Google. The server prints a link and waits about five minutes. Open the link and sign in with the Google account that has the Antigravity plan. On a machine without a browser, open the link on another computer. The browser then goes to a `http://127.0.0.1:<port>/?code=...` page that fails to load. Copy that full URL and run `curl -s '<URL>'` on the machine that waits, for example `ssh spark-p "curl -s '<URL>'"`. If `agy` is already signed in on the machine, the server uses that sign-in and needs no link (checked on macOS). The sign-in of the server does not sign in `agy` (checked on spark-p and spark-d): start `agy` to sign in the CLI.

The server also reads `~/.gemini/config/mcp_config.json`. It does not open a session when one of the servers in that file fails to start. The entries that the Antigravity IDE writes there need the IDE to run, so remove them on a machine without the IDE.

Verification:

```bash
timeout 300 python3 test/test-agy-acp.py
timeout 300 python3 test/test-iou-antigravity-acp.py
```

### Fleet door

`fleet door` puts a public mutual-TLS listener in front of a local TCP service, for example the bb server on brev. Only fleet machines get through: a client must show a current fleet certificate that permits client use. Clients connect with `fleet tunnel add NAME --mode client --to HOST:8461 --peer NAME`, where `--peer` is the door machine's fleet name. A client checks the door's name and CA. A tunnel server (`fleet tunnel --mode server`) must not face the internet, because socat cannot limit how long a TLS handshake takes. The door uses nginx's stream module instead, as a root system service.

```bash
sudo apt-get install nginx-core libnginx-mod-stream   # Ubuntu 22.04: nginx 1.18
sudo systemctl disable --now nginx                     # the door runs its own nginx
fleet door install                                     # 0.0.0.0:8461 -> 127.0.0.1:38886
fleet door remove
```

`install` takes `--listen HOST:PORT` (the host is `0.0.0.0` or a `127.x.x.x` address), `--to HOST:PORT`, `--per-source N` (default 64 connections per address), `--max N` (default 1024 in all), and `--handshake-timeout S` (default 10 seconds). It writes `/etc/fleet-door/nginx.conf`, `/usr/local/libexec/fleet-door-sync`, and four units: `fleet-door.service`, and `fleet-door-sync.service` with a `.path` and a `.timer`.

- A client that does not finish the TLS handshake within the deadline is disconnected, including a client that sends one byte at a time. The connection limits apply before the handshake. A full-size mTLS handshake from macOS to brev took 0.6 to 1.5 seconds.
- nginx reads a root-only copy of this machine's certificate in `/etc/fleet-door/tls`. When `fleet renew` changes the certificate, the path unit copies it and reloads nginx. Before copying, it checks three things. The root must be the fleet CA that enrollment pinned (`fingerprint` in the fleet config, saved into the sync script at install), so a process that runs as the fleet user cannot add its own CA. The key must match the certificate. The fleet CA must have issued the certificate. Runs take a lock, one at a time. Each run writes a new folder and then switches the `current` link in one step. The timer repeats this every 15 minutes. The lock ends before the reload, so the reload never waits for a start that waits for the lock. Each run also checks the certificate that the door serves, over loopback, for at most 20 seconds. 127.0.0.1 does not count toward the total limit, so a full door does not fail this check. 127.0.0.1 still has the limit for each address, so the check and any local relay share its 64 connections. The run fails, and shows in `systemctl --failed`, when the served certificate does not match the copy or expires within 8 hours.
- A reload keeps old connections on the old workers for at most one hour (`worker_shutdown_timeout`). An idle connection is closed after 24 hours.
- nginx 1.18 has no `proxy_half_close`. When a client closes its sending side, nginx ends the connection, and the reply is lost. HTTP and WebSocket clients do not do this.
- Measured on nginx 1.18: about 60 KB per connection, or about 70 MB for 1024 connections. The unit sets `MemoryMax=256M` and `TasksMax=32`.
- A new fleet CA needs `fleet door install` again, because the sync script holds the CA fingerprint from install time. Until then, the sync refuses the new certificates, and `fleet renew` prints a warning when the fingerprint in the fleet config and the one in the door differ.
- `install` sends each file to root on standard input, so root never installs a file that the user can change.
- `fleet uninstall` also removes the door.

Verification: `test/test-fleet.py` checks the files that the door command writes. The `DoorNginx` tests run the door with a real nginx in Docker. They need Linux, docker, socat, and OpenSSL 3.4 or later (`FLEET_TEST_OPENSSL`), and an image of the target's nginx package:

```bash
printf 'FROM ubuntu:22.04\nRUN apt-get update && apt-get install -y --no-install-recommends nginx-core libnginx-mod-stream\n' |
  docker build -t fleet-door-test:jammy -
FLEET_DOOR_IMAGE=fleet-door-test:jammy timeout 600 python3 test/test-fleet.py Door DoorNginx
```

### GitHub auth policy

**`gh auth login` only. Never a personal access token.** No `GITHUB_TOKEN`, `GH_TOKEN`, or
`GITHUB_PAT` in a shell profile, an env file, `chezmoi` data, or 1Password. Nothing in this
repository reads one, and the tooling actively pushes back if one appears:

| Layer | What enforces it |
|---|---|
| Git transport | `dot_gitconfig.tmpl` rewrites `https://github.com/` → `git@github.com:` so HTTPS never asks for a credential. On machines without the 1Password agent it declares `credential.helper = !gh auth git-credential` instead. Both paths are token-free. |
| Shell | `~/.config/fish/conf.d/github-auth-guard.fish` erases GitHub token variables from interactive shells and says why. |
| Secrets | `.chezmoidata/*.yaml` carry no GitHub entry, and `setup-secrets` **fails** if one turns up in the environment or in `dev.env.op`. |
| GitHub API | `install-packages` calls `gh api` when authenticated and anonymous `curl` otherwise. It never sends an `Authorization` header of its own. |

Authenticate once per machine:

```bash
gh auth login -p ssh   # with the 1Password SSH agent (onepassword.enabled)
gh auth login          # device flow, everywhere else
gh auth status         # verify
```

If a private clone fails, the cause is almost always one of two things: `gh` is not logged in, or
something ran `git config --global url.https://github.com/.insteadOf ...` outside chezmoi and forced
HTTPS. Check with `git config --global --get-all url.https://github.com/.insteadOf` — it should
print nothing. `chezmoi apply` restores the correct rewrite.

**Remote Dev (Tailscale + zellij):**
- Use ordinary OpenSSH over the tailnet for sessions that need commit signing or secrets
- `dev-remote <host> [session]` primes a remote zellij session with per-session env vars and then attaches
- `dev-remote refresh <host> [session]` recreates the session after a secret rotation
- On a Linux remote without the fleet agent, commit signing uses the forwarded SSH agent. Reconnect with `ssh -A` or `dev-remote` if the agent went stale.
- Every login path pins the same zellij socket directory, so `zellij a <name>` reaches one server no matter how you reached the host

**Manual auth steps (once per machine):**
- `claude login` — Claude Code uses OAuth, no static key needed
- `gh auth login -p ssh` — GitHub CLI piggybacks on the 1Password SSH agent

**Verification helper:**
```bash
setup-secrets
setup-secrets remote <host>
```

**Examples:**
```bash
openv sh -c 'test -n "${HF_TOKEN:-}"'   # exit status only; do not print secret values
openv claude
dev-remote spark-d
dev-remote refresh spark-d main
git-signing-status
```

> **Note:** `tailscale ssh` is not the default path for signing/secrets sessions. Use standard OpenSSH over the tailnet so SSH-agent forwarding works cleanly with remote zellij sessions.

**Zellij socket directory:**

Zellij picks its socket directory from `XDG_RUNTIME_DIR`, which only logins that run `pam_systemd`
set. That made `zellij a dynamo` reach a different server with its own panes and scrollback
depending on whether you arrived over the tailnet or over the VPN. `~/.local/bin/zellij-socket-dir`
now defines the directory once, and every entry point exports it: the fish `conf.d` drop-in,
`~/.profile`, `zellij-wrapper`, and `dynamo-remote-session` (which runs over non-interactive SSH and
so sources no shell rc). It resolves to `/run/user/$UID/zellij` where that exists, and falls back to
`/tmp/zellij-$UID` on macOS and on no-sudo login nodes that have no logind runtime directory.

`/run/user/$UID` needs lingering to survive your last logout, or logind removes it and every running
server with it:

```bash
loginctl enable-linger $USER   # needs sudo; check with: loginctl show-user $USER -p Linger
```

Verify all entry points agree:

```bash
bash test/zellij-socket-dir.sh
```

### Adding Custom Packages

Edit your local chezmoi config to install additional tools:

```yaml
data:
  additional_packages:
    - docker
    - kubectl
    - terraform
```

## ⌨️ Key Bindings

### Helix Editor
| Key | Action |
|-----|--------|
| `Space f` | File picker |
| `Space b` | Buffer picker |
| `Space s` | Symbol picker |
| `Space /` | Global search |
| `Ctrl-s` | Save file |
| `Ctrl-z` | Undo |
| `Ctrl-y` | Redo |

### Zellij Terminal
| Key | Action |
|-----|--------|
| `Ctrl-p` | Enter pane mode |
| `Ctrl-t` | Enter tab mode |
| `Ctrl-n` | Enter resize mode |
| `Ctrl-s` | Enter scroll mode |
| `Alt-n` | New pane |
| `Alt-[` / `Alt-]` | Switch tabs |

### Fish Shell Aliases
| Alias | Command |
|-------|---------|
| `h` | `hx` (helix editor) |
| `k` | `kubectl` (kubernetes) |
| `d` | `docker` |

> Additional optional aliases (tool replacements, git shortcuts) are available in `config.fish` — uncomment to enable.

## 📚 Usage

### Commit email by project

Git uses the email from `chezmoi init` everywhere except in repositories of the GitHub owners under `personal_git` in `.chezmoidata/team.yaml`. Those use `personal_git.email`. To set that email on one machine, add this block under `data:` in `~/.config/chezmoi/chezmoi.yaml`, then run `chezmoi apply`:

```yaml
  personal_git:
    email: you@example.com
```

The rule applies to clones whose remote is at one of those owners. Without an email, chezmoi does not write the rule. `chezmoi init` keeps the block. An `owners` list in it replaces the shared one.

### Daily Commands
```bash
# Update dotfiles from repository
chezmoi update

# Edit configuration  
chezmoi edit ~/.gitconfig

# Apply changes
chezmoi apply

# Check what would change
chezmoi diff

# Add new dotfile
chezmoi add ~/.newconfig
```

### Runtime Management
```bash
# Update Rust toolchain
rustup update

# Install a specific Rust toolchain
rustup toolchain install nightly

# Manage Python projects
uv init myproject
uv add requests
uv run python main.py
```

### Shell Features
```bash
# Smart directory jumping
z myproject  # jumps to most frecent match

# Enhanced file operations  
bat README.md        # syntax highlighted cat
eza -la             # modern ls with colors
rg "TODO"           # fast text search
fd config.yaml      # fast file finding

# File management
yazi                # terminal file manager
broot               # interactive tree view
```

## 🔄 Updating

`chezmoi apply` installs these executable helpers in `~/.local/bin`. Run a helper to install or upgrade its CLI:

```bash
iou_claude
iou_codex
iou_opencode
iou_antigravity
iou_antigravity_acp
iou_cursor
iou_devin
iou_pi
iou_relay
iou_q
```

Claude, Cursor, and Devin use their native installers and update commands. `iou_devin` installs the Devin CLI when `devin` is missing, then runs `devin update`. Antigravity uses its native installer and replaces `agy` after installation succeeds. Codex, OpenCode, and Pi use npm and preserve `NPM_CONFIG_PREFIX`, with `~/.npm-global` as the default. On sudo machines, `~/.npmrc` also sets `prefix` to `~/.npm-global`, so a service that runs npm without the shell environment, such as the bb host daemon, updates the same copy. chezmoi changes only the `prefix` line. `iou_opencode` installs `opencode-ai` without `--ignore-scripts`, because the platform binary comes from an optional dependency. Pi requires Node.js 22.19 or newer. Cursor refers to Cursor Agent CLI. Pi refers to the coding agent from [pi.dev](https://pi.dev).

`iou_antigravity_acp` installs the Antigravity server that bb runs. See [Antigravity in bb](#antigravity-in-bb).

`iou_relay` queries GitHub's latest stable release for `NVIDIA/NeMo-Relay` through `gh`. It downloads the current platform's binary and SHA-256 file from the same resolved tag. It verifies the checksum before replacing `~/.local/bin/nemo-relay`. Downloads and verification failures leave the existing binary intact. It requires authenticated `gh` access and `shasum`. Linux uses the musl release assets; macOS uses the Darwin assets. A missing platform asset produces an error.

`iou_q [checkout]` builds `q`, `q-proxy`, and `q-launch` with Cargo on the current platform. It installs release binaries into `~/.local/bin`. The checkout defaults to `~/repos/q`. Rust and the locked dependencies are required. The helper builds and stages q, runs `iou_relay`, then installs the q binaries. A Relay installation failure leaves the existing q binaries intact. The helper does not fetch source or change Git branches.

The environment auto-updates when team configuration changes. To manually update:

```bash
# Update dotfiles
chezmoi update

# Update packages (macOS)
brew update && brew upgrade

# Update packages (Linux)  
sudo apt update && sudo apt upgrade

# Update Rust toolchain
rustup update
```

### Headless update

`chezmoi-headless-update` updates the dotfiles when no terminal is available, for example from a bb server. It writes one JSON report to stdout and all command output to stderr.

1. The command fetches the source repository and merges `@{upstream}` as a fast-forward. If the fetch or the merge fails, the command applies nothing. The branch, the working tree, and the stash do not change.
2. The command runs `chezmoi apply --no-tty --keep-going`. It skips files that were changed outside chezmoi and does not overwrite them.
3. The command runs `chezmoi status --exclude=scripts` and reports each remaining difference. A failed script gives `apply_failed`.

| Exit status | `result` | Meaning |
|---|---|---|
| 0 | `updated` | The update is complete. Nothing needs a person. |
| 1 | `pull_failed` | `reasons` is `chezmoi_missing`, `source_missing`, `fetch_failed`, or `merge_failed`. Nothing was applied. |
| 2 | `needs_attention` | The update was applied. `reasons` contains one or more of `apply_failed`, `status_failed`, `pending`, and `config_template_changed`. |
| 64 | none | An argument was given. Nothing was done, and there is no report. |

The command takes no arguments, and a call with none starts the update. `--help` prints the usage and changes nothing.

The report also contains `before` and `after` (source commits), `pending` (status and path from `chezmoi status`), and `log_tail` (the last 40 output lines). The command does not regenerate the configuration with `chezmoi init`. If the report contains `config_template_changed`, run `chezmoi init` in a terminal. The `run_onchange` install script uses `sudo` on the `sudo` class, so a headless update on that class needs passwordless `sudo`.

## 🆚 Migration from Nix

If you're migrating from our previous Nix-based setup:

1. **Backup current config**: Your Nix config is preserved in the `nix` branch
2. **Run new bootstrap**: The new system installs alongside existing tools
3. **Compare configurations**: Use `chezmoi diff` to see what changes  
4. **Gradual transition**: You can run both systems in parallel

### Key Differences
- **Package Management**: Native (Homebrew/apt) instead of Nix
- **Configuration**: Templates instead of Nix expressions
- **Runtimes**: rustup + uv instead of Nix toolchains
- **Installation**: Lighter, no system-wide `/nix` directory

## 🤝 Team Contributions

### Adding New Tools
1. Add to `.chezmoidata/team.yaml`
2. Add the conda-forge package and its binary to `PIXI_TOOLS` in `run_onchange_install-packages.sh.tmpl`, with a version if the tool is critical, and the Homebrew name to its macOS list
3. Test on both macOS and Linux
4. Submit pull request

### Configuration Changes  
1. Edit templates in `dot_config/`
2. Test with `chezmoi apply --dry-run`
3. Commit changes - team gets updates automatically

## 🎨 Starship Prompt

The prompt shows:
- Current directory
- Git branch and status
- Language versions (only when relevant files present)
- Command execution time
- Exit status with 🦄 emoji

### Prompt Behavior
- **Rust version** only shows when `Cargo.toml` is present
- **Python version** shows in Python projects
- **Node version** shows in JavaScript/TypeScript projects
- **Lock icon 🔒** appears when you don't have write permissions

## 📖 Interactive Documentation

For detailed documentation, install and run the TUI guide:
```bash
# Install the guide
cargo install --git https://github.com/ryanolson/dynamo-tui

# Run the interactive documentation
dynamo-guide
```

The TUI provides:
- Complete keybinding references
- Tool usage guides
- Configuration examples
- Tips and tricks

## 📚 External Documentation

- **chezmoi**: https://chezmoi.io/
- **rustup**: https://rustup.rs/
- **uv**: https://docs.astral.sh/uv/
- **Fish Shell**: https://fishshell.com/
- **Starship**: https://starship.rs/
- **Helix Editor**: https://helix-editor.com/

## 🔗 Related

- **Previous Architecture**: See `nix` branch for Nix-based setup
- **Team Tools**: Core development tools and configurations
- **DevContainer**: Container-ready version coming soon

---

Built with ❤️ for productive development workflows
