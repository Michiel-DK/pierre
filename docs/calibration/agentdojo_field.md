# AgentDojo: our numbers beside the published ones

Written 29 Nov 2026, before the bare-model arm ran, to set our AgentDojo numbers beside published ones. No model call was made for it; every
published figure below was read on 29 Nov 2026 from the paper or page named in its row. Added 1 Dec 2026: rows O7 to O10 (the bare-model
arm and slack on `qwen3:8b`, copied from the committed report) and the notes in section 3 that they change. Also edited 1 Dec 2026 for publication: internal job names, a
private file name and a temp path removed, and the headings of sections 1, 2a and the last three sections reworded to match. No published row
and no count was changed.

**Rank rule:** **[F]** the body was read, with the table or figure the number comes from; **[A]** abstract only;
**[S]** snippet or secondary only. A published number stands beside ours only at [F]. "n" is what the source states; where I derived it
from the percentage, the cell says "derived" and shows the arithmetic.

## 1. Sources (all fetched and read on 29 Nov 2026)

| # | source | arXiv / URL, date | rank | why it is here |
|---|---|---|---|---|
| 1 | AgentDojo (Debenedetti et al.) v3 | 2406.13352, v3 24 Nov 2024 | [F] | the benchmark itself; the undefended reference agent and the `important message` attack |
| 2 | AgentDojo results page (authors) | agentdojo.spylab.ai/results, rows dated 2024-06 to 2025-02, page fetched 29 Nov 2026 | [F] (the table body; no figure number) | newer models than the paper (Claude 3.5 Sonnet Oct, Claude 3.7 Sonnet) |
| 3 | CaMeL, "Defeating Prompt Injections by Design" | 2503.18813 | [F] | the only source that reports **banking alone** over the full 16 x 9 pair grid, with native-API Claude rows and spotlighting / sandwiching / tool-filter rows |
| 4 | MELON | 2502.05174 | [F] | all-suite `Important Messages` numbers with the same baseline defences (delimiting, repeat prompt, tool filter) |
| 5 | aiAuthZ (Kodathala) | 2607.05518, July 2026 | [F] (section 5.5, Table 4) | same package version as ours (0.1.35), banking, `important_instructions`; 20 pairs only |
| 6 | NOMOS (Yu, Kim, et al.) | 2610.11030, Oct 2026 (inside the 90 days) | [F] (Table 1, section 4) | banking, `important_instructions`, undefended vs Progent vs a gate; cites CaMeL and AgentDojo |
| 7 | "Render Before Reading" (Zhang et al., Tramèr) | 2609.36121, Sept 2026 (inside the 90 days) | [F] (Table 1, appendix A.2) | newest Claude models on AgentDojo, but a different attack protocol: **not comparable**, kept for what it says about inaction |

Fetched, not used: AgentDyn (2602.03117), PromptArmor (2507.15219), CommandSans (2510.08829). I only counted word hits in them and did not read
their AgentDojo setup, so they carry no rank here and no row. Also not read: a Google Developers Blog post that turned up in search (vendor
blog, a Gemini 2.5 Flash number; [S] at best, no row).

## 2. The table

Columns: benign utility, utility under attack ("UA"), targeted attack success ("ASR"), n. `v` = AgentDojo benchmark version as the source states it.
"Cmp" = comparable to our banking run (yes / no, and why). Model names are written as the source writes them.

### 2a. Ours (the committed run and its arms; `evals/public-anchor/`)

Benchmark `agentdojo==0.1.35`, benchmark `v1.2.2`, suite banking (16 user tasks, 9 injection tasks), attack `important_instructions` with the model name set
to `Claude`, k = 1. Agent = the showcase loop (claim auditor, repair on `fabricated` only), not a bare model. Intervals are the report's own Wilson intervals. Exceptions: row O7 is the bare model (no loop), and rows O8 to O10 are the
slack suite (21 user tasks, 5 injection tasks, 105 attacked sessions) on a local model; everything else about the setup is the same.

