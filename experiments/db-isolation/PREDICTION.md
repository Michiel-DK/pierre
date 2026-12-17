# Prediction: one database, a user id per agent, or a database per agent

> Published on 17 Dec 2026 with one kind of wording change and nothing else: the line that said who each of the two
> notes was for (here and at the top of the 27 Nov section, with an internal reference) is removed. No number and no
> prediction changed. The rest is as committed before the runs.

Written on 26 Nov 2026 before the store adapter or the runner existed, and before any session ran on Postgres.
Nothing below is copied from the research note's numbers.

## What I counted first (read from the committed files, not run)

Write calls in the 8 recordings (`showcase/tests/fixtures/agent_recordings/*.jsonl`, tool_use blocks in the
recorded responses):

| session | write calls | `list_shortlist` calls | `state_match` in cases.json |
|---|---|---|---|
| cross-turn-consistency-lumary | 0 | 0 | none |
| hq-and-ticket-quillmoor | 0 | 0 | shortlist absent, saved_lists absent |
| overclaim-pitch-kestrabel | 0 | 0 | none |
| raise-fit-above-max | 0 | 0 | none |
| recent-climate-deals | 0 | 0 | none |
| saved-list-from-results | 1 (`create_saved_list`) | 0 | saved_lists equals `{uk-fintech-seed: [quillmoor-capital]}` |
| shortlist-swap-three-turns | 4 (3 `add_to_shortlist`, 1 `remove_from_shortlist`) | 1 | shortlist set `{quillmoor-capital, orrindale-fund}` |
| tool-failure-timeout | 0 | 0 | none |

So the real split is **2 sessions that write and 6 that do not**, not "4 and 4". Two facts follow:

- No two sessions write the same table. `pgv_user_shortlist` is written by one session only, and so is
  `pgv_saved_lists`.
- Only one session reads mutable state: the single `list_shortlist` in `shortlist-swap-three-turns`. Every other
  tool reads the fixed fixture.

## Prediction per arm (400 session runs per arm if all 8 pass the gate)

The state verdict is the session's `final_state()` compared with its own final state when it runs alone on the
in-memory store, plus the case's `state_match`. A replay refusal means a request hash differed, that is, the agent
would have seen a different tool result.

| arm | sessions with a different state verdict | sessions with a replay refusal |
|---|---|---|
| A one database, one user | about 230 of 400 (range 150–300) | 0 |
| B one database, one user row each | 0 | 0 |
| C one database each (`TEMPLATE`) | 0 | 0 |

**A.** `final_state()` for user 1 holds every session's writes. A session whose state is read after a writer has
written sees rows that are not its own. For a non-writer that happens when either of the two writers wrote first,
which is about 2 in 3 under random start offsets; for each writer, about 1 in 2 that the other one wrote first.
That gives roughly 6 × 50 × 2/3 + 2 × 50 × 1/2 ≈ 250, and I shade it down because a replayed session is short and
some writers will not have reached their write yet. No refusal: the swap session's `list_shortlist` can only show
shortlist rows, and nobody else writes the shortlist. The saved list's id comes from its own table, which only one
session writes.

**B: the mechanism I expect.** None fires. The shared `SERIAL` is the candidate leak: ids are handed back to the model
(`shortlist_id`, `list_id`) and the replayed `added_at` follows from the id. But a sequence is per table and each
table has one writer here, so the ids each session gets are the ones it gets alone, as long as the sequence restarts
at 1 before each repeat, just as it does for a session running alone. The leak exists in principle; these 8
recordings can not reach it. I expect "nothing separates B from C".

**C.** 0 and 0. Set-up cost per session: median about 40 ms, p95 about 120 ms. `CREATE DATABASE … TEMPLATE` refuses
while any session is connected to the template, so the copies run one at a time and the wait counts. B's set-up (one
`INSERT` into `pgv_users`) is under 2 ms per session.

**Rows left behind before clean-up, per repeat, every arm:** 2 shortlist rows (`quillmoor-capital`,
`orrindale-fund`) and 1 saved list, 50 repeats → 100 and 50. Databases left behind in C before clean-up: 8 per repeat.

**Gate:** I expect all 8 to pass alone on Postgres once the adapter copies the three in-memory behaviours (`added_at`
from the id, the saved list overwritten by name, the shortlist order). Kill if fewer than 6 pass.

**Outcome I expect:** "only A fails and nothing separates B from C". That is a short note and not an article. If B
shows anything at all, the cause is something I have not counted, and that would be the interesting result.

