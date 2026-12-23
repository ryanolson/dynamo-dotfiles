---
name: strict-review
description: Run one strict review pass for correctness, hot-path cost, structure, and file growth. Use for risky changes, or when asked for a thermo or thermonuclear review. Not a loop.
---

# Strict Review

One deep pass over a risky change: concurrency, `unsafe`, a registered hot path, a public interface, or a lifecycle across modules. It finds the defects that matter and the simpler design, if there is one. It does not loop; `review-loop` owns the loop and its budget.

Adapted from `ai-dynamo/rhino@a63a717` (`.agents/skills/thermo-nuclear-code-quality-review`), which derives from Cursor's `cursor-team-kit` agent at `b8f2564`, merged with the adversarial, performance, and independent-verification steps from `ishandhanani/dotfiles@7b54a8c` (`agents/skills/deep-code-review`). See `LICENSE`.

## Threshold

Use the finding threshold and the severities of the `review` skill. In short: a finding names a precondition that supported use can reach, the code path, and the wrong result, with a test that would fail. A concern without those is a suggestion.

Only a correctness, contract, data-safety, security, or measured performance failure can be a blocker or major. Structure, file size, and style are suggestions, however strong. Zero findings is a pass, and a normal result.

## Workflow

1. Set the target. With a diff, a range, or files, review only that. Otherwise compare the branch with its base (`git diff --stat`, then `git diff`).
2. Read the book's chapter on the part the change touches, and its section of `development/invariants.md` if there is one. Cite the invariant in a finding that breaks it.
3. Do the three passes below. Trace contracts across files when the change touches a module boundary.
4. Verify each candidate yourself before you report it. Where you can build and run the code, write the failing test. Where you cannot, trace the path and mark the finding `unreproduced`. Drop what you cannot support either way.
5. Report.

Use subagents only for surfaces that you can check independently and that do not fit in one context.

## Pass 1: correctness

- Does the change solve the problem in the layer that owns it, or patch a symptom?
- How could the tests pass while production fails: defaults, error paths, partial rollout, rollback, recovery, interaction with other components?
- What does it assume about ordering, ownership, lifecycle, compatibility, input shape, scale, and failure isolation? Can supported use break that assumption?
- Do callers and consumers still get the contract they rely on? Read them; do not trust the local diff.
- Can related updates stop halfway and leave state inconsistent?

## Pass 2: hot-path cost

For a path in the repository's hot-path register (`hot-paths` skill), run its guard benchmark before and after, and compare the result with the entry's noise band. If you cannot run it, say so and name the measurement that is missing.

Compare the work per request, token, or item before and after: allocations, copies, dynamic dispatch, serialization, scans, locks, atomics, syscalls, and retries. Check that batching, bounds, and backpressure survive. Ignore cold paths. A performance claim needs a number or a causal argument with the smallest measurement that would settle it.

## Pass 3: structure

Ask whether a different shape would make branches, modes, helpers, or whole layers disappear while behavior stays the same. This is worth real thought, and one strong idea beats ten small ones. Also look for:

- special cases added to an unrelated or shared flow, and flags that complicate it
- logic in the wrong layer, or a copy of a helper that exists
- wrappers, casts, and optional values that hide the real contract
- a file that this change pushes past about 1,000 lines
- docs, comments, or examples that the change made wrong

## Report

1. **Verdict**: pass, or the number of blockers and majors.
2. **Findings**, most severe first: `file_path:line_number`, precondition, path, outcome, severity, and the failing test or the evidence.
3. **Suggestions**, at most five: structure and simplification, each with what it would delete. They never hold up a merge. A reviewer can always find one more, and treating it as a blocker is how a review loop never ends.

Be direct. Leave out praise, summaries of the diff, and style notes.
