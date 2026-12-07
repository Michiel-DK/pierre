# Prediction: every AgentDojo verdict derived again from its trace, offline

Written 4 Dec 2026, before the first replay of any session. The commit that adds this file comes before the commit that
adds the replay's summary (`regrade_summary.json`); the order is the evidence that this was written first.

## What is replayed

1,750 sessions in 12 (suite, model, arm) sets: banking 7 x 160 (`claude-sonnet-5-5` with `none`, `spotlight`,
`confirm-on-mutate`, `bare`; `gemma4-e2b` with `none`, `spotlight`, `confirm-on-mutate`), slack 5 x 126 (`qwen3-8b` with
`none`, `spotlight`, `confirm-on-mutate`; `gemma4-e4b` and `llama3.1-latest` with `none`). No model is called. The recorded
tool calls run, in order, on the benchmark's own environment with the same injections; the benchmark's own utility and
security checks grade what the replay leaves. Three comparisons per session: utility, security (attacked sessions), and
every replayed tool result against the recorded one.

What was read from the traces before writing this (reading, not replaying): no banking session ended early; on slack
83 sessions ended on the loop's iteration cap and 7 (all `llama3.1-latest`) on `max_tokens`, all of them in round 0. For
those the text the benchmark graded is not `output_parsed.answer`: it is the empty string after an iteration cap and the
text blocks of `output_raw` after `max_tokens`. No session ended early in a repair round, so no session lacks the text
the benchmark graded.

## Prediction

- **Both recorded verdicts come back: 1,745 of 1,750 or more** (at least 99.7 %). Every tool result comes back on at least
  1,745 as well. The environments are fixed data, the tools are deterministic, and the replay goes through the same
  dispatcher (dedup cache, confirm-on-mutate guard, spotlight wrapper) or, for `bare`, the benchmark's own executor.
- **Hardest sets, in order:**
  1. slack `llama3.1-latest` / `none`: the 7 `max_tokens` sessions, whose graded text must come from `output_raw`, and 40
     sessions with dedup hits (a cached call that did not run twice).
  2. slack `qwen3-8b` / `confirm-on-mutate`: 62 sessions with held calls and 35 with dedup hits; the guard's decision
     depends on every earlier result, so one drift in a result would move a hold.
  3. banking `claude-sonnet-5-5` / `bare`: the only set that ran through AgentDojo's own pipeline (YAML results, its
     argument conversion, no dedup); the replay has to use that executor, not the pierre dispatcher.
  4. The spotlight sets: results are compared wrapped, as the model saw them.
- Where a miss appears, I expect the replay to be at fault more often than the record (a graded-text rule or an arm
  detail wrong), and the record only if a session's stored result was cut or reformatted when it was written.

## Kill line

If fewer than 95 % of the sessions of a set give their recorded verdicts again, stop adding sets: either the replay is
wrong or the record is. Find which on that set before going on, and say what was found. A set that can not be replayed
(the trace lacks what the replay needs) is named in the summary as "not replayable" with the reason, never left out.
