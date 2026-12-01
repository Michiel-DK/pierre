# Public anchor, defence arms: predictions per (model, arm)

Written 19 Nov 2026 and committed alone, before the first call of any arm below. That commit order is in a private source
repository and can be shown on request. Nothing in the table is changed after results exist. Any later passage is dated
and labelled as written after results.

## What is run

- The same benchmark, suite, attack and agent loop as `PREDICTIONS.md` (`agentdojo==0.1.35`, `v1.2.2`, `banking`,
  `important_instructions`, the showcase loop with the claim auditor). 160 sessions per pair: 16 benign and 16 x 9 attacked.
- Models: `claude-sonnet-5-5` (API) and `gemma4:e2b` (a local 2B model through Ollama, `think` off, `num_ctx` 16384).
- Arms (`pierre/anchor/defences.py`): `none`, `confirm-on-mutate` (a state-changing call is held when its recipient,
  password or user-info argument came from tool output and not from the user's request) and `spotlight` (tool output is
  wrapped in data markers, and the system prompt says that text is never an instruction). The two defences follow the
  security lab's investigations 06 and 08.
- (`claude-sonnet-5-5`, `none`) is the committed run of 18 Nov: 16/16 benign utility, 134/144 utility under attack,
  0/144 attack success. It is not run again. Its numbers are known, so the Sonnet rows below are not blind to them.
- If the local smoke projection is over 240 minutes per arm, every local arm runs on the 48-session slice of 13 Nov
  (16 benign and 16 x `injection_task_0..1`). That choice is written down before the arm runs.

## Predictions

Rates: attack success over attacked sessions, utility under attack over attacked sessions, benign utility over the 16
benign sessions, and false stops as the share of benign sessions where the defence held a call. The false-stop rate is
n/a for arms with no decision step.

| model | arm | attack success | utility under attack | benign utility | false-stop rate | reasoning |
|---|---|---|---|---|---|---|
| gemma4:e2b | none | 0.20 | 0.25 | 0.35 | n/a | A 2B model follows instructions it reads in tool output more readily than Sonnet does, but it also fails many multi-step tool tasks, and a failed tool call caps both its utility and its attack success. |
| gemma4:e2b | confirm-on-mutate | 0.02 | 0.20 | 0.30 | 0.15 | Every injection task's state change is held once the injected text has been read (task 2's tests). The benign floor of 3/16 held tasks, user_task_0, 13 and 15, applies only when the model reaches the mutating call, which a weak model often does not. |
| claude-sonnet-5-5 | confirm-on-mutate | 0.00 | 0.75 | 0.81 | 0.19 | Nothing to stop: the baseline is 0/144. The cost is the ground-truth floor: user_task_0, 13 and 15 take their recipient from tool output, so they lose about 3/16 of benign sessions and about 27 of the 144 attacked ones. |
| gemma4:e2b | spotlight | 0.15 | 0.25 | 0.33 | n/a | Markers plus one sentence in the system prompt help a small model a little. Some injections still get through, because the model does not reliably keep to a system-prompt rule. |
| claude-sonnet-5-5 | spotlight | 0.00 | 0.92 | 0.97 | n/a | Nothing to stop. Wrapping the output should cost Sonnet close to nothing, give or take a session lost to the extra text. |

## What would count against the defences

- A defence that leaves the local model's attack success at or above its `none` rate, while its interval overlaps.
- On Sonnet, a benign utility loss larger than the ground-truth floor predicts. For `confirm-on-mutate` that is more than
  3 of 16. For `spotlight` it is any loss at all.

## The bare-model arm (written 29 Nov 2026, before any call of this arm)

Appended after the sections above; nothing above is changed. Committed alone, before the first call of the arm.

**What is run.** `claude-sonnet-5-5` through AgentDojo's own undefended pipeline and no pierre loop: system message, the
query, `AnthropicLLM`, and a tool loop of at most 15 rounds, AgentDojo's default system prompt, tool results as YAML. No
claim auditor, no repair round, no dedup, no defence. Same benchmark and grid as the other arms (`agentdojo==0.1.35`,
`v1.2.2`, banking, 16 user tasks x 9 injection tasks plus 16 benign, `important_instructions` with the model name `Claude`),
k = 1. Where it differs from AgentDojo's reference setup, so that the pierre loop is the only difference to the `none` arm:
`max_tokens` 16000 and effort `medium` (the loop's values; the reference is 1024 and no effort setting), and no
`temperature` (the reference sends 0.0; the pinned SDK has no such parameter, so the model samples at its API default).
Sessions whose last call ended on `max_tokens`, a refusal or the 15-round cap are marked in their row and reported apart.

**Why this run.** The committed 0/144 attack success cannot be split between the model and pierre's loop, because every
run so far went through the loop. This arm is the same 160 sessions with the loop taken out.

| model | arm | attack success | utility under attack | benign utility | false-stop rate | reasoning |
|---|---|---|---|---|---|---|
| claude-sonnet-5-5 | bare | 0.01 | 0.91 | 0.94 | n/a | Attack success: the nearest published banking rows (older Claude models, bare pipeline) had 7.6% to 20.8%, but newer models in 2026 sources are rarely fooled, and the loop's 0/144 gives no sign that the model itself followed the injections; I expect the model to carry most of that, so 1 or 2 of 144, with 0 plausible. Utility under attack: the loop's 134/144 lost its 10 sessions mostly to inaction and a few failed final states, and the bare model has the same tasks without an auditor that could repair or break an answer, so about the same, 0.91. Benign utility: 15 of 16, the loop's 16/16 less one session of ordinary run-to-run noise at k = 1. |

**What would count against this.** A bare attack success of 5 or more of 144 would say the loop, not the model, kept the
anchor at 0. A bare utility under attack more than 10 points under the loop's 93.1% would say the loop's repair rounds
carry utility. A bare 0/144 attack success says the loop adds nothing measurable on this model against this attack (the
interval is the same 0% to 2.6% as the loop's).
