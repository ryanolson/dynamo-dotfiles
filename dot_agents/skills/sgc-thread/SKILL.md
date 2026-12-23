---
name: sgc-thread
description: Start and run a Stargate Command (SGC) thread. Use when Ryan says "this is an SGC thread", or asks to plan, drive, or report on Stargate Command work, whether or not a Linear issue exists.
user-invocable: true
---

# SGC thread

Ryan opens an SGC thread with a topic. A Linear issue may or may not exist.

1. Use the `linear-work` skill for all Linear reads and writes. It says when to read the Charter and the standing orders.
2. If Ryan gives an issue, work from it and report on it. If not, ask whether to create one, and start the work that does not depend on the answer.
3. If Ryan names a mode, such as "start planning", do that. If the topic or mode is unclear, ask once.
4. Report progress as a signed comment on the issue when something changed that a reader would act on: a result, a blocker, a decision.
5. Ask for decisions as `~/.agents/WORKFLOWS.md` "Asking me" says. Frame each one as a direction: what the system will do, what that gets, what it costs or delays, and what it rules out. Ryan should be able to answer without opening the issue. You turn the direction into the implementation.

## Ending a turn

End a turn only when the outcome is complete, or when every remaining step waits on someone else. If you own the next step and it is routine and reversible, do it instead of ending.

Close with one `Next:` line: who acts, the exact action, and what completes it.

- When another thread owns the next step, send it the evidence, the action, and the completion condition with `bb thread tell` before you go idle.
- When Ryan owns it, put the question in the same message. A statement that waits for an answer but asks no question gets missed. If the decision depends on a condition that is not met yet, ask now and put the condition in the question.
