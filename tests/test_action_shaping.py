"""动作成功奖励塑形（sim/action_shaping.py）的单元测试。"""

from __future__ import annotations

import numpy as np
import pytest

from sim.action_shaping import (
    ACTION_NAMES,
    action_succeeded,
    apply_action_bonus,
    apply_pray_bonus,
    format_action_bonus,
    format_action_bonus_text,
    format_action_target,
    format_action_target_text,
    is_action_spec,
    parse_action_bonus,
    parse_action_names,
    parse_action_target,
    parse_probability_value,
)


def test_parse_action_bonus_supports_single_all_and_override():
    assert parse_action_bonus("") == {}
    assert parse_action_bonus("pray=0.05") == {"pray": 0.05}
    assert parse_action_bonus("pray=0.05, heal=0.03") == {"pray": 0.05, "heal": 0.03}
    assert parse_action_bonus("pray=0.05，heal=0.03") == {"pray": 0.05, "heal": 0.03}

    all_bonus = parse_action_bonus("all=0.02")
    assert set(all_bonus) == set(ACTION_NAMES)
    assert all(value == pytest.approx(0.02) for value in all_bonus.values())

    # 后写的覆盖先写的；显式 0 表示移除
    parsed = parse_action_bonus("all=0.02,pray=0.08,heal=0")
    assert parsed["pray"] == pytest.approx(0.08)
    assert "heal" not in parsed
    assert parsed["attack"] == pytest.approx(0.02)

    with pytest.raises(ValueError):
        parse_action_bonus("pray")
    with pytest.raises(ValueError):
        parse_action_bonus("jump=0.1")
    with pytest.raises(ValueError):
        parse_action_bonus("pray=abc")
    with pytest.raises(ValueError):
        parse_action_bonus("pray=nan")


def test_parse_action_bonus_accepts_action_comma_value_pairs():
    # 交互/命令行主推写法：动作,数值（编号 1-5 / 英文名 / 中文名 / all 均可）
    assert parse_action_bonus("3,0.03") == {"pray": 0.03}
    assert parse_action_bonus("3，0.03") == {"pray": 0.03}
    assert parse_action_bonus("pray,0.03") == {"pray": 0.03}
    assert parse_action_bonus("恢复,0.04,祈福,0.02") == {"heal": 0.04, "pray": 0.02}
    assert parse_action_bonus("4,0.03,3,0.05") == {"heal": 0.03, "pray": 0.05}
    assert parse_action_bonus("4,0.03,3,0.05,3,0") == {"heal": 0.03}
    # 多个动作之间推荐用分号隔开（全角分号也行）
    assert parse_action_bonus("4,0.03;3,0.05") == {"heal": 0.03, "pray": 0.05}
    assert parse_action_bonus("4,0.03；3,0.05") == {"heal": 0.03, "pray": 0.05}
    assert parse_action_bonus("3,0.03; 4,0.04") == {"pray": 0.03, "heal": 0.04}
    all_pairs = parse_action_bonus("all,0.02")
    assert set(all_pairs) == set(ACTION_NAMES)
    assert all(value == pytest.approx(0.02) for value in all_pairs.values())
    assert parse_action_bonus("3,0") == {}

    with pytest.raises(ValueError):
        parse_action_bonus("3")
    with pytest.raises(ValueError):
        parse_action_bonus("3,abc")
    with pytest.raises(ValueError):
        parse_action_bonus("99,0.03")
    with pytest.raises(ValueError):
        parse_action_bonus("3,0.03,4")


def test_format_action_bonus_roundtrips():
    bonuses = {"heal": 0.03, "pray": 0.05}
    text = format_action_bonus(bonuses)
    assert text == "pray,0.05;heal,0.03"
    assert parse_action_bonus(text) == pytest.approx(bonuses)
    readable = format_action_bonus_text(bonuses)
    assert "pray +0.050" in readable and "heal +0.030" in readable
    assert format_action_bonus_text({}) == ""


def test_is_action_spec_distinguishes_action_lists():
    assert is_action_spec("3,0.03")
    assert is_action_spec("pray,0.03")
    assert is_action_spec("4,0.03,3,0.05")
    assert is_action_spec("4,0.03;3,0.05")
    assert is_action_spec("all,0.02")
    assert is_action_spec("pray=0.05")
    for action_list in ("", "4,3", "heal,pray", "all", "恢复,祈福", "3", "3,0.03;4"):
        assert not is_action_spec(action_list)


