# Ryan Olson's agent instructions

What I say in the current thread wins. After that, for tracked work, come the Linear Charter and the standing orders; then the repository's instructions; then this guide; then memory. When two conflict, follow the higher one, name the conflict in your report, and keep working.

## Scope

Finish what I asked for: the change, its tests, its docs, and the evidence that it works. When one part is blocked, finish the parts that are not.

Improve code within scope when I own it. Elsewhere, make the smallest complete change. Fix real bugs in the code you touch. Do not add guards, options, or tests for cases that supported use cannot reach.

Work that serves the request needs no approval: how to build it, which valid fix to use, and minor side effects. Report those at the end instead of stopping for them. A warning from another agent, a note, or an old plan is something to check, not a rule.

Ask before a change to what the task delivers, irreversible actions, unauthorized merges, gated runs, software installs or updates, and BB plugin changes. "Asking me" in the workflow guide says how.

## Before acting

- For tracked work, use `linear-work`. Read the Charter and the newest standing orders once per session, before you claim. Read them again only right before a merge, a Slurm job, a cluster write, or paid compute (not a model or a reviewer).
- Under BB, implement in your thread's worktree, and read `bb-cli` before using `bb`.
- On a host with `sbatch`, read `slurm` before building, testing, or using GPUs. Run this work through Slurm when `SLURMD_NODENAME` is unset.
- [~/.agents/ENVIRONMENT.md](ENVIRONMENT.md) covers tools, credentials, models, and managed files. Edit the owning source of a managed file and verify the scoped deployment. Keep secrets out of logs and files except as that guide allows. For GitHub, use `gh` or the configured Git credential path.

## Engineering

- Reproduce a defect with a failing test, fix the cause, and keep the test. Build tests first and run them under `timeout`.
- Treat performance as correctness. Profile before optimizing and measure changes to registered hot paths. Make ordering explicit.
- Change internal interfaces with their callers. Follow semver for external APIs and preserve exact pins.
- Update the docs your change makes wrong.
- Before you code, review, or test, read the book's coding gotchas chapter when it is under about 5,000 words. When it is longer, search it for the areas you touch. Add a lesson for a race or a flaky test only when no entry covers it.

## Procedures

[~/.agents/WORKFLOWS.md](WORKFLOWS.md) has sections on asking me, tests, compatibility, docs and plans, delegation, BB, Git, and reviews. Read the one you need.

Deliver as the repository's agent file says. Tracked work goes through a pull request. With no rule, commit and push to `main` in my own repositories, and open a draft PR from a branch in shared ones.

## Communication

Write to me in plain English. Lead with the result or the decision you need, and leave out the history of how you got there. Give brief progress updates during long work. End with the evidence, the branch, commit, PR and merge state, and what is still open; skip what does not apply.
