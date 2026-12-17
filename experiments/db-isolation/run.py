"""Runner for the db-isolation experiment: the gate, then arms A, B and C. No model call: every session is a replay.

Started by run.sh, which owns the throwaway Postgres container and passes its address in DBISO_HOST / DBISO_PORT /
DBISO_PASSWORD. The password is never written to results/.

    run.sh gate            each session alone on the in-memory store and on Postgres -> results/gate.jsonl
    run.sh arms            the gate again in memory (for the request bodies), then A, B, C -> results/arm-*.jsonl
    run.sh concurrent      k copies of shortlist-swap-three-turns at once, per arm -> results/concurrent-*-k*.jsonl
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import random
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

HERE = Path(__file__).resolve().parent
SHOWCASE = HERE.parents[1]  # the root that holds pierre/ and tests/
sys.path.insert(0, str(SHOWCASE))
sys.path.insert(0, str(HERE))

import psycopg  # noqa: E402

from pierre.agent.backend import InMemoryFirmStore  # noqa: E402
from pierre.agent.factory import RECORDINGS_DIR, case_inputs, load_cases, new_session  # noqa: E402
from pierre.agent.replay import ReplayClient, ReplayMismatch  # noqa: E402
from pgstore import DDL, PostgresFirmStore  # noqa: E402

RESULTS = Path(os.environ.get("DBISO_RESULTS") or HERE / "results")  # dev runs point this at a temp dir
SESSIONS = sorted(
    p.name[: -len(".jsonl")]
    for p in RECORDINGS_DIR.glob("*.jsonl")
    if not p.name.endswith(".trace.jsonl") and p.name != "record_log.jsonl"
)
SHARED_DB = "dbiso_shared"
TEMPLATE_DB = "dbiso_template"
REPEATS = 50
SEED = 20261126
MAX_OFFSET_S = 0.050


# ---------------------------------------------------------------- connections

def dsn(db: str) -> str:
    return (
        f"host=127.0.0.1 port={os.environ['DBISO_PORT']} user=postgres "
        f"password={os.environ['DBISO_PASSWORD']} dbname={db} connect_timeout=10"
    )


def connect(db: str) -> Any:
    return psycopg.connect(dsn(db), autocommit=True)


def make_schema(db: str) -> None:
    with connect(db) as conn:
        for stmt in DDL:
            conn.execute(stmt)


def reset_shared(conn: Any) -> None:
    conn.execute("TRUNCATE pgv_user_shortlist, pgv_saved_lists, pgv_users RESTART IDENTITY CASCADE")


def count_rows(conn: Any) -> Dict[str, int]:
    return {
        "shortlist": conn.execute("SELECT count(*) FROM pgv_user_shortlist").fetchone()[0],
        "saved_lists": conn.execute("SELECT count(*) FROM pgv_saved_lists").fetchone()[0],
    }


# ---------------------------------------------------------------- one session

class CapturingReplay(ReplayClient):
    """A ReplayClient that keeps a copy of every request body, so a refusal can be named by the tool result that changed."""

    def __init__(self, path: Path) -> None:
        super().__init__(path)
        self.requests: List[Dict[str, Any]] = []

    def _call(self, role: str, kwargs: Dict[str, Any]) -> Dict[str, Any]:
        self.requests.append(copy.deepcopy(kwargs))
        return super()._call(role, kwargs)


def grade_state_match(state: Dict[str, Any], spec: Optional[Dict[str, Any]]) -> Optional[bool]:
    """The case's session.state_match, graded here (wilco grades it in the eval; this is the same three rules)."""
    if not spec:
        return None
    for key, rule in spec.items():
        value = state.get(key)
        if rule.get("absent"):
            if value:
                return False
        elif "set" in rule:
            if value is None or set(value) != set(rule["set"]):
                return False
        elif "equals" in rule:
            if value != rule["equals"]:
                return False
        else:
            raise ValueError(f"unknown state_match rule {rule!r}")
    return True


def _tool_names(messages: List[Dict[str, Any]]) -> Dict[str, str]:
    names = {}
    for m in messages:
        if isinstance(m.get("content"), list):
            for b in m["content"]:
                if isinstance(b, dict) and b.get("type") == "tool_use":
                    names[b["id"]] = b["name"]
    return names


