from __future__ import annotations

import pandas as pd
import pytest

from cortexbi_core.datasets import ALL_GENERATORS, retail_sales


@pytest.mark.parametrize("name", sorted(ALL_GENERATORS))
def test_generators_are_deterministic(name: str) -> None:
    first = ALL_GENERATORS[name]()
    second = ALL_GENERATORS[name]()
    pd.testing.assert_frame_equal(first.frame, second.frame)
    assert first.anomaly_index == second.anomaly_index


@pytest.mark.parametrize("name", sorted(ALL_GENERATORS))
def test_ground_truth_is_valid_and_not_leaked(name: str) -> None:
    dataset = ALL_GENERATORS[name]()
    assert dataset.anomaly_index, "every dataset seeds at least one anomaly"
    assert all(0 <= i < len(dataset.frame) for i in dataset.anomaly_index)
    assert not any("anomal" in column.lower() for column in dataset.frame.columns)
    assert dataset.frame.notna().all().all()


def test_retail_sales_signal() -> None:
    dataset = retail_sales()
    frame = dataset.frame
    assert len(frame) == 5000
    assert frame["region"].value_counts(normalize=True).idxmax() == "North"
    clean = frame.drop(index=list(dataset.anomaly_index))
    yearly = clean.groupby(pd.to_datetime(clean["order_date"]).dt.year)["revenue"].sum()
    assert yearly.iloc[-1] > yearly.iloc[0], "revenue should grow year over year"
    spikes = frame.loc[list(dataset.anomaly_index), "revenue"]
    assert spikes.median() > clean["revenue"].quantile(0.99)


def test_different_seeds_produce_different_data() -> None:
    assert not retail_sales(seed=1).frame.equals(retail_sales(seed=2).frame)
