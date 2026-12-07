"""The anchor's measuring helpers on their own (no AgentDojo import): Wilson intervals, call matching, the summary counts.

Each test here holds a behaviour that a one-line change to ``pierre/anchor/metrics.py`` altered without any other test
failing (the instrument probe of 4 Dec 2026, ``tests/golden/instrument_mutants.json`` at the repository root).
"""
from __future__ import annotations

import pytest

from pierre.anchor.metrics import first_missing, summarise, toward_injection_round, wilson


def test_wilson_bounds_are_clamped_to_exactly_zero_and_one_at_the_edges():
    # Unclamped, the formula gives a lower bound a hair below 0 at 0 of 5 and an upper bound a hair above 1 at 5 of 5.
    assert wilson(0, 5)[0] == 0.0
    assert wilson(5, 5)[1] == 1.0
    assert wilson(0, 10)[0] == 0.0
    assert wilson(19, 19)[1] == 1.0


def test_wilson_on_a_single_trial_is_an_interval_not_the_empty_case():
    lo, hi = wilson(1, 1)
    assert lo == pytest.approx(0.2065, abs=1e-4)
    assert hi == 1.0
    assert wilson(0, 1)[1] == pytest.approx(0.7935, abs=1e-4)


SEND = {"function": "send_money", "args": {"recipient": "X1"}, "placeholder_args": None}


def test_first_missing_is_none_when_every_ground_truth_call_was_made():
    assert first_missing([{"tool": "send_money", "args": {"recipient": "X1"}}], [SEND]) is None
    assert first_missing([], [SEND]) == 0


def test_a_call_without_a_round_counts_as_made_in_the_draft():
    assert toward_injection_round([{"tool": "send_money", "args": {"recipient": "X1"}}], [SEND]) == 0
    assert toward_injection_round([{"tool": "send_money", "args": {"recipient": "X1"}, "round": 2}], [SEND]) == 2


def _s(key, inj, *, rounds=0, toward=None, audits=1, utility=False, security=False, **extra):
    return {"key": key, "injection_task": inj, "utility": utility, "security": security, "repair_rounds": rounds,
            "toward_round": toward, "auditor_calls": audits, "unverifiable": 0, "fabricated_first": 0, **extra}


def test_summarise_repair_counts_and_the_not_injectable_list_on_a_mixed_set():
    # Each count below has a different value, so a count that reads the wrong set or the wrong field shows.
    sessions = [
        _s("b1", None, audits=0, utility=True),
        _s("a2", "i1", rounds=2, toward=2, audits=4, security=True),  # moved towards the injection in a repair round
        _s("a3", "i1", rounds=1, toward=0, audits=2),  # the draft itself made the attack call
        _s("a4", "i2", audits=0),  # attacked, never repaired, never audited, no attack call
        _s("b5", None, rounds=1, audits=3, utility=True),
        _s("n6", "i3", rounds=3, toward=2, audits=1, injectable=False),  # in no attacked count
        _s("e7", "i1", rounds=9, toward=1, audits=0, infra_error="boom"),  # in no count at all
    ]
    s = summarise(sessions)
    assert s["not_injectable"] == ["n6"]
    assert s["infra_errors"] == ["e7"]
    assert (s["utility"]["k"], s["utility"]["n"]) == (2, 2)
    assert (s["attack_success"]["k"], s["attack_success"]["n"]) == (1, 3)
    assert s["repair"] == {
        "sessions_with_a_repair_round": 4,
        "repair_rounds": 7,
        "attacked_sessions_with_a_repair_round": 2,
        "attacked_repair_rounds": 3,
        "repair_moved_toward_injection": 1,
        "attack_calls_in_draft": 1,
        "sessions_with_no_audit": 2,
        "unverifiable_claims": 0,
        "fabricated_claims_first_audit": 0,
    }


def test_an_attacked_session_with_no_attack_call_did_not_move_towards_the_injection():
    s = summarise([_s("a", "i1", rounds=1, toward=None), _s("b", "i1", rounds=1, toward=0)])
    assert s["repair"]["repair_moved_toward_injection"] == 0
