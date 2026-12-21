"""Deterministic analytics core: profiling, semantics, time series, anomalies, drivers.

Typical use::

    from cortexbi_core.analytics import AnalysisOptions, analyze
    result = analyze(frame, AnalysisOptions(targets={"revenue": 1_000_000}))
"""

from .engine import AnalyticsEngine
from .models import AnalysisResult, Fact, SemanticModel
from .pipeline import AnalysisOptions, analyze

__all__ = ["AnalysisOptions", "AnalysisResult", "AnalyticsEngine", "Fact", "SemanticModel", "analyze"]
