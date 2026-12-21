"""动作成功奖励塑形：不改游戏规则，只给训练期“动作成功”的回合加额外奖励。

训练器每个环境每回合只产生终局胜负奖励（胜 +1 / 负 -1 / 平 0）。奖励塑形利用
规则引擎随状态返回的 ``events``（game.mjs ``resolveRoundDetailed``），按 learner
本回合选择的动作判断是否“成功”，成功则该步额外加 ``bonus``：

| 动作 | 成功判定（只认 actor == learner 座位的事件） |
|---|---|
| attack | 出现 attack 事件且 outcome 不是 fullBlock / tie / counter，实际伤害 > 0 |
| skill  | 出现 skill 事件且伤害 > 0 或治疗量 > 0 |
| pray   | 出现 pray 事件且 success=true（未被普攻或伤害技能打断） |
| heal   | 出现 heal 事件且 success=true（未被打断） |
| block  | 选择格挡且本回合对手有 attack 事件落在自己座位上（实际挡到攻击） |

规格字符串（命令行 ``--action-bonus`` 与一键训练交互输入共用）：
``3,0.03`` / ``3,0.03;4,0.04``（动作,数值 成对书写，多个动作之间用分号隔开；动作支持
编号 1-5 / 英文名 / 中文名）；``all,0.02`` 表示同时给 5 个动作各 +0.02；数值可写负数
表示惩罚（如 ``3,-0.03``）；中文/英文逗号与分号（`，`/`;`/`；`）可任意混用；后写的条目会
覆盖先写的同名动作。旧写法 ``pray=0.05,heal=0.03`` 与逗号串联写法仍兼容。

本模块同时提供「动作预期训练」的解析/格式化：``--action-target "3,0.05;4,3%"``
（小数 0.05 与百分数 5% 都表示 5%），用于训练器把指定动作在可用回合里的平均
选择概率拉向目标值（同样不改游戏规则）。
"""

from __future__ import annotations

import math
import re
from typing import Any

import numpy as np

ACTION_NAMES: tuple[str, ...] = ("attack", "skill", "pray", "heal", "block")
ACTION_LABELS: dict[str, str] = {
    "attack": "攻击",
    "skill": "技能",
    "pray": "祈福",
    "heal": "恢复",
    "block": "格挡",
}
ACTION_SUCCESS_RULES: dict[str, str] = {
    "attack": "普攻未被完全格挡 / 平手，且造成实际伤害 > 0",
    "skill": "技能结算成功（造成伤害 > 0 或治疗量 > 0）",
    "pray": "祈福未被打断（success=true）",
    "heal": "恢复未被打断（success=true）",
    "block": "选择格挡且本回合对手普攻落在自己身上（实际挡到攻击）",
}
ACTION_TARGET_RULES: dict[str, str] = {
    "attack": "把攻击在可用回合里的平均出招概率拉向目标值",
    "skill": "把技能在可用回合里的平均出招概率拉向目标值",
    "pray": "把祈福在可用回合里的平均出招概率拉向目标值",
    "heal": "把恢复在可用回合里的平均出招概率拉向目标值",
    "block": "把格挡在可用回合里的平均出招概率拉向目标值",
}


def _split_tokens(text: str) -> list[str]:
    """按逗号 / 分号 / 顿号 / 空格切分（全角符号也行）。"""
    normalized = (
        str(text or "")
        .replace("，", ",")
        .replace("；", ";")
        .replace("、", ",")
        .replace(";", ",")
    )
    return [token for token in re.split(r"[,\s]+", normalized) if token]


def _looks_like_spec_value(token: str) -> bool:
    """判断 token 是否像“数值”而不是动作编号（如 ``0.03`` / ``5%`` 是数值，``4`` 可能是动作编号）。"""
    text = str(token or "").strip()
    if not text:
        return False
    if text.endswith(("%", "％")):
        return True
    try:
        number = float(text)
    except ValueError:
        return False
    if number.is_integer() and 1 <= int(number) <= len(ACTION_NAMES):
        return False
    return True


def resolve_action_targets(raw_name: str) -> tuple[str, ...]:
    """把动作标识统一解析为动作名元组：编号 1-5 / 英文名 / 中文名 / all。"""
    name = str(raw_name or "").strip()
    lowered = name.lower()
    if lowered == "all":
        return ACTION_NAMES
    if lowered in ACTION_NAMES:
        return (lowered,)
    aliases = {label: key for key, label in ACTION_LABELS.items()}
    if name in aliases:
        return (aliases[name],)
    if lowered.isdigit() and 1 <= int(lowered) <= len(ACTION_NAMES):
        return (ACTION_NAMES[int(lowered) - 1],)
    raise ValueError(
        f"未知动作 {raw_name!r}：请输入编号 1-5、动作名"
        f"（{'/'.join(ACTION_NAMES)} 或中文名）或 all"
    )


