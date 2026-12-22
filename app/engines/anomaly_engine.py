from __future__ import annotations

from collections import defaultdict, deque
from statistics import median


class RobustAnomalyEngine:
    def __init__(self, history_size: int = 120, min_samples: int = 10) -> None:
        self.history: dict[str, deque[float]] = defaultdict(lambda: deque(maxlen=history_size))
        self.min_samples = min_samples

    def score(self, key: str, value: float) -> float:
        values = self.history[key]
        if len(values) < self.min_samples:
            values.append(value)
            return 0
        center = median(values)
        mad = median(abs(item - center) for item in values)
        robust_z = 0.6745 * (value - center) / mad if mad else 0
        values.append(value)
        return robust_z

    def is_spike(self, key: str, value: float, threshold: float = 3.5) -> tuple[bool, float]:
        score = self.score(key, value)
        return score >= threshold, score
