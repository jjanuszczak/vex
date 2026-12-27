"""K03 pilot evaluation suite: labeled dataset, deterministic runner, scorecard."""

from .dataset import DATASET_VERSION, Dataset, EvaluationCase, load_dataset
from .runner import CaseResult, EvaluationRunner
from .scorecard import HistoricalStratum, Metric, build_scorecard, render_scorecard

__all__ = [
    "DATASET_VERSION",
    "CaseResult",
    "Dataset",
    "EvaluationCase",
    "EvaluationRunner",
    "HistoricalStratum",
    "Metric",
    "build_scorecard",
    "load_dataset",
    "render_scorecard",
]