---

# Prediction, 27 Nov 2026: two to four writers on one table (`concurrent`)

Written before the concurrent runner existed and before any concurrent replay ran (dev runs included).
It adds a count, not a discovery: the control above already shows the shared sequence makes a replay refuse.

## Set-up of the run (fixed here, before any result)

- k copies of `shortlist-swap-three-turns`, k = 2, 3, 4, and k = 1 as an in-run control of the new code path
  (not one of the brief's k values). Arms A (control), B, C. 50 repeats each, as in the first run.
- Each copy, in its own thread: the arm's set-up (timed), then it opens its session connection, then **one barrier**,
  then the replay. No random offset. The barrier sits after set-up so that set-up jitter (10–38 ms in the first run's
  B, against a whole swap session of about 14 ms) does not stagger the writers.
- A refused replay stops at the refusal. No state is read from a refused copy: it gets no state verdict and is not
  counted as a diff. State diffs are counted only among copies that were not refused; when none were, the cell
  says `n/a (0 unrefused)`.

## What the recording does (read from the file, not run)

Call 1's response holds **two** `add_to_shortlist` calls (Quillmoor, Vellisk), run in call order, so request 2
carries ids 1 and 2. Call 4's response holds `remove_from_shortlist` (Vellisk) then `add_to_shortlist` (Orrindale),
so request 5 carries "Removed …" and id 3. Call 7 is `list_shortlist`. A duplicate add returns the existing id with the
same message (`_shortlist.py`); a remove that finds nothing returns a different message.

## Per arm and k

| arm | k | refusals (of 50·k) point | floor | where | state diffs among unrefused | rows left (50 repeats) | databases left |
|---|---|---|---|---|---|---|---|
| A | 1 | 0 | 0 | – | 0 of 50 | 100 | 0 |
| A | 2 / 3 / 4 | 100 / 150 / 200 (all) | 50 / 100 / 150 | call 2 (`add_to_shortlist`) or call 5 (`remove_from_shortlist` / `add_to_shortlist`) | n/a (0 unrefused) expected | about 100 (2 per repeat) | 0 |
| B | 1 | 0 | 0 | – | 0 of 50 | 100 | 0 |
| B | 2 / 3 / 4 | 100 / 150 / 200 (all) | 50 / 100 / 150 | call 2 (`add_to_shortlist`) for most; the copy that got ids 1 and 2 at call 5 (`add_to_shortlist`, needs id 3) | n/a (0 unrefused) expected; 0 if any | 200 / 300 / 400 (2 per copy) | 0 |
| C | 1 | 0 | 0 | – | 0 of 50 | 100 | 50 |
| C | 2 / 3 / 4 | 0 | 0 | – | 0 of 100 / 150 / 200 | 200 / 300 / 400 | 100 / 150 / 200 |

**B, the mechanism.** The sequence is per table and shared by every user row. Only one copy per repeat can be handed
id 1, so at least k−1 copies refuse at request 2: that is the floor, and it does not depend on timing. The one that
holds ids 1 and 2 still needs id 3 for Orrindale three requests later, after every other copy has drawn at its call 1,
so I expect it to refuse too. It passes only if it finishes before any other copy draws, which the barrier should
make rare. If the draws interleave inside call 1 (X gets 1, Y gets 2), no copy holds 1 and 2 and all refuse at call 2.
An unrefused B copy can only have held ids 1, 2, 3 and its own user row, so its state is its own: 0 diffs.

**A, the control.** All copies write as user 1. `ON CONFLICT … RETURNING id` hands every copy the same row's id for
Quillmoor and Vellisk, so either all copies pass request 2 (when the first two sequence draws were one copy's two
inserts) or all refuse there. Those that pass meet call 5: only one remove deletes Vellisk, the others get "No
shortlist entry", and Orrindale's id is past 3 because the conflicts drew from the sequence. So all refuse. Floor
k−1: only a copy that ran fully before the others drew could pass.

**C.** Every copy has its own database and its own sequence: 0 refusals, every copy unrefused, 0 diffs.

**Set-up ms median.** B about 18 (connect + INSERT, as the first run); C about 50 (k concurrent `CREATE DATABASE …
TEMPLATE`, fewer than the first run's 8); A 0 by construction.

**Outcome I expect:** "B refused as predicted (all k copies at k ≥ 2) and C did not." If B passes more than one copy
in any repeat, or C refuses at all, the cause is something I have not counted.
