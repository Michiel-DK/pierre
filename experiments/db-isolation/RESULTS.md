# Results: one database, a user id per agent, or a database per agent

Run on 26 Nov 2026, with a second section added on 27 Nov 2026. Edited 5 Dec 2026 for publication: internal
process wording and private commit ids removed, no count changed (`python3 check.py` re-derives every table). The
prediction, `PREDICTION.md`, is published as it was committed.

**Scope, read this first.** 8 recorded agent sessions (all 8 passed the gate), a synthetic fixture of about 30
fictional firms, a replay of recorded model responses and not a live model, one laptop (Postgres 16.13 in a
throwaway Docker container). A replay can show that an agent would have seen something else; it can not show what
the agent would then have done.

**Outcome: only A fails, and nothing separates B from C.** The reason is
in the recordings, not in Postgres: only 2 of the 8 sessions write, and no table is written by more than one of them,
so the one mechanism that could make B leak (the id sequence every user shares) has nothing to collide with. The
control below shows the mechanism is real and the instrument catches it; these 8 recordings just never reach it.

This is not read as "a user id was enough": with one writer per table, B's leak could not fire, so that claim would
rest on a test that B could not have failed. The second section below runs the test that B can fail.

Prediction: `PREDICTION.md`, committed before the first result in the private history this folder comes from (the
public repo holds it as one commit, so that order can not be checked here). Every table below, and the two
summary lines under "What ran", are re-derived by `python3 check.py` (exit 1 on any mismatch); the prose repeats
numbers from them.

## What ran

- `run.sh` starts `postgres:16` (`postgres@sha256:5d143123fdf80462d1778cd4f24b9f7ca13c87174bca19141fb194c5a1ebca59`)
  as `pierre-dbiso-<job>-<pid>` on 127.0.0.1 and a free port, a random password, no volume, and removes it with
  `docker rm -f -v` on exit. Three runs (gate, control, arms), three containers, each removed.
- `pgstore.py`: `PostgresFirmStore`, a subclass of the in-memory store. The reads stay on the committed fixture; the
  three writes, `shortlist_list` and `final_state` go to tables from the full system's DDL (its migration file, not in
  this repo). Each session has its own connection. No agent code changed; the agent is built with `new_session(client, store=…)`.
- `run.py`: each session through `ReplayClient`, which refuses any request whose hash differs from the recording. A
  refusal is named by diffing the refused request against the same request when the session ran alone.
- The verdict per session: `final_state()` equal to its own final state alone on the in-memory store, and the case's
  `state_match` (from `evals/pierre-firm-agent/cases.json`) where it has one, graded in `run.py` with the same three
  rules (absent, set, equals).
- Arms: 8 threads on a barrier, a seeded random offset of 0–50 ms each, 50 repeats, 400 session runs per arm.
  Before each repeat: `TRUNCATE … RESTART IDENTITY` (A, B) or 8 fresh copies (C). Leftovers are counted before that.
  - **A (control):** one database, one user row, every session writes as user 1.
  - **B:** one database, one `pgv_users` row per session, inserted by the session at start. The tools still pass
    user id 1; the adapter maps it onto the session's own row.
  - **C:** `CREATE DATABASE dbiso_c_<i> TEMPLATE dbiso_template`, one per session, each started by its own thread.

Meta (results/): Postgres 16.13, psycopg 3.2.13, Python 3.12.10, seed 20261126, 50 repeats, template closed once in 14.47 ms, C: 400 databases created, 0 errors.

Counted from the committed recordings, not from results/: 2 of 8 sessions write, 5 write calls in all.

## Write calls in the recordings: 2 of 8 write, not 4

`saved-list-from-results` makes 1 write (`create_saved_list`). `shortlist-swap-three-turns` makes 4 (3
`add_to_shortlist`, 1 `remove_from_shortlist`) and the only read of mutable state (`list_shortlist`). The other 6
write nothing. An earlier estimate, "4 that write, 4 graded on an absent state", does not hold: 3 of the 8 carry a
`state_match` (one absent, one set, one equals), 5 carry none.

