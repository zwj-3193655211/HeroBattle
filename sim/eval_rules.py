"""纯规则模型对战评估（默认：圣骑士规则 vs 狂战士规则）。

两侧都是不依赖神经网络权重的规则策略，逐局交替座位，固定种子可复现。
输出胜负、Wilson 95% 区间、行动与购买分布，可直接写入 JSON。

用法：
  python sim/eval_rules.py --p1 paladin-rule --p2 berserker-rule --games 2000
  python sim/eval_rules.py --p1 berserker-rule --p2 paladin-rule --games 2000 --out result.json
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import numpy as np

REPO_DIR = Path(__file__).resolve().parent.parent
if str(REPO_DIR) not in sys.path:
    sys.path.insert(0, str(REPO_DIR))

from sim.bridge import WorkerBridge
from sim.scripted_berserker import (
    BERSERKER_HERO_NAME,
    HEALING_SKILL_NAME,
    RULE_AI_ID as BERSERKER_RULE_AI_ID,
    BerserkerRuleState,
    scripted_berserker_actions,
    update_berserker_rule_state,
)
from sim.scripted_paladin import (
    PALADIN_HERO_NAME,
    RULE_AI_ID as PALADIN_RULE_AI_ID,
    PaladinRuleState,
    scripted_paladin_actions,
    update_paladin_rule_state,
)

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")


@dataclass(frozen=True)
class RuleSpec:
    kind: str
    label: str
    hero_name: str
    skill_name: str
    state_factory: Callable[[], Any]


RULE_SPECS: dict[str, RuleSpec] = {
    BERSERKER_RULE_AI_ID: RuleSpec(
        "berserker",
        BERSERKER_RULE_AI_ID,
        BERSERKER_HERO_NAME,
        HEALING_SKILL_NAME,
        BerserkerRuleState,
    ),
    "berserker": RuleSpec(
        "berserker",
        BERSERKER_RULE_AI_ID,
        BERSERKER_HERO_NAME,
        HEALING_SKILL_NAME,
        BerserkerRuleState,
    ),
    PALADIN_RULE_AI_ID: RuleSpec(
        "paladin",
        PALADIN_RULE_AI_ID,
        PALADIN_HERO_NAME,
        HEALING_SKILL_NAME,
        PaladinRuleState,
    ),
    "paladin": RuleSpec(
        "paladin",
        PALADIN_RULE_AI_ID,
        PALADIN_HERO_NAME,
        HEALING_SKILL_NAME,
        PaladinRuleState,
    ),
}


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="评估两个 HeroBattle 纯规则模型对战")
    p.add_argument("--p1", default=PALADIN_RULE_AI_ID, help="1 号规则模型：berserker-rule 或 paladin-rule")
    p.add_argument("--p2", default=BERSERKER_RULE_AI_ID, help="2 号规则模型：berserker-rule 或 paladin-rule")
    p.add_argument("--games", type=int, default=2000)
    p.add_argument("--batch", type=int, default=64)
    p.add_argument("--seed", type=int, default=20262401)
    p.add_argument("--out", type=str, default="")
    p.add_argument("--node", type=str, default=None)
    return p.parse_args()


def wilson_interval(wins: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n <= 0:
        return 0.0, 0.0
    p = wins / n
    denom = 1.0 + z * z / n
    center = (p + z * z / (2.0 * n)) / denom
    half = z * math.sqrt(p * (1.0 - p) / n + z * z / (4.0 * n * n)) / denom
    return max(0.0, center - half), min(1.0, center + half)


def unpack_results(results: list[dict[str, Any]]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    obs = np.asarray([r["obs"] for r in results], dtype=np.float32)
    action_mask = np.asarray([r["mask"] for r in results], dtype=np.float32)
    item_buy_mask = np.asarray([r["buyMask"] for r in results], dtype=np.float32)
    buy_mask = np.concatenate(
        [np.ones((item_buy_mask.shape[0], item_buy_mask.shape[1], 1), dtype=np.float32), item_buy_mask],
        axis=2,
    )
    return obs, action_mask, buy_mask


def choose_rule_actions(
    spec: RuleSpec,
    obs: np.ndarray,
    action_mask: np.ndarray,
    buy_mask: np.ndarray,
    states: list[Any],
    rng: np.random.Generator,
    max_rounds: int,
) -> tuple[np.ndarray, list[list[int]]]:
    if spec.kind == "berserker":
        return scripted_berserker_actions(
            obs, action_mask, buy_mask, states, rng, max_rounds=max_rounds
        )
    return scripted_paladin_actions(
        obs, action_mask, buy_mask, states, max_rounds=max_rounds
    )


def update_rule_state(
    spec: RuleSpec,
    state: Any,
    events: list[dict[str, Any]],
    own_seat: int,
) -> Any:
    if spec.kind == "berserker":
        return update_berserker_rule_state(state, events, own_seat)
    return update_paladin_rule_state(state, events, 1 - int(own_seat))


def main() -> None:
    args = parse_args()
    if args.games <= 0:
        raise SystemExit("--games 必须大于 0")
    spec1 = RULE_SPECS.get(args.p1)
    spec2 = RULE_SPECS.get(args.p2)
    if spec1 is None or spec2 is None:
        raise SystemExit(f"未知规则模型：--p1={args.p1!r} --p2={args.p2!r}")

    rng = np.random.default_rng(args.seed)
    n = max(1, min(args.batch, args.games))
    with WorkerBridge(node=args.node) as bridge:
        meta = bridge.meta()
        hero_names = list(meta["heroes"])
        skill_names = list(meta["skills"])
        action_names = list(meta["actions"])
        item_names = list(meta["items"])
        max_rounds = int(meta["max_rounds"])
        hero_idx = {
            spec1.label: hero_names.index(spec1.hero_name),
            spec2.label: hero_names.index(spec2.hero_name),
        }
        skill_idx = {
            spec1.label: skill_names.index(spec1.skill_name),
            spec2.label: skill_names.index(spec2.skill_name),
        }

        next_game = 0

        def make_reset_payload(count: int) -> tuple[list[int], list[list[int]], list[list[int]], list[int], list[int]]:
            nonlocal next_game
            seeds: list[int] = []
            heroes: list[list[int]] = []
            skills: list[list[int]] = []
            gids: list[int] = []
            seats: list[int] = []
            for _ in range(count):
                seeds.append(int(rng.integers(1, 2**31 - 1)))
                if next_game < args.games:
                    gid = next_game
                    next_game += 1
                    seat = gid % 2
                else:
                    gid = -1
                    seat = int(rng.integers(0, 2))
                gids.append(gid)
                seats.append(seat)
                hero_pair = [0, 0]
                skill_pair = [0, 0]
                hero_pair[seat] = hero_idx[spec1.label]
                skill_pair[seat] = skill_idx[spec1.label]
                hero_pair[1 - seat] = hero_idx[spec2.label]
                skill_pair[1 - seat] = skill_idx[spec2.label]
                heroes.append(hero_pair)
                skills.append(skill_pair)
            return seeds, heroes, skills, gids, seats

        seeds, heroes, skills, game_ids, p1_seats = make_reset_payload(n)
        reset = bridge.vec_reset(seeds=seeds, heroes=heroes, skills=skills)["results"]
        obs_pair, am_pair, bm_pair = unpack_results(reset)
        game_ids_arr = np.asarray(game_ids, dtype=np.int64)
        p1_seat_arr = np.asarray(p1_seats, dtype=np.int64)
        p1_states = [spec1.state_factory() for _ in range(n)]
        p2_states = [spec2.state_factory() for _ in range(n)]

        wins = losses = draws = 0
        round_sum = 0
        done_count = 0
        num_actions = len(action_names)
        num_items = len(item_names)
        p1_action_counts = np.zeros(num_actions, dtype=np.int64)
        p2_action_counts = np.zeros(num_actions, dtype=np.int64)
        p1_buy_counts = np.zeros(num_items, dtype=np.int64)
        p2_buy_counts = np.zeros(num_items, dtype=np.int64)

        while done_count < args.games:
            row = np.arange(n)
            p2_seat_arr = 1 - p1_seat_arr
            p1_actions, p1_buys = choose_rule_actions(
                spec1,
                obs_pair[row, p1_seat_arr],
                am_pair[row, p1_seat_arr],
                bm_pair[row, p1_seat_arr],
                p1_states,
                rng,
                max_rounds,
            )
            p2_actions, p2_buys = choose_rule_actions(
                spec2,
                obs_pair[row, p2_seat_arr],
                am_pair[row, p2_seat_arr],
                bm_pair[row, p2_seat_arr],
                p2_states,
                rng,
                max_rounds,
            )

            def compact(action_idx: int, buys: list[int]) -> Any:
                action = action_names[int(action_idx)]
                return {"action": action, "buys": [int(b) for b in buys]} if buys else action

            action_batch: list[list[Any]] = []
            real_rows = np.flatnonzero(game_ids_arr >= 0)
            for i in real_rows:
                p1_action_counts[int(p1_actions[i])] += 1
                p2_action_counts[int(p2_actions[i])] += 1
                for item_index in p1_buys[int(i)]:
                    p1_buy_counts[int(item_index)] += 1
                for item_index in p2_buys[int(i)]:
                    p2_buy_counts[int(item_index)] += 1
            for i in range(n):
                a1 = compact(int(p1_actions[i]), p1_buys[i])
                a2 = compact(int(p2_actions[i]), p2_buys[i])
                action_batch.append([a1, a2] if int(p1_seat_arr[i]) == 0 else [a2, a1])

            stepped = bridge.vec_step(action_batch, events=True)["results"]
            new_obs, new_am, new_bm = unpack_results(stepped)
            obs_pair[:] = new_obs
            am_pair[:] = new_am
            bm_pair[:] = new_bm

            for i, res in enumerate(stepped):
                events = res.get("events") or []
                p1_states[i] = update_rule_state(spec1, p1_states[i], events, int(p1_seat_arr[i]))
                p2_states[i] = update_rule_state(spec2, p2_states[i], events, int(1 - p1_seat_arr[i]))

            done_indices: list[int] = []
            for i, res in enumerate(stepped):
                if not res.get("done"):
                    continue
                gid = int(game_ids_arr[i])
                if gid >= 0:
                    winner = res.get("winner")
                    if winner is None:
                        draws += 1
                    elif int(winner) == int(p1_seat_arr[i]):
                        wins += 1
                    else:
                        losses += 1
                    round_sum += int(res.get("playedRound") or res.get("round") or 0)
                    done_count += 1
                done_indices.append(i)

            if done_count >= args.games:
                break
            if done_indices:
                seeds, heroes, skills, new_gids, new_seats = make_reset_payload(len(done_indices))
                reset_results = bridge.vec_reset(
                    indices=[int(i) for i in done_indices],
                    seeds=seeds,
                    heroes=heroes,
                    skills=skills,
                )["results"]
                r_obs, r_am, r_bm = unpack_results(reset_results)
                for k, env_index in enumerate(done_indices):
                    env_index = int(env_index)
                    obs_pair[env_index] = r_obs[k]
                    am_pair[env_index] = r_am[k]
                    bm_pair[env_index] = r_bm[k]
                    game_ids_arr[env_index] = int(new_gids[k])
                    p1_seat_arr[env_index] = int(new_seats[k])
                    p1_states[env_index] = spec1.state_factory()
                    p2_states[env_index] = spec2.state_factory()

    win_rate = wins / args.games
    ci_low, ci_high = wilson_interval(wins, args.games)
    def distribution(counts: np.ndarray, labels: list[str]) -> dict[str, Any]:
        total = int(counts.sum())
        return {
            "total": total,
            "counts": {label: int(c) for label, c in zip(labels, counts)},
            "rates": {
                label: (float(c) / total if total else 0.0)
                for label, c in zip(labels, counts)
            },
        }

    report = {
        "p1": spec1.label,
        "p2": spec2.label,
        "games": args.games,
        "wins": wins,
        "losses": losses,
        "draws": draws,
        "win_rate": win_rate,
        "score": (wins + 0.5 * draws) / args.games,
        "wilson_95": [ci_low, ci_high],
        "mean_rounds": round_sum / max(1, wins + losses + draws),
        "action_distribution": {
            "p1": distribution(p1_action_counts, action_names),
            "p2": distribution(p2_action_counts, action_names),
        },
        "buy_distribution": {
            "p1": distribution(p1_buy_counts, item_names),
            "p2": distribution(p2_buy_counts, item_names),
        },
        "config": {
            "seed": args.seed,
            "batch": args.batch,
            "p1_hero": spec1.hero_name,
            "p1_skill": spec1.skill_name,
            "p2_hero": spec2.hero_name,
            "p2_skill": spec2.skill_name,
            "seat_order": "p1 alternates seat; p1 seat = game_id % 2",
        },
    }
    text = json.dumps(report, ensure_ascii=False, indent=2)
    print(text)
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
