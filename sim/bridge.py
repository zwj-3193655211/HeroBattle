"""Node 训练环境 worker 的 Python 客户端（零第三方依赖，仅标准库）。"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any


class WorkerBridge:
    def __init__(self, node: str | None = None, cwd: str | Path | None = None):
        self.repo_dir = Path(cwd or Path(__file__).resolve().parent.parent).resolve()
        self.worker_path = self.repo_dir / "sim" / "hb-env.mjs"
        self.node = node or os.environ.get("NODE") or "node"
        self.proc = subprocess.Popen(
            [self.node, str(self.worker_path), "--worker"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            bufsize=1,
            cwd=str(self.repo_dir),
        )

    def call(self, payload: dict[str, Any]) -> dict[str, Any]:
        if self.proc.poll() is not None:
            err = self.proc.stderr.read() if self.proc.stderr else ""
            raise RuntimeError(f"Node worker 已退出：{err.strip()}")
        assert self.proc.stdin is not None and self.proc.stdout is not None
        self.proc.stdin.write(json.dumps(payload, separators=(",", ":"), ensure_ascii=False) + "\n")
        self.proc.stdin.flush()
        line = self.proc.stdout.readline()
        if not line:
            err = self.proc.stderr.read() if self.proc.stderr else ""
            raise RuntimeError(f"Node worker 无响应：{err.strip()}")
        data = json.loads(line)
        if not data.get("ok"):
            raise RuntimeError(data.get("error") or f"worker 执行失败：{payload.get('cmd')}")
        return data

    def meta(self) -> dict[str, Any]:
        return self.call({"cmd": "meta"})

    def reset(self, **kwargs: Any) -> dict[str, Any]:
        return self.call({"cmd": "reset", **kwargs})

    def step(self, actions: list[Any], **kwargs: Any) -> dict[str, Any]:
        return self.call({"cmd": "step", "actions": actions, **kwargs})

    def vec_reset(self, **kwargs: Any) -> dict[str, Any]:
        return self.call({"cmd": "vec_reset", **kwargs})

    def vec_step(self, actions: list[list[Any]], **kwargs: Any) -> dict[str, Any]:
        return self.call({"cmd": "vec_step", "actions": actions, **kwargs})

    def close(self) -> None:
        if self.proc.poll() is not None:
            return
        try:
            self.call({"cmd": "close"})
        except Exception:
            pass
        try:
            self.proc.wait(timeout=2)
        except Exception:
            self.proc.kill()

    def __enter__(self) -> "WorkerBridge":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()