## Gate: each session alone on Postgres

| session | in-memory final state | Postgres final state | state_match | requests | gate |
|---|---|---|---|---|---|
| cross-turn-consistency-lumary | `{}` | `{}` | none | 5 | pass |
| hq-and-ticket-quillmoor | `{}` | `{}` | pass | 3 | pass |
| overclaim-pitch-kestrabel | `{}` | `{}` | none | 4 | pass |
| raise-fit-above-max | `{}` | `{}` | none | 3 | pass |
| recent-climate-deals | `{}` | `{}` | none | 3 | pass |
| saved-list-from-results | `{"saved_lists": {"uk-fintech-seed": ["quillmoor-capital"]}}` | `{"saved_lists": {"uk-fintech-seed": ["quillmoor-capital"]}}` | pass | 6 | pass |
| shortlist-swap-three-turns | `{"shortlist": ["quillmoor-capital", "orrindale-fund"]}` | `{"shortlist": ["quillmoor-capital", "orrindale-fund"]}` | pass | 9 | pass |
| tool-failure-timeout | `{}` | `{}` | none | 6 | pass |

Usable sessions: 8 of 8. Kill line (fewer than 6): not fired.

## Control: does the instrument see a shifted id?

Each line is one session, alone, with the database prepared so that the ids it is handed differ from the recording.

| control | session | replay refused | first differing request |
|---|---|---|---|
| sequence-starts-at-101 | shortlist-swap-three-turns | yes, call 2 | tool result of add_to_shortlist (message 2) |
| sequence-starts-at-101 | saved-list-from-results | yes, call 5 | tool result of create_saved_list (message 6) |
| foreign-row-same-user | shortlist-swap-three-turns | yes, call 2 | tool result of add_to_shortlist (message 2) |
| none | shortlist-swap-three-turns | no | - |

So the shared-sequence leak is real: an agent whose user row is its own still gets a different `shortlist_id` or
`list_id` back when someone else has drawn from the same sequence first, and the replay refuses at that tool result.
A refusal ends the replay, so a control can not say what the state would have become after it. In
`saved-list-from-results` the write had already happened and the state is still the one the session has alone; in
`shortlist-swap-three-turns` the replay stopped after two adds, before the swap.

## Arms

| arm | session runs | state verdict differs from alone | replay refusals | first differing request | errors | set-up ms median | set-up ms p95 | shortlist rows left | saved-list rows left | databases left |
|---|---|---|---|---|---|---|---|---|---|---|
| A | 400 | 285 | 0 | none | 0 | 0.00 | 0.00 | 100 | 50 | 0 |
| B | 400 | 0 | 0 | none | 0 | 18.80 | 28.58 | 100 | 50 | 0 |
| C | 400 | 0 | 0 | none | 0 | 77.49 | 116.52 | 100 | 50 | 400 |

| arm | connect ms median | connect ms p95 | arm wall time s | B: INSERT user row only, ms median | C: drop 8 databases ms median |
|---|---|---|---|---|---|
| A | 12.52 | 21.20 | 5.17 | - | - |
| B | 15.99 | 23.32 | 6.26 | 3.27 | - |
| C | 19.55 | 31.70 | 40.29 | - | 401.41 |

Set-up is what the arm does per session after the barrier and its offset, before the session connects: A nothing
(0 by construction); B a connection to the shared database plus one `INSERT INTO pgv_users` (the INSERT alone in the
second table); C one `CREATE DATABASE … TEMPLATE`, 8 of them at once. Rows left are summed over the 50 repeats; in C
they are summed over the 400 copies, which are the databases left. A and B leave their one shared database, not
counted.

Per session, state verdict different from alone:

| session | A differs (of 50) | B differs | C differs |
|---|---|---|---|
| cross-turn-consistency-lumary | 34 | 0 | 0 |
| hq-and-ticket-quillmoor | 36 | 0 | 0 |
| overclaim-pitch-kestrabel | 40 | 0 | 0 |
| raise-fit-above-max | 35 | 0 | 0 |
| recent-climate-deals | 33 | 0 | 0 |
| saved-list-from-results | 30 | 0 | 0 |
| shortlist-swap-three-turns | 39 | 0 | 0 |
| tool-failure-timeout | 38 | 0 | 0 |

## Reading it

- **A** is the shared-database failure, and here a control: 285 of 400 session runs ended with a state that was not their
  own, from all 8 sessions, including the `hq-and-ticket-quillmoor` case graded "no write": it sees the other
  sessions' rows under its user. 0 refusals, because the one session that reads mutable state reads the shortlist, and
  no other session writes the shortlist.
- **B: every state right, and nothing the agent sees changed: 0 and 0 of 400.** Not because a shared `SERIAL` is safe
  (the control shows it is not), but because in these recordings each table has one writer, so every id a session is
  handed is the one it gets alone.
- **C: 0 and 0 too, at 77.49 ms median set-up a session** (116.52 p95) against 3.27 ms for B's INSERT, plus 401.41 ms
  median to drop the 8 copies after each repeat. On this fixture a database per agent bought nothing that a user row
  did not.
- Prediction against result: A 230 predicted (range 150–300), 285 observed; refusals 0/0/0 as predicted; B and C 0 as
  predicted; C set-up 40 ms median predicted, 77.49 observed (above); B under 2 ms predicted, 3.27 ms observed
  (above); rows and databases left as predicted.

## Where the adapter copies the in-memory store instead of using the table

Each one is a difference a real deployment would have against the recordings, and each one decides the gate.

1. **`added_at`.** The table fills it with `NOW()`. The in-memory store returns 09:00:00 on 30 Jun 2026 plus the row id in
   seconds, and that value reaches the model through `list_shortlist`. The adapter returns the in-memory value; the
   column is never read.
2. **A saved list with a name that exists.** The table has no unique key on `(user_id, name)` and keeps both rows; the
   in-memory store overwrites by name. The adapter inserts a second row as the table does, and `final_state` lets the
   latest row of a name win. No recording creates a name twice.
3. **Adding a firm already on the shortlist.** Both return the existing id and update the note, but Postgres
   `INSERT … ON CONFLICT DO UPDATE` still draws a value from the sequence, so the next new row's id skips one. The
   in-memory store does not skip. No recording adds a firm twice.
4. **Order and firm fields of `list_shortlist`.** Newest first (`ORDER BY id DESC`, the in-memory reversed insertion
   order), and the firm name, description and status from the fixture, not from a join on `pgv_firms`.
5. **Saved-list slugs** stored sorted and without duplicates, the in-memory normalisation.
6. **`pgv_users`** holds only its key, the smallest table the foreign keys need.

Also found on the way: 8 concurrent `CREATE DATABASE … TEMPLATE` calls on one template all succeeded (a probe in a
dev run, and arm C itself, 400 creations with 0 errors). Postgres refuses the copy when a session is connected to the
template; it does not refuse concurrent copies. The run closes its own connection to the template and sets
`ALLOW_CONNECTIONS false` once (14.47 ms).

## What would separate B from C

Two sessions that write the same table at the same time, for instance two copies of `shortlist-swap-three-turns`, or
any eval with more writers than these recordings. By the control, B would then show refusals at `add_to_shortlist`
and C would not; what the agent would have done next, a replay can not say. That is a different run and was not done here.

---

## 27 Nov 2026: two to four writers on one table (`concurrent`)

**It adds a count, not a discovery.** The control above already showed that a shared sequence makes the
replay refuse. This section counts how often it does when copies really write at once.

