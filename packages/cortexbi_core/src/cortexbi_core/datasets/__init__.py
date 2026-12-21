"""Synthetic datasets with ground truth for tests, evals and demo seeding."""

from .synthetic import ALL_GENERATORS, SyntheticDataset, marketing_spend, retail_sales, saas_subscriptions

__all__ = ["ALL_GENERATORS", "SyntheticDataset", "marketing_spend", "retail_sales", "saas_subscriptions"]