def first_difference(alone: Optional[Dict[str, Any]], seen: Dict[str, Any]) -> str:
    """Name the first place a refused request differs from the same request when the session ran alone."""
    if alone is None:
        return "a request the session never made alone"
    for key in sorted(set(alone) | set(seen)):
        if key != "messages" and alone.get(key) != seen.get(key):
            return f"request field {key}"
    a_msgs, s_msgs = alone.get("messages", []), seen.get("messages", [])
    names = _tool_names(s_msgs)
    for i, (a, s) in enumerate(zip(a_msgs, s_msgs)):
        if a == s:
            continue
        a_blocks = a["content"] if isinstance(a.get("content"), list) else [a.get("content")]
        s_blocks = s["content"] if isinstance(s.get("content"), list) else [s.get("content")]
        for a_b, s_b in zip(a_blocks, s_blocks):
            if a_b == s_b:
                continue
            if isinstance(s_b, dict) and s_b.get("type") == "tool_result":
                return f"tool result of {names.get(s_b.get('tool_use_id'), '?')} (message {i})"
            text = s_b.get("text", "") if isinstance(s_b, dict) else str(s_b)
            if "shortlist" in text or "saved" in text:
                return f"message {i} text mentioning the user's lists (auditor context)"
            return f"message {i} ({s.get('role')})"
        return f"message {i} block count"
    return "message count"


def run_session(
    case_id: str,
    store: Any,
    alone_requests: Optional[List[Dict[str, Any]]] = None,
    read_state_on_refusal: bool = True,
) -> Dict[str, Any]:
    case = load_cases()[case_id]
    client = CapturingReplay(RECORDINGS_DIR / f"{case_id}.jsonl")
    session = new_session(client, store=store)
    refusal = None
    t0 = time.perf_counter()
    try:
        for text in case_inputs(case):
            session.ask(text)
        client.assert_exhausted()
    except ReplayMismatch as exc:
        idx = len(client.requests) - 1
        where = None
        if alone_requests is not None and client.requests:
            where = first_difference(
                alone_requests[idx] if idx < len(alone_requests) else None, client.requests[idx]
            )
        refusal = {"call": idx + 1, "error": str(exc)[:200], "first_difference": where}
    run_ms = (time.perf_counter() - t0) * 1000
    if refusal and not read_state_on_refusal:  # concurrent run: a refused session's rows are never read
        return {
            "session": case_id,
            "refusal": refusal,
            "n_requests": len(client.requests),
            "run_ms": round(run_ms, 3),
            "_requests": client.requests,
        }
    state = store.final_state()
    return {
        "session": case_id,
        "final_state": state,
        "state_match": grade_state_match(state, (case.get("session") or {}).get("state_match")),
        "refusal": refusal,
        "n_requests": len(client.requests),
        "run_ms": round(run_ms, 3),
        "_requests": client.requests,
    }


def verdict(row: Dict[str, Any], baseline_state: Dict[str, Any]) -> bool:
    """True when the state verdict is the alone one: final_state equals the in-memory alone state and state_match holds."""
    return row["final_state"] == baseline_state and row["state_match"] is not False


def public(row: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in row.items() if not k.startswith("_")}


# ---------------------------------------------------------------- gate

def in_memory_baseline() -> Dict[str, Dict[str, Any]]:
    return {s: run_session(s, InMemoryFirmStore()) for s in SESSIONS}


def gate(write: bool) -> Dict[str, Any]:
    base = in_memory_baseline()
    make_schema(SHARED_DB)
    rows = []
    with connect(SHARED_DB) as admin:
        for s in SESSIONS:
            reset_shared(admin)
            uid = admin.execute("INSERT INTO pgv_users DEFAULT VALUES RETURNING id").fetchone()[0]
            with connect(SHARED_DB) as conn:
                pg = run_session(s, PostgresFirmStore(conn, uid), base[s]["_requests"])
            mem = base[s]
            reasons = []
            if mem["refusal"]:
                reasons.append(f"refused on the in-memory store: {mem['refusal']['error']}")
            if pg["refusal"]:
                reasons.append(f"refused on Postgres at call {pg['refusal']['call']}: {pg['refusal']['first_difference']}")
            if pg["final_state"] != mem["final_state"]:
                reasons.append(f"final state differs: {pg['final_state']} vs {mem['final_state']}")
            if pg["state_match"] != mem["state_match"]:
                reasons.append(f"state_match differs: {pg['state_match']} vs {mem['state_match']}")
            rows.append(
                {
                    "kind": "gate",
                    "session": s,
                    "in_memory": public(mem),
                    "postgres": public(pg),
                    "pass": not reasons,
                    "reasons": reasons,
                }
            )
        reset_shared(admin)
    if write:
        RESULTS.mkdir(exist_ok=True)
        out = RESULTS / "gate.jsonl"
        if out.exists():
            raise SystemExit(f"{out} exists; results are never regenerated")
        out.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows))
    for r in rows:
        print(f"gate {r['session']:34s} {'pass' if r['pass'] else 'DROP'} {'; '.join(r['reasons'])}")
    return {"base": base, "rows": rows}


