"""HeroBattle 观测特征的 Python 侧升级工具。

旧模型使用 39 维输入，上一版为 41 维（追加两个技能可用标记）；当前布局为 96 维：
前 41 个特征的位置保持不变，末尾追加双方的行动历史、技能就绪释放率、已购装备、
累计购买数、技能 one-hot，以及购买序列槽位标记 self_buy_slot_norm
（索引 95，仅购买序列各槽位推理时写入）。旧记录升级时，新增特征没有记录，统一补 0。
"""

from __future__ import annotations

from typing import Iterable

import numpy as np


LEGACY_FEATURE_SIZE = 39
SELF_SKILL_READY_INDEX = 39
OPP_SKILL_READY_INDEX = 40
V41_FEATURE_SIZE = 41
FEATURE_SIZE = 96
BUY_SLOT_FEATURE_INDEX = 95

_SELF_SKILL_CD_INDEX = 4
_OPP_SKILL_CD_INDEX = 19 + 4


def skill_ready_from_cooldown(cooldown: float) -> float:
    return 1.0 if float(cooldown) <= 0.0 else 0.0


def upgrade_observation(features: Iterable[float]) -> np.ndarray:
    """把旧 39 维、上一版 41 维或当前观测统一为当前布局。"""
    arr = np.asarray(list(features), dtype=np.float32)
    if arr.shape == (FEATURE_SIZE,):
        return arr.copy()
    if arr.shape not in ((LEGACY_FEATURE_SIZE,), (V41_FEATURE_SIZE,)):
        raise ValueError(
            f"观测特征应为 {FEATURE_SIZE} 维、{V41_FEATURE_SIZE} 维或旧版 {LEGACY_FEATURE_SIZE} 维"
        )

    upgraded = np.zeros((FEATURE_SIZE,), dtype=np.float32)
    upgraded[:LEGACY_FEATURE_SIZE] = arr[:LEGACY_FEATURE_SIZE]
    if arr.shape == (V41_FEATURE_SIZE,):
        upgraded[LEGACY_FEATURE_SIZE:V41_FEATURE_SIZE] = arr[
            LEGACY_FEATURE_SIZE:V41_FEATURE_SIZE
        ]
    else:
        upgraded[SELF_SKILL_READY_INDEX] = skill_ready_from_cooldown(
            arr[_SELF_SKILL_CD_INDEX]
        )
        upgraded[OPP_SKILL_READY_INDEX] = skill_ready_from_cooldown(
            arr[_OPP_SKILL_CD_INDEX]
        )
    return upgraded
