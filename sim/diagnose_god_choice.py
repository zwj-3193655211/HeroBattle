"""诊断模型在两件神装同时买得起时的条件购买概率。

该脚本只读取模型并模拟对局，不训练、不修改权重。规则由 hb-env.mjs 决定；
做泰坦数值实验时需要在启动本脚本前显式设置 HB_SIM_TITAN_HEALTH。
"""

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
from sim.eval import compact_action, matchup, resolve_device
from sim.ppo_model import ActorCritic, load_checkpoint

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="统计两件神装均可购买时的策略条件概率")
    p.add_argument("--model", required=True)
    p.add_argument("--opponent", default="random")
    p.add_argument("--games", type=int, default=2000)
    p.add_argument("--batch", type=int, default=64)
    p.add_argument("--seed", type=int, default=20261461)
    p.add_argument("--temperature", type=float, default=1.0)
    p.add_argument("--opponent-temperature", type=float, default=0.35)
    p.add_argument("--device", choices=["auto", "cpu", "cuda"], default="auto")
    p.add_argument("--out", default="")
    return p.parse_args()


def masked_probs(logits: torch.Tensor, mask: torch.Tensor, temperature: float) -> torch.Tensor:
    masked = logits.masked_fill(mask <= 0.5, -1e9)
    return torch.softmax(masked / max(temperature, 1e-3), dim=-1)


