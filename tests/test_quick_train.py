"""一键训练脚本的单元测试：选择解析、训练命令、决策汇总与末位淘汰纳池。"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from sim import quick_train as qt


def make_args(**overrides) -> argparse.Namespace:
    values = {
        "games": 2000,
        "envs": 64,
        "horizon": 4096,
        "lr": 5e-5,
        "seed": 20261221,
        "device": "cpu",
        "max_updates": 1000,
    }
    values.update(overrides)
    return argparse.Namespace(**values)


def make_entry(index: int) -> dict:
    return {
        "id": f"model-{index}",
        "checkpoint_path": REPO / f"sim/runs/model-{index}/ckpt.pt",
        "specialist_hero": "",
    }


def test_parse_multi_selection_supports_all_ranges_ids_and_dedup():
    entries = [{"id": f"m{i}"} for i in range(5)]
    assert qt.parse_multi_selection("all", entries) == [0, 1, 2, 3, 4]
    assert qt.parse_multi_selection("1,3,5", entries) == [0, 2, 4]
    assert qt.parse_multi_selection("2-4", entries) == [1, 2, 3]
    assert qt.parse_multi_selection("m1, 2, 4-5", entries) == [1, 3, 4]
    assert qt.parse_multi_selection("", entries) == []
    with pytest.raises(ValueError):
        qt.parse_multi_selection("9", entries)


def test_build_train_command_uses_only_frozen_pool_anchors_and_target_games(tmp_path):
    profile = {
        "checkpoint_path": tmp_path / "ckpt.pt",
        "hidden_sizes": [256, 256],
        "moe": False,
        "expert_hidden": 32,
        "specialist_hero": "",
    }
    sparring = [make_entry(0), make_entry(1)]
    cmd = qt.build_train_command(profile, sparring, tmp_path / "out", make_args(), REPO)
    assert "--resume" in cmd and str(profile["checkpoint_path"]) in cmd
    assert "--anchors" in cmd
    anchor_start = cmd.index("--anchors")
    assert cmd[anchor_start + 1 : anchor_start + 3] == [
        str(sparring[0]["checkpoint_path"]),
        str(sparring[1]["checkpoint_path"]),
    ]
    assert cmd[cmd.index("--anchor-prob") + 1] == "1.0"
    assert cmd[cmd.index("--random-prob") + 1] == "0.0"
    assert cmd[cmd.index("--snapshot-every") + 1] == "0"
    assert cmd[cmd.index("--pool-size") + 1] == "0"
    assert cmd[cmd.index("--target-games") + 1] == "2000"
    assert cmd[cmd.index("--updates") + 1] == "1000"
    assert cmd[cmd.index("--minibatch") + 1] == "512"
    assert "--moe" not in cmd
    assert "--specialist-hero" not in cmd
    assert "--combos" in cmd
    with pytest.raises(ValueError):
        qt.build_train_command(profile, [], tmp_path / "out", make_args(), REPO)


def test_build_train_command_adds_moe_and_specialist_flags(tmp_path):
    moe_profile = {
        "checkpoint_path": tmp_path / "moe.pt",
        "hidden_sizes": [256, 256],
        "moe": True,
        "expert_hidden": 32,
        "specialist_hero": "",
    }
    cmd = qt.build_train_command(moe_profile, [make_entry(0)], tmp_path / "out", make_args(), REPO)
    assert "--moe" in cmd
    assert cmd[cmd.index("--moe-expert-hidden") + 1] == "32"

    specialist_profile = {
        "checkpoint_path": tmp_path / "sp.pt",
        "hidden_sizes": [128, 128],
        "moe": False,
        "expert_hidden": 32,
        "specialist_hero": "圣骑士",
    }
    cmd = qt.build_train_command(
        specialist_profile, [make_entry(0)], tmp_path / "out", make_args(), REPO
    )
    assert cmd[cmd.index("--specialist-hero") + 1] == "圣骑士"
    assert cmd[cmd.index("--minibatch") + 1] == "256"


def test_aggregate_decisions_combines_action_and_buy_probabilities():
    def report(actions: dict[str, int], buys: dict[str, int], games: int) -> dict:
        return {
            "games": games,
            "action_distribution": {"model": {"counts": actions}},
            "buy_distribution": {"model": {"counts": buys}},
        }

    reports = [
        report(
            {"attack": 6, "skill": 2, "pray": 1, "heal": 1, "block": 0},
            {"none": 6, "匕首": 2, "布甲": 0},
            10,
        ),
        report(
            {"attack": 4, "skill": 2, "pray": 2, "heal": 2, "block": 0},
            {"none": 6, "匕首": 1, "布甲": 2},
            10,
        ),
    ]
    result = qt.aggregate_decisions(reports)
    assert result["total_decisions"] == 20
    assert result["total_games"] == 20
    assert result["action"]["counts"] == {
        "attack": 10,
        "skill": 4,
        "pray": 3,
        "heal": 3,
        "block": 0,
    }
    assert result["action"]["rates"]["attack"] == pytest.approx(0.5)
    assert result["action"]["rates"]["skill"] == pytest.approx(0.2)
    # 购买统计只看“平均每局买多少件”：匕首 3 件 / 20 局、布甲 2 件 / 20 局，共 5 件 / 20 局
    assert result["total_purchases"] == 5
    assert result["buy"]["counts"] == {"匕首": 3, "布甲": 2}
    assert result["buy"]["per_game"]["匕首"] == pytest.approx(3 / 20)
    assert result["buy"]["per_game"]["布甲"] == pytest.approx(2 / 20)
    assert result["buy"]["buys_per_game"] == pytest.approx(5 / 20)
    assert "none" not in result["buy"]["counts"]
    assert "event_rates" not in result["buy"]
    assert qt.item_purchase_frequency(0.5) == "约每 2.0 局 1 件"
    assert qt.item_purchase_frequency(1.5) == "每局约 1.5 件"
    assert qt.item_purchase_frequency(0.0) == "—"
    # 展示口径：总局数里购买了几次（件/总局数）+ 括号内频次换算，避免出现「0.00 件/局（约每 342.9 局 1 件）」
    assert qt.format_purchase_count(3, 20) == "3 件/20 局"
    assert qt.format_purchase_count(7, 2400) == "7 件/2400 局"
    assert qt.format_purchase_item("匕首", 3, 20, 3 / 20) == "匕首 3 件/20 局（约每 6.7 局 1 件）"
    assert qt.format_purchase_item("铁甲", 3766, 2400, 3766 / 2400) == "铁甲 3766 件/2400 局（每局约 1.6 件）"
    assert qt.format_purchase_item("匕首", 7, 2400, 7 / 2400) == "匕首 7 件/2400 局（约每 342.9 局 1 件）"


def test_select_last_place_uses_lowest_strength_score(tmp_path):
    entries = [
        {"id": "a-u10", "real_score": 0.62},
        {"id": "b-u20", "real_score": 0.45},
        {"id": "c-u30", "real_score": 0.73},
    ]
    entry, score = qt.select_last_place(entries, tmp_path)
    assert entry["id"] == "b-u20"
    assert score == pytest.approx(0.45)

    # 通用模型没有 real_score 时，读取 multibuy-eval summary 的 combined 分
    summary = tmp_path / "sim/runs/pool-selection/multibuy-eval/summary.json"
    summary.parent.mkdir(parents=True, exist_ok=True)
    summary.write_text(
        json.dumps(
            {
                "candidates": {
                    "model-a": {"combined": 0.61},
                    "model-b": {"combined": 0.40},
                }
            }
        ),
        encoding="utf-8",
    )
    general_entries = [
        {"id": "model-a-u1"},
        {"id": "model-b-u2"},
    ]
    entry, score = qt.select_last_place(general_entries, tmp_path)
    assert entry["id"] == "model-b-u2"
    assert score == pytest.approx(0.40)

    # 全部无评分时退回 manifest 最后一位
    entry, score = qt.select_last_place([{"id": "x"}, {"id": "y"}], tmp_path / "empty")
    assert entry["id"] == "y"
    assert score is None


def test_derive_new_id_rename_and_next_base_helpers(tmp_path):
    profile = {"base_id": "tactician-v31", "id": "tactician-v31-u1170"}
    pool_dir = tmp_path
    # 纳池时改名：只给基础名则自动补 -u<update>；带 -u 后缀则按完整 id 用
    assert qt.derive_new_id(
        profile, 1185, set(), pool_dir, requested_base="tactician-v32"
    ) == "tactician-v32-u1185"
    assert qt.derive_new_id(
        profile, 1185, set(), pool_dir, requested_base="tactician-v32-u1200"
    ) == "tactician-v32-u1200"
    (pool_dir / "tactician-v32-u1185.json").write_text("{}", encoding="utf-8")
    assert qt.derive_new_id(
        profile, 1185, set(), pool_dir, ts="20261221-120000", requested_base="tactician-v32"
    ) == "tactician-v32-u1185-120000"
    assert qt.resolve_renamed_model_id("tactician-v33", 1278) == "tactician-v33-u1278"
    assert qt.resolve_renamed_model_id("tactician-v33-u1300", 1278) == "tactician-v33-u1300"
    assert qt.resolve_renamed_model_id("", 1278) == ""
    assert qt.sanitize_model_base(" tactician v33! ") == "tactician-v33"
    assert qt.suggest_next_base_name("tactician-v32") == "tactician-v33"
    assert qt.suggest_next_base_name("moe-v14") == "moe-v15"
    assert qt.suggest_next_base_name("tactician") == "tactician-next"


def test_pick_retire_entries_is_scoped_to_same_series(tmp_path):
    entries = [
        {"id": "moe-v14-u260", "family": "moe"},
        {"id": "tactician-v31-u1170", "family": "tactician"},
        {
            "id": "specialist-paladin-v8-u1620",
            "specialist_hero": "圣骑士",
            "hero_slug": "paladin",
            "real_score": 0.67,
        },
        {
            "id": "specialist-paladin-v8-u1665",
            "specialist_hero": "圣骑士",
            "hero_slug": "paladin",
        },
        {
            "id": "specialist-priest-v8-u2560",
            "specialist_hero": "牧师",
            "hero_slug": "priest",
            "real_score": 0.58,
        },
    ]
    # 新圣骑士只替换同英雄旧专精（多余的副本一并清理），不碰通用模型和其他英雄
    plans = qt.pick_retire_entries(
        {
            "id": "specialist-paladin-v8-u1634",
            "specialist_hero": "圣骑士",
            "hero_slug": "paladin",
        },
        entries,
        tmp_path,
    )
    assert [entry["id"] for entry, _ in plans] == [
        "specialist-paladin-v8-u1620",
        "specialist-paladin-v8-u1665",
    ]
    assert plans[0][1] == pytest.approx(0.67)
    assert plans[1][1] is None
    # 通用模型按 family 判断系列：即使 base 名不同（tactician-v31 / v33）也属同系列
    assert qt.general_series_key({"id": "tactician-v31-u1170", "family": "tactician"}) == "tactician"
    assert qt.general_series_key({"id": "tactician-v33-u1300"}) == "tactician"
    assert qt.general_series_key({"id": "moe-v14-u260", "family": "moe"}) == "moe"
    # 该英雄还没有专精时不淘汰任何模型（随机池 +1）
    assert (
        qt.pick_retire_entries(
            {"id": "specialist-mage-v9-u100", "specialist_hero": "法师", "hero_slug": "mage"},
            entries,
            tmp_path,
        )
        == []
    )
    assert qt.build_retire_hint({"specialist_hero": "法师"}, entries, tmp_path).startswith(
        "池内没有同英雄旧专精"
    )
    assert "同英雄（圣骑士）专精" in qt.build_retire_hint(
        {"id": "specialist-paladin-v8-u1635", "specialist_hero": "圣骑士"}, entries, tmp_path
    )
    assert qt.build_retire_hint({}, entries, tmp_path, requested="x-u1") == "替换 x-u1"
    # 通用池只有 2 个通用（moe + tactician）时还有空位：新通用入池不淘汰
    assert qt.pick_retire_entries({"id": "tactician-v33-u1300"}, entries, tmp_path / "empty") == []
    hint = qt.build_retire_hint({"id": "tactician-v33-u1300"}, entries, tmp_path / "empty")
    assert "通用池还有空位（2/4）" in hint


def test_general_slots_keep_each_series_and_eliminate_weakest_extra(tmp_path):
    # 4 个通用槽：moe / research / tactician-v31 + 第 4 个浮动位 tactician-v33
    base = [
        {"id": "moe-v14-u260", "family": "moe", "combined": 0.61},
        {"id": "research-v3-u360", "family": "research", "combined": 0.59},
        {"id": "tactician-v31-u1170", "family": "tactician", "combined": 0.626},
        {"id": "tactician-v33-u1315", "family": "tactician"},
    ]
    # 满 4 槽后新 tactician 入池 → 5 个超限：只在「非系列唯一」里末位淘汰（有评分最低的 v31）
    plans = qt.pick_retire_entries({"id": "tactician-v34-u1400"}, base, tmp_path / "empty")
    assert [entry["id"] for entry, _ in plans] == ["tactician-v31-u1170"]
    assert plans[0][1] == pytest.approx(0.626)
    # 新 moe 入池：候选是 moe-v14（同系列还有新 moe）、tactician 两兄弟；末位淘汰最弱的 moe-v14
    plans = qt.pick_retire_entries({"id": "moe-v15-u100"}, base, tmp_path / "empty")
    assert [entry["id"] for entry, _ in plans] == ["moe-v14-u260"]
    # 全新系列入池：从有多余副本的 tactician 系列里淘汰最弱的 v31，新系列保留（不碰唯一副本的 moe/research）
    plans = qt.pick_retire_entries({"id": "guardian-v1-u50"}, base, tmp_path / "empty")
    assert [entry["id"] for entry, _ in plans] == ["tactician-v31-u1170"]
    hint = qt.build_retire_hint({"id": "tactician-v34-u1400"}, base, tmp_path / "empty")
    assert "通用池满 4 槽，末位淘汰：tactician-v31-u1170" in hint
    # 每个系列都只有 1 个时，新系列入池不淘汰任何系列（池子允许超过 4 槽）
    solo = [
        {"id": "moe-v1-u10", "family": "moe"},
        {"id": "research-v1-u10", "family": "research"},
        {"id": "tactician-v1-u10", "family": "tactician"},
        {"id": "guardian-v1-u10", "family": "guardian"},
    ]
    assert qt.pick_retire_entries({"id": "support-v1-u10"}, solo, tmp_path / "empty") == []
    assert "本次不淘汰" in qt.build_retire_hint({"id": "support-v1-u10"}, solo, tmp_path / "empty")


def test_promote_rejects_cross_series_retire(tmp_path):
    pool_dir = tmp_path / "pool"
    pool_dir.mkdir()
    manifest = {
        "version": 1,
        "models": [{"id": "moe-v14-u260"}],
        "specialists": [
            {
                "id": "specialist-paladin-v8-u1620",
                "specialist_hero": "圣骑士",
                "hero_slug": "paladin",
            },
            {
                "id": "specialist-priest-v8-u2560",
                "specialist_hero": "牧师",
                "hero_slug": "priest",
            },
        ],
        "retired": [],
    }
    manifest_path = pool_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(ValueError, match="不是同英雄"):
        qt.promote_to_pool(
            repo_dir=tmp_path,
            pool_dir=pool_dir,
            manifest_path=manifest_path,
            profile={
                "id": "specialist-paladin-v8-u1620",
                "base_id": "specialist-paladin-v8",
                "specialist_hero": "圣骑士",
            },
            final_checkpoint=tmp_path / "latest.pt",
            final_update=1635,
            run_dir=tmp_path / "run",
            report_rel="report.json",
            protagonist_id="specialist-paladin-v8-u1620",
            sparring_ids=[],
            trained_episodes=0,
            trained_updates=0,
            requested_retire_id="specialist-priest-v8-u2560",
            ts="20261221-150000",
        )


def test_derive_new_id_and_manifest_update_retires_last_place(tmp_path):
    pool_dir = tmp_path / "pool"
    pool_dir.mkdir()
    profile = {"id": "tactician-v31-u1170", "base_id": "tactician-v31"}
    existing = {"tactician-v31-u1170", "tactician-v32-u1230"}
    assert qt.derive_new_id(profile, 1185, existing, pool_dir, ts="20261221-120000") == "tactician-v31-u1185"
    (pool_dir / "tactician-v31-u1185.json").write_text("{}", encoding="utf-8")
    assert qt.derive_new_id(profile, 1185, existing, pool_dir, ts="20261221-120000") == "tactician-v31-u1185-120000"

    manifest = {
        "version": 1,
        "models": [
            {"id": "tactician-v31-u1170", "family": "tactician"},
            {"id": "tactician-v32-u1230", "family": "tactician"},
        ],
        "specialists": [{"id": "specialist-paladin-v8-u1620", "specialist_hero": "圣骑士"}],
        "retired": [{"id": "old", "reason": "history", "at": "20261219-000000"}],
    }
    new_entry = {"id": "specialist-paladin-v8-u1635", "specialist_hero": "圣骑士"}
    updated, retired = qt.apply_manifest_update(
        manifest,
        new_entry,
        ["tactician-v32-u1230"],
        "20261221-120000",
        ["同英雄专精迭代"],
    )
    assert [entry["id"] for entry in retired] == ["tactician-v32-u1230"]
    assert [e["id"] for e in updated["models"]] == ["tactician-v31-u1170"]
    assert [e["id"] for e in updated["specialists"]] == [
        "specialist-paladin-v8-u1620",
        "specialist-paladin-v8-u1635",
    ]
    assert updated["retired"][-1] == {
        "id": "tactician-v32-u1230",
        "reason": "同英雄专精迭代",
        "at": "20261221-120000",
    }
    # 原 manifest 不被就地修改
    assert len(manifest["models"]) == 2
    assert len(manifest["retired"]) == 1
    # 支持一次替换多个同系列旧模型（如清理同英雄多余的专精副本）
    multi_manifest = {
        "version": 1,
        "models": [],
        "specialists": [
            {"id": "specialist-paladin-v8-u1620", "specialist_hero": "圣骑士"},
            {"id": "specialist-paladin-v9-u1680", "specialist_hero": "圣骑士"},
            {"id": "specialist-priest-v8-u2560", "specialist_hero": "牧师"},
        ],
        "retired": [],
    }
    updated2, retired2 = qt.apply_manifest_update(
        multi_manifest,
        new_entry,
        ["specialist-paladin-v8-u1620", "specialist-paladin-v9-u1680"],
        "t",
        ["replaced a", "replaced b"],
    )
    assert [item["id"] for item in retired2] == [
        "specialist-paladin-v8-u1620",
        "specialist-paladin-v9-u1680",
    ]
    assert [e["id"] for e in updated2["specialists"]] == [
        "specialist-priest-v8-u2560",
        "specialist-paladin-v8-u1635",
    ]
    assert [r["reason"] for r in updated2["retired"]] == ["replaced a", "replaced b"]
    with pytest.raises(ValueError):
        qt.apply_manifest_update(manifest, new_entry, ["missing"], "t", "x")
    with pytest.raises(ValueError):
        qt.apply_manifest_update(manifest, {"id": "tactician-v31-u1170"}, None, "t", "x")


def test_recent_quick_runs_prefers_newest_latest_checkpoint(tmp_path):
    runs = tmp_path / "sim" / "runs"
    old = runs / "quick-old-20261220-000000"
    new = runs / "quick-new-20261221-000000"
    old.mkdir(parents=True)
    new.mkdir(parents=True)
    (old / "latest.pt").write_bytes(b"old")
    (old / "ckpt_0010.pt").write_bytes(b"old-ckpt")
    (new / "ckpt_0020.pt").write_bytes(b"new-ckpt")
    import os
    import time

    os.utime(old / "latest.pt", (time.time() - 100, time.time() - 100))
    os.utime(new / "ckpt_0020.pt", (time.time(), time.time()))
    recent = qt.recent_quick_runs(tmp_path, limit=5)
    assert len(recent) == 2
    assert recent[0][0] == new
    assert recent[0][1] == new / "ckpt_0020.pt"
    assert qt.latest_quick_checkpoint(tmp_path) == new / "ckpt_0020.pt"


def test_build_train_command_passes_action_bonus_and_target_options(tmp_path):
    profile = {
        "checkpoint_path": tmp_path / "ckpt.pt",
        "hidden_sizes": [128, 128],
        "moe": False,
        "expert_hidden": 32,
        "specialist_hero": "",
    }
    args = make_args(
        action_bonus="pray=0.05,heal=0.03",
        pray_bonus=0.0,
        action_target="pray=0.05,heal=3%",
        action_target_coef=2.0,
    )
    config = qt.apply_action_config(args, qt.action_config_from_args(args))
    assert config["action_target"] == {"pray": 0.05, "heal": 0.03}
    cmd = qt.build_train_command(
        profile, [make_entry(0)], tmp_path / "out", args, REPO
    )
    assert cmd[cmd.index("--action-bonus") + 1] == "pray,0.05;heal,0.03"
    assert "--pray-bonus" not in cmd
    assert cmd[cmd.index("--action-target") + 1] == "pray,0.05;heal,0.03"
    assert cmd[cmd.index("--action-target-coef") + 1] == "2.0"
    assert "--pray-target" not in cmd
    # 部署偏置已移除
    assert "--pray-bias" not in cmd
    # 普通陪练没有专精英雄时不传 --anchor-heroes
    assert "--anchor-heroes" not in cmd

    # 旧参数 --pray-bonus 仍兼容
    legacy = make_args(action_bonus="", pray_bonus=0.05)
    legacy_cmd = qt.build_train_command(
        profile, [make_entry(0)], tmp_path / "out", legacy, REPO
    )
    assert legacy_cmd[legacy_cmd.index("--pray-bonus") + 1] == "0.05"

    # 旧参数 --pray-target / --pray-target-coef 等价于 --action-target pray=X
    legacy_target = make_args(pray_target=0.05, pray_target_coef=2.0)
    normalized = qt.apply_action_config(
        legacy_target, qt.action_config_from_args(legacy_target)
    )
    assert normalized["action_target"] == {"pray": 0.05}
    legacy_target_cmd = qt.build_train_command(
        profile, [make_entry(0)], tmp_path / "out", legacy_target, REPO
    )
    assert legacy_target_cmd[legacy_target_cmd.index("--action-target") + 1] == "pray,0.05"
    assert (
        legacy_target_cmd[legacy_target_cmd.index("--action-target-coef") + 1]
        == "2.0"
    )

    plain = qt.build_train_command(
        profile, [make_entry(0)], tmp_path / "out", make_args(), REPO
    )
    assert "--action-bonus" not in plain
    assert "--pray-bonus" not in plain
    assert "--action-target" not in plain
    assert "--pray-target" not in plain
    assert "--pray-bias" not in plain


def test_build_train_command_binds_specialist_sparring_heroes(tmp_path):
    profile = {
        "checkpoint_path": tmp_path / "ckpt.pt",
        "hidden_sizes": [256, 256],
        "moe": False,
        "expert_hidden": 32,
        "specialist_hero": "",
    }
    warrior = {
        "id": "specialist-warrior-v8-u3680",
        "checkpoint_path": REPO / "sim/runs/specialist-v8-warrior-r1/ckpt_3680.pt",
        "specialist_hero": "战士",
    }
    paladin = {
        "id": "specialist-paladin-v8-u1620",
        "checkpoint_path": REPO / "sim/runs/specialist-v8-paladin-r1/ckpt_1620.pt",
        "specialist_hero": "圣骑士",
    }
    general = make_entry(1)
    cmd = qt.build_train_command(
        profile, [warrior, general, paladin], tmp_path / "out", make_args(), REPO
    )
    anchor_start = cmd.index("--anchor-heroes")
    assert cmd[anchor_start + 1 : anchor_start + 4] == ["战士", "random", "圣骑士"]


def test_action_config_helpers_roundtrip_from_args_and_from_interactive():
    args = make_args(action_bonus="", pray_bonus=0.0, action_target="", action_target_coef=None)
    config = qt.action_config_from_args(args)
    assert config == {
        "action_bonus": {},
        "action_target": {},
        "action_target_coef": 1.0,
    }
    assert not qt.has_action_shaping(config)
    assert qt.describe_action_shaping(config) == "无"

    config = qt.apply_action_config(
        args,
        {
            "action_bonus": {"pray": 0.05, "heal": 0.03},
            "action_target": {"pray": 0.05, "heal": 0.03},
            "action_target_coef": 2.0,
        },
    )
    assert args.action_bonus == "pray,0.05;heal,0.03"
    assert args.pray_bonus == 0.0
    assert args.action_target == "pray,0.05;heal,0.03"
    assert args.action_target_coef == pytest.approx(2.0)
    assert qt.has_action_shaping(config)
    text = qt.describe_action_shaping(config)
    assert "动作奖励强化" in text
    assert "pray +0.050" in text and "heal +0.030" in text
    assert "动作预期训练" in text
    assert "pray 5.0%" in text and "heal 3.0%" in text
    assert "2.0" in text

    # 旧 --pray-bonus 与新 --action-bonus 合并到 pray
    legacy = make_args(action_bonus="heal=0.02,pray=0.01", pray_bonus=0.04)
    merged = qt.action_config_from_args(legacy)
    assert merged["action_bonus"] == {"heal": 0.02, "pray": 0.05}
    # 旧 --pray-target 并入 action_target；非法值报错
    legacy_target = qt.action_config_from_args(
        make_args(action_target="heal=3%", pray_target=0.05)
    )
    assert legacy_target["action_target"] == {"pray": 0.05, "heal": 0.03}
    with pytest.raises(SystemExit):
        qt.action_config_from_args(make_args(action_bonus="pray=abc"))
    with pytest.raises(SystemExit):
        qt.action_config_from_args(make_args(action_target="pray=abc"))
    with pytest.raises(SystemExit):
        qt.action_config_from_args(make_args(action_target="pray=0.05", action_target_coef=0.0))


def test_build_resume_command_includes_shaping_flags():
    assert qt.build_resume_command("x.pt", make_args()) == (
        "python sim/quick_train.py --protagonist x.pt --sparring all"
    )
    args = make_args(
        action_bonus="pray=0.05,heal=0.03",
        action_target="pray=5%,heal=3%",
        action_target_coef=2.0,
    )
    qt.apply_action_config(args, qt.action_config_from_args(args))
    cmd = qt.build_resume_command("sim/runs/x/latest.pt", args)
    assert "--protagonist sim/runs/x/latest.pt" in cmd
    assert "--action-bonus pray,0.05;heal,0.03" in cmd
    assert "--action-target pray,0.05;heal,0.03 --action-target-coef 2.0" in cmd
    assert "--pray-bias" not in cmd
    # 旧 --pray-bonus 仍可出现在续训命令里
    legacy = qt.build_resume_command("x.pt", make_args(action_bonus="", pray_bonus=0.05))
    assert "--pray-bonus 0.05" in legacy


def test_prompt_next_step_defaults_and_aliases(monkeypatch):
    answers = iter(["", "2", "report", "q", "what", "3"])
    monkeypatch.setattr("builtins.input", lambda *_a, **_k: next(answers))
    assert qt.prompt_next_step() == "continue"
    assert qt.prompt_next_step() == "new"
    assert qt.prompt_next_step() == "report"
    assert qt.prompt_next_step() == "exit"
    # 无法识别的输入会重新询问
    assert qt.prompt_next_step() == "report"


def test_resolve_sparring_spec_excludes_protagonist_and_validates(tmp_path):
    entries = [
        {"id": "a", "checkpoint_path": tmp_path / "a.pt", "checkpoint_exists": True},
        {"id": "b", "checkpoint_path": tmp_path / "b.pt", "checkpoint_exists": True},
        {"id": "c", "checkpoint_path": tmp_path / "c.pt", "checkpoint_exists": False},
    ]
    selected = qt.resolve_sparring_spec(["1", "2"], entries, "a")
    assert [entry["id"] for entry in selected] == ["b"]
    with pytest.raises(ValueError):
        qt.resolve_sparring_spec(["3"], entries, "a")
    with pytest.raises(ValueError):
        qt.resolve_sparring_spec(["1"], entries, "a")
    with pytest.raises(ValueError):
        qt.resolve_sparring_spec([], entries, "a")


def test_choose_action_shaping_interactive_parses_actions(monkeypatch):
    current = {
        "action_bonus": {},
        "action_target": {},
        "action_target_coef": 1.0,
    }
    # 选项 1：先选一个动作（可写中文名），再填统一奖励值
    answers = iter(["1", "恢复", "0.04"])
    monkeypatch.setattr("builtins.input", lambda *_a, **_k: next(answers))
    config = qt.choose_action_shaping_interactive(current)
    assert config["action_bonus"] == {"heal": 0.04}
    assert current["action_bonus"] == {}  # 不就地修改旧配置

    # 选项 1：只写动作的分支一次只能填一个动作，多填会提示并重新询问
    answers = iter(["1", "恢复,祈福", "3", "0.02"])
    monkeypatch.setattr("builtins.input", lambda *_a, **_k: next(answers))
    config = qt.choose_action_shaping_interactive(current)
    assert config["action_bonus"] == {"pray": 0.02}

    # 选项 1：直接按 动作=数值 规格填写
    answers = iter(["1", "pray=0.05,heal=0.03"])
    monkeypatch.setattr("builtins.input", lambda *_a, **_k: next(answers))
    config = qt.choose_action_shaping_interactive(current)
    assert config["action_bonus"] == {"pray": 0.05, "heal": 0.03}

    # 选项 1：输入单个编号（1=attack 2=skill 3=pray 4=heal 5=block）
    answers = iter(["1", "4", "0.02"])
    monkeypatch.setattr("builtins.input", lambda *_a, **_k: next(answers))
    config = qt.choose_action_shaping_interactive(current)
    assert config["action_bonus"] == {"heal": 0.02}

    # 选项 1：all 在「只写一个动作」分支会被拒绝，要求改用 all,数值 规格；all,0.01 直接生效
    answers = iter(["1", "all", "3", "0.01"])
    monkeypatch.setattr("builtins.input", lambda *_a, **_k: next(answers))
    config = qt.choose_action_shaping_interactive(current)
    assert config["action_bonus"] == {"pray": 0.01}

    answers = iter(["1", "all,0.01"])
    monkeypatch.setattr("builtins.input", lambda *_a, **_k: next(answers))
    config = qt.choose_action_shaping_interactive(current)
    assert set(config["action_bonus"]) == set(qt.ACTION_NAMES)
    assert set(config["action_bonus"].values()) == {0.01}

    # 选项 1：主推写法「动作,数值」——编号,数值（半角/全角逗号都行），不再问奖励值
    answers = iter(["1", "3,0.03"])
    monkeypatch.setattr("builtins.input", lambda *_a, **_k: next(answers))
    config = qt.choose_action_shaping_interactive(current)
    assert config["action_bonus"] == {"pray": 0.03}

    answers = iter(["1", "3，0.03"])
    monkeypatch.setattr("builtins.input", lambda *_a, **_k: next(answers))
    config = qt.choose_action_shaping_interactive(current)
    assert config["action_bonus"] == {"pray": 0.03}

    answers = iter(["1", "4,0.03,3,0.02"])
    monkeypatch.setattr("builtins.input", lambda *_a, **_k: next(answers))
    config = qt.choose_action_shaping_interactive(current)
    assert config["action_bonus"] == {"pray": 0.02, "heal": 0.03}

    # 多个动作用分号隔开（新推荐写法）
    answers = iter(["1", "4,0.03;3,0.02"])
    monkeypatch.setattr("builtins.input", lambda *_a, **_k: next(answers))
    config = qt.choose_action_shaping_interactive(current)
    assert config["action_bonus"] == {"pray": 0.02, "heal": 0.03}

    answers = iter(["1", "3,0.03；4,0.04"])
    monkeypatch.setattr("builtins.input", lambda *_a, **_k: next(answers))
    config = qt.choose_action_shaping_interactive(current)
    assert config["action_bonus"] == {"pray": 0.03, "heal": 0.04}

    answers = iter(["1", "pray,0.03"])
    monkeypatch.setattr("builtins.input", lambda *_a, **_k: next(answers))
    config = qt.choose_action_shaping_interactive(current)
    assert config["action_bonus"] == {"pray": 0.03}

    # 选项 2：直接写「动作,数值」——编号,百分数
    answers = iter(["2", "3,5%", ""])
    monkeypatch.setattr("builtins.input", lambda *_a, **_k: next(answers))
    config = qt.choose_action_shaping_interactive(current)
    assert config["action_target"] == {"pray": 0.05}
    assert config["action_target_coef"] == pytest.approx(1.0)

    answers = iter(["2", "4,3%,3,5%", "1.5"])
    monkeypatch.setattr("builtins.input", lambda *_a, **_k: next(answers))
    config = qt.choose_action_shaping_interactive(current)
    assert config["action_target"] == {"pray": 0.05, "heal": 0.03}
    assert config["action_target_coef"] == pytest.approx(1.5)

    # 预期训练也支持分号分隔多个动作（小数/百分数混用）
    answers = iter(["2", "3,5%;4,3%", "1.5"])
    monkeypatch.setattr("builtins.input", lambda *_a, **_k: next(answers))
    config = qt.choose_action_shaping_interactive(current)
    assert config["action_target"] == {"pray": 0.05, "heal": 0.03}
    assert config["action_target_coef"] == pytest.approx(1.5)

    answers = iter(["2", "pray,0.05", ""])
    monkeypatch.setattr("builtins.input", lambda *_a, **_k: next(answers))
    config = qt.choose_action_shaping_interactive(current)
    assert config["action_target"] == {"pray": 0.05}

    # 选项 2：直接写规格，小数与百分数混用；系数直接回车沿用 1.0
    answers = iter(["2", "pray=0.05,heal=3%", ""])
    monkeypatch.setattr("builtins.input", lambda *_a, **_k: next(answers))
    config = qt.choose_action_shaping_interactive(current)
    assert config["action_target"] == {"pray": 0.05, "heal": 0.03}
    assert config["action_target_coef"] == pytest.approx(1.0)
    assert config["action_bonus"] == {}

    # 选项 2：只填一个动作编号 + 百分数 + 自定义系数；多填动作会被拒绝并重新询问
    answers = iter(["2", "4,3", "4", "5%", "2.5"])
    monkeypatch.setattr("builtins.input", lambda *_a, **_k: next(answers))
    config = qt.choose_action_shaping_interactive(current)
    assert config["action_target"] == {"heal": 0.05}
    assert config["action_target_coef"] == pytest.approx(2.5)

    # 选项 2：小数形式输入单个动作
    answers = iter(["2", "heal", "0.1", ""])
    monkeypatch.setattr("builtins.input", lambda *_a, **_k: next(answers))
    config = qt.choose_action_shaping_interactive(current)
    assert config["action_target"] == {"heal": 0.1}

    # 同时选 1,2：先奖励强化再预期训练，最后统一问系数
    answers = iter(["1,2", "heal", "0.04", "pray", "5%", "0.5"])
    monkeypatch.setattr("builtins.input", lambda *_a, **_k: next(answers))
    config = qt.choose_action_shaping_interactive(current)
    assert config["action_bonus"] == {"heal": 0.04}
    assert config["action_target"] == {"pray": 0.05}
    assert config["action_target_coef"] == pytest.approx(0.5)

    # 旧选项 3（部署偏置）已删除：被忽略，不改变配置
    answers = iter(["3"])
    monkeypatch.setattr("builtins.input", lambda *_a, **_k: next(answers))
    config = qt.choose_action_shaping_interactive(current)
    assert config == current

    # 子菜单直接回车=返回主菜单：回到主菜单后可重新选 2，也可再回车跳过
    answers = iter(["1", "", "2", "3,5%", ""])
    monkeypatch.setattr("builtins.input", lambda *_a, **_k: next(answers))
    config = qt.choose_action_shaping_interactive(current)
    assert config["action_bonus"] == {}
    assert config["action_target"] == {"pray": 0.05}

    answers = iter(["1", "", ""])
    monkeypatch.setattr("builtins.input", lambda *_a, **_k: next(answers))
    config = qt.choose_action_shaping_interactive(current)
    assert config == current

    # 直接回车沿用当前配置（即普通训练）
    monkeypatch.setattr("builtins.input", lambda *_a, **_k: "")
    assert qt.choose_action_shaping_interactive(config) == config


def test_resolve_recent_checkpoint_supports_latest_n_forms(tmp_path):
    import os
    import time

    runs = tmp_path / "sim" / "runs"
    paths = []
    for i in range(3):
        run = runs / f"quick-m-2026122{i}-000000"
        run.mkdir(parents=True)
        ckpt = run / "latest.pt"
        ckpt.write_bytes(b"ckpt")
        os.utime(ckpt, (time.time() - (3 - i) * 100, time.time() - (3 - i) * 100))
        paths.append(ckpt)
    assert qt.resolve_recent_checkpoint("latest", tmp_path) == paths[2]
    assert qt.resolve_recent_checkpoint("latest1", tmp_path) == paths[2]
    assert qt.resolve_recent_checkpoint("latest2", tmp_path) == paths[1]
    assert qt.resolve_recent_checkpoint("latest#2", tmp_path) == paths[1]
    assert qt.resolve_recent_checkpoint("最近#3", tmp_path) == paths[0]
    assert qt.resolve_recent_checkpoint("最新3", tmp_path) == paths[0]
    assert qt.resolve_recent_checkpoint("tactician-v32-u1230", tmp_path) is None
    with pytest.raises(ValueError):
        qt.resolve_recent_checkpoint("latest9", tmp_path)


def make_full_general_pool(tmp_path):
    """构造满 4 槽的通用模型池夹具：moe / research / tactician-v31（有评分）/ tactician-v33（无评分）。"""
    repo = tmp_path / "repo"
    pool_dir = repo / "sim" / "weights" / "pool"
    pool_dir.mkdir(parents=True)
    models = [
        ("moe-v14-u260", "moe", 0.61),
        ("research-v3-u360", "research", 0.59),
        ("tactician-v31-u1170", "tactician", 0.626),
        ("tactician-v33-u1315", "tactician", None),
    ]
    manifest_models = []
    for model_id, family, score in models:
        (pool_dir / f"{model_id}.pt").write_bytes(b"ckpt")
        (pool_dir / f"{model_id}.json").write_text("{}", encoding="utf-8")
        item = {
            "id": model_id,
            "family": family,
            "file": f"pool/{model_id}.json",
            "checkpoint": f"sim/weights/pool/{model_id}.pt",
        }
        if score is not None:
            item["combined"] = score
        manifest_models.append(item)
    manifest = {
        "version": 1,
        "models": manifest_models,
        "specialists": [],
        "retired": [],
    }
    manifest_path = pool_dir / "manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return repo, pool_dir, manifest_path, manifest


def fake_export_policy(monkeypatch):
    def fake_export(**kwargs):
        out_json = Path(kwargs["out_json"])
        out_json.parent.mkdir(parents=True, exist_ok=True)
        out_json.write_text(json.dumps({"id": kwargs["new_id"]}), encoding="utf-8")

    monkeypatch.setattr(qt, "export_policy_file", fake_export)


def fake_eval_report(score: float):
    def fake_eval(profile, opponent, model_checkpoint, out_json, *, games, seed, **kwargs):
        Path(out_json).write_text(json.dumps({"games": games}), encoding="utf-8")
        return {
            "games": games,
            "wins": int(round(score * games)),
            "losses": games - int(round(score * games)),
            "draws": 0,
            "win_rate": score,
            "score": score,
            "wilson_95": [max(0.0, score - 0.03), min(1.0, score + 0.03)],
            "mean_rounds": 9.0,
        }

    return fake_eval


def test_qualifier_candidate_picks_weakest_non_unique_general_and_skips_others(tmp_path):
    repo, _, _, manifest = make_full_general_pool(tmp_path)
    entries = qt.pool_entries_from_manifest(manifest, repo)
    # 满 4 槽：新 tactician 的守擂候选是末位（有评分的 v31，最弱）
    cand = qt.qualifier_candidate(
        {"id": "tactician-v34-u1400", "family": "tactician"}, entries, repo
    )
    assert cand is not None and cand["id"] == "tactician-v31-u1170"
    # 显式 --retire 跳过资格赛
    assert (
        qt.qualifier_candidate(
            {"id": "tactician-v34-u1400", "family": "tactician"},
            entries,
            repo,
            requested_retire_id="tactician-v33-u1315",
        )
        is None
    )
    # 专精（同英雄槽位迭代）不打资格赛
    assert (
        qt.qualifier_candidate(
            {"id": "specialist-paladin-v9-u1", "specialist_hero": "圣骑士"}, entries, repo
        )
        is None
    )
    # 未满 4 槽不打资格赛
    assert (
        qt.qualifier_candidate(
            {"id": "tactician-v34-u1400", "family": "tactician"}, entries[:3], repo
        )
        is None
    )
    # 纳池提示区分是否带资格赛
    hint = qt.build_retire_hint(
        {"id": "tactician-v34-u1400", "family": "tactician"},
        entries,
        repo,
        qualifier_games=1000,
    )
    assert "资格赛" in hint and "tactician-v31-u1170" in hint and "1000" in hint
    plain = qt.build_retire_hint(
        {"id": "tactician-v34-u1400", "family": "tactician"}, entries, repo
    )
    assert "资格赛" not in plain and "末位淘汰" in plain


def test_qualifier_passed_requires_strict_majority():
    assert qt.qualifier_passed(0.51) is True
    assert qt.qualifier_passed(0.5) is False
    assert qt.qualifier_passed(0.49) is False


def test_promote_full_slots_runs_qualifier_and_replaces_candidate_on_win(
    tmp_path, monkeypatch
):
    repo, pool_dir, manifest_path, _ = make_full_general_pool(tmp_path)
    fake_export_policy(monkeypatch)
    calls = []

    def spy_eval(profile, opponent, model_checkpoint, out_json, *, games, seed, **kwargs):
        calls.append({"opponent": opponent["id"], "games": games, "seed": seed})
        return fake_eval_report(0.62)(
            profile, opponent, model_checkpoint, out_json, games=games, seed=seed
        )

    monkeypatch.setattr(qt, "evaluate_match", spy_eval)
    result = qt.promote_to_pool(
        repo_dir=repo,
        pool_dir=pool_dir,
        manifest_path=manifest_path,
        profile={"id": "tactician-v31-u1170", "base_id": "tactician-v31", "family": "tactician"},
        final_checkpoint=repo / "sim/runs/quick-x/latest.pt",
        final_update=1400,
        run_dir=repo / "sim/runs/quick-x",
        report_rel="report.json",
        protagonist_id="tactician-v31-u1170",
        sparring_ids=[],
        trained_episodes=2000,
        trained_updates=10,
        ts="20261221-160000",
        qualifier_games=1000,
        qualifier_seed=123,
    )
    assert result["promoted"] is True
    assert result["new_id"] == "tactician-v31-u1400"
    assert result["retired_ids"] == ["tactician-v31-u1170"]
    assert result["qualifier"]["opponent_id"] == "tactician-v31-u1170"
    assert result["qualifier"]["passed"] is True
    assert result["qualifier"]["score"] == pytest.approx(0.62)
    assert result["qualifier"]["report"] == "sim/runs/quick-x/qualifier.json"
    assert calls == [{"opponent": "tactician-v31-u1170", "games": 1000, "seed": 123}]
    assert (pool_dir / "tactician-v31-u1400.json").exists()
    assert not (pool_dir / "tactician-v31-u1170.json").exists()
    assert (pool_dir / "_retired" / "tactician-v31-u1170.json").exists()
    updated = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert [m["id"] for m in updated["models"]] == [
        "moe-v14-u260",
        "research-v3-u360",
        "tactician-v33-u1315",
        "tactician-v31-u1400",
    ]
    assert updated["retired"][-1]["id"] == "tactician-v31-u1170"
    assert "资格赛胜出" in updated["retired"][-1]["reason"]


def test_promote_full_slots_keeps_incumbent_when_new_model_loses_qualifier(
    tmp_path, monkeypatch
):
    repo, pool_dir, manifest_path, manifest = make_full_general_pool(tmp_path)
    fake_export_policy(monkeypatch)
    monkeypatch.setattr(qt, "evaluate_match", fake_eval_report(0.47))
    result = qt.promote_to_pool(
        repo_dir=repo,
        pool_dir=pool_dir,
        manifest_path=manifest_path,
        profile={"id": "tactician-v31-u1170", "base_id": "tactician-v31", "family": "tactician"},
        final_checkpoint=repo / "sim/runs/quick-x/latest.pt",
        final_update=1400,
        run_dir=repo / "sim/runs/quick-x",
        report_rel="report.json",
        protagonist_id="tactician-v31-u1170",
        sparring_ids=[],
        trained_episodes=2000,
        trained_updates=10,
        ts="20261221-160000",
        qualifier_games=1000,
    )
    assert result["promoted"] is False
    assert result["new_id"] == "tactician-v31-u1400"
    assert result["retired_ids"] == []
    assert result["qualified_out_by"] == "tactician-v31-u1170"
    assert result["qualifier"]["passed"] is False
    assert (repo / result["qualifier"]["report"]).exists()
    # 池内模型保持不变；新权重归档到 _retired/
    assert not (pool_dir / "tactician-v31-u1400.json").exists()
    assert (pool_dir / "_retired" / "tactician-v31-u1400.json").exists()
    assert (pool_dir / "tactician-v31-u1170.json").exists()
    updated = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert [m["id"] for m in updated["models"]] == [m["id"] for m in manifest["models"]]
    assert updated["retired"][-1]["id"] == "tactician-v31-u1400"
    assert "资格赛落败" in updated["retired"][-1]["reason"]


def test_promote_skips_qualifier_when_games_zero(tmp_path, monkeypatch):
    repo, pool_dir, manifest_path, _ = make_full_general_pool(tmp_path)
    fake_export_policy(monkeypatch)

    def fail_eval(*_args, **_kwargs):
        raise AssertionError("qualifier_games=0 时不应调用 evaluate_match")

    monkeypatch.setattr(qt, "evaluate_match", fail_eval)
    result = qt.promote_to_pool(
        repo_dir=repo,
        pool_dir=pool_dir,
        manifest_path=manifest_path,
        profile={"id": "tactician-v31-u1170", "base_id": "tactician-v31", "family": "tactician"},
        final_checkpoint=repo / "sim/runs/quick-x/latest.pt",
        final_update=1400,
        run_dir=repo / "sim/runs/quick-x",
        report_rel="report.json",
        protagonist_id="tactician-v31-u1170",
        sparring_ids=[],
        trained_episodes=2000,
        trained_updates=10,
        ts="20261221-160000",
        qualifier_games=0,
    )
    assert result["promoted"] is True
    assert result["qualifier"] is None
    assert result["retired_ids"] == ["tactician-v31-u1170"]


def test_rule_eval_games_resolution_and_rule_opponent_eval_command(
    tmp_path, monkeypatch
):
    assert qt.resolve_rule_eval_games(argparse.Namespace(eval_games=200)) == 200
    assert (
        qt.resolve_rule_eval_games(
            argparse.Namespace(eval_games=200, rule_eval_games=-1)
        )
        == 200
    )
    assert (
        qt.resolve_rule_eval_games(argparse.Namespace(eval_games=200, rule_eval_games=0))
        == 0
    )
    assert (
        qt.resolve_rule_eval_games(
            argparse.Namespace(eval_games=200, rule_eval_games=300)
        )
        == 300
    )

    calls: list[list[str]] = []

    def fake_run(cmd, **_kwargs):
        calls.append(list(cmd))
        out = cmd[cmd.index("--out") + 1]
        Path(out).write_text(
            json.dumps(
                {
                    "games": 50,
                    "wins": 30,
                    "losses": 20,
                    "draws": 0,
                    "win_rate": 0.6,
                    "score": 0.6,
                    "wilson_95": [0.46, 0.73],
                    "mean_rounds": 8.0,
                }
            ),
            encoding="utf-8",
        )
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(qt.subprocess, "run", fake_run)
    rule_opponent = qt.make_rule_opponent()
    rep = qt.evaluate_match(
        {"specialist_hero": ""},
        rule_opponent,
        tmp_path / "ckpt.pt",
        tmp_path / "out.json",
        games=50,
        seed=7,
        repo_dir=tmp_path,
    )
    assert rep["games"] == 50
    rule_cmd = calls[0]
    assert rule_cmd[rule_cmd.index("--opponent") + 1] == "berserker-rule"
    assert "--opponent-hero" not in rule_cmd
    summary = qt.summarize_match(rep, rule_opponent)
    assert summary["opponent_id"] == "berserker-rule"
    assert summary["opponent_checkpoint"] is None
    assert summary["is_rule_opponent"] is True

    # 普通模型对手仍传 checkpoint 路径与专精英雄绑定
    calls.clear()
    opponent = {
        "id": "specialist-paladin-v8-u1634",
        "checkpoint_path": str(tmp_path / "opp.pt"),
        "specialist_hero": "圣骑士",
    }
    qt.evaluate_match(
        {"specialist_hero": "游侠"},
        opponent,
        tmp_path / "ckpt.pt",
        tmp_path / "out2.json",
        games=50,
        seed=8,
        repo_dir=tmp_path,
    )
    model_cmd = calls[0]
    assert model_cmd[model_cmd.index("--opponent") + 1] == str(tmp_path / "opp.pt")
    assert model_cmd[model_cmd.index("--opponent-hero") + 1] == "圣骑士"
    assert model_cmd[model_cmd.index("--model-hero") + 1] == "游侠"
    assert qt.summarize_match(rep, opponent)["is_rule_opponent"] is False


def make_minimal_report(rule_baseline=None) -> dict:
    summary = {
        "opponent_id": "x",
        "games": 10,
        "wins": 5,
        "losses": 5,
        "draws": 0,
        "win_rate": 0.5,
        "score": 0.5,
        "wilson_95": [0.24, 0.76],
        "mean_rounds": 8.0,
    }
    return {
        "generated_at": "2026-12-21 15:00:00",
        "protagonist": {
            "id": "tactician-v31-u1170",
            "family_label": "战术家",
            "update": 1170,
            "source_checkpoint": "ckpt.pt",
            "specialist_hero": None,
        },
        "training": {
            "games_target": 2000,
            "episodes": 2000,
            "updates_run": 10,
            "start_update": 1170,
            "final_update": 1184,
            "duration_sec": 10.0,
            "final_checkpoint": "ckpt.pt",
            "resume_command": "python sim/train_ppo.py --resume ckpt.pt",
        },
        "sparring_results": [],
        "self_play": {"mirror_new_vs_new": summary, "vs_initial_self": summary},
        "decision_probabilities": {
            "total_games": 20,
            "total_decisions": 100,
            "total_purchases": 10,
            "action": {
                "rates": {key: 0.2 for key in qt.ACTION_NAMES},
                "counts": {key: 20 for key in qt.ACTION_NAMES},
            },
            "buy": {
                "counts": {"巨斧": 5, "none": 0},
                "per_game": {"巨斧": 0.25},
                "buys_per_game": 0.5,
            },
        },
        "total_eval_games": 20,
        "action_shaping": {"enabled": False},
        "rule_baseline": rule_baseline,
    }


def test_report_and_console_include_rule_baseline(capsys):
    baseline = {
        "opponent_id": "berserker-rule",
        "label": "狂战士规则",
        "games": 50,
        "wins": 32,
        "losses": 17,
        "draws": 1,
        "win_rate": 0.64,
        "score": 0.65,
        "wilson_95": [0.50, 0.76],
        "mean_rounds": 8.0,
        "is_rule_opponent": True,
    }
    report = make_minimal_report(baseline)
    md = qt.build_markdown_report(report)
    assert "## 规则模型基线" in md
    assert "berserker-rule" in md
    assert "64.00%" in md
    qt.print_console_summary(report)
    out = capsys.readouterr().out
    assert "规则模型基线" in out
    assert "berserker-rule" in out
    assert "64.00%" in out


def test_qualifier_candidates_include_same_series_and_allow_manual_choice(tmp_path):
    repo, _, _, manifest = make_full_general_pool(tmp_path)
    entries = qt.pool_entries_from_manifest(manifest, repo)
    # 新 moe 入池：同系列旧 moe（加入后该系列仍有 1 个）与有多余副本的 tactician 均可守擂；
    # research 是系列唯一模型，不可被替换；按强度分最弱在前，无评分排最后。
    candidates = qt.qualifier_candidates(
        {"id": "moe-v15-u300", "family": "moe"}, entries, repo
    )
    assert [entry["id"] for entry, _ in candidates] == [
        "moe-v14-u260",
        "tactician-v31-u1170",
        "tactician-v33-u1315",
    ]
    assert candidates[0][1] == pytest.approx(0.61)
    assert candidates[1][1] == pytest.approx(0.626)
    assert candidates[2][1] is None
    # 新 tactician 入池（同系列：v31/v33；moe 系列唯一受保护）
    t_candidates = qt.qualifier_candidates(
        {"id": "tactician-v34-u1400", "family": "tactician"}, entries, repo
    )
    assert [entry["id"] for entry, _ in t_candidates] == [
        "tactician-v31-u1170",
        "tactician-v33-u1315",
    ]
    # 解析交互选择：空=默认末位、编号、id、无效输入
    assert qt.resolve_qualifier_choice("", candidates) == "moe-v14-u260"
    assert qt.resolve_qualifier_choice("2", candidates) == "tactician-v31-u1170"
    assert (
        qt.resolve_qualifier_choice("tactician-v33-u1315", candidates)
        == "tactician-v33-u1315"
    )
    with pytest.raises(ValueError):
        qt.resolve_qualifier_choice("research-v3-u360", candidates)
    assert qt.resolve_qualifier_choice("1", []) == ""


def test_promote_uses_manually_chosen_qualifier_opponent(tmp_path, monkeypatch):
    repo, pool_dir, manifest_path, _ = make_full_general_pool(tmp_path)
    fake_export_policy(monkeypatch)
    seen = []
    monkeypatch.setattr(
        qt,
        "evaluate_match",
        lambda profile, opponent, ckpt, out_json, *, games, seed, **kw: (
            seen.append({"opponent": opponent["id"], "games": games})
            or fake_eval_report(0.55)(
                profile, opponent, ckpt, out_json, games=games, seed=seed
            )
        ),
    )
    result = qt.promote_to_pool(
        repo_dir=repo,
        pool_dir=pool_dir,
        manifest_path=manifest_path,
        profile={"id": "tactician-v31-u1170", "base_id": "tactician-v31", "family": "tactician"},
        final_checkpoint=repo / "sim/runs/quick-x/latest.pt",
        final_update=1400,
        run_dir=repo / "sim/runs/quick-x",
        report_rel="report.json",
        protagonist_id="tactician-v31-u1170",
        sparring_ids=[],
        trained_episodes=2000,
        trained_updates=10,
        ts="20261221-160000",
        qualifier_games=1000,
        requested_opponent_id="tactician-v33-u1315",
    )
    assert result["promoted"] is True
    assert seen == [{"opponent": "tactician-v33-u1315", "games": 1000}]
    assert result["qualifier"]["opponent_id"] == "tactician-v33-u1315"
    assert result["retired_ids"] == ["tactician-v33-u1315"]
    updated = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert [m["id"] for m in updated["models"]] == [
        "moe-v14-u260",
        "research-v3-u360",
        "tactician-v31-u1170",
        "tactician-v31-u1400",
    ]
    assert updated["retired"][-1]["id"] == "tactician-v33-u1315"
    # 自选守擂模型必须是可守擂候选（系列唯一模型 / 不存在 / 专精均拒绝）
    with pytest.raises(ValueError, match="不在可守擂候选内"):
        qt.promote_to_pool(
            repo_dir=repo,
            pool_dir=pool_dir,
            manifest_path=manifest_path,
            profile={"id": "tactician-v33-u1315", "base_id": "tactician-v33", "family": "tactician"},
            final_checkpoint=repo / "sim/runs/quick-y/latest.pt",
            final_update=1401,
            run_dir=repo / "sim/runs/quick-y",
            report_rel="report.json",
            protagonist_id="tactician-v33-u1315",
            sparring_ids=[],
            trained_episodes=1,
            trained_updates=1,
            ts="20261221-160100",
            qualifier_games=1000,
            requested_opponent_id="research-v3-u360",
        )
