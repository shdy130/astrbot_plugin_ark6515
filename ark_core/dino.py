"""恐龙数据：加载 data/dinos.json，别名查找、驯服估算。"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path


class DinoNotFound(Exception):
    pass


@dataclass
class TameEstimate:
    narcotics: int
    food_name: str
    food_count: int
    seconds: int
    preferred: str

    @property
    def duration(self) -> str:
        m, s = divmod(self.seconds, 60)
        if m >= 60:
            h, m = divmod(m, 60)
            return f"{h} 小时 {m} 分"
        return f"{m} 分 {s} 秒" if m else f"{s} 秒"


class DinoDB:
    def __init__(self, path: Path):
        self.path = path
        self.dinos: dict[str, dict] = {}
        self.foods: dict[str, dict] = {}
        self.coef: dict = {}
        self.load()

    def load(self) -> None:
        data = json.loads(self.path.read_text(encoding="utf-8"))
        self.dinos = data.get("dinos", {})
        self.foods = data.get("foods", {})
        self.coef = data.get("coefficients", {})
        for key, item in self.dinos.items():
            item.setdefault("key", key)
            item.setdefault("aliases", [])

    # ---------- 查找 ----------
    def find(self, query: str) -> dict:
        q = (query or "").strip().lower()
        if not q:
            raise DinoNotFound("要查哪只？例如 /恐龙 霸王龙")
        if q in self.dinos:
            return self.dinos[q]
        for key, item in self.dinos.items():
            names = [key, item.get("name", "")] + list(item.get("aliases", []))
            for n in names:
                n = str(n).lower()
                if n and (n == q or q in n or n in q):
                    return item
        raise DinoNotFound(f"没收录「{query}」，可以先用 /恐龙 列表 看有什么")

    def names(self) -> list[str]:
        return [d.get("name", k) for k, d in self.dinos.items()]

    def food_name(self, key: str) -> str:
        return self.foods.get(key, {}).get("name", key)

    # ---------- 估算 ----------
    def estimate(self, dino: dict, level: int = 1) -> TameEstimate:
        torpor = float(dino.get("torpor") or 0)
        drain = float(dino.get("drain_per_sec") or 0.4)
        if torpor <= 0:
            raise DinoNotFound(
                f"{dino.get('name')} 不能晕驯：{dino.get('note') or '请用偷蛋/幼体方式'}"
            )
        level = max(1, int(level or 1))
        bonus = float(self.coef.get("level_torpor_bonus", 0.02))
        torpor_eff = torpor * (1 + bonus * (level - 1))

        narcotic_torpor = float(self.coef.get("narcotic_torpor", 40))
        overhead = float(self.coef.get("narcotics_overhead", 1.2))
        narcotics = math.ceil(torpor_eff * overhead / narcotic_torpor)

        food_key = dino.get("food") or "raw_meat"
        points = float(self.foods.get(food_key, {}).get("points", 50)) or 50
        seconds = torpor_eff / max(drain, 0.01)
        rate = float(self.coef.get("food_points_per_sec", 0.4))
        food_count = max(1, math.ceil(seconds * rate / points))

        preferred_key = dino.get("preferred") or ""
        preferred = self.foods.get(preferred_key, {}).get("name", preferred_key or "—")
        return TameEstimate(
            narcotics=narcotics,
            food_name=self.food_name(food_key),
            food_count=food_count,
            seconds=int(seconds),
            preferred=preferred,
        )