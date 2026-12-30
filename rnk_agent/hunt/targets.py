"""Who is who: a registry of players with codenames, matched by clothing
colours (rnk_agent.hunt.appearance), saved between games."""

from __future__ import annotations

import json
import random
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .appearance import COLOURS, describe, similarity

#: Fresh codenames for new players, used in order of a shuffled list.
CODENAMES = ["Гром", "Комета", "Тень", "Вихрь", "Призрак", "Метеор", "Искра",
             "Торнадо", "Сокол", "Пантера", "Ракета", "Квазар", "Нейтрон", "Шторм"]


@dataclass
class Target:
    codename: str
    signature: np.ndarray
    description: str
    sightings: int = 0
    touches: int = 0
    last_seen: float = 0.0
    last_announced: float = 0.0

    def to_json(self) -> dict:
        return {"codename": self.codename, "description": self.description,
                "signature": {c: round(float(v), 4) for c, v in zip(COLOURS, self.signature)},
                "sightings": self.sightings, "touches": self.touches}

    @classmethod
    def from_json(cls, d: dict) -> "Target":
        sig = np.array([float(d["signature"].get(c, 0.0)) for c in COLOURS], np.float32)
        return cls(d["codename"], sig / max(sig.sum(), 1e-6), d.get("description", ""),
                   d.get("sightings", 0), d.get("touches", 0))


@dataclass
class Registry:
    targets: list[Target] = field(default_factory=list)
    match_threshold: float = 0.55
    _names: list[str] = field(default_factory=lambda: random.sample(CODENAMES, len(CODENAMES)))

    def match(self, sig: np.ndarray) -> tuple[Target | None, float]:
        best, score = None, 0.0
        for t in self.targets:
            s = similarity(sig, t.signature)
            if s > score:
                best, score = t, s
        return (best, score) if score >= self.match_threshold else (None, score)

    def add(self, sig: np.ndarray) -> Target:
        used = {t.codename for t in self.targets}
        name = next((n for n in self._names if n not in used), f"Объект {len(self.targets) + 1}")
        target = Target(name, sig.copy(), describe(sig), last_seen=time.time())
        self.targets.append(target)
        return target

    def update(self, target: Target, sig: np.ndarray, alpha: float = 0.15) -> None:
        """Let the signature follow lighting/pose changes slowly."""
        target.signature = (1 - alpha) * target.signature + alpha * sig
        target.signature /= target.signature.sum()

    def save(self, path: Path) -> None:
        path.write_text(json.dumps([t.to_json() for t in self.targets], ensure_ascii=False, indent=1))

    @classmethod
    def load(cls, path: Path) -> "Registry":
        reg = cls()
        if path.exists():
            reg.targets = [Target.from_json(d) for d in json.loads(path.read_text())]
        return reg
