"""HeroBattle 观测特征的 Python 侧升级工具。

旧模型使用 39 维输入。为了不破坏已导出的权重，前 39 个特征的位置保持不变；
新的技能可用标记追加在末尾，其中 ``1`` 表示当前可以释放技能，``0`` 表示冷却中。
"""

from __future__ import annotations

from typing import Iterable

import numpy as np


LEGACY_FEATURE_SIZE = 39
SELF_SKILL_READY_INDEX = 39
OPP_SKILL_READY_INDEX = 40
FEATURE_SIZE = 41

_SELF_SKILL_CD_INDEX = 4
_OPP_SKILL_CD_INDEX = 19 + 4


def skill_ready_from_cooldown(cooldown: float) -> float:
    return 1.0 if float(cooldown) <= 0.0 else 0.0


def upgrade_observation(features: Iterable[float]) -> np.ndarray:
    """把旧 39 维或当前 41 维观测统一为当前布局。"""
    arr = np.asarray(list(features), dtype=np.float32)
    if arr.shape == (FEATURE_SIZE,):
        return arr.copy()
    if arr.shape != (LEGACY_FEATURE_SIZE,):
        raise ValueError(
            f"观测特征应为 {FEATURE_SIZE} 维或旧版 {LEGACY_FEATURE_SIZE} 维"
        )

    upgraded = np.empty((FEATURE_SIZE,), dtype=np.float32)
    upgraded[:LEGACY_FEATURE_SIZE] = arr
    upgraded[SELF_SKILL_READY_INDEX] = skill_ready_from_cooldown(
        arr[_SELF_SKILL_CD_INDEX]
    )
    upgraded[OPP_SKILL_READY_INDEX] = skill_ready_from_cooldown(
        arr[_OPP_SKILL_CD_INDEX]
    )
    return upgraded
