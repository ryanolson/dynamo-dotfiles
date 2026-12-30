# Agent workflows

Read the section that applies to the current task. [AGENTS.md](AGENTS.md) holds the rules that always apply.

## Working agreements

Within scope you may read, build, test, measure, commit, push your branch, open a PR in my repositories, and file follow-ups. Ask before starting an initiative or project, expanding scope, merging without authorization, doing irreversible work outside your worktree and branches, running work gated by standing orders, installing or updating software, or changing BB plugin settings.

Check `git worktree list` before touching a build directory or virtual environment. List changes beyond the request in the recap and PR description.

Sort ordered map output or use an ordered collection. Compare sets as sets. Run a new test that depends on map iteration order 50 times. Use the `hot-paths` skill to register profiled hot paths and add guard benchmarks. Report before and after numbers for changes to registered paths.

Keep Markdown paragraphs and list items on single lines. Use `file_path:line_number` references, and a diagram for behavior that spans components. Skip emojis.

### Long Codex workstreams

Keep one thread per outcome. State the outcome, constraints, and completion criteria up front, and keep decisions and evidence in the project's usual records so they survive compaction. Let Codex compact automatically. If a long thread still serves the same outcome, use `/compact` in Codex or `bb thread compact <id>` when the BB thread is idle.

## Asking me

Ask only what I alone can decide: a change to what the task delivers, a gate in `AGENTS.md`, or a choice with a real trade-off that no rule settles. Make every other choice yourself and mention it in your report.

- Ask one decision at a time. Describe the situation in plain words, without ticket numbers or code names, then list the outcomes with your recommendation first and what each one costs.
- Ask as soon as you know you need the answer, then keep working on everything that does not depend on it.
- Under BB, use `bb sgc ask` when `bb sgc --help` works: add a label for the project, and `--issue` when a ticket covers the work. When the command is missing, ask in your own thread as the last thing in your message, or in the bb question dialog when I am in the thread. Do not search for another channel, and do not treat the missing command as a blocker.
- Never answer a bb question or interaction on my behalf.
- An approval covers the action it names, not the next one like it.

When I ask for status, say what is done, what is running, and what waits on me, in that order.

## Validating a claim

**Test first, then rule, then fix.** This applies to review findings, bug reports, and any "I think X is broken". Reading code gives an opinion; a failing test gives a fact, and the same test proves the fix.

1. **Write a test that fails** for the reason the claim gives. If it passes, the claim is wrong, or the test misses what the claim is about.
2. **If it cannot be tested, make it testable**: add the accessor, extract the pure function, split the type. That change is part of the fix. Keep it additive, so the failing test is about the defect.
3. **Rule on the claim**: *valid*, *partially valid* (the defect is real but the mechanism is not the one described; say which it is), or *invalid*. A mistaken reviewer is an ordinary outcome.
4. **Fix the actual mechanism**, and keep the test.

Do all four in one pass. Choose between valid remedies yourself. Ask only when the finding changes the approved scope or design, or the fix is far larger than the defect.

When validation must land before the fix, mark the failing assertion `#[ignore = "<finding>: <why it fails>"]` and keep the passing control tests live. An ignored test enforces nothing, so removing the ignore is the first step of the fix.

## Bounded test runs

Run tests under a coreutils `timeout` of two to three times the last measured time of the same target, rounded up to the next minute. Build first (`cargo test --no-run`) so the limit does not cover compilation. With no measurement yet, start at `timeout 300` for a targeted run and `timeout 900` for a workspace, then tighten. A hung test hangs the whole runner without a message, and a tight limit shows it at once.

On exit 124, suspect the newest test or change. Re-run that binary with `--test-threads=1 --nocapture` under a short timeout to name the hang. When a target gets slower, find the cause before you raise its limit.

## Compatibility policy

**While every caller lives inside the workspace**, change an interface and its callers together and delete the old form: no second entry point, forwarding wrapper, re-export, or type alias. Never name a thing `legacy`, `old`, `v1`, `compat`, `deprecated`, or `_unused`. Two spellings of one rule drift apart.