def test_action_succeeded_matches_rule_events():
    # 普攻：命中(pierce/hit)算成功；被完全格挡/平手不算
    assert action_succeeded(
        "attack",
        [{"type": "attack", "actor": 1, "target": 0, "damage": 90, "outcome": "hit"}],
        1,
    )
    assert not action_succeeded(
        "attack",
        [{"type": "attack", "actor": 1, "target": 0, "damage": 90, "outcome": "fullBlock"}],
        1,
    )
    assert not action_succeeded(
        "attack",
        [{"type": "attack", "actor": 1, "target": 0, "damage": 90, "outcome": "tie"}],
        1,
    )
    # 格挡反击的 counter 不是 learner 主动普攻成功
    assert not action_succeeded(
        "attack",
        [{"type": "attack", "actor": 1, "target": 0, "damage": 90, "outcome": "counter"}],
        1,
    )
    # 穿隙 effective>0 视为成功
    assert action_succeeded(
        "attack",
        [
            {
                "type": "attack",
                "actor": 1,
                "target": 0,
                "damage": 90,
                "outcome": "graze",
                "effective": 12,
            }
        ],
        1,
    )

    # 技能：伤害或治疗量 > 0 且 actor 是自己
    assert action_succeeded(
        "skill",
        [{"type": "skill", "actor": 0, "target": 1, "damage": 120, "heal": 0}],
        0,
    )
    assert action_succeeded(
        "skill",
        [{"type": "skill", "actor": 0, "target": 0, "damage": 0, "heal": 220}],
        0,
    )
    assert not action_succeeded(
        "skill",
        [{"type": "skill", "actor": 1, "target": 0, "damage": 120, "heal": 0}],
        0,
    )

    # 祈福 / 恢复：只认 success=true 且 actor 是自己
    assert action_succeeded(
        "pray", [{"type": "pray", "actor": 0, "success": True}], 0
    )
    assert not action_succeeded(
        "pray", [{"type": "pray", "actor": 0, "success": False}], 0
    )
    assert action_succeeded(
        "heal", [{"type": "heal", "actor": 1, "success": True, "value": 250}], 1
    )
    assert not action_succeeded(
        "heal", [{"type": "heal", "actor": 1, "success": False}], 1
    )

    # 格挡：对手普攻打到自己的座位才算成功；对手放技能 / 自己没被攻击不算
    assert action_succeeded(
        "block",
        [
            {"type": "block", "actor": 0},
            {"type": "attack", "actor": 1, "target": 0, "outcome": "fullBlock"},
        ],
        0,
    )
    assert action_succeeded(
        "block",
        [{"type": "attack", "actor": 1, "target": 0, "outcome": "pierce"}],
        0,
    )
    assert not action_succeeded(
        "block",
        [
            {"type": "block", "actor": 0},
            {"type": "skill", "actor": 1, "target": 0, "damage": 200},
        ],
        0,
    )
    # 自己攻击被别人格挡产生的对手反击（actor=对手,target=自己）不算自己格挡成功
    assert not action_succeeded(
        "block",
        [{"type": "attack", "actor": 1, "target": 0, "outcome": "counter"}],
        0,
    )


def test_apply_action_bonus_adds_reward_per_action_and_counts_triggers():
    rewards = np.zeros(4, dtype=np.float32)
    results = [
        {  # env0: learner seat0 选 pray(2) 且成功 -> +0.05
            "events": [{"type": "pray", "actor": 0, "success": True}]
        },
        {  # env1: learner seat0 选 heal(3) 未被打断 -> +0.03
            "events": [{"type": "heal", "actor": 0, "success": True, "value": 250}]
        },
        {  # env2: learner seat1 选 pray(2) 但被打断 -> 不加
            "events": [{"type": "pray", "actor": 1, "success": False}]
        },
        {  # env3: learner seat1 选 attack(0) 命中 -> attack 未在 bonuses 中不加
            "events": [{"type": "attack", "actor": 1, "target": 0, "outcome": "hit"}]
        },
    ]
    seats = np.array([0, 0, 1, 1], dtype=np.int64)
    actions = np.array([2, 3, 2, 0], dtype=np.int64)
    names = ["attack", "skill", "pray", "heal", "block"]
    bonuses = {"pray": 0.05, "heal": 0.03}
    triggers = apply_action_bonus(rewards, results, seats, actions, names, bonuses)
    assert triggers == {"pray": 1, "heal": 1}
    assert rewards.tolist() == pytest.approx([0.05, 0.03, 0.0, 0.0], abs=1e-6)

    # 空配置不改奖励
    untouched = np.zeros(4, dtype=np.float32)
    assert apply_action_bonus(untouched, results, seats, actions, names, {}) == {}
    assert untouched.tolist() == pytest.approx([0.0, 0.0, 0.0, 0.0])

    # 兼容旧接口：apply_pray_bonus 只统计祈福
    legacy = np.zeros(3, dtype=np.float32)
    legacy_results = results[:3]
    count = apply_pray_bonus(
        legacy, legacy_results, seats[:3], np.array([2, 2, 2]), 2, 0.25
    )
    assert count == 1
    assert legacy.tolist() == pytest.approx([0.25, 0.0, 0.0])


