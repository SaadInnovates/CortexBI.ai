from __future__ import annotations

import pytest

from cortexbi_core.evals.golden import GOLDEN, Golden
from cortexbi_core.evals.run import number_matches, run_evals, score, shortfalls


def test_golden_ids_unique_and_answerable_ones_have_sql() -> None:
    assert len({g.id for g in GOLDEN}) == len(GOLDEN)
    assert all(g.reference_sql for g in GOLDEN if g.kind != "refuse")
    assert {g.kind for g in GOLDEN} == {"number", "label", "refuse"}


@pytest.mark.parametrize(
    ("text", "expected", "ok"),
    [
        ("Total revenue is $44,309,206.22.", 44_309_206.22, True),
        ("Total revenue is about 44.3M.", 44_309_206.22, True),  # rounded as written
        ("Total revenue is 44.3 million.", 44_309_206.22, True),
        ("Gross margin is 43.1%.", 43.0985, True),
        ("Total revenue is 47.9M.", 44_309_206.22, False),
        ("There are 831 customers.", 830, True),  # within half a unit
        ("There are 900 customers.", 831, False),
        ("No figure here.", 12.0, False),
    ],
)
def test_number_scoring(text: str, expected: float, ok: bool) -> None:
    assert number_matches(expected, text, tolerance=0.01) is ok


def test_label_and_refusal_scoring() -> None:
    label = Golden("x", "d", "q", "label", "SELECT 1")
    assert score(label, "West", "The West region leads.")[0]
    assert not score(label, "West", "The North region leads.")[0]
    refuse = Golden("y", "d", "q", "refuse")
    assert score(refuse, None, "The dataset does not contain NPS data.")[0]
    assert not score(refuse, None, "Your NPS was 42.")[0]


async def test_oracle_scores_perfectly_through_the_real_tool_loop() -> None:
    report = await run_evals("oracle", only="mkt.", narratives=False)
    summary = report.summary()
    assert summary["accuracy"] == 1.0
    assert all(case.sql for case in report.cases if case.kind != "refuse")


def test_shortfalls_set_the_exit_status() -> None:
    summary = {"accuracy": 0.875, "narrative_grounded": "2/3"}
    assert shortfalls(summary, min_accuracy=None, require_grounded=False) == []
    assert shortfalls({**summary, "accuracy": 0.9}, min_accuracy=0.9, require_grounded=False) == []
    assert shortfalls(summary, min_accuracy=0.9, require_grounded=True) == [
        "accuracy 87.5% is below 90%",
        "only 2 of 3 summaries passed the grounding check",
    ]
    no_summaries = {**summary, "narrative_grounded": "0/0"}
    assert shortfalls(no_summaries, min_accuracy=None, require_grounded=True) == []