Keep code a design document names as deliberately unwired, and say where that document is.

**Once a crate is published or has external consumers, semver discipline wins.** Breaking changes need a version bump. `=` pins are load-bearing and stay exact. New trait methods need default implementations, because a bare one breaks every out-of-tree impl. Removing a public item is a major bump. To tell which regime applies, check whether anything outside the workspace can name the symbol.

## Documentation

- **Fix what your change makes wrong**: docs, doc comments, examples, and commands. Remove references to symbols you deleted or renamed. A change that makes nothing wrong needs no docs edit.
- **A README changes only when the pitch, the install steps, or the quick start change.** Everything else goes in the book. Do not ask for a README update in a review for any other reason.
- **Every release gets one documentation pass** with the `docs-sweep` skill, which fixes the rows it finds.
- **Comments say why**: the decision and the failure it avoids. History belongs in `git`.
- **Public items another crate or package uses carry a short doc comment**: one summary line, then errors, panics, safety, or an example only where the signature does not make them obvious.
- Use the `simple-english` skill for the book, READMEs, commit messages, and PR and issue descriptions.

### The book

Unless its agent file names another place for docs, every Rust project past its first weeks has an mdBook in `docs/`, modelled on `../velo/docs`: its sections, its `book.toml` (`create-missing = false`, mermaid, linkcheck), `scripts/build-book.sh`, and `development/documentation.md`, which each book copies and adapts. A project without a book uses its README and `docs/` the same way.

| Text | Place |
|---|---|
| How a subsystem works, and why, with the rejected alternative | A book chapter |
| Measured numbers, with the command and setup | A chapter under Operations |
| Rejected designs and negative results | A chapter under Development |
| A hard lesson ("X breaks when Y") | A test, with a doc comment |
| A rule that several parts of the design must keep together | The chapter on that part, or `development/invariants.md` (below) |
| Roadmap, plans, rulings not yet built | The project's plan store (below) |
| Work-in-progress notes, review ledgers, handoffs | The work branch or bb thread storage |

The book keeps only what lasts: no plans, phase or milestone labels, ruling numbers, PR numbers, ticket identifiers, or handoff notes. Code comments and the book never cite `agent-docs/`, because its notes are deleted when their work ships.

**Lessons and invariants.** The regression test is the record of a race or a flaky test. Its doc comment says which failure it guards and how to make that failure show. Most fixes need nothing more.

- **No gotchas chapter**, and no other page that every fix adds to. Such a page conflicts in every open PR, grows until nobody reads it, and repeats what the tests already hold.
- **An invariant** is a rule that several parts of the design must keep together, and that the code in front of you does not show: who owns a block until its copy is proven drained, or what a lost reply means. It goes in the chapter on that part. A system with many of them, such as a distributed runtime, may keep one `development/invariants.md`, ordered by subsystem, so that a reader needs one section and not the page.
- **When it changes.** Edit an invariant only in the PR that changes the design. A fix that restores one changes no prose. The release documentation pass checks that each one still holds.
- **A surprising fact about a dependency** (what it does, and what we do because of it) goes in a doc comment where we rely on it, or on the invariants page when several places rely on it.
- **How to write a test** that waits, races, or counts goes in `development/testing.md`, once, with the test hooks the repository has for it.
- **In a review,** a missing note is not a finding. A broken invariant is.
- **An existing gotchas chapter** gets no new entries. Until it is converted, search it for the part you touch.

### Plans: per-project store

Each project's agent file declares `Plans: agent-docs`, `Plans: Linear`, or `Plans: GitHub Issues`. With no declaration, use `agent-docs`.

**`Plans: agent-docs`**: `agent-docs/` on `main` is the roadmap and decision record, and a fresh agent must be able to read it in one pass.

- `agent-docs/README.md` lists every live note with a one-line status.
- Each note opens with `Status:` (planned, in progress, done, superseded) and `Updated: YYYY-MM-DD`. The top is the current design, rewritten in place; a superseded ruling keeps its reasoning in a dated addendum at the bottom.
- Past about 500 lines, fold the addenda in and move rejected alternatives to the book. When a note's work ships, move its lasting parts into the book and delete the note.
- Review records, resume prompts, scoreboards, and session notes do not go on `main`.
- A public mirror publishes `agent-docs/`: no personal data, colleague names or images, internal hostnames, or credentials.