def parse_probability_value(raw: str) -> float:
    """解析概率值：支持小数 ``0.05`` 与百分数 ``5%``，均转成 0..1 的小数。"""
    text = str(raw).strip()
    if not text:
        raise ValueError("概率值不能为空")
    if text.endswith(("%", "％")):
        try:
            value = float(text[:-1]) / 100.0
        except ValueError as exc:
            raise ValueError(f"概率数值无法解析：{raw!r}") from exc
    else:
        try:
            value = float(text)
        except ValueError as exc:
            raise ValueError(f"概率数值无法解析：{raw!r}") from exc
    if not math.isfinite(value) or not 0.0 <= value <= 1.0:
        raise ValueError(
            f"概率应在 0..1（或 0%..100%）之间：{raw!r}"
            "（例如 0.05 表示 5%，也可以直接写 5%）"
        )
    return value


def parse_action_names(raw: str) -> list[str]:
    """解析交互输入的动作列表（支持编号 1-5 / 英文名 / 中文名 / all），默认 pray。"""
    text = str(raw or "").strip()
    if not text:
        return ["pray"]
    names: list[str] = []
    for token in _split_tokens(text):
        for name in resolve_action_targets(token):
            if name not in names:
                names.append(name)
    return names


def split_action_spec_entries(text: str, *, what: str = "动作强化") -> list[tuple[tuple[str, ...], str]]:
    """解析「动作,数值」对：``3,0.03`` / ``pray,0.05`` / ``3,0.03;4,0.04``。

    多个动作之间用分号 ``;`` 隔开（逗号串联的旧写法与 ``动作=数值`` 旧写法仍兼容）。
    返回 [(动作名元组, 原始数值字符串), ...]。
    """
    raw = str(text or "").strip()
    if not raw:
        return []
    tokens = _split_tokens(raw)
    example = f"{what}格式应为 动作,数值（如 3,0.03；多个动作用分号隔开，如 3,0.03;4,0.04）"
    if any("=" in token for token in tokens):
        entries: list[tuple[tuple[str, ...], str]] = []
        for token in tokens:
            if "=" not in token:
                raise ValueError(f"{example}：{raw!r}")
            name_raw, value_raw = token.split("=", 1)
            entries.append((resolve_action_targets(name_raw), value_raw.strip()))
        return entries
    if len(tokens) >= 2 and len(tokens) % 2 == 0:
        pairs: list[tuple[tuple[str, ...], str]] = []
        for index in range(0, len(tokens), 2):
            name_token, value_token = tokens[index], tokens[index + 1]
            if not _looks_like_spec_value(value_token):
                raise ValueError(f"{example}：{raw!r}")
            pairs.append((resolve_action_targets(name_token), value_token))
        return pairs
    raise ValueError(f"{example}：{raw!r}")


def is_action_spec(text: str) -> bool:
    """判断输入是否为「动作,数值」规格（而不是单纯的动作列表如 ``4,3`` / ``heal,pray``）。"""
    raw = str(text or "").strip()
    if not raw:
        return False
    if "=" in raw:
        return True
    tokens = _split_tokens(raw)
    if len(tokens) < 2 or len(tokens) % 2 != 0:
        return False
    try:
        split_action_spec_entries(raw)
    except ValueError:
        return False
    return True


def parse_action_bonus(text: str) -> dict[str, float]:
    """解析 ``3,0.03`` / ``3,0.03;4,0.04`` / ``all,0.02`` 为 {动作: 奖励}。

    兼容旧写法 ``pray=0.05,heal=0.03``；``0`` 表示移除该动作。
    """
    bonuses: dict[str, float] = {}
    if not text:
        return bonuses
    for targets, value_raw in split_action_spec_entries(text, what="动作奖励"):
        try:
            value = float(value_raw)
        except ValueError as exc:
            raise ValueError(f"动作奖励数值无法解析：{value_raw!r}") from exc
        if not math.isfinite(value):
            raise ValueError(f"动作奖励必须是有限数值：{value_raw!r}")
        for target in targets:
            if value == 0.0:
                bonuses.pop(target, None)
            else:
                bonuses[target] = value
    return bonuses


def format_action_bonus(bonuses: dict[str, float]) -> str:
    """把 {动作: 奖励} 转回规格字符串：``pray,0.05;heal,0.03``（动作顺序固定）。"""
    parts: list[str] = []
    for action in ACTION_NAMES:
        value = float(bonuses.get(action, 0.0) or 0.0)
        if value != 0.0:
            parts.append(f"{action},{value:g}")
    return ";".join(parts)


def format_action_bonus_text(bonuses: dict[str, float]) -> str:
    """中文可读描述：``pray +0.050、heal +0.030``。"""
    parts = [
        f"{action} {float(bonuses[action]):+.3f}"
        for action in ACTION_NAMES
        if float(bonuses.get(action, 0.0) or 0.0) != 0.0
    ]
    return "、".join(parts)


