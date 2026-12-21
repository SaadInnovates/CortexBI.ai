"""Deterministic synthetic business datasets with known ground truth.

These power characterization tests, analytics golden tests, agent evals and the
demo workspace seed. Ground truth (which rows are injected anomalies, the true
trend, etc.) is returned separately so detectors never see it as a feature.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

DEFAULT_SEED = 20260101


@dataclass(frozen=True, slots=True)
class SyntheticDataset:
    """A generated frame plus the facts a correct analysis should recover."""

    name: str
    frame: pd.DataFrame
    anomaly_index: tuple[int, ...] = ()
    notes: dict[str, str] = field(default_factory=dict)


def retail_sales(rows: int = 5000, seed: int = DEFAULT_SEED) -> SyntheticDataset:
    """Order-level retail sales over two years.

    Signal baked in: ~15% yearly growth, weekly seasonality (weekend peak),
    December uplift, North region carries ~40% of revenue (concentration risk),
    and 0.6% of orders are injected revenue spikes (8-15x normal).
    """
    rng = np.random.default_rng(seed)
    start = pd.Timestamp("2024-01-01")
    day_offsets = np.sort(rng.integers(0, 730, size=rows))
    order_date = start + pd.to_timedelta(day_offsets, unit="D")

    regions = np.array(["North", "South", "East", "West"])
    region = rng.choice(regions, size=rows, p=[0.40, 0.22, 0.20, 0.18])
    products = np.array(["Analytics Suite", "Insights Cloud", "Reporting Hub", "Data Connect"])
    product = rng.choice(products, size=rows, p=[0.35, 0.30, 0.20, 0.15])
    base_price = (
        pd.Series(product)
        .map(
            {
                "Analytics Suite": 1400.0,
                "Insights Cloud": 950.0,
                "Reporting Hub": 620.0,
                "Data Connect": 380.0,
            }
        )
        .to_numpy()
    )
    channel = rng.choice(np.array(["Direct", "Partner", "Online"]), size=rows, p=[0.45, 0.25, 0.30])
    segment = rng.choice(np.array(["Enterprise", "Mid-Market", "SMB"]), size=rows, p=[0.25, 0.35, 0.40])

    growth = 1.0 + 0.15 * (day_offsets / 365.0)
    weekday = pd.DatetimeIndex(order_date).day_of_week.to_numpy()
    weekly = np.where(weekday >= 5, 1.18, 1.0)
    december = np.where(pd.DatetimeIndex(order_date).month == 12, 1.25, 1.0)

    units = rng.poisson(lam=6, size=rows) + 1
    noise = rng.lognormal(mean=0.0, sigma=0.12, size=rows)
    revenue = units * base_price * growth * weekly * december * noise
    cost = revenue * rng.uniform(0.52, 0.68, size=rows)

    anomaly_count = max(int(rows * 0.006), 1)
    anomaly_index = np.sort(rng.choice(rows, size=anomaly_count, replace=False))
    revenue[anomaly_index] *= rng.uniform(8.0, 15.0, size=anomaly_count)

    customer_pool = max(rows // 6, 10)
    customer_id = [f"C-{n:05d}" for n in rng.integers(1, customer_pool, size=rows)]

    frame = pd.DataFrame(
        {
            "order_id": [f"O-{n:06d}" for n in range(1, rows + 1)],
            "order_date": pd.DatetimeIndex(order_date).strftime("%Y-%m-%d"),
            "customer_id": customer_id,
            "region": region,
            "product": product,
            "channel": channel,
            "customer_segment": segment,
            "units": units,
            "revenue": np.round(revenue, 2),
            "cost": np.round(cost, 2),
        }
    )
    return SyntheticDataset(
        name="retail_sales",
        frame=frame,
        anomaly_index=tuple(int(i) for i in anomaly_index),
        notes={
            "trend": "revenue grows ~15% per year",
            "concentration": "North is the top region with ~40% of orders",
            "seasonality": "weekend and December uplift",
        },
    )


def saas_subscriptions(accounts: int = 300, months: int = 18, seed: int = DEFAULT_SEED) -> SyntheticDataset:
    """Monthly account-level SaaS metrics with churn.

    Signal: Starter plan churns ~4%/month vs ~1% for Enterprise; support tickets
    rise in the two months before churn; three accounts get an MRR glitch (x20).
    """
    rng = np.random.default_rng(seed + 1)
    plans = np.array(["Starter", "Growth", "Enterprise"])
    plan_mrr = {"Starter": 99.0, "Growth": 499.0, "Enterprise": 2499.0}
    churn_rate = {"Starter": 0.04, "Growth": 0.02, "Enterprise": 0.01}
    periods = pd.period_range("2025-01", periods=months, freq="M")

    records: list[dict[str, object]] = []
    for account in range(1, accounts + 1):
        plan = str(rng.choice(plans, p=[0.5, 0.35, 0.15]))
        region = str(rng.choice(np.array(["NA", "EMEA", "APAC"]), p=[0.5, 0.3, 0.2]))
        seats = int(rng.integers(2, 12 if plan == "Starter" else 60))
        start_month = int(rng.integers(0, months // 2))
        churn_month: int | None = None
        for m in range(start_month + 1, months):
            if rng.random() < churn_rate[plan]:
                churn_month = m
                break
        end = churn_month if churn_month is not None else months
        for m in range(start_month, end):
            seats = max(1, seats + int(rng.integers(-1, 3)))
            pre_churn = churn_month is not None and churn_month - m <= 2
            tickets = int(rng.poisson(6 if pre_churn else 1.5))
            records.append(
                {
                    "month": str(periods[m]),
                    "account_id": f"A-{account:04d}",
                    "plan": plan,
                    "region": region,
                    "seats": seats,
                    "mrr": round(plan_mrr[plan] + seats * plan_mrr[plan] * 0.08, 2),
                    "support_tickets": tickets,
                }
            )

    frame = pd.DataFrame.from_records(records)
    anomaly_index = np.sort(rng.choice(len(frame), size=3, replace=False))
    glitch_rows = anomaly_index.tolist()
    frame.loc[glitch_rows, "mrr"] = frame.loc[glitch_rows, "mrr"] * 20
    return SyntheticDataset(
        name="saas_subscriptions",
        frame=frame,
        anomaly_index=tuple(int(i) for i in anomaly_index),
        notes={
            "churn": "Starter churns ~4x faster than Enterprise",
            "leading_indicator": "support_tickets spike before churn",
        },
    )


def marketing_spend(weeks: int = 104, seed: int = DEFAULT_SEED) -> SyntheticDataset:
    """Weekly marketing performance by channel.

    Signal: revenue is driven mostly by conversions; Search has the best ROAS,
    Display the worst; one Social week has a tracking outage (clicks = 0).
    """
    rng = np.random.default_rng(seed + 2)
    channels = {"Search": 4.2, "Social": 2.6, "Display": 1.4, "Email": 5.5}
    week_start = pd.date_range("2025-01-06", periods=weeks, freq="W-MON")

    records: list[dict[str, object]] = []
    for channel, roas in channels.items():
        for i, week in enumerate(week_start):
            seasonal = 1.0 + 0.2 * np.sin(2 * np.pi * i / 52)
            spend = float(rng.uniform(4000, 9000) * seasonal)
            impressions = int(spend * rng.uniform(80, 120))
            clicks = int(impressions * rng.uniform(0.01, 0.03))
            conversions = int(clicks * rng.uniform(0.02, 0.06))
            revenue = spend * roas * float(rng.lognormal(0, 0.1))
            records.append(
                {
                    "week": week.strftime("%Y-%m-%d"),
                    "channel": channel,
                    "spend": round(spend, 2),
                    "impressions": impressions,
                    "clicks": clicks,
                    "conversions": conversions,
                    "revenue": round(revenue, 2),
                }
            )

    frame = pd.DataFrame.from_records(records)
    social_rows = frame.index[frame["channel"] == "Social"]
    outage = int(social_rows[weeks // 2])
    frame.loc[outage, ["clicks", "conversions"]] = 0
    return SyntheticDataset(
        name="marketing_spend",
        frame=frame,
        anomaly_index=(outage,),
        notes={"best_roas": "Email then Search", "worst_roas": "Display", "outage": "one Social week"},
    )


ALL_GENERATORS: dict[str, Callable[[], SyntheticDataset]] = {
    "retail_sales": retail_sales,
    "saas_subscriptions": saas_subscriptions,
    "marketing_spend": marketing_spend,
}
