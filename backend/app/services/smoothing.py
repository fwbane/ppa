"""Robust local regression in which no point gets to vouch for itself."""

from __future__ import annotations

import numpy as np

HALF_WINDOW = 8  # neighbours used on each side
MIN_POINTS = 4  # fewer than this: nothing to compare against
_ROBUST_PASSES = 3


def smooth_leave_one_out(
    x: np.ndarray, y: np.ndarray, *, max_degree: int, noise_floor: float
) -> tuple[np.ndarray, np.ndarray]:
    """Fitted value and slope at each point, from its neighbours only.

    ``x`` must be strictly increasing with at least ``MIN_POINTS`` points.
    Outliers lose their influence over the passes; ``noise_floor`` (in units of
    ``y``) is the residual always regarded as ordinary.
    """
    count = len(x)
    trust = np.ones(count)
    fitted = y.astype(float).copy()
    slopes = np.zeros(count)
    for _ in range(_ROBUST_PASSES):
        for idx in range(count):
            lo, hi = max(0, idx - HALF_WINDOW), min(count, idx + HALF_WINDOW + 1)
            others = np.array([j for j in range(lo, hi) if j != idx])
            dx = x[others] - x[idx]
            reach = np.abs(dx).max() * 1.1
            weights = (1.0 - (np.abs(dx) / reach) ** 3) ** 3 * trust[others]
            # Curvature needs support on both sides; at the ends it would
            # extrapolate wildly, so use a straight line there.
            degree = max_degree if min(idx - lo, hi - 1 - idx) >= 3 else 1
            design = np.vander(dx / reach, degree + 1, increasing=True)
            root = np.sqrt(np.maximum(weights, 1e-6))
            solution = np.linalg.lstsq(design * root[:, None], y[others] * root, rcond=None)[0]
            fitted[idx] = solution[0]
            slopes[idx] = solution[1] / reach
        residual = np.abs(y - fitted)
        scale = 6.0 * max(float(np.median(residual)), noise_floor)
        trust = np.clip(1.0 - (residual / scale) ** 2, 0.0, 1.0) ** 2
    return fitted, slopes