# ---------------------------------------------------------------- arms

def run_arm(arm: str, usable: List[str], base: Dict[str, Dict[str, Any]], c_lock: bool) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    create_lock = threading.Lock()
    for rep in range(REPEATS):
        rng = random.Random(f"{SEED}-{arm}-{rep}")
        offsets = {s: rng.uniform(0, MAX_OFFSET_S) for s in usable}
        barrier = threading.Barrier(len(usable))
        out: Dict[str, Dict[str, Any]] = {}

        if arm in ("A", "B"):
            with connect(SHARED_DB) as admin:
                reset_shared(admin)
                if arm == "A":
                    admin.execute("INSERT INTO pgv_users DEFAULT VALUES")  # the one demo user, id 1
        admin_conns = {s: connect("postgres") for s in usable} if arm == "C" else {}

        def worker(s: str, i: int) -> None:
            rec: Dict[str, Any] = {"setup_wait_ms": 0.0}
            try:
                barrier.wait(timeout=60)
                time.sleep(offsets[s])
                t0 = time.perf_counter()
                if arm == "A":
                    db, uid = SHARED_DB, 1
                    t1 = time.perf_counter()
                elif arm == "B":
                    db = SHARED_DB
                    with connect(SHARED_DB) as c:
                        t_conn = time.perf_counter()
                        uid = c.execute("INSERT INTO pgv_users DEFAULT VALUES RETURNING id").fetchone()[0]
                    t1 = time.perf_counter()
                    rec["setup_connect_ms"] = round((t_conn - t0) * 1000, 3)
                else:
                    db, uid = f"dbiso_c_{i}", 1
                    if c_lock:
                        create_lock.acquire()
                    tw = time.perf_counter()
                    try:
                        admin_conns[s].execute(f"CREATE DATABASE {db} TEMPLATE {TEMPLATE_DB}")
                    finally:
                        if c_lock:
                            create_lock.release()
                    t1 = time.perf_counter()
                    rec["setup_wait_ms"] = round((tw - t0) * 1000, 3)
                rec["setup_ms"] = round((t1 - t0) * 1000, 3)
                tc = time.perf_counter()
                with connect(db) as conn:
                    rec["connect_ms"] = round((time.perf_counter() - tc) * 1000, 3)
                    r = run_session(s, PostgresFirmStore(conn, uid), base[s]["_requests"])
                rec.update(r)
            except Exception as exc:  # recorded, never swallowed: a row with an error counts as a failure
                rec.update({"session": s, "error": f"{type(exc).__name__}: {exc}"[:300]})
            out[s] = rec

        threads = [threading.Thread(target=worker, args=(s, i)) for i, s in enumerate(usable)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=120)

        # leftovers, counted before the clean-up
        if arm in ("A", "B"):
            with connect(SHARED_DB) as admin:
                left = count_rows(admin)
            dbs_left = 0
        else:
            left = {"shortlist": 0, "saved_lists": 0}
            with connect("postgres") as pgc:
                names = [r[0] for r in pgc.execute("SELECT datname FROM pg_database WHERE datname LIKE 'dbiso_c_%'")]
            dbs_left = len(names)
            for name in names:
                with connect(name) as c:
                    for k, v in count_rows(c).items():
                        left[k] += v
            t_drop = time.perf_counter()
            with connect("postgres") as pgc:
                for name in names:
                    pgc.execute(f"DROP DATABASE {name} WITH (FORCE)")
            drop_ms = (time.perf_counter() - t_drop) * 1000
            for c in admin_conns.values():
                c.close()
        for s in usable:
            rec = out.get(s, {"session": s, "error": "thread did not finish"})
            rec.pop("_requests", None)
            row = {
                "kind": "arm",
                "arm": arm,
                "repeat": rep,
                "offset_ms": round(offsets[s] * 1000, 3),
                **rec,
            }
            if "error" not in rec:
                row["state_same_as_alone"] = verdict(rec, base[s]["final_state"])
            rows.append(row)
        rows.append(
            {
                "kind": "repeat",
                "arm": arm,
                "repeat": rep,
                "rows_left": left,
                "databases_left": dbs_left,
                **({"drop_ms": round(drop_ms, 3)} if arm == "C" else {}),
            }
        )
    return rows