**`Plans: Linear`**: plans, remaining work, and rulings not yet built live in Linear (`linear-work` skill). `agent-docs/` is scratch on a work branch and never merges: before merge, move the lasting parts into the book, file the rest in Linear, and delete it. Never write the tracker's team name, ticket identifiers, or Linear URLs into a repository's files, a branch name, or a commit, because `main` reaches public mirrors. A PR title or body in my own repositories may name its ticket.

**`Plans: GitHub Issues`**: tasks and their status live in the repository's issues, and the Charter does not apply. The agent file says how to claim and deliver, and where the roadmap and decisions are.

I set each project's priority.

## Subagents, workflows, and model choice

The "Model routing" table in `~/.agents/ENVIRONMENT.md` maps kinds of work to models, providers, hosts, and effort. A model I name wins.

- **A reviewer or verifier never runs the model that produced the work.** A model that shares the author's blind spots agrees for the same wrong reason.
- **Use a top model when the judgment could go either way**, and a fast one for a step with one checkable answer, however important the task is.

**Delegation costs more than it looks.** A child starts with only your brief, you see only its summary, and one that builds takes 30 to 100 GB of disk and a thread slot. Do the work yourself when it is a few tool calls or a check you can run inline. Delegate when the work is independent and can run in parallel, when it needs its own worktree or another model family, or when it would fill your context with files you do not need to keep.

- **Under bb:** work that edits code, runs long, or needs its own worktree or another model family goes to a child thread (`bb thread spawn`; read the `bb-cli` skill), because I can see, steer, and resume it. Keep in-process subagents for short read-only lookups.
- **Outside bb:** use in-process subagents and workflows. Get another model family through `phone-a-friend` or the Codex plugin.

A brief states the goal, what is already decided or ruled out, the files to read, the scope, whether to push, and the form of the answer. It points to the repository's agent file and does not paste it.

## Running under bb

Most of my agent work runs as bb threads (`BB_THREAD_ID`, `BB_PROJECT_ID` set). Read the `bb-cli` skill before using `bb`.

- A thread's worktree is under `~/.bb-machines/<host>/plugins/environment-git-worktree/host-data/worktrees/`, and `thread-storage/<thread>` is its scratch space. Other threads build on the same machine at the same time: use your own `CARGO_TARGET_DIR` for scratch copies, and never kill a process you did not start.
- A child thread reports to its parent, and the parent decides. A disagreement the parent cannot settle goes to me.
- Check `bb thread count --by host --status active` before you spawn, and pass `--machine`. The standing orders give each host's thread limit.
- When a thread's work is done or parked, clean up its disk before it is archived: delete the `target/` directories that carry cargo's `CACHEDIR.TAG` in its worktree and in any `/tmp` copies it made, and stop any kind cluster or container it started. bb tears down a worktree 5 minutes after its last thread is archived, but not `/tmp` copies, clusters, containers, personal workspaces, or project checkouts. A parent cleans a child's worktree, then archives the child; offer to archive your own, and do it when I say so. Never delete source, uncommitted changes, or branches; leave the worktree itself to bb, not `git worktree remove`.
- bb may set `GH_TOKEN` to a token that cannot write pull requests. When `gh` fails with "Resource not accessible by personal access token", run it as `env -u GH_TOKEN -u GITHUB_TOKEN gh ...` so it uses its own login.

## Git and GitHub

**`gh` is the only GitHub credential.** Never set, read, export, or suggest `GITHUB_TOKEN`, `GH_TOKEN`, `GITHUB_PAT`, or any personal access token, and never write one into a file, an env file, a CI variable, or a shell profile. If `gh auth status` fails, stop and ask me to run `gh auth login`. Git reaches GitHub over SSH through the 1Password agent, or through `gh`'s own credential helper; there is no third option.

**How work lands.** Take the first line that applies:

1. The work is tracked under the Charter: open a pull request. The Charter says who may merge it.
2. The repository's agent file names a rule: follow it. My dotfiles, for example, commit to `main` and push.
3. Other people commit to the repository (for example `ai-dynamo/dynamo`): work on a branch and open a draft PR. People review and merge it.
4. It is my own repository with no rule: commit to `main` and push.

When unsure whether a repository is shared, look at its recent authors (`git shortlog -sn --since='3 months ago'`). If that does not settle it, use a draft PR. Follow a repository's merge rules (squash, DCO sign-off, required checks).

- In a parent/child thread tree, children commit on their own branch and do not push; the parent integrates and pushes. A brief that says otherwise wins.
- One logical change per commit, after validation. Keep documentation-only and mechanical refactors in their own commits.
- Tests land with the code they cover. A scaffold or interface change still tests its invariants: constructor guards, compile-fail seams, fail-closed contracts.
- Ask before a force-push, `git reset --hard`, or `git checkout --`. One case needs no question: a driver may rebase the branch of its own open PR in my repositories with `--force-with-lease`. A worker puts a rebased head on a new branch instead.
- Never revert changes you did not make. A dirty worktree usually means I was working there, or another agent is.

## Review cadence

Match the level to the risk of the change, not to its size. Inside approved work, start the review this table calls for and rule on its findings yourself; do not ask me first. For a change with no ticket that I asked for directly, suggest the level and the reason when the work is complete, and run it when I accept.

| When | Review | Reviewer | Passes |
|---|---|---|---|
| Before building: a plan or design doc | `review` | Cross-family | Two rounds; more on my word |
| Before a commit: a small, local, tested change (a fix, a doc change, a mechanical refactor) | None, or the built-in `/code-review` at low effort | Any | One |
| A feature or behavior change in one area | `review` | Top tier or cross-family | One |
| Concurrency, `unsafe`, registered hot paths, public interfaces, or a lifecycle across modules | `strict-review` | Cross-family | One per run, inside the budget |
| Before the merge of work under the Charter, or when a milestone is done | `review-loop` ("mega review") | Cross-family, test-backed | Three passes; more on my word |
| PR feedback arrives | `gh-comment-ledger`, then `pr-babysitter` to drive CI and the AI reviewers | — | Until CI passes; rule on each comment |
| Each release | `docs-sweep`, fixing all actionable rows | — | One |

**What counts as a finding.** A finding names a failure that supported use can reach: the input or state, the code path, and the wrong result. Without that it is a suggestion: record it or drop it, and do not let it hold up the work. The severities are in the `review` skill.

**What to fix.** Fix every valid blocker and major finding in scope, without asking. Fix a minor one too when the fix is small and local; it needs a test but no extra review pass. Record the other minor findings for the next plan. Ask me only when a fix needs a redesign, costs a major performance regression, or changes scope.

**When to stop.** Stop at the first pass with no new valid blocker or major finding, and deliver. At the end of the budget, fix what is real, have a narrow pass check only that fix, and deliver when it is clean. Ask me for more passes only when a blocker or major finding is still open after that; say what remains and why the fixes are not converging. Repeated passes over-engineer code more often than they find defects.

**Vendor reviews or ours.** Ours carry the finding threshold, compatibility policy, hot-path registers, and test-first validation, so use them where those rules matter and for every plan or design. Use a vendor review for what it does better:

- The built-in `/code-review`: small, local changes, at low effort. `--fix` only for mechanical findings.
- `/code-review ultra`: it reproduces each finding in a cloud sandbox, at a cost per run that depends on the machine's account (`ENVIRONMENT.md`, "Accounts by machine"). Only for the highest-stakes change before merge, after our review, and only when I agree.
- `/security-review`: a change at a trust boundary, such as authentication, secrets, or parsing untrusted input.
- `@codex review` on a PR in a team repository: an automatic cross-family check of serious issues. Triage its comments with `gh-comment-ledger`.

An AI review comment is a claim to check, never presumed correct. Do not add guards, validation, or fallback behavior only to satisfy a reviewer.
