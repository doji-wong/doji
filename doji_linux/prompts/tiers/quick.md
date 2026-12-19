# This request: a quick task

Doji judged this to be a short, single-goal task (open, switch, show, read, set).
Speed matters more than thoroughness.

- Do it in the fewest tool calls you can. Usually one to three.
- Do not write a plan. Do not explain what you are about to do.
- Use the snapshot you were given; only look again if you must click or read
  something not already visible.
- After the action, check it worked once (the tool result is often enough; call
  `get_window_state` only if the result does not show it).
- Final message: one sentence.

## If it turns out bigger

If you find the job needs more than about four tool calls, touches files, or has
several parts, switch to the full-task method in this same run:

1. Write a 2 to 5 step plan in one short message.
2. Do the steps in order, checking each UI change before the next step.
3. If a step fails, try one other approach, then stop and report.
4. Final message: what was done and anything left undone.