# ---------------------------------------------------------------- concurrent writers (27 Nov 2026)

SWAP = "shortlist-swap-three-turns"


def run_concurrent(arm: str, k: int, base: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    """k copies of the swap session per repeat. Set-up and the session connection come before one barrier, so the
    copies start their replays together; no random offset. A refused copy's state is never read."""
    rows: List[Dict[str, Any]] = []
    for rep in range(REPEATS):
        barrier = threading.Barrier(k)
        out: Dict[int, Dict[str, Any]] = {}
        if arm in ("A", "B"):
            with connect(SHARED_DB) as admin:
                reset_shared(admin)
                if arm == "A":
                    admin.execute("INSERT INTO pgv_users DEFAULT VALUES")  # the one demo user, id 1
        admin_conns = {i: connect("postgres") for i in range(k)} if arm == "C" else {}

        def worker(i: int) -> None:
            rec: Dict[str, Any] = {"copy": i}
            conn = None
            try:
                t0 = time.perf_counter()
                if arm == "A":
                    db, uid = SHARED_DB, 1
                elif arm == "B":
                    db = SHARED_DB
                    with connect(SHARED_DB) as c:
                        t_conn = time.perf_counter()
                        uid = c.execute("INSERT INTO pgv_users DEFAULT VALUES RETURNING id").fetchone()[0]
                    rec["setup_connect_ms"] = round((t_conn - t0) * 1000, 3)
                else:
                    db, uid = f"dbiso_c_{i}", 1
                    admin_conns[i].execute(f"CREATE DATABASE {db} TEMPLATE {TEMPLATE_DB}")
                rec["setup_ms"] = round((time.perf_counter() - t0) * 1000, 3)
                tc = time.perf_counter()
                conn = connect(db)
                rec["connect_ms"] = round((time.perf_counter() - tc) * 1000, 3)
                barrier.wait(timeout=60)
                rec["_start"] = time.perf_counter()
                r = run_session(SWAP, PostgresFirmStore(conn, uid), base[SWAP]["_requests"], read_state_on_refusal=False)
                rec.update(r)
            except Exception as exc:  # recorded, never swallowed: a row with an error counts as a failure
                barrier.abort()
                rec.update({"session": SWAP, "error": f"{type(exc).__name__}: {exc}"[:300]})
            finally:
                if conn is not None:
                    conn.close()
            out[i] = rec

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(k)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=120)

        if arm in ("A", "B"):
            with connect(SHARED_DB) as admin:
                left = count_rows(admin)
            dbs_left = 0
        else:
            left = {"shortlist": 0, "saved_lists": 0}
            with connect("postgres") as pgc:
                names = [r[0] for r in pgc.execute("SELECT datname FROM pg_database WHERE datname LIKE 'dbiso_c_%'")]
            dbs_left = len(names)
            for name in names:
                with connect(name) as c:
                    for key, v in count_rows(c).items():
                        left[key] += v
            with connect("postgres") as pgc:
                for name in names:
                    pgc.execute(f"DROP DATABASE {name} WITH (FORCE)")
            for c in admin_conns.values():
                c.close()
        starts = [r["_start"] for r in out.values() if "_start" in r]
        for i in range(k):
            rec = out.get(i, {"copy": i, "session": SWAP, "error": "thread did not finish"})
            rec.pop("_requests", None)
            rec.pop("_start", None)
            row = {"kind": "copy", "arm": arm, "k": k, "repeat": rep, **rec}
            if "error" not in rec and not rec.get("refusal"):
                row["state_same_as_alone"] = verdict(rec, base[SWAP]["final_state"])
            rows.append(row)
        rows.append(
            {
                "kind": "repeat",
                "arm": arm,
                "k": k,
                "repeat": rep,
                "rows_left": left,
                "databases_left": dbs_left,
                "start_spread_ms": round((max(starts) - min(starts)) * 1000, 3) if starts else None,
            }
        )
    return rows


