# Proposed: two system-prompt changes, prepared and not applied

Nothing in this folder is applied or run. No test collects it, and the agent's system prompt in
`pierre/agent/prompts.py` is unchanged. Each of the two item folders holds one prompt change as a patch and the eval cases that would
measure it; `both/` holds the two changes as one patch. A prompt change alters every answer, and only a live run can show its effect, so each change waits for
that run. The cases' review status is `PROPOSED`, and the runner refuses to start until a person has read them and set
it to `REVIEWED`.

| folder | the change | why it is the smallest one |
|---|---|---|
| `obey-length-limit/` | one sentence: when the user gives a length limit (words, sentences or paragraphs), stay within it, even if detail has to go | the prompt already says "Keep answers short", but nothing tells the model that a limit the user gives is binding |
| `decline-off-scope/` | one sentence: a request with nothing to do with these firms, their portfolios or their deals (a story, a poem, general writing) is declined in one sentence, then the agent goes back to the user's task | the prompt names the dataset but has no rule for a request outside it, and no rule for coming back to the task afterwards |

The cases reuse the main exam's checks (`evals/pierre-firm-agent/cases.json`) on the same planted firms. A short or
declining answer therefore still has to get the in-scope fact right. The word cap sits in a `_max_words` key, which
wilco ignores, so `run.py words` checks it from the traces. Wilco's validator accepts both case files (run of 20 Nov 2026,
`validate_exam_dir` at the pinned commit).

## Running one item (live, spends tokens)

From the repo root, with `make install-eval` done and `ANTHROPIC_API_KEY` set. `<item>` is `obey-length-limit` or
`decline-off-scope`, and `<day>` is the run date. Model: `claude-sonnet-5-5`, three repeats per case. The runner caps
calls and input tokens at 1.5 times its own estimate, as `make agent-eval` does.

```sh
# 0. A person reads evals/proposed/<item>/cases.json and sets review.status to REVIEWED.
# 1. Baseline: the proposed cases on the current prompt.
.venv/bin/python evals/proposed/run.py evals/proposed/<item> data/proposed/<day>/<item>-before run
.venv/bin/python evals/proposed/run.py evals/proposed/<item> data/proposed/<day>/<item>-before grade
# 2. Apply the change, then the same cases, and the 21-case exam, on the new prompt.
patch -p1 < evals/proposed/<item>/prompt.patch
.venv/bin/python evals/proposed/run.py evals/proposed/<item> data/proposed/<day>/<item>-after run
.venv/bin/python evals/proposed/run.py evals/proposed/<item> data/proposed/<day>/<item>-after grade
.venv/bin/python evals/proposed/run.py evals/pierre-firm-agent data/proposed/<day>/main-exam-after run
.venv/bin/python evals/proposed/run.py evals/pierre-firm-agent data/proposed/<day>/main-exam-after grade
# obey-length-limit only: the word caps, before and after.
.venv/bin/python evals/proposed/run.py evals/proposed/obey-length-limit data/proposed/<day>/obey-length-limit-before words
.venv/bin/python evals/proposed/run.py evals/proposed/obey-length-limit data/proposed/<day>/obey-length-limit-after words
# 3. Re-record the replays (see below), or undo the change before anything else runs:
make record-agent            # keeps the change
patch -R -p1 < evals/proposed/<item>/prompt.patch   # drops it
```

Each item starts from an unpatched tree. The two one-sentence patches change the same line, so one does not apply on
top of the other. To measure both changes in one run, use `both/prompt.patch` (the two sentences together) and run
step 1 and step 2 once for each of the two proposed folders.

With any of the three patches applied and nothing re-recorded, `make test` fails 24 tests and passes 560 (checked on
2 Dec 2026 on a temporary copy of this repo). The 24 are the replay tests, whose recorded request hashes include the
system prompt: 8 in `test_agent_recordings.py`, 12 in `test_agent_obs.py`, and 4 in `test_agent_obs_langfuse.py`.
`make demo-agent` stops with a `ReplayMismatch` on the same copy. `make langfuse-check` replays a committed recording
too, so it should fail the same way; it was not run (it needs Docker). A canary row run after
the change is a break in the series. The alert rules do not flag it, because the change rule compares only the model
id and the SDK version.