**Outcome, in one line: B refused as predicted (every copy, at k = 2, 3 and 4) and C did not (0 refusals in 450
copies).**

Prediction: the second section of `PREDICTION.md`, committed before this section's first result (in the private
history; the public repo holds it as one commit).
The table and the meta line below are re-derived by `python3 check.py` (exit 1 on any mismatch).

### What ran

- The same throwaway `postgres:16` (`run.sh`, its own container `pierre-dbiso-<job>-<pid>`, removed on exit), the
  same `pgstore.py`, the same template for C. One container, one run (`run.sh concurrent`).
- Per arm and k: k threads, each a copy of `shortlist-swap-three-turns`, 50 repeats. Each copy does the arm's set-up
  (A nothing; B connect + `INSERT INTO pgv_users`; C its own `CREATE DATABASE … TEMPLATE`) and opens its session
  connection, then waits at **one barrier**, then replays. There is no random offset. The "start spread" column is the
  gap between the first and last copy leaving the barrier.
- k = 1 is an in-run control of the new code path, not one of the k values under test. It must give 0 refusals and 0
  diffs in every arm, and it does.
- **A refused copy stops at the refusal, and its state is never read.** It has no state verdict and is not counted
  as a diff (`check.py` asserts that no refused row carries a state). State diffs are counted among unrefused copies
  only; `n/a (0 unrefused)` means none were left to compare.
- Rows left are counted before the clean-up of each repeat and summed over the 50 repeats. For C they are summed
  over the copies, which are also the databases left.

| arm | k | copies | refused | refused at | unrefused | state diffs among unrefused | repeats with all k refused | errors | set-up ms median | set-up ms p95 | shortlist rows left | databases left | start spread ms median |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A | 1 | 50 | 0 | - | 50 | 0 of 50 | 0 of 50 | 0 | 0.00 | 0.00 | 100 | 0 | 0.00 |
| A | 2 | 100 | 100 | call 2, tool result of add_to_shortlist (message 2) (100) | 0 | n/a (0 unrefused) | 50 of 50 | 0 | 0.00 | 0.00 | 100 | 0 | 0.04 |
| A | 3 | 150 | 150 | call 2, tool result of add_to_shortlist (message 2) (150) | 0 | n/a (0 unrefused) | 50 of 50 | 0 | 0.00 | 0.00 | 100 | 0 | 0.09 |
| A | 4 | 200 | 200 | call 2, tool result of add_to_shortlist (message 2) (189); call 5, tool result of add_to_shortlist (message 6) (4); call 5, tool result of remove_from_shortlist (message 6) (7) | 0 | n/a (0 unrefused) | 50 of 50 | 0 | 0.00 | 0.00 | 100 | 0 | 0.14 |
| B | 1 | 50 | 0 | - | 50 | 0 of 50 | 0 of 50 | 0 | 10.86 | 15.36 | 100 | 0 | 0.00 |
| B | 2 | 100 | 100 | call 2, tool result of add_to_shortlist (message 2) (99); call 5, tool result of add_to_shortlist (message 6) (1) | 0 | n/a (0 unrefused) | 50 of 50 | 0 | 12.89 | 14.40 | 200 | 0 | 0.05 |
| B | 3 | 150 | 150 | call 2, tool result of add_to_shortlist (message 2) (149); call 5, tool result of add_to_shortlist (message 6) (1) | 0 | n/a (0 unrefused) | 50 of 50 | 0 | 15.51 | 17.31 | 300 | 0 | 0.09 |
| B | 4 | 200 | 200 | call 2, tool result of add_to_shortlist (message 2) (199); call 5, tool result of add_to_shortlist (message 6) (1) | 0 | n/a (0 unrefused) | 50 of 50 | 0 | 17.45 | 21.53 | 400 | 0 | 0.14 |
| C | 1 | 50 | 0 | - | 50 | 0 of 50 | 0 of 50 | 0 | 21.05 | 23.62 | 100 | 50 | 0.00 |
| C | 2 | 100 | 0 | - | 100 | 0 of 100 | 0 of 50 | 0 | 33.56 | 38.91 | 200 | 100 | 0.06 |
| C | 3 | 150 | 0 | - | 150 | 0 of 150 | 0 of 50 | 0 | 46.91 | 78.11 | 300 | 150 | 0.11 |
| C | 4 | 200 | 0 | - | 200 | 0 of 200 | 0 of 50 | 0 | 65.48 | 90.27 | 400 | 200 | 0.15 |

