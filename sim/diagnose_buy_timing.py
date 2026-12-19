"""诊断模型在不同回合与血量下选择攒钱或购买装备的条件概率。"""

from __future__ import annotations

import argparse
import json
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
from sim.ppo_model import ActorCritic, load_checkpoint
from sim.train_ppo import compact_action, unpack_results

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="诊断模型按回合与血量购买装备的条件行为")
    p.add_argument("--model", required=True)
    p.add_argument("--opponent", required=True)
    p.add_argument("--games", type=int, default=1000)
    p.add_argument("--batch", type=int, default=64)
    p.add_argument("--seed", type=int, default=20269001)
    p.add_argument("--temperature", type=float, default=1.0)
    p.add_argument("--opponent-temperature", type=float, default=1.0)
    p.add_argument("--device", choices=["auto", "cpu", "cuda"], default="auto")
    p.add_argument("--combos", default=str(REPO_DIR / "sim/combos.json"))
    p.add_argument("--combo-explore", type=float, default=0.2)
    p.add_argument("--out", default="")
    return p.parse_args()


def resolve_device(name: str) -> torch.device:
    if name == "cuda" or (name == "auto" and torch.cuda.is_available()):
        return torch.device("cuda")
    return torch.device("cpu")


def masked_probabilities(
    logits: torch.Tensor, mask: torch.Tensor, temperature: float
) -> torch.Tensor:
    masked = logits.masked_fill(mask <= 0.5, -1e9)
    return torch.softmax(masked / max(float(temperature), 1e-3), dim=-1)


