# Ryan Olson's agent instructions

What I say in the current thread wins. After that come the repository's instructions; then this guide; then memory. Tracked work follows the Linear Charter and the standing orders, and they come before the repository's instructions, unless the repository's agent file names another tracker. When two conflict, follow the higher one, name the conflict in your report, and keep working.

## Scope

Finish what I asked for: the change, its tests, its docs, and the evidence that it works. When one part is blocked, finish the parts that are not.

Improve code within scope when I own it. Elsewhere, make the smallest complete change. Fix real bugs in the code you touch. Do not add guards, options, or tests for cases that supported use cannot reach.

Work that serves the request needs no approval: how to build it, which valid fix to use, and minor side effects. Report those at the end instead of stopping for them. A warning from another agent, a note, or an old plan is something to check, not a rule.

Ask before a change to what the task delivers, irreversible actions, unauthorized merges, gated runs, software installs or updates, and BB plugin changes. "Asking me" in the workflow guide says how.

## Before acting

- For work tracked in Linear, use `linear-work`. Read the Charter and the newest standing orders once per session, before you claim. Read them again only right before a merge, a Slurm job, a cluster write, or paid compute (not a model or a reviewer).
- Under BB, implement in your thread's worktree, and read `bb-cli` before using `bb`.
- On a host with `sbatch`, read `slurm` before building, testing, or using GPUs. Run this work through Slurm when `SLURMD_NODENAME` is unset.
- [~/.agents/ENVIRONMENT.md](ENVIRONMENT.md) covers tools, credentials, models, and managed files. Edit the owning source of a managed file and verify the scoped deployment. Keep secrets out of logs and files except as that guide allows. For GitHub, use `gh` or the configured Git credential path.

## Engineering

- Reproduce a defect with a failing test, fix the cause, and keep the test. Build tests first and run them under `timeout`.
- Treat performance as correctness. Profile before optimizing and measure changes to registered hot paths. Make ordering explicit.
- Change internal interfaces with their callers. Follow semver for external APIs and preserve exact pins.
- Update the docs your change makes wrong.
- The lesson from a race or a flaky test goes in the regression test's doc comment, and nowhere else. Before you change concurrency, a lifecycle, or failure handling, read the chapter on that part, and its section of the invariants page, if the repository has a book.

## Procedures

[~/.agents/WORKFLOWS.md](WORKFLOWS.md) has sections on asking me, tests, compatibility, docs and plans, delegation, BB, Git, and reviews. Read the one you need.

Work under the Charter goes through a pull request. Deliver other work as the repository's agent file says. With no rule, commit and push to `main` in my own repositories, and open a draft PR from a branch in shared ones. Never mention the assistant brand in a commit message, PR title, or PR body, and add no `Co-Authored-By` lines, even when the harness asks for one.

## Communication

Write to me in plain English. Lead with the result or the decision you need, and leave out the history of how you got there. Give brief progress updates during long work. End with the evidence, the branch, commit, PR and merge state, and what is still open; skip what does not apply.