def test_parse_action_target_accepts_decimal_and_percent():
    assert parse_probability_value("0.05") == pytest.approx(0.05)
    assert parse_probability_value("5%") == pytest.approx(0.05)
    assert parse_probability_value("5％") == pytest.approx(0.05)
    assert parse_probability_value("100%") == pytest.approx(1.0)
    assert parse_probability_value("0") == pytest.approx(0.0)
    for bad in ("", "abc", "5%%", "-0.1", "1.5", "120%"):
        with pytest.raises(ValueError):
            parse_probability_value(bad)

    assert parse_action_target("") == {}
    assert parse_action_target("pray=0.05, heal=3%") == {
        "pray": 0.05,
        "heal": pytest.approx(0.03),
    }
    assert parse_action_target("pray=5%") == {"pray": pytest.approx(0.05)}
    # 动作,数值 写法：编号 / 英文名 / 中文名 + 小数 / 百分数
    assert parse_action_target("3,0.05") == {"pray": 0.05}
    assert parse_action_target("3,5%") == {"pray": pytest.approx(0.05)}
    assert parse_action_target("pray,5%,heal,3%") == {
        "pray": pytest.approx(0.05),
        "heal": pytest.approx(0.03),
    }
    # 多个动作用分号隔开
    assert parse_action_target("3,5%;4,3%") == {
        "pray": pytest.approx(0.05),
        "heal": pytest.approx(0.03),
    }


def test_mixed_width_punctuation_and_negative_bonus():
    # 中文/英文逗号、分号可任意混用（含全角/半角、空格）
    assert parse_action_bonus("3，0.03;4,0.04") == {"pray": 0.03, "heal": 0.04}
    assert parse_action_bonus("3,0.03；4，0.04") == {"pray": 0.03, "heal": 0.04}
    assert parse_action_bonus("3，0.03；4，0.04") == {"pray": 0.03, "heal": 0.04}
    assert parse_action_bonus("恢复，-0.03；3,-0.02") == {"heal": -0.03, "pray": -0.02}
    assert parse_action_bonus("all，-0.01") == {
        action: -0.01 for action in ACTION_NAMES
    }
    assert parse_action_target("3，5%；4,3%；恢复，2%") == {
        "pray": pytest.approx(0.05),
        "heal": pytest.approx(0.02),
    }
    assert is_action_spec("3，-0.03；4,0.04")
    assert format_action_bonus({"pray": -0.03, "heal": -0.02}) == "pray,-0.03;heal,-0.02"
    assert "pray -0.030" in format_action_bonus_text({"pray": -0.03})
    assert parse_action_target("pray,5%; heal,3%") == {
        "pray": pytest.approx(0.05),
        "heal": pytest.approx(0.03),
    }
    assert parse_action_target("恢复,3%") == {"heal": pytest.approx(0.03)}
    all_targets = parse_action_target("all,0.05")
    assert set(all_targets) == set(ACTION_NAMES)
    assert all(value == pytest.approx(0.05) for value in all_targets.values())
    # 后写覆盖先写；目标 0 表示压低该动作（保留条目）
    parsed = parse_action_target("all,0.05,block,0")
    assert parsed["block"] == pytest.approx(0.0)
    assert parsed["pray"] == pytest.approx(0.05)
    with pytest.raises(ValueError):
        parse_action_target("pray")
    with pytest.raises(ValueError):
        parse_action_target("jump=0.05")
    with pytest.raises(ValueError):
        parse_action_target("pray=150%")
    with pytest.raises(ValueError):
        parse_action_target("3,150%")


def test_format_action_target_roundtrips_and_names():
    targets = {"heal": 0.03, "pray": 0.05, "block": 0.0}
    text = format_action_target(targets)
    assert text == "pray,0.05;heal,0.03;block,0"
    assert parse_action_target(text) == pytest.approx(targets)
    readable = format_action_target_text(targets)
    assert "pray 5.0%" in readable and "heal 3.0%" in readable and "block 0.0%" in readable
    assert format_action_target_text({}) == ""

    assert parse_action_names("") == ["pray"]
    assert parse_action_names("4,3") == ["heal", "pray"]
    assert parse_action_names("恢复 祈福") == ["heal", "pray"]
    assert parse_action_names("all") == list(ACTION_NAMES)
    with pytest.raises(ValueError):
        parse_action_names("jump")
