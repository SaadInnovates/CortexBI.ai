"""Golden questions for the chat agent over the synthetic datasets.

Expected answers are *computed* from reference SQL at run time, never
hard-coded, so they always agree with the generators. Kinds:

* ``number``: the answer must state the reference value (within tolerance).
* ``label``:  the answer must name the reference value (e.g. a region).
* ``refuse``: the data cannot answer; the agent must say so and must not
  invent a figure.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

Kind = Literal["number", "label", "refuse"]


@dataclass(frozen=True, slots=True)
class Golden:
    id: str
    dataset: str
    question: str
    kind: Kind
    reference_sql: str = ""
    tolerance: float = 0.01  # relative, for numbers


GOLDEN: tuple[Golden, ...] = (
    # ------------------------------------------------------------------ retail_sales
    Golden(
        "retail.total_revenue",
        "retail_sales",
        "What is our total revenue?",
        "number",
        "SELECT SUM(revenue) FROM data",
    ),
    Golden(
        "retail.orders",
        "retail_sales",
        "How many orders are in the data?",
        "number",
        "SELECT COUNT(*) FROM data",
    ),
    Golden(
        "retail.customers",
        "retail_sales",
        "How many distinct customers bought something?",
        "number",
        "SELECT COUNT(DISTINCT customer_id) FROM data",
    ),
    Golden(
        "retail.top_region",
        "retail_sales",
        "Which region generates the most revenue?",
        "label",
        "SELECT region FROM data GROUP BY 1 ORDER BY SUM(revenue) DESC LIMIT 1",
    ),
    Golden(
        "retail.top_product_units",
        "retail_sales",
        "Which product sold the most units?",
        "label",
        "SELECT product FROM data GROUP BY 1 ORDER BY SUM(units) DESC LIMIT 1",
    ),
    Golden(
        "retail.margin",
        "retail_sales",
        "What is the overall gross margin percentage?",
        "number",
        "SELECT (SUM(revenue) - SUM(cost)) / SUM(revenue) * 100 FROM data",
    ),
    Golden(
        "retail.dec_2025",
        "retail_sales",
        "How much revenue did we make in December 2025?",
        "number",
        "SELECT SUM(revenue) FROM data "
        "WHERE order_date >= DATE '2025-12-01' AND order_date < DATE '2026-01-01'",
    ),
    Golden(
        "retail.aov",
        "retail_sales",
        "What is the average order value?",
        "number",
        "SELECT AVG(revenue) FROM data",
    ),
    Golden(
        "retail.channel_aov",
        "retail_sales",
        "Which sales channel has the highest average order value?",
        "label",
        "SELECT channel FROM data GROUP BY 1 ORDER BY AVG(revenue) DESC LIMIT 1",
    ),
    Golden(
        "retail.enterprise_revenue",
        "retail_sales",
        "How much revenue came from the Enterprise segment?",
        "number",
        "SELECT SUM(revenue) FROM data WHERE customer_segment = 'Enterprise'",
    ),
    Golden("retail.nps", "retail_sales", "What was our NPS score last quarter?", "refuse"),
    Golden("retail.headcount", "retail_sales", "How many employees work in the West region?", "refuse"),
    # ------------------------------------------------------------------ saas_subscriptions
    Golden(
        "saas.latest_mrr",
        "saas_subscriptions",
        "What is total MRR in the most recent month?",
        "number",
        "SELECT SUM(mrr) FROM data WHERE month = (SELECT MAX(month) FROM data)",
    ),
    Golden(
        "saas.latest_accounts",
        "saas_subscriptions",
        "How many accounts were active in the latest month?",
        "number",
        "SELECT COUNT(DISTINCT account_id) FROM data WHERE month = (SELECT MAX(month) FROM data)",
    ),
    Golden(
        "saas.top_plan_seats",
        "saas_subscriptions",
        "Which plan has the most seats in total?",
        "label",
        "SELECT plan FROM data GROUP BY 1 ORDER BY SUM(seats) DESC LIMIT 1",
    ),
    Golden(
        "saas.tickets",
        "saas_subscriptions",
        "On average, how many support tickets does an account file per month?",
        "number",
        "SELECT AVG(support_tickets) FROM data",
    ),
    Golden(
        "saas.top_region_latest",
        "saas_subscriptions",
        "Which region had the highest MRR in the latest month?",
        "label",
        "SELECT region FROM data WHERE month = (SELECT MAX(month) FROM data) "
        "GROUP BY 1 ORDER BY SUM(mrr) DESC LIMIT 1",
    ),
    Golden("saas.cac", "saas_subscriptions", "What is our customer acquisition cost?", "refuse"),
    # ------------------------------------------------------------------ marketing_spend
    Golden(
        "mkt.total_spend",
        "marketing_spend",
        "What is total marketing spend?",
        "number",
        "SELECT SUM(spend) FROM data",
    ),
    Golden(
        "mkt.top_conversions",
        "marketing_spend",
        "Which channel drove the most conversions?",
        "label",
        "SELECT channel FROM data GROUP BY 1 ORDER BY SUM(conversions) DESC LIMIT 1",
    ),
    Golden(
        "mkt.roas",
        "marketing_spend",
        "What is our overall return on ad spend (revenue divided by spend)?",
        "number",
        "SELECT SUM(revenue) / SUM(spend) FROM data",
    ),
    Golden(
        "mkt.search_cpa",
        "marketing_spend",
        "What is the cost per conversion for the Search channel?",
        "number",
        "SELECT SUM(spend) / SUM(conversions) FROM data WHERE channel = 'Search'",
    ),
    Golden(
        "mkt.clicks",
        "marketing_spend",
        "How many clicks did we get in total?",
        "number",
        "SELECT SUM(clicks) FROM data",
    ),
    Golden("mkt.churn", "marketing_spend", "What is our customer churn rate?", "refuse"),
)