def sample_action(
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
        am = torch.from_numpy(action_mask).to(device)
        bm = torch.from_numpy(buy_mask).to(device)
        action_prob = masked_probs(action_logits, am, temperature)
        buy_prob = masked_probs(buy_logits, bm, temperature)
        action = Categorical(probs=action_prob).sample()
        buy = Categorical(probs=buy_prob).sample()
    return (
        action.cpu().numpy().astype(np.int64),
        buy.cpu().numpy().astype(np.int64),
        buy_prob.cpu().numpy().astype(np.float32),
    )


def random_actions(
    action_mask: np.ndarray,
    buy_mask: np.ndarray,
    rng: np.random.Generator,
) -> tuple[np.ndarray, np.ndarray]:
    action = np.zeros(len(action_mask), dtype=np.int64)
    buy = np.zeros(len(buy_mask), dtype=np.int64)
    for i in range(len(action_mask)):
        action[i] = rng.choice(np.flatnonzero(action_mask[i] > 0.5))
        if rng.random() < 0.3:
            affordable = np.flatnonzero(buy_mask[i, 1:] > 0.5)
            if affordable.size:
                buy[i] = 1 + rng.choice(affordable)
    return action, buy


def unpack(results: list[dict[str, Any]]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    obs = np.asarray([r["obs"] for r in results], dtype=np.float32)
    am = np.asarray([r["mask"] for r in results], dtype=np.float32)
    bm8 = np.asarray([r["buyMask"] for r in results], dtype=np.float32)
    bm = np.concatenate([np.ones((bm8.shape[0], bm8.shape[1], 1), dtype=np.float32), bm8], axis=2)
    return obs, am, bm


def main() -> None:
    args = parse_args()
    device = resolve_device(args.device)
    np.random.seed(args.seed)
    torch.manual_seed(args.seed)
    rng = np.random.default_rng(args.seed)
    model, _ = load_checkpoint(args.model, map_location="cpu")
    model = model.to(device).eval()
    opponent_model: ActorCritic | None = None
    if args.opponent != "random":
        opponent_model, _ = load_checkpoint(args.opponent, map_location="cpu")
        opponent_model = opponent_model.to(device).eval()

    n = max(1, min(args.batch, args.games))
    with WorkerBridge() as bridge:
        meta = bridge.meta()
        action_names = meta["actions"]
        hero_count = len(meta["heroes"])
        skill_count = len(meta["skills"])

        def payload(count: int, start_gid: int) -> tuple[list[int], list[list[int]], list[list[int]]]:
            seeds: list[int] = []
            heroes: list[list[int]] = []
            skills: list[list[int]] = []
            for j in range(count):
                gid = start_gid + j
                seeds.append(int(rng.integers(1, 2**31 - 1)))
                h, s = matchup(gid % (hero_count * skill_count), hero_count, skill_count)
                heroes.append(h)
                skills.append(s)
            return seeds, heroes, skills

        seeds, heroes, skills = payload(n, 0)
        obs, am, bm = unpack(bridge.vec_reset(seeds=seeds, heroes=heroes, skills=skills)["results"])
        game_ids = np.arange(n, dtype=np.int64)
        seats = (game_ids % 2).astype(np.int64)
        next_gid = n
        finished = 0
        wins = losses = draws = 0
        recorded: set[int] = set()
        choice = {"titan": 0, "thorn": 0, "none": 0, "other": 0}
        prob_sum = {"titan": 0.0, "thorn": 0.0, "none": 0.0, "other": 0.0}
        p_thorn_values: list[float] = []
        p_titan_values: list[float] = []

        while finished < args.games:
            row = np.arange(n)
            model_obs = obs[row, seats]
            model_am = am[row, seats]
            model_bm = bm[row, seats]
            action, buy, buy_prob = sample_action(
                model, model_obs, model_am, model_bm,
                device=device, temperature=args.temperature,
            )

            both = (model_bm[:, 7] > 0.5) & (model_bm[:, 8] > 0.5)
            for i in np.flatnonzero(both):
                gid = int(game_ids[i])
                if gid not in recorded:
                    recorded.add(gid)
                    p = buy_prob[i]
                    p_thorn_values.append(float(p[8]))
                    p_titan_values.append(float(p[7]))
                    prob_sum["thorn"] += float(p[8])
                    prob_sum["titan"] += float(p[7])
                    prob_sum["none"] += float(p[0])
                    prob_sum["other"] += float(p[[1, 2, 3, 4, 5, 6]].sum())
                    sampled = int(buy[i])
                    key = "thorn" if sampled == 8 else "titan" if sampled == 7 else "none" if sampled == 0 else "other"
                    choice[key] += 1

            opp_obs = obs[row, 1 - seats]
            opp_am = am[row, 1 - seats]
            opp_bm = bm[row, 1 - seats]
            if opponent_model is None:
                opp_action, opp_buy = random_actions(opp_am, opp_bm, rng)
            else:
                opp_action, opp_buy, _ = sample_action(
                    opponent_model, opp_obs, opp_am, opp_bm,
                    device=device, temperature=args.opponent_temperature,
                )

            batch_actions: list[list[Any]] = []
            for i in range(n):
                ma = compact_action(action[i], buy[i], action_names)
                oa = compact_action(opp_action[i], opp_buy[i], action_names)
                batch_actions.append([ma, oa] if seats[i] == 0 else [oa, ma])
            results = bridge.vec_step(batch_actions)["results"]
            obs, am, bm = unpack(results)

            done_rows: list[int] = []
            for i, res in enumerate(results):
                if not res.get("done"):
                    continue
                if finished >= args.games:
                    break
                winner = res.get("winner")
                if winner is None:
                    draws += 1
                elif int(winner) == int(seats[i]):
                    wins += 1
                else:
                    losses += 1
                finished += 1
                done_rows.append(i)
            if finished >= args.games:
                break
            if done_rows:
                count = len(done_rows)
                seeds, heroes, skills = payload(count, next_gid)
                reset = unpack(bridge.vec_reset(
                    indices=done_rows, seeds=seeds, heroes=heroes, skills=skills,
                )["results"])
                for j, env_idx in enumerate(done_rows):
                    obs[env_idx], am[env_idx], bm[env_idx] = reset[0][j], reset[1][j], reset[2][j]
                    game_ids[env_idx] = next_gid + j
                    seats[env_idx] = game_ids[env_idx] % 2
                next_gid += count

    eligible = len(recorded)
    summary = {
        "model": args.model,
        "opponent": args.opponent,
        "games": args.games,
        "seed": args.seed,
        "temperature": args.temperature,
        "rule_overrides": meta.get("rule_overrides", {}),
        "score": (wins + 0.5 * draws) / args.games,
        "first_eligible_games": eligible,
        "sampled_choice": choice,
        "mean_probability": {
            key: (value / eligible if eligible else None) for key, value in prob_sum.items()
        },
        "median_probability": {
            "thorn": float(np.median(p_thorn_values)) if eligible else None,
            "titan": float(np.median(p_titan_values)) if eligible else None,
        },
        "notes": "只统计每局第一次到达两件神装均可购买的状态；概率为当时温度下的 softmax。",
    }
    text = json.dumps(summary, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