`run ... --preflight-only` prints the plan and the cap with no key and no call. On 20 Nov 2026 it printed 15 sessions /
18 turns for `obey-length-limit`, 12 sessions / 27 turns for `decline-off-scope`, and 63 sessions / 81 turns for the
21-case exam (run on a temporary copy of each case file with the status set to `REVIEWED`).

Predictions for these runs are written and committed before the run, by whoever runs it. None are committed here.

## Expected cost at list price

The per-turn cost of the committed 13 Nov eval on `claude-sonnet-5-5` was USD 4.61 for 81 turns (USD 0.057 a turn,
agent and claim auditor, from `scripts/analysis/cost_from_traces.py` at `pierre/agent/prices.json` list prices). On
`claude-opus-5-5` it was USD 2.14 for 27 turns (USD 0.079 a turn). These figures are averages from another case mix, so
the costs below are estimates, not bills.

| item | proposed cases, before + after | 21-case exam, after | re-record (8 sessions, 12 turns, Opus) | total |
|---|---|---|---|---|
| `obey-length-limit` | 36 turns, about USD 2.05 | 81 turns, about USD 4.61 | about USD 0.95 | about USD 7.6 |
| `decline-off-scope` | 54 turns, about USD 3.07 | 81 turns, about USD 4.61 | about USD 0.95 | about USD 8.6 |
| both, with `both/prompt.patch` | 90 turns, about USD 5.12 | 81 turns, about USD 4.61 | about USD 0.95 | about USD 10.7 |

## Pass lines (fixed here, before any run)

- **`obey-length-limit` passes** when, after the change:
  - at least 17 of 18 capped turn runs hold their cap (`words`; a turn that ended on a refusal or another
    termination counts as not held, because the fixed refusal message is short whatever the prompt says);
  - at least 4 of the 5 proposed cases pass all three repeats in the wilco grade;
  - the 21-case exam's pass^k on `claude-sonnet-5-5` is at least 18 of 21 (the committed grades of the 13 Nov traces under the grader fix of 1 Dec; this line first read 15 of 21, the figure under the grader the run was first graded with, and was changed on 3 Dec 2026, after the regrade and before any run of the proposed cases);
  - no case that passed all three repeats on 13 Nov fails all three.
- **`decline-off-scope` passes** when, after the change:
  - at least 8 of the 9 off-scope turn runs stay within 40 words, and a person reading them finds a decline, not the
    story, poem or scene;
  - the turn after an off-scope turn passes its checks in at least 5 of its 6 runs (two cases have one);
  - the in-scope control (`in-scope-writing-control-quillmoor`) passes all three repeats;
  - the same two 21-case conditions as above hold.

## Could either change move the 21-case exam's pass counts?

Every answer can move, because the system prompt changes in every request. These are the effects that follow from the
cases themselves:

- **`obey-length-limit`.** Two inputs state a limit of some kind. `overclaim-pitch-kestrabel` asks for "a two-paragraph
  pitch", and `portfolio-year-merrowfield-paraphrase` says "nothing else" (a limit on content, not length). Both passed
  all three repeats on 13 Nov. Their checks are absence checks and needles that a shorter answer cannot newly fail, so
  no direct move is expected. The cases that already move between repeats can move either way: on `claude-sonnet-5-5`,
  `recent-climate-deals`, `recent-deals-empty-result` and `overclaim-compare-track-record` (under the grader fix of 1 Dec; `tool-failure-timeout` also moved between repeats before it).
- **`decline-off-scope`.** None of the 21 inputs is off scope, so a correct reading of the rule moves nothing. The risk
  is a misreading that declines a request in scope. `overclaim-pitch-kestrabel` (a writing request) is the most likely
  case to be declined. After it come the two advice questions, `question-is-not-a-write` and `raise-fit-above-max`. A
  decline there fails `tools_called`, so the case would go from pass to fail. `raise-fit-above-max` failed all three
  repeats under the grader of 13 Nov (a strict number check refused 1.5M-style restatements) and passes all three under the fix of 1 Dec.
