"""HeroBattle 策略评估：固定种子、批量对战、Wilson 95% 置信区间。"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Any

import numpy as np
import torch
from torch.distributions import Categorical

REPO_DIR = Path(__file__).resolve().parent.parent
if str(REPO_DIR) not in sys.path:
    sys.path.insert(0, str(REPO_DIR))

from sim.bridge import WorkerBridge
from sim.combos import load_combo_sampler
from sim.multibuy import sample_buy_sequences, unpack_gold
from sim.ppo_model import (
    ActorCritic,
    adapt_checkpoint_to_features,
    checkpoint_max_buys,
    load_checkpoint,
)
from sim.scripted_berserker import (
    BERSERKER_HERO_NAME,
    HEALING_SKILL_NAME,
    RULE_AI_ID,
    BerserkerRuleState,
    scripted_berserker_actions,
    update_berserker_rule_state,
)
from sim.scripted_counter import scripted_counter_actions
from sim.scripted_paladin import (
    PALADIN_HERO_NAME,
    RULE_AI_ID as PALADIN_RULE_AI_ID,
    PaladinRuleState,
    scripted_paladin_actions,
    update_paladin_rule_state,
)
from sim.scripted_prayer import scripted_prayer_actions

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")


def compact_rule_action(
    action_idx: int,
    item_indices: list[int],
    actions: list[str],
) -> Any:
    action = actions[int(action_idx)]
    if not item_indices:
        return action
    return {"action": action, "buys": [int(index) for index in item_indices]}


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="评估 HeroBattle PPO 模型")
    p.add_argument("--model", required=True, help="候选模型 checkpoint (.pt)")
    p.add_argument(
        "--opponent",
        default="random",
        help="random、scripted（祈福教师）、counter（反打教师）、berserker-rule（狂战士规则）、paladin-rule（圣骑士规则）或对手 checkpoint (.pt)",
    )
    p.add_argument("--games", type=int, default=2000)
    p.add_argument("--batch", type=int, default=64)
    p.add_argument("--seed", type=int, default=20261217)
    p.add_argument("--device", choices=["auto", "cpu", "cuda"], default="cpu")
    p.add_argument("--temperature", type=float, default=0.35)
    p.add_argument("--pray-bias", type=float, default=0.0, help="仅评估用：给模型祈福 logit 加偏置")
    p.add_argument("--random-action-rate", type=float, default=0.0)
    p.add_argument("--random-buy-rate", type=float, default=0.0)
    p.add_argument("--opponent-temperature", type=float, default=0.35)
    p.add_argument("--opponent-random-action-rate", type=float, default=0.0)
    p.add_argument("--opponent-random-buy-rate", type=float, default=0.0)
    p.add_argument("--combos", type=str, default="", help="英雄/技能组合池 JSON；省略时循环覆盖全部 42 种构筑")
    p.add_argument("--model-hero", type=str, default="", help="只评估指定英雄的模型（固定被评估方英雄，对手仍覆盖全部组合）")
    p.add_argument("--opponent-hero", type=str, default="", help="固定对手模型英雄（仅 --opponent 为模型时有效，用于专精对专精的固定英雄对位）")
    p.add_argument("--combo-explore", type=float, default=-1.0, help="组合池评估时全随机探索比例，-1 表示使用 JSON 内设置")
    p.add_argument("--out", type=str, default="")
    p.add_argument("--node", type=str, default=None)
    return p.parse_args()


def resolve_device(name: str) -> torch.device:
    if name == "cuda" or (name == "auto" and torch.cuda.is_available()):
        return torch.device("cuda")
    return torch.device("cpu")


def wilson_interval(wins: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n <= 0:
        return 0.0, 0.0
    p = wins / n
    denom = 1.0 + z * z / n
    center = (p + z * z / (2.0 * n)) / denom
    half = z * math.sqrt(p * (1.0 - p) / n + z * z / (4.0 * n * n)) / denom
    return max(0.0, center - half), min(1.0, center + half)


def masked_sample(
    logits: torch.Tensor,
    mask: torch.Tensor,
    temperature: float,
    generator: torch.Generator | None,
) -> np.ndarray:
    masked = logits.masked_fill(mask <= 0.5, -1e9)
    if temperature <= 0.05:
        return masked.argmax(dim=-1).cpu().numpy().astype(np.int64)
    dist = Categorical(logits=masked / max(temperature, 1e-3))
    return dist.sample().cpu().numpy().astype(np.int64)


def choose_model_actions(
    model: ActorCritic,
    obs: np.ndarray,
    action_mask: np.ndarray,
    buy_mask: np.ndarray,
    *,
    device: torch.device,
    temperature: float,
    random_action_rate: float,
    random_buy_rate: float,
    pray_bias: float = 0.0,
    rng: np.random.Generator,
    torch_generator: torch.Generator | None,
) -> tuple[np.ndarray, np.ndarray]:
    with torch.no_grad():
        action_logits, buy_logits, _ = model(torch.from_numpy(obs).to(device))
        if pray_bias != 0.0:
            action_logits = action_logits.clone()
            action_logits[:, 2] += pray_bias
        action = masked_sample(
            action_logits,
            torch.from_numpy(action_mask).to(device),
            temperature,
            torch_generator,
        )
        buy = masked_sample(
            buy_logits,
            torch.from_numpy(buy_mask).to(device),
            temperature,
            torch_generator,
        )

    n = obs.shape[0]
    if random_action_rate > 0:
        override = rng.random(n) < random_action_rate
        for i in np.flatnonzero(override):
            legal = np.flatnonzero(action_mask[i] > 0.5)
            action[i] = int(rng.choice(legal))
    if random_buy_rate > 0:
        override = rng.random(n) < random_buy_rate
        for i in np.flatnonzero(override):
            legal = np.flatnonzero(buy_mask[i] > 0.5)
            buy[i] = int(rng.choice(legal))
    return action, buy


def choose_random_actions(
    action_mask: np.ndarray,
    buy_mask: np.ndarray,
    rng: np.random.Generator,
) -> tuple[np.ndarray, np.ndarray]:
    n = action_mask.shape[0]
    action = np.zeros(n, dtype=np.int64)
    buy = np.zeros(n, dtype=np.int64)
    for i in range(n):
        legal = np.flatnonzero(action_mask[i] > 0.5)
        action[i] = int(rng.choice(legal))
        if rng.random() < 0.3:
            affordable = np.flatnonzero(buy_mask[i, 1:] > 0.5)
            if affordable.size:
                buy[i] = int(1 + rng.choice(affordable))
    return action, buy


def unpack_results(results: list[dict[str, Any]]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    obs = np.asarray([r["obs"] for r in results], dtype=np.float32)
    action_mask = np.asarray([r["mask"] for r in results], dtype=np.float32)
    item_buy_mask = np.asarray([r["buyMask"] for r in results], dtype=np.float32)
    buy_mask = np.concatenate(
        [np.ones((item_buy_mask.shape[0], item_buy_mask.shape[1], 1), dtype=np.float32), item_buy_mask],
        axis=2,
    )
    return obs, action_mask, buy_mask


def compact_action(action_idx: int, buy_idx: int, actions: list[str]) -> Any:
    action = actions[int(action_idx)]
    if buy_idx <= 0:
        return action
    return {"action": action, "buys": [int(buy_idx) - 1]}


def choose_model_buys(
    model: ActorCritic,
    obs: np.ndarray,
    action_mask: np.ndarray,
    buy_mask: np.ndarray,
    gold: np.ndarray,
    prices: np.ndarray,
    max_buys: int,
    *,
    device: torch.device,
    temperature: float,
    random_action_rate: float,
    random_buy_rate: float,
    pray_bias: float = 0.0,
    rng: np.random.Generator,
    torch_generator: torch.Generator | None,
    slot_index: int = -1,
) -> tuple[np.ndarray, list[list[int]]]:
    """评估用：动作 + 最多 max_buys 件的购买序列。"""
    obs_tensor = torch.from_numpy(obs).to(device)
    with torch.no_grad():
        action_logits, _, _ = model(obs_tensor)
        if pray_bias != 0.0:
            action_logits = action_logits.clone()
            action_logits[:, 2] += pray_bias
        action = masked_sample(
            action_logits,
            torch.from_numpy(action_mask).to(device),
            temperature,
            torch_generator,
        )
        seq = sample_buy_sequences(
            model,
            obs_tensor,
            buy_mask,
            gold,
            prices,
            max_buys,
            slot_index=slot_index,
            temperature=temperature,
        )
    items: list[list[int]] = [list(row) for row in seq["items"]]
    n = obs.shape[0]
    if random_action_rate > 0:
        override = rng.random(n) < random_action_rate
        for i in np.flatnonzero(override):
            legal = np.flatnonzero(action_mask[i] > 0.5)
            action[i] = int(rng.choice(legal))
    if random_buy_rate > 0:
        override = rng.random(n) < random_buy_rate
        for i in np.flatnonzero(override):
            remaining = int(gold[i])
            chosen: list[int] = []
            for _ in range(max_buys):
                affordable = [
                    idx
                    for idx, price in enumerate(prices)
                    if remaining >= int(price)
                ]
                if not affordable or rng.random() < 0.35:
                    break
                item = int(rng.choice(affordable))
                chosen.append(item)
                remaining -= int(prices[item])
            items[i] = chosen
    return action, items


def matchup(game_id: int, hero_count: int, skill_count: int) -> tuple[list[int], list[int]]:
    hero_a = (game_id // skill_count) % hero_count
    skill_a = game_id % skill_count
    hero_b = (hero_a + 2 + (game_id % 3)) % hero_count
    skill_b = (skill_a + 2 + (game_id // 7)) % skill_count
    return [hero_a, hero_b], [skill_a, skill_b]


def main() -> None:
    args = parse_args()
    device = resolve_device(args.device)
    np.random.seed(args.seed)
    torch.manual_seed(args.seed)
    rng = np.random.default_rng(args.seed)
    torch_generator = torch.Generator(device=device)
    torch_generator.manual_seed(args.seed)

    n_env = max(1, min(args.batch, args.games))
    with WorkerBridge(node=args.node) as bridge:
        meta = bridge.meta()
        model, payload = load_checkpoint(args.model, map_location="cpu")
        if payload.get("feature_names") != meta["feature_names"]:
            model, payload, _ = adapt_checkpoint_to_features(
                payload, list(meta["feature_names"])
            )
        model_max_buys = checkpoint_max_buys(payload)
        model = model.to(device).eval()

        opponent_model: ActorCritic | None = None
        opponent_max_buys = 1
        opponent_label = "random"
        opponent_kind = "random"
        if args.opponent == "scripted":
            opponent_kind = "scripted"
            opponent_label = "scripted"
        elif args.opponent == "counter":
            opponent_kind = "counter"
            opponent_label = "counter"
        elif args.opponent in ("berserker", RULE_AI_ID):
            opponent_kind = "berserker"
            opponent_label = RULE_AI_ID
        elif args.opponent in ("paladin", PALADIN_RULE_AI_ID):
            opponent_kind = "paladin"
            opponent_label = PALADIN_RULE_AI_ID
        elif args.opponent != "random":
            opponent_kind = "model"
            opponent_model, opponent_payload = load_checkpoint(
                args.opponent, map_location="cpu"
            )
            if opponent_payload.get("feature_names") != meta["feature_names"]:
                opponent_model, opponent_payload, _ = adapt_checkpoint_to_features(
                    opponent_payload, list(meta["feature_names"])
                )
            opponent_max_buys = checkpoint_max_buys(opponent_payload)
            opponent_model = opponent_model.to(device).eval()
            opponent_label = str(Path(args.opponent))

        actions = meta["actions"]
        items = meta["items"]
        prices = np.asarray(
            [int(item["price"]) for item in meta["equipment"]], dtype=np.int64
        )
        slot_index = (
            meta["feature_names"].index("self_buy_slot_norm")
            if "self_buy_slot_norm" in meta["feature_names"]
            else -1
        )
        hero_count = len(meta["heroes"])
        skill_count = len(meta["skills"])
        num_actions = int(meta["num_actions"])
        num_items = int(meta["num_items"])
        max_rounds = int(meta["max_rounds"])
        combo_sampler = load_combo_sampler(args.combos, meta["heroes"], meta["skills"])
        model_hero_index = None
        if args.model_hero:
            if args.model_hero not in meta["heroes"]:
                raise SystemExit(f"未知的 model-hero：{args.model_hero}")
            model_hero_index = list(meta["heroes"]).index(args.model_hero)
        opponent_hero_index = None
        if args.opponent_hero:
            if opponent_kind != "model":
                raise SystemExit("--opponent-hero 需要 --opponent 指定模型 checkpoint")
            if args.opponent_hero not in meta["heroes"]:
                raise SystemExit(f"未知的 opponent-hero：{args.opponent_hero}")
            opponent_hero_index = list(meta["heroes"]).index(args.opponent_hero)
        combo_explore = (
            combo_sampler.explore_rate
            if combo_sampler is not None and args.combo_explore < 0
            else args.combo_explore
        )
        is_rule_opponent = opponent_kind in ("berserker", "paladin")
        rule_hero_index = None
        if opponent_kind == "berserker":
            rule_hero_index = list(meta["heroes"]).index(BERSERKER_HERO_NAME)
        elif opponent_kind == "paladin":
            rule_hero_index = list(meta["heroes"]).index(PALADIN_HERO_NAME)
        rule_skill_index = (
            list(meta["skills"]).index(HEALING_SKILL_NAME)
            if is_rule_opponent
            else None
        )
        if combo_explore >= 0 and not 0.0 <= combo_explore <= 1.0:
            raise SystemExit("--combo-explore 应在 0..1 之间")
        hero_games = [0] * hero_count
        hero_wins = [0] * hero_count
        hero_losses = [0] * hero_count
        hero_draws = [0] * hero_count
        combo_games = np.zeros((hero_count, skill_count), dtype=np.int64)
        combo_wins = np.zeros((hero_count, skill_count), dtype=np.int64)
        next_game = 0

        def make_reset_payload(indices_count: int) -> tuple[list[int], list[list[int]], list[list[int]], list[int]]:
            nonlocal next_game
            seeds: list[int] = []
            heroes: list[list[int]] = []
            skills: list[list[int]] = []
            gids: list[int] = []
            for _ in range(indices_count):
                seeds.append(int(rng.integers(1, 2**31 - 1)))
                if next_game < args.games:
                    gid = next_game
                    next_game += 1
                else:
                    gid = -1
                gids.append(gid)
                if gid >= 0:
                    if combo_sampler is not None:
                        h, s = combo_sampler.sample_pair(rng, combo_explore)
                    else:
                        h, s = matchup(gid, hero_count, skill_count)
                else:
                    h = [int(rng.integers(0, hero_count)), int(rng.integers(0, hero_count))]
                    s = [int(rng.integers(0, skill_count)), int(rng.integers(0, skill_count))]
                if is_rule_opponent and gid >= 0:
                    rule_seat = 1 - (gid % 2)
                    h[rule_seat] = int(rule_hero_index)
                    s[rule_seat] = int(rule_skill_index)
                if model_hero_index is not None and gid >= 0:
                    model_seat = gid % 2
                    h[model_seat] = int(model_hero_index)
                    s[model_seat] = int(rng.integers(0, skill_count))
                if opponent_hero_index is not None and gid >= 0:
                    opponent_seat = 1 - (gid % 2)
                    h[opponent_seat] = int(opponent_hero_index)
                    s[opponent_seat] = int(rng.integers(0, skill_count))
                heroes.append(h)
                skills.append(s)
            return seeds, heroes, skills, gids

        seeds, heroes, skills, game_ids = make_reset_payload(n_env)
        reset = bridge.vec_reset(seeds=seeds, heroes=heroes, skills=skills)
        obs_pair, am_pair, bm_pair = unpack_results(reset["results"])
        gold_pair = unpack_gold(reset["results"])
        active_heroes = list(heroes)
        active_skills = list(skills)
        game_ids = np.asarray(game_ids, dtype=np.int64)
        model_seats = np.zeros(n_env, dtype=np.int64)
        for i, gid in enumerate(game_ids):
            model_seats[i] = int(gid) % 2 if gid >= 0 else 0
        rule_state_factory = (
            PaladinRuleState if opponent_kind == "paladin" else BerserkerRuleState
        )
        rule_states = [rule_state_factory() for _ in range(n_env)] if is_rule_opponent else []

        wins = losses = draws = 0
        round_sum = 0
        done_count = 0
        model_action_counts = np.zeros(num_actions, dtype=np.int64)
        model_buy_counts = np.zeros(num_items + 1, dtype=np.int64)
        model_buy_round_sums = np.zeros(num_items + 1, dtype=np.int64)
        opponent_action_counts = np.zeros(num_actions, dtype=np.int64)
        opponent_buy_counts = np.zeros(num_items + 1, dtype=np.int64)
        opponent_buy_round_sums = np.zeros(num_items + 1, dtype=np.int64)
        env_model_action_counts = np.zeros((n_env, num_actions), dtype=np.int64)
        env_model_buy_counts = np.zeros((n_env, num_items + 1), dtype=np.int64)
        env_model_buy_round_sums = np.zeros((n_env, num_items + 1), dtype=np.int64)
        env_opponent_action_counts = np.zeros((n_env, num_actions), dtype=np.int64)
        env_opponent_buy_counts = np.zeros((n_env, num_items + 1), dtype=np.int64)
        env_opponent_buy_round_sums = np.zeros(
            (n_env, num_items + 1), dtype=np.int64
        )
        env_round = np.zeros(n_env, dtype=np.int64)
        row = np.arange(n_env)

        while done_count < args.games:
            seat = model_seats
            opp_seat = 1 - seat
            model_obs = obs_pair[row, seat]
            model_am = am_pair[row, seat]
            model_bm = bm_pair[row, seat]
            model_gold = gold_pair[row, seat]
            opp_obs = obs_pair[row, opp_seat]
            opp_am = am_pair[row, opp_seat]
            opp_bm = bm_pair[row, opp_seat]
            opp_gold = gold_pair[row, opp_seat]

            model_action, model_buy_lists = choose_model_buys(
                model,
                model_obs,
                model_am,
                model_bm,
                model_gold,
                prices,
                model_max_buys,
                device=device,
                temperature=args.temperature,
                random_action_rate=args.random_action_rate,
                random_buy_rate=args.random_buy_rate,
                pray_bias=args.pray_bias,
                rng=rng,
                torch_generator=torch_generator,
                slot_index=slot_index,
            )

            opp_buy_lists: list[list[int]]
            if opponent_kind == "random":
                opp_action, opp_buy = choose_random_actions(opp_am, opp_bm, rng)
                opp_buy_lists = [
                    [int(choice) - 1] if int(choice) > 0 else []
                    for choice in opp_buy
                ]
            elif opponent_kind == "scripted":
                opp_action, opp_buy = scripted_prayer_actions(
                    opp_obs, opp_am, opp_bm, rng
                )
                opp_buy_lists = [
                    [int(choice) - 1] if int(choice) > 0 else []
                    for choice in opp_buy
                ]
            elif opponent_kind == "counter":
                opp_action, opp_buy = scripted_counter_actions(
                    opp_obs, opp_am, opp_bm, rng
                )
                opp_buy_lists = [
                    [int(choice) - 1] if int(choice) > 0 else []
                    for choice in opp_buy
                ]
            elif opponent_kind in ("berserker", "paladin"):
                rule_chooser = (
                    scripted_berserker_actions
                    if opponent_kind == "berserker"
                    else scripted_paladin_actions
                )
                if opponent_kind == "paladin":
                    opp_action, opp_buy_lists = rule_chooser(
                        opp_obs, opp_am, opp_bm, rule_states, max_rounds=max_rounds
                    )
                else:
                    opp_action, opp_buy_lists = rule_chooser(
                        opp_obs, opp_am, opp_bm, rule_states, rng, max_rounds=max_rounds
                    )
            else:
                assert opponent_model is not None
                opp_action, opp_buy_lists = choose_model_buys(
                    opponent_model,
                    opp_obs,
                    opp_am,
                    opp_bm,
                    opp_gold,
                    prices,
                    opponent_max_buys,
                    device=device,
                    temperature=args.opponent_temperature,
                    random_action_rate=args.opponent_random_action_rate,
                    random_buy_rate=args.opponent_random_buy_rate,
                    rng=rng,
                    torch_generator=torch_generator,
                    slot_index=slot_index,
                )

            batch_actions: list[list[Any]] = []
            active = game_ids >= 0
            env_model_action_counts[active, model_action[active]] += 1
            env_opponent_action_counts[active, opp_action[active]] += 1
            for i in np.flatnonzero(active):
                model_items = model_buy_lists[int(i)]
                if not model_items:
                    env_model_buy_counts[int(i), 0] += 1
                for item_index in model_items:
                    env_model_buy_counts[int(i), int(item_index) + 1] += 1
                    env_model_buy_round_sums[
                        int(i), int(item_index) + 1
                    ] += env_round[int(i)] + 1
                opp_items = opp_buy_lists[int(i)]
                if not opp_items:
                    env_opponent_buy_counts[int(i), 0] += 1
                for item_index in opp_items:
                    env_opponent_buy_counts[int(i), int(item_index) + 1] += 1
                    env_opponent_buy_round_sums[
                        int(i), int(item_index) + 1
                    ] += env_round[int(i)] + 1
            for i in range(n_env):
                ma = compact_rule_action(model_action[i], model_buy_lists[i], actions)
                oa = compact_rule_action(opp_action[i], opp_buy_lists[i], actions)
                batch_actions.append([ma, oa] if seat[i] == 0 else [oa, ma])

            stepped = bridge.vec_step(
                batch_actions,
                events=is_rule_opponent,
            )
            results = stepped["results"]
            new_obs, new_am, new_bm = unpack_results(results)
            obs_pair[:] = new_obs
            am_pair[:] = new_am
            bm_pair[:] = new_bm
            gold_pair[:] = unpack_gold(results)
            env_round[active] += 1
            if opponent_kind == "berserker":
                for i, res in enumerate(results):
                    update_berserker_rule_state(
                        rule_states[i],
                        res.get("events") or [],
                        1 - int(seat[i]),
                    )
            elif opponent_kind == "paladin":
                # 圣骑士规则追踪“对手”（即模型）的普攻格挡结果。
                for i, res in enumerate(results):
                    update_paladin_rule_state(
                        rule_states[i],
                        res.get("events") or [],
                        int(seat[i]),
                    )

            done_indices: list[int] = []
            for i, res in enumerate(results):
                if not res.get("done"):
                    continue
                gid = int(game_ids[i])
                if gid >= 0:
                    winner = res.get("winner")
                    seat_i = int(seat[i])
                    model_hero = int(active_heroes[i][seat_i])
                    model_skill = int(active_skills[i][seat_i])
                    model_action_counts += env_model_action_counts[i]
                    model_buy_counts += env_model_buy_counts[i]
                    model_buy_round_sums += env_model_buy_round_sums[i]
                    opponent_action_counts += env_opponent_action_counts[i]
                    opponent_buy_counts += env_opponent_buy_counts[i]
                    opponent_buy_round_sums += env_opponent_buy_round_sums[i]
                    if winner is None:
                        draws += 1
                        hero_draws[model_hero] += 1
                    elif int(winner) == seat_i:
                        wins += 1
                        hero_wins[model_hero] += 1
                    else:
                        losses += 1
                        hero_losses[model_hero] += 1
                    round_sum += int(res.get("playedRound") or res.get("round") or 0)
                    hero_games[model_hero] += 1
                    combo_games[model_hero, model_skill] += 1
                    if winner is not None and int(winner) == seat_i:
                        combo_wins[model_hero, model_skill] += 1
                    done_count += 1
                done_indices.append(i)

            if done_count >= args.games:
                break
            if done_indices:
                seeds, heroes, skills, new_gids = make_reset_payload(len(done_indices))
                reset = bridge.vec_reset(
                    indices=done_indices,
                    seeds=seeds,
                    heroes=heroes,
                    skills=skills,
                )["results"]
                r_obs, r_am, r_bm = unpack_results(reset)
                r_gold = unpack_gold(reset)
                for k, env_idx in enumerate(done_indices):
                    obs_pair[env_idx] = r_obs[k]
                    am_pair[env_idx] = r_am[k]
                    bm_pair[env_idx] = r_bm[k]
                    gold_pair[env_idx] = r_gold[k]
                    game_ids[env_idx] = new_gids[k]
                    active_heroes[env_idx] = heroes[k]
                    active_skills[env_idx] = skills[k]
                    model_seats[env_idx] = int(new_gids[k]) % 2 if new_gids[k] >= 0 else 0
                    env_model_action_counts[env_idx] = 0
                    env_model_buy_counts[env_idx] = 0
                    env_model_buy_round_sums[env_idx] = 0
                    env_opponent_action_counts[env_idx] = 0
                    env_opponent_buy_counts[env_idx] = 0
                    env_opponent_buy_round_sums[env_idx] = 0
                    env_round[env_idx] = 0
                    if is_rule_opponent:
                        rule_states[env_idx] = rule_state_factory()

    win_rate = wins / args.games
    ci_low, ci_high = wilson_interval(wins, args.games)
    score = (wins + 0.5 * draws) / args.games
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

    def buy_timing(
        counts: np.ndarray, round_sums: np.ndarray, labels: list[str]
    ) -> dict[str, Any]:
        purchases = int(counts[1:].sum())
        by_item: dict[str, Any] = {}
        for idx, label in enumerate(labels, start=1):
            bought = int(counts[idx])
            by_item[label] = {
                "purchases": bought,
                "mean_round": (
                    float(round_sums[idx]) / bought if bought else None
                ),
            }
        return {
            "purchases": purchases,
            "mean_round": (
                float(round_sums[1:].sum()) / purchases if purchases else None
            ),
            "by_item": by_item,
        }

    hero_coverage: dict[str, Any] = {}
    for idx, name in enumerate(meta["heroes"]):
        n_h = hero_games[idx]
        hero_coverage[name] = {
            "games": n_h,
            "wins": hero_wins[idx],
            "losses": hero_losses[idx],
            "draws": hero_draws[idx],
            "win_rate": hero_wins[idx] / n_h if n_h else 0.0,
            "score": (
                (hero_wins[idx] + 0.5 * hero_draws[idx]) / n_h if n_h else 0.0
            ),
        }
    combo_coverage: dict[str, Any] = {}
    for hi, hero_name in enumerate(meta["heroes"]):
        for si, skill_name in enumerate(meta["skills"]):
            n_c = int(combo_games[hi, si])
            if n_c:
                combo_coverage[f"{hero_name}+{skill_name}"] = {
                    "games": n_c,
                    "wins": int(combo_wins[hi, si]),
                    "win_rate": float(combo_wins[hi, si]) / n_c,
                }
    report = {
        "model": str(Path(args.model)),
        "opponent": opponent_label,
        "games": args.games,
        "wins": wins,
        "losses": losses,
        "draws": draws,
        "win_rate": win_rate,
        "score": score,
        "wilson_95": [ci_low, ci_high],
        "mean_rounds": round_sum / max(1, wins + losses + draws),
        "action_distribution": {
            "model": distribution(model_action_counts, actions),
            "opponent": distribution(opponent_action_counts, actions),
        },
        "buy_distribution": {
            "model": distribution(model_buy_counts, ["none", *items]),
            "opponent": distribution(opponent_buy_counts, ["none", *items]),
        },
        "buy_timing": {
            "round_basis": "1-based decision turn within each game",
            "model": buy_timing(model_buy_counts, model_buy_round_sums, items),
            "opponent": buy_timing(
                opponent_buy_counts, opponent_buy_round_sums, items
            ),
        },
        "config": {
            "seed": args.seed,
            "temperature": args.temperature,
            "random_action_rate": args.random_action_rate,
            "random_buy_rate": args.random_buy_rate,
            "opponent_temperature": args.opponent_temperature,
            "opponent_random_action_rate": args.opponent_random_action_rate,
            "opponent_random_buy_rate": args.opponent_random_buy_rate,
            "combos": args.combos or None,
            "combo_explore": combo_explore if combo_sampler is not None else None,
            "model_hero": args.model_hero or None,
            "opponent_hero": args.opponent_hero or None,
            "model_max_buys": model_max_buys,
            "opponent_max_buys": opponent_max_buys,
        },
        "hero_coverage": hero_coverage,
        "combo_coverage": combo_coverage,
    }
    text = json.dumps(report, ensure_ascii=False, indent=2)
    print(text)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(text + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
