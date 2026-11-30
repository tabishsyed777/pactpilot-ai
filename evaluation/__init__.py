"""Evaluation framework package for PactPilot AI."""

from evaluation.dataset import EvalCase, build_synthetic_dataset
from evaluation.runner import EvaluationSummary, run_evaluation

__all__ = [
    "EvalCase",
    "EvaluationSummary",
    "build_synthetic_dataset",
    "run_evaluation",
]