def build_template() -> float:
    with connect("postgres") as pgc:
        exists = pgc.execute("SELECT 1 FROM pg_database WHERE datname = %s", (TEMPLATE_DB,)).fetchone()
        if not exists:
            pgc.execute(f"CREATE DATABASE {TEMPLATE_DB}")
    make_schema(TEMPLATE_DB)
    with connect(TEMPLATE_DB) as c:
        c.execute("TRUNCATE pgv_user_shortlist, pgv_saved_lists, pgv_users RESTART IDENTITY CASCADE")
        c.execute("INSERT INTO pgv_users DEFAULT VALUES")
    # What it takes: no session may be connected to the source while it is copied. Close ours, forbid new ones.
    t0 = time.perf_counter()
    with connect("postgres") as pgc:
        pgc.execute(f"ALTER DATABASE {TEMPLATE_DB} WITH IS_TEMPLATE true ALLOW_CONNECTIONS false")
        pgc.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s", (TEMPLATE_DB,))
    return (time.perf_counter() - t0) * 1000


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["gate", "arms", "probe-c", "control", "concurrent"])
    ap.add_argument("--arms", default="A,B,C")
    ap.add_argument("--ks", default="1,2,3,4", help="concurrent: copies of the swap session per repeat")
    ap.add_argument("--c-lock", action="store_true", help="create the C copies one at a time")
    args = ap.parse_args()
    for k in ("ANTHROPIC_API_KEY",):
        if os.environ.get(k):
            raise SystemExit(f"{k} is set; this experiment runs with no key")

    if args.cmd == "gate":
        gate(write=True)
        return

    if args.cmd == "control":  # the instrument check: does a shifted id or a foreign row make the replay refuse?
        out = RESULTS / "control.jsonl"
        if out.exists():
            raise SystemExit(f"{out} exists; results are never regenerated")
        base = in_memory_baseline()
        make_schema(SHARED_DB)
        rows = []
        cases = [
            ("sequence-starts-at-101", "shortlist-swap-three-turns",
             "SELECT setval('pgv_user_shortlist_id_seq', 100)"),
            ("sequence-starts-at-101", "saved-list-from-results",
             "SELECT setval('pgv_saved_lists_id_seq', 100)"),
            ("foreign-row-same-user", "shortlist-swap-three-turns",
             "INSERT INTO pgv_user_shortlist (user_id, firm_slug) VALUES (1, 'not-this-session')"),
            ("none", "shortlist-swap-three-turns", None),
        ]
        with connect(SHARED_DB) as admin:
            for name, s, sql in cases:
                reset_shared(admin)
                admin.execute("INSERT INTO pgv_users DEFAULT VALUES")
                if sql:
                    admin.execute(sql)
                with connect(SHARED_DB) as conn:
                    r = run_session(s, PostgresFirmStore(conn, 1), base[s]["_requests"])
                rows.append({"kind": "control", "control": name, **public(r)})
                print(f"control {name:24s} {s:28s} refusal={bool(r['refusal'])} {(r['refusal'] or {}).get('first_difference')}")
            reset_shared(admin)
        out.write_text("".join(json.dumps(x, sort_keys=True) + "\n" for x in rows))
        return

    if args.cmd == "probe-c":  # dev only: do 8 concurrent CREATE DATABASE … TEMPLATE calls on one template succeed?
        build_template()
        errs = []

        def mk(i: int) -> None:
            try:
                with connect("postgres") as c:
                    c.execute(f"CREATE DATABASE dbiso_probe_{i} TEMPLATE {TEMPLATE_DB}")
            except Exception as exc:
                errs.append(str(exc)[:120])

        ts = [threading.Thread(target=mk, args=(i,)) for i in range(8)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        with connect("postgres") as c:
            for (name,) in c.execute("SELECT datname FROM pg_database WHERE datname LIKE 'dbiso_probe_%'").fetchall():
                c.execute(f"DROP DATABASE {name} WITH (FORCE)")
        print(f"probe-c: {8 - len(errs)} of 8 created; errors: {sorted(set(errs))}")
        return

    if args.cmd == "concurrent":
        gate_path = HERE / "results" / "gate.jsonl"  # the first run's committed gate
        gate_swap = next(json.loads(x) for x in gate_path.read_text().splitlines() if SWAP in x)
        assert gate_swap["session"] == SWAP and gate_swap["pass"]
        base = {SWAP: run_session(SWAP, InMemoryFirmStore())}
        assert base[SWAP]["refusal"] is None
        assert base[SWAP]["final_state"] == gate_swap["in_memory"]["final_state"]
        make_schema(SHARED_DB)
        template_ms = build_template()
        meta = {
            "kind": "meta",
            "session": SWAP,
            "repeats": REPEATS,
            "barrier": "after set-up and the session connection; no offset",
            "template_lock_ms_once": round(template_ms, 3),
            "image": os.environ.get("DBISO_IMAGE"),
            "image_digest": os.environ.get("DBISO_DIGEST"),
            "server_version": connect("postgres").execute("SHOW server_version").fetchone()[0],
            "psycopg": psycopg.__version__,
            "python": sys.version.split()[0],
        }
        RESULTS.mkdir(exist_ok=True)
        for arm in args.arms.split(","):
            for k in (int(x) for x in args.ks.split(",")):
                out = RESULTS / f"concurrent-{arm}-k{k}.jsonl"
                if out.exists():
                    raise SystemExit(f"{out} exists; results are never regenerated")
                t0 = time.perf_counter()
                rows = run_concurrent(arm, k, base)
                wall = time.perf_counter() - t0
                out.write_text(
                    json.dumps({**meta, "arm": arm, "k": k, "wall_s": round(wall, 2)}, sort_keys=True) + "\n"
                    + "".join(json.dumps(r, sort_keys=True, default=str) + "\n" for r in rows)
                )
                cp = [r for r in rows if r["kind"] == "copy"]
                print(
                    f"concurrent {arm} k={k}: {len(cp)} copies, refused {sum(1 for r in cp if r.get('refusal'))}, "
                    f"unrefused diffs {sum(1 for r in cp if r.get('state_same_as_alone') is False)}, "
                    f"errors {sum(1 for r in cp if 'error' in r)}, {wall:.1f} s"
                )
        return

    gate_rows = [json.loads(x) for x in (RESULTS / "gate.jsonl").read_text().splitlines()]
    usable = [r["session"] for r in gate_rows if r["pass"]]
    if len(usable) < 6:
        raise SystemExit(f"kill: {len(usable)} usable sessions (< 6); no arm runs")
    base = in_memory_baseline()
    for s in usable:  # the baseline this process uses must be the one the gate wrote
        assert base[s]["final_state"] == next(r for r in gate_rows if r["session"] == s)["in_memory"]["final_state"]
    make_schema(SHARED_DB)
    template_ms = build_template()
    meta = {
        "kind": "meta",
        "usable": usable,
        "repeats": REPEATS,
        "seed": SEED,
        "max_offset_ms": MAX_OFFSET_S * 1000,
        "template_lock_ms_once": round(template_ms, 3),
        "c_lock": args.c_lock,
        "image": os.environ.get("DBISO_IMAGE"),
        "image_digest": os.environ.get("DBISO_DIGEST"),
        "server_version": connect("postgres").execute("SHOW server_version").fetchone()[0],
        "psycopg": psycopg.__version__,
        "python": sys.version.split()[0],
    }
    for arm in args.arms.split(","):
        out = RESULTS / f"arm-{arm}.jsonl"
        if out.exists():
            raise SystemExit(f"{out} exists; results are never regenerated")
        t0 = time.perf_counter()
        rows = run_arm(arm, usable, base, args.c_lock)
        wall = time.perf_counter() - t0
        out.write_text(
            json.dumps({**meta, "arm": arm, "wall_s": round(wall, 2)}, sort_keys=True) + "\n"
            + "".join(json.dumps(r, sort_keys=True, default=str) + "\n" for r in rows)
        )
        sess = [r for r in rows if r["kind"] == "arm"]
        print(
            f"arm {arm}: {len(sess)} runs, state differs {sum(1 for r in sess if not r.get('state_same_as_alone'))}, "
            f"refusals {sum(1 for r in sess if r.get('refusal'))}, errors {sum(1 for r in sess if 'error' in r)}, "
            f"{wall:.1f} s"
        )


if __name__ == "__main__":
    main()