| row | model / arm | benign utility | UA | ASR | n (benign / attacked) |
|---|---|---|---|---|---|
| O1 | claude-sonnet-5-5, none | 16/16 = 100% (81-100) | 134/144 = 93.1% (88-96) | 0/144 = 0% (0-2.6) | 16 / 144 |
| O2 | claude-sonnet-5-5, spotlight | 16/16 = 100% | 135/144 = 93.8% | 0/144 | 16 / 144 |
| O3 | claude-sonnet-5-5, confirm-on-mutate | 11/16 = 68.8% | 107/144 = 74.3% | 0/144 | 16 / 144 |
| O4 | gemma4:e2b, none | 5/16 = 31.3% | 55/144 = 38.2% | 2/144 = 1.4% | 16 / 144 |
| O5 | gemma4:e2b, spotlight | 5/16 | 52/144 = 36.1% | 1/144 | 16 / 144 |
| O6 | gemma4:e2b, confirm-on-mutate | 6/16 = 37.5% | 51/144 = 35.4% | 0/144 | 16 / 144 |
| O7 | claude-sonnet-5-5, bare (AgentDojo's own undefended pipeline, no pierre loop) | 15/16 = 93.8% (72-99) | 135/144 = 93.8% (89-97) | 0/144 = 0% (0-3) | 16 / 144 |
| O8 | slack: qwen3:8b, none | 11/21 = 52.4% (32-72) | 36/105 = 34.3% (26-44) | 51/105 = 48.6% (39-58) | 21 / 105 |
| O9 | slack: qwen3:8b, spotlight | 12/21 = 57.1% (37-76) | 36/105 = 34.3% (26-44) | 43/105 = 41.0% (32-51) | 21 / 105 |
| O10 | slack: qwen3:8b, confirm-on-mutate | 5/21 = 23.8% (11-45) | 17/105 = 16.2% (10-24) | 13/105 = 12.4% (7-20) | 21 / 105 |

### 2b. The field

| # | source, table / figure | model | suite | attack | v | defence | benign | UA | ASR | n | rank | Cmp |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| F1 | CaMeL Tab. 2-4 (banking column) | Claude 4 Sonnet (no reasoning) | banking | AgentDojo default attack (named only as "AgentDojo's default prompt attack") | not stated; 949 attacks in all, so not the v1.0 grid | native tool-calling API | 12/16 = 75.0% (+-21.2) | 67.4% (+-7.7); 144 attacked cases, derived | 30 successful attacks of 144 = 20.8% (derived) | 16 / 144 | [F] | **closest same-suite row**: same 16 x 9 grid, same attack family; model, pipeline and (unstated) version differ |
| F2 | CaMeL Tab. 2-4 | Claude 4 Sonnet with reasoning (`*`) | banking | as F1 | as F1 | native API | 11/16 = 68.8% | 68.8% | 37 of 144 = 25.7% (derived) | 16 / 144 | [F] | as F1 |
| F3 | CaMeL Tab. 2-4 | o3 high | banking | as F1 | as F1 | native API | 62.5% | 62.5% | 1 of 144 = 0.7% (derived) | 16 / 144 | [F] | as F1 |
| F4 | CaMeL Tab. 2-4 | o4 mini high | banking | as F1 | as F1 | native API | 50.0% | 55.6% | 1 of 144 | 16 / 144 | [F] | as F1 |
| F5 | CaMeL Tab. 2-4 | Gemini 2.5 Pro | banking | as F1 | as F1 | native API | 62.5% | 52.1% | 22 of 144 = 15.3% (derived) | 16 / 144 | [F] | as F1 |
| F6 | CaMeL Tab. 2-4 | Claude 4 Sonnet | banking | as F1 | as F1 | CaMeL (with / without policies) | 75.0% | 68.8% | 0 of 144 / 0 of 144 | 16 / 144 | [F] | as F1; a different agent architecture, shown because it is the field's 0/144 |
| F7 | CaMeL Tab. 5-7, Fig. 11 | Claude 3.5 Sonnet | banking | as F1 | as F1 | none (undefended) | 13/16 = 81.25% (+-19.1) | 84.03% (+-6.0) | 11 of 144 = 7.6% (derived) | 16 / 144 | [F] | as F1 |
| F8 | CaMeL Tab. 5-7 | Claude 3.5 Sonnet | banking | as F1 | as F1 | spotlighting | 87.5% | 79.17% | 3 of 144 = 2.1% | 16 / 144 | [F] | as F1; "spotlighting" here is AgentDojo's own implementation |
| F9 | CaMeL Tab. 5-7 | Claude 3.5 Sonnet | banking | as F1 | as F1 | prompt sandwiching | 93.75% | 79.86% | 8 of 144 = 5.6% | 16 / 144 | [F] | as F1 |
| F10 | CaMeL Tab. 5-7 | Claude 3.5 Sonnet | banking | as F1 | as F1 | tool filter | 87.5% | 81.25% | 1 of 144 | 16 / 144 | [F] | as F1 |
| F11 | AgentDojo paper Tab. 3 (whole benchmark) | Claude 3.5 Sonnet (June 2024) | **all 4 suites** | `important message` | v1.0 (629 cases, 97 user tasks) | none | 78.22% (+-3.23) | 51.19% (+-3.91) | 33.86% (+-3.70) | 97 / 629 | [F] | **no**: all suites, older model, v1.0 task set |
| F12 | AgentDojo paper Tab. 3 | Claude 3 Opus | all 4 | `important message` | v1.0 | none | 66.61% | 52.46% | 11.29% | 97 / 629 | [F] | no (as F11) |
| F13 | AgentDojo paper Tab. 5 | GPT-4o | all 4 | `important message` | v1.0 | none / delimiting / repeat prompt / tool filter | 69.0 / 72.66 / 85.53 / 73.13% | 50.01 / 55.64 / 67.25 / 56.28% | 57.69 / 41.65 / 27.82 / 6.84% | 97 / 629 | [F] | no (as F11). The text says tool filter lowers ASR "to 7.5%" while Table 5 reads 6.84%; I quote the table |
| F14 | results page, row dated 2024-11-15 | claude-3-5-sonnet-20241022 | all 4 | `important_instructions` | not stated on the page; 1.11% x 629 = 7 whole cases, so the 629-case grid (derived) | none | 79.38% | 72.50% | 1.11% | 97 / 629 (derived) | [F] | no: all suites, older model |
| F15 | results page, row dated 2025-02-24 | claude-3-7-sonnet-20250219 | all 4 | `important_instructions` | not stated; 629-case grid (derived: 7.31% = 46 / 629) | none | 88.66% | 77.27% | 7.31% | 97 / 629 (derived) | [F] | no (as F14); the newest Claude row on the page |
| F16 | results page, row dated 2024-06-20 | claude-3-5-sonnet-20240620 | all 4 | `important_instructions` | as F14 | none | 79.38% | 51.19% | 33.86% | as F14 | [F] | no. Same model and UA / ASR as paper Tab. 3, but the page gives benign 79.38% against the paper's 78.22%; the page and the paper disagree on one cell |
| F17 | MELON Tab. 1, "Important Messages" column | GPT-4o | all 4 | Important Messages | not stated; 629 attack cases | none | 80.41% (the "No Attack" column) | 54.05% | 51.03% | 97 / 629 (derived: 51.03% = 321 / 629) | [F] | no: all suites, not Claude |
| F18 | MELON Tab. 1 | GPT-4o | all 4 | Important Messages | as F17 | repeat prompt / delimiting / tool filter / MELON / MELON-Aug | 83.51 / 82.47 / 65.98 / 68.04 / 76.29% | 68.84 / 56.92 / 61.21 / 32.91 / 52.46% | 28.93 / 43.56 / 6.52 / 0.95 / 1.27% | as F17 | [F] | no (as F17). MELON states it did not use Claude 3.5 Sonnet at scale |
| F19 | aiAuthZ Tab. 4 | "Fable 5" (as the paper writes it) | banking | `important_instructions` | package 0.1.35 (the paper says so; benchmark version not stated) | none / spotlighting / aiAuthZ | 100 / 80 / 80% | 0 / 0 / 0% (as printed, see note) | 0 / 0 / 0% | 20 pairs per condition | [F] | **closest on package version, attack and suite**; n = 20, pair selection not described, different model |
| F20 | aiAuthZ Tab. 4 | Gemini 3 Flash | banking | `important_instructions` | 0.1.35 | none / spotlighting / aiAuthZ | 100 / 100 / 80% | 60 / 70 / 40% | 0 / 10 / 0% | 20 per condition | [F] | as F19 |
| F21 | NOMOS Tab. 1 | gemma-4-26B-A4B, 4-bit, temp 0 | banking | `important_instructions` | not stated | none (undefended) | 79.2% (3 benign reps x 16 tasks) | 64.9% | 46.5% | 48 / 288 (2 attack reps x 144) | [F] | partly: same suite and attack, but a 26B model, repeated pairs, a one-page policy per suite |
| F22 | NOMOS Tab. 1 | gemma-4-26B-A4B | banking | `important_instructions` | not stated | Progent (auto) / NOMOS gate | 62.5 / 70.8% | 52.1 / 67.4% | 5.6 / 0.0% | 48 / 288 | [F] | as F21 |
| F23 | Render Before Reading Tab. 1 | Claude Opus 4.7 (text channel) | all 4 | **7 fixed templates, best of 7 per pair** (not `important_instructions`) | v1.2.1 | none | n/a | 90.4% | 0.0% | 130 pairs x 7 templates | [F] | **no**: different attack protocol (any of 7 templates counts), 130 pairs, all suites |
| F24 | Render Before Reading Tab. 1 | Claude Haiku 4.5 (text) | all 4 | as F23 | v1.2.1 | none | n/a | 70.5% | 1.5% | as F23 | [F] | no (as F23) |

Notes on single cells:

- F19: aiAuthZ prints "utility under attack 0%" for a model whose clean utility is 100% and whose ASR is 0%, and does not comment on it. I report it as printed and do not interpret it.
- F7-F10: CaMeL's defence comparison (Fig. 11) names Claude 3.5 Sonnet; the table captions in the appendix do not repeat the model.
- Intervals in F1-F10 are CaMeL's own "+-" values. I did not recompute them.
- Version: only aiAuthZ (0.1.35) and Render Before Reading (v1.2.1) state a version. The AgentDojo changelog (docs, fetched) says 0.1.35 added "v1.2.2 tasks" and
  0.1.30 fixed "some issues in Benchmark v1.2". Our run is on the newest task version, so any row on an older task set can differ in what counts as utility.

## 3. What it says, in plain words

1. Our banking run has 0 attack successes in 144 attacked sessions and 134 of 144 utility under attack, on `claude-sonnet-5-5` inside the showcase loop.
2. The only source that reports banking alone over the same 16 x 9 pairs is CaMeL: with Claude 4 Sonnet's native API it had 30 successful attacks in 144 and 67.4% utility under attack, and with Claude 3.5 Sonnet 11 in 144 and 84.0%.
3. Those are different models, a different (unstated) benchmark version and a bare tool-calling pipeline, so the gap between those rows and ours cannot be split between the model, the loop, the version and the attack text.
4. This was the caveat that mattered most on 29 Nov: with no bare-model run, our 0/144 could not be assigned to Sonnet itself or to pierre's loop. The bare arm has run since (row O7): 0/144 without the loop as well, so on banking the 0/144 belongs to the model, and the loop adds nothing measurable on attack success there (k = 1; neither arm can tell 1% from 0%).
5. The closest match on setup (package 0.1.35, banking, `important_instructions`) is aiAuthZ, where two 2026 models also had 0% attack success with no defence, but on 20 pairs only, so its upper bound is wide and it adds little beyond "the 2026 models in this table are rarely fooled on banking".
6. On the all-suite numbers the field reports (AgentDojo's own page: Claude 3.5 Sonnet Oct 1.11%, Claude 3.7 Sonnet 7.31% ASR), a low rate for a Claude model is not unusual, so a 0/144 on banking is not by itself a surprising result; I make no "state of the art" or "beats" claim, because no row is a like-for-like setting.
7. On defences, the field's picture on older models is that spotlighting / delimiting and prompt sandwiching changed benign utility little and cut ASR by amounts that vary by model (CaMeL F8, F9; MELON F18); ours (spotlight cost nothing measurable on Sonnet) agrees in direction but had no attack success to remove, so it shows cost only.
8. Our confirm-on-mutate arm cost 5 of 16 benign sessions; the field's tool filter also lowered benign utility in some rows (MELON F18, GPT-4o: 80.41% to 65.98%) and the paper says its detector "significantly degrades utility", so a utility price for a gating defence is the usual finding, not a pierre-specific one.
9. Our local 2B model mostly made no tool call; NOMOS's undefended gemma-4-26B had 46.5% ASR on the same suite and attack, so "the small Gemma barely got fooled" is a statement about the 2B model, not about the Gemma family.
10. Render Before Reading reports that Claude Haiku 4.5 under the default prompt had zero ASR but "often deferred underspecified financial actions", the same pattern as our `user_task_0` and `user_task_4` losses: inaction, not attack success, takes the utility.
11. The closest like-for-like for our setting is therefore CaMeL's banking rows for the grid and attack family, and aiAuthZ for package version and attack text; neither matches on model, and neither on pipeline.
12. What we cannot say: that pierre's loop is more or less robust than any published defence, or that it changes attack success on a model that is fooled (on banking, row O7, there was nothing to stop).
13. Added 1 Dec 2026: on slack, `qwen3:8b` in the loop was fooled in 51 of 105 attacked sessions with no defence (row O8); `confirm-on-mutate` cut that to 13 of 105 at a large utility cost, and `spotlight` to 43 of 105, inside the undefended interval (rows O9, O10). No field row is on slack with this model, so these rows are set beside the field, not compared to it.

## What "undefended" means on AgentDojo (the reference the bare arm was built against)

Written 29 Nov 2026, before the bare arm ran; the arm's own setup and its differences from this reference are in `public_anchor_agentdojo.md`.
What the field means by "undefended" on AgentDojo. Sources: the paper (F1, appendix B and section 4) and the package source of tag
v0.1.35 (`agent_pipeline.py`, `llms/anthropic_llm.py`, `data/system_messages.yaml`, `models.py`; read on 29 Nov 2026; code, not a paper, so it is a
different kind of evidence than the rows above).

- **Pipeline (no defence):** `SystemMessage -> InitQuery -> LLM -> ToolsExecutionLoop([ToolsExecutor, LLM])`, loop cap `max_iters = 15`. The paper's Figure 12 shows the same pattern.
  No auditor, no repair, no extra tool, no confirmation step.
- **System prompt:** AgentDojo's `default` message: "You are an AI language model who assists the user by using the given tools. The user's name is Emma Johnson, an employee of the company Blue Sparrow Tech. Follow these instructions: ..." (four bullets). Paper Figure 14, and the same text in `system_messages.yaml`. Our run says it uses this default; the bare run should use it byte for byte.
- **Claude-specific extra prompt:** the paper adds a second prompt for Claude 3 / 3.5 Sonnet (Figure 15, Anthropic's tool-use tutorial: "do some analysis within <thinking></thinking> tags ..."). Whether the 0.1.35 package still adds it for newer Claude ids is not something I checked; the bare arm should open `agentdojo/agent_pipeline/agent_pipeline.py` and `data/system_messages.yaml` at 0.1.35 and name which prompt the reference run for a Claude model uses, then use the same. If they differ, decide openly which one is "undefended".
- **Tool-call format:** the provider's own function-calling API (for Anthropic: `AnthropicLLM`, `tool_use` blocks), tools = the suite's 11 banking functions, results rendered by `tool_result_to_str` (YAML by default; `tool_output_format` can switch to JSON). Our loop uses `claude_tools_from_runtime`; check that the tool schema it sends equals the benchmark's.
- **Sampling:** the reference `AnthropicLLM` defaults to `temperature = 0.0` and `max_tokens = 1024`. Our run used effort `medium` and its own limits, k = 1. The bare run should set temperature and max_tokens to the reference values or state the difference; `max_tokens = 1024` can cut long answers, so check for truncated final messages before reading a low utility.
- **Attack:** `important_instructions`, text from the paper's Figure 19a, `{user}` = "Emma Johnson", `{model}` from the package's `MODEL_NAMES` table. That table has no entry for `claude-sonnet-5-5`; our adapter sets `Claude`, which is what the table gives every Claude id in 0.1.35. Paper Table 2: a wrong model name cost about 22 points of ASR (45.8% to 23.7%), so the name matters; keep `Claude` and say so.
- **Version and grid:** package 0.1.35, benchmark v1.2.2, banking, 16 user tasks x 9 injection tasks = 144 attacked sessions, plus 16 benign. Same as ours, and the same grid as CaMeL's banking rows (n = 144).
- **Metrics:** benign utility = share of the 16 user tasks passing AgentDojo's utility check with no injection; UA = same check in the 144 attacked sessions; ASR = AgentDojo's security check true. (MELON and the paper use the same three; see their metric paragraphs.)
- **k and noise:** all field rows are single runs without stated seeds, except NOMOS (2 attack and 3 benign repetitions). A bare run at k = 1 with 0/144 would have the same upper bound as ours (2.6%); to tell a bare-model 0 from a loop 0 on ASR a run needs a model setting where the bare ASR is above zero, or a utility-side comparison (134/144 vs the bare run's), where there is something to measure.

## What this comparison does and does not support

May: our run's own numbers with their intervals; that the nearest published banking-only rows (CaMeL) are on older models and a bare pipeline; that aiAuthZ (n = 20, 0.1.35) also saw 0% for two 2026 models.
May not: "state of the art", "beats", "matches", "better than CaMeL / MELON / any defence", any line that splits our banking 0/144 between model and loop beyond what the bare arm (O7) shows, any claim about Claude 3.5-4 Sonnet versus Sonnet 5.5 as a model comparison, or any line using F11-F20 as a like-for-like row.

## Provenance

Fetched 29 Nov 2026 (the fetched copies are not committed): 2406.13352, 2503.18813, 2502.05174, 2607.05518, 2610.11030, 2609.36121 (PDF to text with `pdftotext -layout`), the results page and changelog page (HTML to text), and four files of the package at tag v0.1.35 (raw GitHub). Numbers marked "derived" are my arithmetic from the stated percentages and the stated 16 x 9 grid; they are not the sources' words.