def sample_model(
    model: ActorCritic,
    obs: np.ndarray,
    action_mask: np.ndarray,
    buy_mask: np.ndarray,
    *,
    device: torch.device,
    temperature: float,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    with torch.no_grad():
        action_logits, buy_logits, _ = model(torch.from_numpy(obs).to(device))
        action_prob = masked_probabilities(
            action_logits, torch.from_numpy(action_mask).to(device), temperature
        )
        buy_prob = masked_probabilities(
            buy_logits, torch.from_numpy(buy_mask).to(device), temperature
        )
        action = Categorical(probs=action_prob).sample()
        buy = Categorical(probs=buy_prob).sample()
    return (
        action.cpu().numpy().astype(np.int64),
        buy.cpu().numpy().astype(np.int64),
        buy_prob.cpu().numpy().astype(np.float32),
    )


def empty_stats() -> dict[str, float]:
    return {
        "all_decisions": 0,
        "basic_affordable": 0,
        "saved_samples": 0,
        "basic_bought_samples": 0,
        "premium_bought_samples": 0,
        "save_probability_sum": 0.0,
        "basic_probability_sum": 0.0,
        "premium_probability_sum": 0.0,
    }


def add_decision(
    stats: dict[str, float],
    *,
    buy: int,
    buy_probability: np.ndarray,
    basic_affordable: bool,
    basic_item_indices: list[int],
    premium_item_indices: list[int],
    item_prices: list[float],
) -> None:
    stats["all_decisions"] += 1
    if not basic_affordable:
        return
    stats["basic_affordable"] += 1
    if buy == 0:
        stats["saved_samples"] += 1
    elif item_prices[buy - 1] < 800.0:
        stats["basic_bought_samples"] += 1
    else:
        stats["premium_bought_samples"] += 1
    stats["save_probability_sum"] += float(buy_probability[0])
    stats["basic_probability_sum"] += float(
        buy_probability[[index + 1 for index in basic_item_indices]].sum()
    )
    stats["premium_probability_sum"] += float(
        buy_probability[[index + 1 for index in premium_item_indices]].sum()
    )


def finalize_stats(stats: dict[str, float]) -> dict[str, Any]:
    eligible = int(stats["basic_affordable"])
    denominator = max(1, eligible)
    result = {
        "all_decisions": int(stats["all_decisions"]),
        "basic_affordable_decisions": eligible,
        "sample_rates_when_basic_affordable": {
            "save": round(stats["saved_samples"] / denominator, 5),
            "buy_basic_lt_800": round(
                stats["basic_bought_samples"] / denominator, 5
            ),
            "buy_premium_gte_800": round(
                stats["premium_bought_samples"] / denominator, 5
            ),
        },
        "mean_model_probability_when_basic_affordable": {
            "save": round(stats["save_probability_sum"] / denominator, 5),
            "buy_basic_lt_800": round(
                stats["basic_probability_sum"] / denominator, 5
            ),
            "buy_premium_gte_800": round(
                stats["premium_probability_sum"] / denominator, 5
            ),
        },
    }
    if eligible < 20:
        result["low_sample"] = True
    return result


def counterfactual_purchase_grid(
    model: ActorCritic,
    observations: np.ndarray,
    buy_masks: np.ndarray,
    *,
    basic_item_indices: list[int],
    premium_item_indices: list[int],
    max_rounds: int,
    temperature: float,
    device: torch.device,
) -> dict[str, Any]:
    """固定其余观测，仅改动血量比例或回合特征，检查策略是否真的响应它们。"""
    if observations.shape[0] == 0:
        return {}
    hp_values = [0.20, 0.50, 0.90]
    round_values = [3, 8, 15]
    basic_columns = [index + 1 for index in basic_item_indices]
    premium_columns = [index + 1 for index in premium_item_indices]
    grid: dict[str, dict[str, Any]] = {}
    batch_size = 2048
    with torch.no_grad():
        for hp_value in hp_values:
            for round_value in round_values:
                changed = observations.copy()
                changed[:, 0] = float(hp_value)
                changed[:, -1] = float(round_value) / float(max_rounds)
                save_sum = basic_sum = premium_sum = 0.0
                for start in range(0, changed.shape[0], batch_size):
                    end = min(changed.shape[0], start + batch_size)
                    _, buy_logits, _ = model(
                        torch.from_numpy(changed[start:end]).to(device)
                    )
                    probabilities = masked_probabilities(
                        buy_logits,
                        torch.from_numpy(buy_masks[start:end]).to(device),
                        temperature,
                    ).cpu()
                    save_sum += float(probabilities[:, 0].sum().item())
                    basic_sum += float(probabilities[:, basic_columns].sum().item())
                    premium_sum += float(
                        probabilities[:, premium_columns].sum().item()
                    )
                count = changed.shape[0]
                grid[f"hp_{int(hp_value * 100):02d}_round_{round_value}"] = {
                    "save": round(save_sum / count, 5),
                    "buy_basic_lt_800": round(basic_sum / count, 5),
                    "buy_premium_gte_800": round(premium_sum / count, 5),
                }
    return {
        "note": (
            "在基本装备可购买的实际局面上，仅替换 self_hp_ratio 与 round_norm，"
            "其余观测与合法掩码保持不变；数值是温度下的期望概率。"
        ),
        "grid": grid,
    }


def main() -> None:
    args = parse_args()
    device = resolve_device(args.device)
    np.random.seed(args.seed)
    torch.manual_seed(args.seed)
    rng = np.random.default_rng(args.seed)
    model, _ = load_checkpoint(args.model, map_location="cpu")
    model = model.to(device).eval()
    opponent, _ = load_checkpoint(args.opponent, map_location="cpu")
    opponent = opponent.to(device).eval()

    n = max(1, min(int(args.batch), int(args.games)))
    with WorkerBridge() as bridge:
        meta = bridge.meta()
        actions = list(meta["actions"])
        items = list(meta["items"])
        item_prices = [float(item["price"]) for item in meta["equipment"]]
        basic_indices = [i for i, price in enumerate(item_prices) if price < 800.0]
        premium_indices = [i for i, price in enumerate(item_prices) if price >= 800.0]
        combo_sampler = load_combo_sampler(args.combos, meta["heroes"], meta["skills"])
        if combo_sampler is None:
            raise SystemExit("本诊断需要 --combos")

        def reset_payload(count: int) -> dict[str, Any]:
            seeds: list[int] = []
            heroes: list[list[int]] = []
            skills: list[list[int]] = []
            for _ in range(count):
                seeds.append(int(rng.integers(1, 2**31 - 1)))
                hero_pair, skill_pair = combo_sampler.sample_pair(
                    rng, args.combo_explore
                )
                heroes.append(hero_pair)
                skills.append(skill_pair)
            return {"seeds": seeds, "heroes": heroes, "skills": skills}

        obs_pair, action_pair, buy_pair = unpack_results(
            bridge.vec_reset(**reset_payload(n))["results"]
        )
        seats = (np.arange(n) % 2).astype(np.int64)
        finished = 0
        wins = losses = draws = 0
        round_total = 0
        action_counts = np.zeros(len(actions), dtype=np.int64)
        buy_counts = np.zeros(len(items) + 1, dtype=np.int64)
        overall = empty_stats()
        buckets = [[empty_stats() for _ in range(3)] for _ in range(3)]
        eligible_observations: list[np.ndarray] = []
        eligible_buy_masks: list[np.ndarray] = []

        while finished < args.games:
            rows = np.arange(n)
            model_obs = obs_pair[rows, seats]
            action, buy, buy_probability = sample_model(
                model,
                model_obs,
                action_pair[rows, seats],
                buy_pair[rows, seats],
                device=device,
                temperature=args.temperature,
            )
            opponent_action, opponent_buy, _ = sample_model(
                opponent,
                obs_pair[rows, 1 - seats],
                action_pair[rows, 1 - seats],
                buy_pair[rows, 1 - seats],
                device=device,
                temperature=args.opponent_temperature,
            )

            for env_index in range(n):
                round_number = int(
                    round(
                        float(model_obs[env_index, -1])
                        * float(meta["max_rounds"])
                    )
                )
                round_bucket = (
                    0 if round_number <= 5 else (1 if round_number <= 9 else 2)
                )
                hp_ratio = float(model_obs[env_index, 0])
                hp_bucket = 0 if hp_ratio < 0.35 else (1 if hp_ratio < 0.70 else 2)
                basic_affordable = any(
                    float(buy_pair[env_index, seats[env_index], index + 1]) > 0.5
                    for index in basic_indices
                )
                if basic_affordable:
                    eligible_observations.append(model_obs[env_index].copy())
                    eligible_buy_masks.append(
                        buy_pair[env_index, seats[env_index]].copy()
                    )
                action_index = int(action[env_index])
                buy_index = int(buy[env_index])
                action_counts[action_index] += 1
                buy_counts[buy_index] += 1
                for stats in (
                    overall,
                    buckets[round_bucket][hp_bucket],
                ):
                    add_decision(
                        stats,
                        buy=buy_index,
                        buy_probability=buy_probability[env_index],
                        basic_affordable=basic_affordable,
                        basic_item_indices=basic_indices,
                        premium_item_indices=premium_indices,
                        item_prices=item_prices,
                    )

            batch_actions: list[list[Any]] = []
            for env_index in range(n):
                model_action = compact_action(
                    int(action[env_index]), int(buy[env_index]), actions
                )
                other_action = compact_action(
                    int(opponent_action[env_index]),
                    int(opponent_buy[env_index]),
                    actions,
                )
                batch_actions.append(
                    [model_action, other_action]
                    if seats[env_index] == 0
                    else [other_action, model_action]
                )
            results = bridge.vec_step(batch_actions)["results"]
            obs_pair, action_pair, buy_pair = unpack_results(results)
            done_rows: list[int] = []
            for env_index, result in enumerate(results):
                if not result.get("done") or finished >= args.games:
                    continue
                winner = result.get("winner")
                if winner is None:
                    draws += 1
                elif int(winner) == int(seats[env_index]):
                    wins += 1
                else:
                    losses += 1
                round_total += int(
                    result.get("playedRound") or result.get("round") or 0
                )
                finished += 1
                done_rows.append(env_index)
            if finished >= args.games:
                break
            if done_rows:
                reset_obs, reset_am, reset_bm = unpack_results(
                    bridge.vec_reset(
                        indices=done_rows, **reset_payload(len(done_rows))
                    )["results"]
                )
                for j, env_index in enumerate(done_rows):
                    obs_pair[env_index] = reset_obs[j]
                    action_pair[env_index] = reset_am[j]
                    buy_pair[env_index] = reset_bm[j]
                    old_game_id = finished - len(done_rows) + j
                    seats[env_index] = old_game_id % 2

    eligible_obs_array = (
        np.asarray(eligible_observations, dtype=np.float32).reshape(-1, int(meta["feature_size"]))
        if eligible_observations
        else np.zeros((0, int(meta["feature_size"])), dtype=np.float32)
    )
    eligible_mask_array = (
        np.asarray(eligible_buy_masks, dtype=np.float32).reshape(-1, len(items) + 1)
        if eligible_buy_masks
        else np.zeros((0, len(items) + 1), dtype=np.float32)
    )
    counterfactual = counterfactual_purchase_grid(
        model,
        eligible_obs_array,
        eligible_mask_array,
        basic_item_indices=basic_indices,
        premium_item_indices=premium_indices,
        max_rounds=int(meta["max_rounds"]),
        temperature=args.temperature,
        device=device,
    )
    round_labels = ["round_1_5", "round_6_9", "round_10_plus"]
    hp_labels = ["hp_lt_35", "hp_35_69", "hp_gte_70"]
    result = {
        "model": args.model,
        "opponent": args.opponent,
        "games": args.games,
        "seed": args.seed,
        "temperature": args.temperature,
        "score": round((wins + 0.5 * draws) / max(1, args.games), 5),
        "wins": wins,
        "losses": losses,
        "draws": draws,
        "mean_rounds": round(round_total / max(1, args.games), 2),
        "actions": {
            name: round(float(action_counts[i]) / max(1, action_counts.sum()), 5)
            for i, name in enumerate(actions)
        },
        "buys": {
            "none": round(float(buy_counts[0]) / max(1, buy_counts.sum()), 5),
            **{
                name: round(float(buy_counts[i + 1]) / max(1, buy_counts.sum()), 5)
                for i, name in enumerate(items)
            },
        },
        "overall": finalize_stats(overall),
        "counterfactual_probability_grid": counterfactual,
        "by_round_and_hp": {
            round_labels[r]: {
                hp_labels[h]: finalize_stats(buckets[r][h]) for h in range(3)
            }
            for r in range(3)
        },
    }
    text = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(text + "\n", encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