def parse_action_target(text: str) -> dict[str, float]:
    """解析 ``3,5%`` / ``3,0.05;4,3%`` / ``all,0.05`` 为 {动作: 目标概率(0..1)}。

    概率值支持小数（``0.05`` = 5%）与百分数（``5%`` = 0.05）；动作可写编号 1-5 /
    英文名 / 中文名 / all；多个动作之间用分号隔开；兼容旧写法 ``pray=0.05,heal=3%``；
    后写覆盖先写。
    """
    targets: dict[str, float] = {}
    for names, value_raw in split_action_spec_entries(text, what="动作预期"):
        try:
            value = parse_probability_value(value_raw)
        except ValueError as exc:
            raise ValueError(f"动作预期概率无法解析：{value_raw!r}") from exc
        for name in names:
            targets[name] = value
    return targets


def format_action_target(targets: dict[str, float]) -> str:
    """把 {动作: 目标概率} 转回规格字符串：``pray,0.05;heal,0.03``（小数，动作顺序固定）。"""
    parts: list[str] = []
    for action in ACTION_NAMES:
        if action in targets and targets[action] is not None:
            parts.append(f"{action},{float(targets[action]):g}")
    return ";".join(parts)


def format_action_target_text(targets: dict[str, float]) -> str:
    """中文可读描述：``pray 5.0%、heal 3.0%``。"""
    parts = [
        f"{action} {float(targets[action]) * 100:.1f}%"
        for action in ACTION_NAMES
        if action in targets and targets[action] is not None
    ]
    return "、".join(parts)


def _actor(event: dict[str, Any]) -> int:
    try:
        return int(event.get("actor", -1))
    except (TypeError, ValueError):
        return -1


def _target(event: dict[str, Any]) -> int:
    try:
        return int(event.get("target", -1))
    except (TypeError, ValueError):
        return -1


def action_succeeded(action: str, events: list[dict[str, Any]], seat: int) -> bool:
    """判断 learner 在 ``seat`` 选择 ``action`` 后是否本回合成功。"""
    if action == "pray":
        return any(
            event.get("type") == "pray"
            and event.get("success") is True
            and _actor(event) == seat
            for event in events
        )
    if action == "heal":
        return any(
            event.get("type") == "heal"
            and event.get("success") is True
            and _actor(event) == seat
            for event in events
        )
    if action == "skill":
        for event in events:
            if event.get("type") != "skill" or _actor(event) != seat:
                continue
            damage = float(event.get("damage") or 0.0)
            healed = float(event.get("heal") or 0.0)
            if damage > 0.0 or healed > 0.0:
                return True
        return False
    if action == "attack":
        for event in events:
            if event.get("type") != "attack" or _actor(event) != seat:
                continue
            outcome = event.get("outcome")
            if outcome in ("fullBlock", "tie", "counter"):
                continue
            effective = event.get("effective")
            if effective is None:
                effective = event.get("damage")
            if float(effective or 0.0) > 0.0:
                return True
        return False
    if action == "block":
        for event in events:
            if event.get("type") != "attack":
                continue
            if _actor(event) == seat or _target(event) != seat:
                continue
            # counter 是格挡者的反击，不是对手打到自己身上的攻击
            if event.get("outcome") == "counter":
                continue
            return True
        return False
    return False


def apply_action_bonus(
    rewards: np.ndarray,
    results: list[dict[str, Any]],
    learner_seats: np.ndarray,
    action_choice: np.ndarray,
    action_names: list[str],
    bonuses: dict[str, float],
) -> dict[str, int]:
    """按动作成功事件给 ``rewards`` 加额外奖励，返回各动作触发次数。

    必须在组 batch 前调用（原地修改 ``rewards``）。``bonuses`` 为空或全 0 直接返回。
    """
    triggers: dict[str, int] = {
        action: 0 for action in bonuses if float(bonuses.get(action, 0.0) or 0.0) != 0.0
    }
    if not triggers:
        return triggers
    for action, bonus in bonuses.items():
        if action not in triggers or action not in action_names:
            continue
        action_index = action_names.index(action)
        bonus_value = float(bonus)
        for env_index in np.flatnonzero(action_choice == action_index):
            index = int(env_index)
            seat = int(learner_seats[index])
            events = results[index].get("events") or []
            if action_succeeded(action, events, seat):
                rewards[index] += bonus_value
                triggers[action] += 1
    return triggers


def apply_pray_bonus(
    rewards: np.ndarray,
    results: list[dict[str, Any]],
    learner_seats: np.ndarray,
    action_choice: np.ndarray,
    pray_index: int,
    bonus: float,
) -> int:
    """兼容旧接口：只给祈福成功加奖励，返回触发次数。"""
    if bonus == 0.0:
        return 0
    triggers = 0
    for env_index in np.flatnonzero(action_choice == pray_index):
        index = int(env_index)
        seat = int(learner_seats[index])
        events = results[index].get("events") or []
        if action_succeeded("pray", events, seat):
            rewards[index] += float(bonus)
            triggers += 1
    return triggers
