"""英雄/技能组合池：支持全组合探索，以及按对局表现自适应调整权重。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np


class ComboSampler:
    """按英雄采样权重选英雄，再按该英雄的当前权重选择技能。

    组合池不限制单个英雄可搭配的技能数量。每个英雄内部的技能权重可以在训练中
    根据平滑后的得分更新；所有技能保留非零下限，避免早期弱势组合永久消失。
    """

    def __init__(
        self,
        manifest_path: str | Path,
        hero_names: list[str],
        skill_names: list[str],
    ) -> None:
        path = Path(manifest_path)
        data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
        if int(data.get("version", 0)) != 1:
            raise ValueError(f"组合池版本不受支持：{path}")

        hero_index = {name: i for i, name in enumerate(hero_names)}
        skill_index = {name: i for i, name in enumerate(skill_names)}
        entries = data.get("heroes")
        if not isinstance(entries, list):
            raise ValueError("组合池缺少 heroes 数组")

        self.name = str(data.get("name") or path.stem)
        self.explore_rate = float(data.get("explore_rate", 0.15))
        if not 0.0 <= self.explore_rate <= 1.0:
            raise ValueError("explore_rate 应在 0..1 之间")

        self.hero_names = list(hero_names)
        self.skill_names = list(skill_names)
        self._heroes: list[tuple[int, list[int], np.ndarray, np.ndarray]] = []
        self._hero_weights = np.ones(len(hero_names), dtype=np.float64)
        self._hero_probs = np.full(len(hero_names), 1.0 / max(1, len(hero_names)))
        seen_heroes: set[int] = set()

        for entry in entries:
            hero_name = entry.get("hero")
            if hero_name not in hero_index:
                raise ValueError(f"组合池包含未知英雄：{hero_name}")
            hi = hero_index[hero_name]
            if hi in seen_heroes:
                raise ValueError(f"组合池重复英雄：{hero_name}")
            seen_heroes.add(hi)

            skill_entries = entry.get("skills")
            if not isinstance(skill_entries, list) or not skill_entries:
                raise ValueError(f"{hero_name} 至少需要一个适配技能")
            skill_ids: list[int] = []
            weights: list[float] = []
            seen_skills: set[int] = set()
            for item in skill_entries:
                skill_name = item.get("skill")
                if skill_name not in skill_index:
                    raise ValueError(f"组合池包含未知技能：{skill_name}")
                si = skill_index[skill_name]
                if si in seen_skills:
                    raise ValueError(f"{hero_name} 重复配置技能：{skill_name}")
                seen_skills.add(si)
                weight = float(item.get("weight", 1.0))
                if weight <= 0:
                    raise ValueError(f"{hero_name}+{skill_name} 权重必须大于 0")
                skill_ids.append(si)
                weights.append(weight)
            raw = np.asarray(weights, dtype=np.float64)
            self._heroes.append((hi, skill_ids, raw, raw / raw.sum()))

        missing = [name for i, name in enumerate(hero_names) if i not in seen_heroes]
        if missing:
            raise ValueError(f"组合池缺少英雄：{', '.join(missing)}")

    @property
    def builds(self) -> list[tuple[int, int]]:
        """返回组合池内的全部 (英雄下标, 技能下标)。"""
        return [
            (hero, skill)
            for hero, skill_ids, _weights, _probs in self._heroes
            for skill in skill_ids
        ]

    def sample_build(
        self, rng: np.random.Generator, explore_rate: float | None = None
    ) -> tuple[int, int]:
        rate = self.explore_rate if explore_rate is None else explore_rate
        if rng.random() < rate:
            return (
                int(rng.integers(0, len(self.hero_names))),
                int(rng.integers(0, len(self.skill_names))),
            )
        hero_slots = np.asarray([entry[0] for entry in self._heroes], dtype=np.int64)
        slot = int(rng.choice(len(self._heroes), p=self._hero_probs[hero_slots]))
        hero, skills, _weights, probs = self._heroes[slot]
        skill = int(skills[int(rng.choice(len(skills), p=probs))])
        return hero, skill

    def update_hero_weights(
        self,
        scores: dict[int, float],
        *,
        floor: float = 0.5,
    ) -> int:
        """提高近期低胜率英雄的出场率，同时保留出场概率下限。

        得分在 0..1 之间。传入的得分建议使用带先验的平滑胜率，避免小样本
        造成采样权重大幅摆动。以本次有足够样本的英雄平均得分为基准，低于
        平均得分的英雄获得较高权重。floor 限制最低采样权重。
        """
        if floor <= 0:
            raise ValueError("英雄采样权重下限必须大于 0")
        validated: dict[int, float] = {}
        for hero, score_value in scores.items():
            if not 0 <= int(hero) < len(self.hero_names):
                raise ValueError(f"未知英雄下标：{hero}")
            score = float(score_value)
            if not 0.0 <= score <= 1.0:
                raise ValueError(f"英雄得分应在 0..1 之间：{hero}={score}")
            validated[int(hero)] = score
        if not validated:
            return 0
        mean_score = float(np.mean(list(validated.values())))
        for hero, score in validated.items():
            # 系数 2 让 10 个百分点的表现差形成约 20% 的权重调整。
            self._hero_weights[hero] = max(float(floor), 1.0 + 2.0 * (mean_score - score))
        total = float(self._hero_weights.sum())
        self._hero_probs = self._hero_weights / total
        return len(validated)

    def hero_weights_snapshot(self) -> list[dict[str, Any]]:
        return [
            {
                "hero": name,
                "weight": round(float(self._hero_weights[i]), 6),
                "probability": round(float(self._hero_probs[i]), 6),
            }
            for i, name in enumerate(self.hero_names)
        ]

    def sample_pair(
        self, rng: np.random.Generator, explore_rate: float | None = None
    ) -> tuple[list[int], list[int]]:
        h0, s0 = self.sample_build(rng, explore_rate)
        h1, s1 = self.sample_build(rng, explore_rate)
        return [h0, h1], [s0, s1]

    def update_weights(
        self,
        scores: dict[tuple[int, int], float],
        *,
        floor: float = 0.35,
    ) -> int:
        """按平滑得分更新组合权重。

        scores 的值应在 0..1 之间，通常为 (胜场 + 0.5*平局 + 1)/(总局数 + 2)。
        没有出现在 scores 中的组合保持原权重；floor 保证每个组合仍有探索机会。
        """
        if floor <= 0:
            raise ValueError("组合权重下限必须大于 0")

        updated = 0
        next_heroes: list[tuple[int, list[int], np.ndarray, np.ndarray]] = []
        for hero, skill_ids, weights, _probs in self._heroes:
            new_weights = weights.copy()
            for i, skill in enumerate(skill_ids):
                if (hero, skill) not in scores:
                    continue
                score = float(scores[(hero, skill)])
                if not 0.0 <= score <= 1.0:
                    raise ValueError(f"组合得分应在 0..1 之间：{(hero, skill)}={score}")
                new_weights[i] = max(float(floor), score)
                updated += 1
            next_heroes.append((hero, skill_ids, new_weights, new_weights / new_weights.sum()))
        self._heroes = next_heroes
        return updated

    def weights_snapshot(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for hero, skill_ids, weights, probs in self._heroes:
            for i, skill in enumerate(skill_ids):
                rows.append(
                    {
                        "hero": self.hero_names[hero],
                        "skill": self.skill_names[skill],
                        "weight": round(float(weights[i]), 6),
                        "probability_within_hero": round(float(probs[i]), 6),
                    }
                )
        return rows

    def describe(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "explore_rate": self.explore_rate,
            "heroes": len(self._heroes),
            "combos": len(self.builds),
        }


def load_combo_sampler(
    manifest_path: str | Path | None,
    hero_names: list[str],
    skill_names: list[str],
) -> ComboSampler | None:
    if not manifest_path:
        return None
    return ComboSampler(manifest_path, hero_names, skill_names)
