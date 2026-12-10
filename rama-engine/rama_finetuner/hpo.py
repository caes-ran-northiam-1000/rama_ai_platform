"""Sequential hyperparameter search — runs Ground experiments one at a time.

Never parallel: local training is memory-bound, so experiments queue
strictly. Each trial is a full Ground experiment with its own manifest,
so results are comparable and reproducible.
"""
from __future__ import annotations

import itertools
import json
import time
from pathlib import Path
from typing import Any, Callable

from .ground import GroundOrchestrator


def grid(spec: dict[str, list]) -> list[dict]:
    """Expand {param: [values]} into a list of config dicts."""
    keys = list(spec)
    return [dict(zip(keys, combo)) for combo in itertools.product(*(spec[k] for k in keys))]


def random_search(ranges: dict[str, tuple[float, float]], n: int, seed: int = 0) -> list[dict]:
    import random
    rng = random.Random(seed)
    out = []
    for _ in range(n):
        cfg = {}
        for k, (lo, hi) in ranges.items():
            cfg[k] = round(rng.uniform(lo, hi), 6)
        out.append(cfg)
    return out


class HpoRunner:
    """Sequential trial executor. status_cb(trial, status, metrics)."""

    def __init__(self, orchestrator: GroundOrchestrator | None = None,
                 status_cb: Callable[[dict, str, dict], None] | None = None):
        self.orchestrator = orchestrator or GroundOrchestrator()
        self.status_cb = status_cb or (lambda *a: None)
        self.trials: list[dict] = []
        self._stop = False

    def stop(self) -> None:
        self._stop = True

    def run(self, *, experiment_root: Path, model_path, model_id,
            dataset_dir, data_schema, base_config: dict,
            search_space: dict[str, list] | None = None,
            random_ranges: dict[str, tuple] | None = None,
            n_random: int = 0, seed: int = 0) -> list[dict]:
        """Run trials sequentially; returns results with metrics."""
        if search_space:
            variants = grid(search_space)
        elif random_ranges and n_random:
            variants = random_search(random_ranges, n_random, seed)
        else:
            variants = [{}]
        results = []
        for i, override in enumerate(variants):
            if self._stop:
                break
            cfg = {**base_config, **override}
            trial = {"index": i, "config": cfg, "status": "prepared", "metrics": {}}
            self.trials.append(trial)
            try:
                project = self.orchestrator.create_experiment(
                    experiment_root=experiment_root, model_path=model_path,
                    model_id=model_id, model_revision=None, dataset_dir=dataset_dir,
                    data_schema=data_schema, training_config=cfg)
                trial["experiment_id"] = project["experiment_id"]
                trial["project_dir"] = project["project_dir"]
                command = self.orchestrator.build_trainer_command(project)
                trial["status"] = "launched"
                self.status_cb(trial, "launched", {})
                # sequential: run to completion before next trial
                import subprocess, sys
                proc = subprocess.run(command, capture_output=True, text=True)
                trial["status"] = "completed" if proc.returncode == 0 else "failed"
                trial["exit_code"] = proc.returncode
                trial["metrics"] = self._extract_metrics(project["project_dir"])
            except Exception as exc:
                trial["status"] = "error"
                trial["error"] = str(exc)
            results.append(trial)
            self.status_cb(trial, trial["status"], trial.get("metrics", {}))
        return results

    @staticmethod
    def _extract_metrics(project_dir: str) -> dict:
        report = Path(project_dir) / "checkpoints" / "adapter" / "finetune_report.json"
        try:
            data = json.loads(report.read_text())
            return {
                "train_loss": (data.get("train_result") or {}).get("train_loss"),
                "eval_loss": (data.get("eval_metrics") or {}).get("eval_loss"),
                "elapsed_seconds": data.get("elapsed_seconds"),
            }
        except (OSError, ValueError, KeyError):
            return {}

    @staticmethod
    def best(results: list[dict], metric: str = "eval_loss") -> dict | None:
        """Best trial by metric (lower is better for loss)."""
        scored = [r for r in results if r.get("metrics", {}).get(metric) is not None]
        if not scored:
            return None
        return min(scored, key=lambda r: r["metrics"][metric])