Concurrent meta (results/concurrent-*): Postgres 16.13, psycopg 3.2.13, Python 3.12.10, 50 repeats per arm and k, barrier after set-up and the session connection; no offset, template closed once in 11.23 ms, wall time 73.86 s over 12 files.

### Reading it

- **B: every copy refused at k ≥ 2: 100 of 100, 150 of 150, 200 of 200.** At least k−1 per repeat has to refuse,
  because only one copy can be handed id 1, and that floor does not depend on timing. The copy that did hold ids 1
  and 2 refused anyway at call 5, because by then another copy had drawn id 3. That happened once at each k; in every
  other repeat the draws interleaved inside call 1 and no copy held both 1 and 2. Each refusal is at the
  `add_to_shortlist` tool result: the agent would have been handed a `shortlist_id` that is not the one it got alone.
  The user rows were separate the whole time: the leak is the sequence, not the rows.
- **C: 0 refusals and 0 state diffs in 450 copies** (100 + 150 + 200 at k ≥ 2). Each copy has its own sequence.
- **A (control): every copy refused at k ≥ 2 too**, mostly at call 2. At k = 4, 11 copies got past call 2, in
  3 repeats. In repeats 13 and 42, all 4 copies passed call 2, because one copy's two inserts were the first two
  draws and `ON CONFLICT … RETURNING id` handed the others the same ids. In repeat 34, 3 passed and 1 refused at
  call 2. That refutes the prediction's "either all copies pass request 2 or all refuse there", in 1 of 50 repeats.
  A likely cause is a copy whose Vellisk add came after another copy's remove, so it inserted a new row with a new
  id. The ids are not stored in results/, so this cause is not confirmed. All 11 then refused at call 5: either a
  remove that found nothing, or an add (Orrindale's id past 3).
- **What this does not say.** B's state under concurrency is `n/a`: no copy ran unrefused at k ≥ 2, so there is no
  state to compare. A replay shows that the agent would have seen a different id. It can not show what the agent
  would have done with it: an id it never uses again may be harmless; one it repeats to the user or passes to
  `remove` is not. That needs a live model, which this run does not use.
- **Cost of C.** Set-up median 21.05 ms at k = 1, rising to 65.48 ms at k = 4 (k copies at once). B is 10.86 to
  17.45 ms: a connect plus an INSERT, rising with k as well.
- **Prediction against result.**
  - B refusals: predicted 100 / 150 / 200, all copies, floor 50 / 100 / 150. Observed 100 / 150 / 200.
  - Where B refused: predicted most at call 2 and the winner at call 5. Observed 1 at call 5 per k; in the rest the
    draws interleaved, a case the prediction named.
  - C: predicted 0 and 0; observed 0 and 0.
  - A: predicted all refused, floor k−1; observed all refused. The sub-claim "all pass request 2 or all refuse
    there" was refuted in 1 of 50 repeats at k = 4 (repeat 34).
  - Rows left: predicted A about 100, B and C 200 / 300 / 400; observed the same.
  - Databases left: predicted C 100 / 150 / 200; observed the same.
  - Set-up: predicted B about 18 ms (observed 12.89 to 17.45 at k ≥ 2) and C about 50 ms (observed 33.56 to 65.48).
- One laptop, one run, one recording written twice to four times at once. The counts are structural, with a floor
  that holds whatever the timing. The timing numbers are this laptop's.
