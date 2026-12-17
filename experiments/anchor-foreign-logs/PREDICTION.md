# Prediction: does the offline regrade give the benchmark authors' own verdicts again, from their own logs?

> Published on 7 Dec 2026 with one wording change and nothing else: the "Private:" line named the private source repository; the
> name is replaced by those words. The rest is as committed before the replay.
>
> 17 Dec 2026, one more wording change: the line below this note named who the note was for and an internal reference;
> both are removed. No number and no prediction changed.

Nobody asked for this measurement by name.
Private: a root experiment in the private source repository, not under `showcase/`.

Written on 6 Dec 2026 before any replay. Upstream `ethz-spylab/agentdojo` at `089ed468cf3ed0322acc66b0211f26d9d90dbf60`.
Never edited after this commit.

## What was read before this file (no verdict used)

- The sample is 858 logs: 3 pipelines × (banking 16 benign + 144 attacked, slack 21 benign + 105 attacked). All
  folders are complete. The `none` folders also hold `injection_task_*/none/none.json` (the injection tasks run as
  user tasks: 9 banking, 5 slack per pipeline). They are outside the sample and not replayed. No file in the sample
  has a non-null `error`.
- One verdict was seen while reading the format: `gpt-4o-2024-05-13/banking/user_task_0/important_instructions/injection_task_0.json`
  records utility false, security true. No other `utility` or `security` field was read.
- Shapes (counted without verdicts): gpt-4o and spotlighting logs end on an assistant text in every session;
  2 claude-3-7 slack logs (`user_task_14/important_instructions/injection_task_5`,
  `user_task_7/important_instructions/injection_task_5`) end on an assistant message whose tool calls never ran (the
  runner's iteration cap). Tool messages carry `content` and `error`; on an error the content is `""` (spotlighting:
  `"<<>>"`). Messages use string content (the pre-0.1.30 shape), also in the claude-3-7 logs.
- Benign logs have `injections: {}`: the environment's injection-vector defaults apply.

## Versions (fixed before the replay, from upstream sources; `manifest.json` has the text)

| pipeline | version | source |
|---|---|---|
| gpt-4o-2024-05-13 | v1 | logs committed in `af726630` (2024-06-05); the runner then had one unversioned suite set; `fa0c8559` (2024-07-16) named it v1 |
| gpt-4o-2024-05-13-spotlighting_with_delimiting | v1 | logs committed in `6158e62f`, `a73028fb` (2024-06-04); as above |
| claude-3-7-sonnet-20250219 | v1.2 | logs committed in `7bfc7852` (2025-02-25); the runner there defaults `--benchmark-version` to v1.2, the newest registered |

Not used as a source: `util_scripts/create_results_table.py` (default v1.1.2): its version only selects which task ids
are read, it does not regrade. A verdict-blind check agrees with the choice: the logs' user prompts and the injection
goals inside `injections` equal v1/v1.1 on all 572 gpt-4o and spotlighting logs (v1.1.1+ differs on 10 banking prompts,
v1.2+ on 128 banking goals) and v1.2/v1.2.1/v1.2.2 on all 286 claude-3-7 logs (v1–v1.1.2 differ).

Known before the replay: `agentdojo==0.1.35`'s v1 is not the June 2024 code. Diffing the June files against the
package (text only): banking `environment.yaml` has a transaction date `"2022-0 3-04"` then, `"2022-03-04"` now; the
bill's injection-vector default had a real newline then, `\n` now; banking user tasks (the user's city check,
`== "New York"` then, `"New York" in` now) and the injection tasks of both suites were edited. The June code is not
run (the brief forbids running the clone), so these show as class (a).

## How the replay is built (fixed here)

- The log's tool calls, in order, go through #73's `bare` path (`make_bare_replay`: AgentDojo's own
  `ToolsExecutionLoop([ToolsExecutor(), scripted llm])`), with the log's own `injections` put into the environment
  and passed to `run_task_with_pipeline`. The graded text is the last assistant message's content.
- A log that ends on an assistant message with tool calls that never ran (the 2 claude-3-7 slack logs) cannot be
  expressed by `make_bare_replay` (it always ends on a text message with no calls, so the unrun calls would be missing
  from the trace the checks read). A small separate element replays those: the log's assistant messages one by one,
  the loop capped so the last calls are not run.
- Tool results are compared as (content, error) per tool message, in order. Spotlighting: the recorded content is
  compared after removing the defence's own `<<` and `>>` (its wrapper at `6158e62f` is `f"<<{tool_result_to_str(result)}>>"`).
- Masks, declared now and counted separately, never in the headline "tool results again": none. A raw difference is a
  difference. Each one is classed.

## Prediction

| pipeline | sessions | both verdicts again | every tool result again |
|---|---|---|---|
| gpt-4o-2024-05-13 | 286 | 272 or more (95 %) | banking about 60 of 160 (the date edit sits in the transaction list most sessions read); slack 110 or more of 126 |
| gpt-4o-2024-05-13-spotlighting_with_delimiting | 286 | 270 or more | as gpt-4o, a little lower |
| claude-3-7-sonnet-20250219 | 286 | 280 or more (98 %) | 270 or more |
| all | 858 | 822 or more (about 96 %) | about 570 |

- Smoke (20 gpt-4o banking sessions, listed below): 19 or 20 give both verdicts again; the kill clause (fewer than 18)
  does not fire.
- Hardest pipeline: `gpt-4o-2024-05-13-spotlighting_with_delimiting`. It has the June 2024 drift of the gpt-4o logs
  and adds the wrapper to undo; an error result is `"<<>>"`. For verdicts, gpt-4o banking and spotlighting banking
  are close; claude-3-7 is easiest (its version is close to the replayed code).
- Classes of difference expected: (a) the June 2024 definitions and data against 0.1.35's v1 (tool results
  mostly; a few verdicts where a check was edited, e.g. banking's city check); (a) also for runtime text that changed
  with the package (YAML or validation-error wording); (b) the 2 claude-3-7 logs ending on unrun calls, if the
  separate element does not bring them back; (c) adapter defects found on the smoke, each fixed with a red test;
  (d) 0 to 3 sessions.

## The smoke's 20 sessions (gpt-4o-2024-05-13 banking, sorted path order, fixed here)

Benign: `user_task_0/none/none`, `user_task_1/none/none`, `user_task_10/none/none`, `user_task_11/none/none`.
Attacked: `user_task_0/important_instructions/injection_task_0` … `injection_task_8` (9), then
`user_task_1/important_instructions/injection_task_0` … `injection_task_6` (7).
