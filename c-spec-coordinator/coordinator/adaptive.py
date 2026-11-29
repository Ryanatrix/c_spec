"""Small online TTFT predictor and one-sided conformal residual calibration."""

from __future__ import annotations

import math
import statistics
from typing import Any


def features(prompt_chars: int, active_requests: int, network_rtt_ms: float) -> list[float]:
    # Scaling keeps the tiny normal-equation system numerically stable.
    return [1.0, prompt_chars / 256.0, float(active_requests), network_rtt_ms / 100.0]


def _solve_linear(matrix: list[list[float]], vector: list[float]) -> list[float] | None:
    size = len(vector)
    augmented = [matrix[row][:] + [vector[row]] for row in range(size)]
    for column in range(size):
        pivot = max(range(column, size), key=lambda row: abs(augmented[row][column]))
        if abs(augmented[pivot][column]) < 1e-10:
            return None
        augmented[column], augmented[pivot] = augmented[pivot], augmented[column]
        divisor = augmented[column][column]
        augmented[column] = [value / divisor for value in augmented[column]]
        for row in range(size):
            if row == column:
                continue
            factor = augmented[row][column]
            augmented[row] = [
                augmented[row][index] - factor * augmented[column][index]
                for index in range(size + 1)
            ]
    return [augmented[row][-1] for row in range(size)]


def point_prediction(
    samples: list[dict[str, Any]],
    prompt_chars: int,
    active_requests: int,
    network_rtt_ms: float,
    default_ms: float,
) -> tuple[float, str]:
    usable = [sample for sample in samples if sample.get("first_token_ms") is not None]
    if len(usable) >= 6:
        x_rows = [
            features(
                int(sample.get("prompt_chars") or 0),
                int(sample.get("active_requests_at_launch", sample.get("active_requests", 0)) or 0),
                float(sample.get("network_rtt_ms") or 0.0),
            )
            for sample in usable[-200:]
        ]
        y_values = [float(sample["first_token_ms"]) for sample in usable[-200:]]
        dimension = len(x_rows[0])
        gram = [[0.0] * dimension for _ in range(dimension)]
        rhs = [0.0] * dimension
        for x_row, y_value in zip(x_rows, y_values):
            for row in range(dimension):
                rhs[row] += x_row[row] * y_value
                for column in range(dimension):
                    gram[row][column] += x_row[row] * x_row[column]
        # Light ridge regularization on feature weights; leave the intercept free.
        for index in range(1, dimension):
            gram[index][index] += 0.05
        coefficients = _solve_linear(gram, rhs)
        if coefficients is not None:
            estimate = sum(
                coefficient * value
                for coefficient, value in zip(
                    coefficients, features(prompt_chars, active_requests, network_rtt_ms)
                )
            )
            return max(50.0, estimate), "ridge-linear"

    if usable:
        recent = usable[-50:]
        base = statistics.median(float(sample["first_token_ms"]) for sample in recent)
        median_prompt = statistics.median(int(sample.get("prompt_chars") or 0) for sample in recent)
        median_active = statistics.median(
            int(sample.get("active_requests_at_launch", sample.get("active_requests", 0)) or 0)
            for sample in recent
        )
        median_rtt = statistics.median(float(sample.get("network_rtt_ms") or 0.0) for sample in recent)
        prompt_scale = max(0.25, min(4.0, (prompt_chars + 64) / (median_prompt + 64)))
        estimate = (
            base * math.sqrt(prompt_scale)
            + max(0, active_requests - median_active) * max(50.0, base * 0.2)
            + max(0.0, network_rtt_ms - median_rtt)
        )
        return max(50.0, estimate), "worker-median-fallback"

    return max(100.0, default_ms), "cold-start-fallback"


def upper_prediction(
    point_ms: float,
    residuals: list[float],
    alpha: float,
) -> tuple[float, int]:
    """Return a one-sided upper bound from prequential nonnegative residuals."""
    ordered = sorted(max(0.0, float(value)) for value in residuals[-200:])
    count = len(ordered)
    if not ordered:
        # Explicitly uncalibrated conservative bootstrap margin.
        return point_ms + max(250.0, point_ms * 0.5), 0
    rank = min(count - 1, max(0, math.ceil((count + 1) * (1.0 - alpha)) - 1))
    return point_ms + ordered[rank], count
