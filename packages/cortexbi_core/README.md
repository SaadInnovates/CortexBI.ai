# cortexbi-core

The framework-free domain core of CortexBI: deterministic analytics today, connectors and agents in later phases. It has no web or LLM dependencies, so the API, the workers and the evals all share it.

```python
from cortexbi_core.analytics import AnalysisOptions, analyze

result = analyze(frame, AnalysisOptions(targets={"revenue": 1_000_000}))
result.trends, result.forecasts, result.anomalies, result.change_explanations
result.facts  # every number, with a stable citable ID, e.g. "trend.revenue.total_change_pct"
```

## Design

| Concern | Approach |
|---|---|
| Contracts | Frozen Pydantic v2 models (`analytics/models.py`); no `dict[str, Any]` crosses a module boundary |
| Aggregation | DuckDB (`engine.py`) over a frame or Parquet; identifiers quoted, values bound as parameters |
| Column roles | `SemanticModel` (time / metrics / dimensions / entity / identifiers), inferred heuristically and overridable by the user |
| Time series | Grain chosen from the data's native granularity; **incomplete periods are flagged and excluded**; trends are OLS with p-values |
| Forecast | Damped ETS (seasonal once there are 2 full seasons) with 80/95% intervals and a holdout-backtest MAPE |
| Anomalies | Contextual robust z-scores over metrics and metric log-ratios, so every flag explains itself; STL for pre-aggregated series |
| Root cause | Additive decomposition of period changes by dimension, plus segment lift on anomalies with a Bonferroni-corrected binomial test |
| Grounding | `facts.py` flattens every number into a `Fact` registry, which the Phase 3 narrative check verifies against |

## Measured against the legacy engine

The synthetic datasets in `cortexbi_core.datasets` seed known anomalies. `tests/characterization/snapshots/anomaly_recall.json` records what the legacy engine found, and `test_v2_beats_legacy.py` enforces the comparison. The old Streamlit app was removed once v2 reached parity; it is in git history.

| Dataset | Legacy: flagged / seeded found | v2: flagged / seeded found |
|---|---|---|
| retail_sales (5,000 orders) | 250 / 28 of 30 | **30 / 30 of 30** |
| saas_subscriptions | 178 / 1 of 3 | **9 / 3 of 3** (seeded rank 1–3) |
| marketing_spend | 21 / 1 of 1 | **1 / 1 of 1** |

Legacy bugs this port fixes, each covered by a test:

- a partial current month compared against a full one, producing a fake ~50% drop
- `order_id` analysed as a concentration dimension
- every 4-value dimension rated "high" concentration risk (the raw HHI has a 1/n floor)
- generated `_year`/`_month` columns treated as business metrics
- revenue gaps median-filled, which inflates totals
- `discount` classified as a volume metric
- most customers labelled churned because of fixed 90-day windows
