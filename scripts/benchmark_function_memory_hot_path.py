"""Replay archived target and result checks offline, without desktop/input APIs.

The source library is copied into a temporary workspace. Each timed sample runs
the production target resolver plus both original-after proof construction and
settlement validation. Original files and configured thresholds remain intact.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
from hashlib import sha256
import json
import importlib.util
from pathlib import Path
import shutil
import statistics
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.image_pixels import PIXEL_CACHE
from app.core import image_pixels
from app.function_memory.verification import build_local_image_proof, validate_local_image_proof
from app.learning_memory.receipt_adapter import resolve_execution_receipt
from app.learning_memory.target_resolution import resolve_target_recipe
from app.learning_memory import target_resolution
from app.learning_memory.workspace import MemoryWorkspace


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def samples(data_root, *, all_runs=False):
    selected = {}
    for path in sorted(data_root.glob("session-*/task-plans/trial-*.json")):
        state = read(path)
        history = state.get("history") or []
        if state.get("status") != "completed" or not history:
            continue
        source = read(path.parent / (state["plan_id"] + ".json"))
        plan = source["plan"]
        binding = plan.get("function_memory") or {}
        if binding.get("mode") != "reuse" or any(row.get("judged_by") != "function_memory" for row in history):
            continue
        definition = read(data_root / "memory-library/function-memory" / binding["memory_id"] /
                          "revisions" / (binding["revision_sha256"] + ".json"))
        application = definition["application"]["executable_name"]
        if not all_runs and application in selected:
            continue
        steps = []
        session = path.parent.parent
        for step, row in zip(plan["steps"], history):
            receipt_path = session / "responses" / (row["execution_request_id"] + ".json")
            effective, _ = resolve_execution_receipt(read(receipt_path), receipt_path, row["execution_request_id"])
            execution = effective["result"]
            resolution = execution.get("memory_resolution")
            if resolution is None and step["action"]["kind"] == "input_sequence":
                focus = [item["receipt"] for item in execution["steps"] if item["name"] == "focus"]
                if len(focus) != 1:
                    raise ValueError("archived_input_focus_ambiguous")
                resolution = focus[0]["memory_resolution"]
            before = resolution["frame"]
            after = row["function_memory_proof"]["frame"]
            result = state["verification_results"][row["verification_request_id"]]
            steps.append({"step": step, "before": before, "after": after, "result": result})
        key = application + ":" + state["run_id"] if all_runs else application
        selected[key] = {"state_file": str(path), "run_id": state["run_id"], "application": application,
                                 "plan": plan, "steps": steps}
    return selected


def replay(library, sample):
    signatures = []
    target_seconds = verification_seconds = 0.0
    plan = sample["plan"]
    for row in sample["steps"]:
        step = row["step"]
        started = perf_counter()
        target = resolve_target_recipe(library, step["action"]["target_memory"], frame=row["before"],
            observations={}, bindings={"action": step["action"], "run_id": sample["run_id"],
                                       "inputs": plan["inputs"], "outputs": {}})
        target_seconds += perf_counter() - started
        if target["status"] != "matched":
            raise ValueError("archived_target_replay_failed:" + target["reason"])
        started = perf_counter()
        proof = build_local_image_proof(plan, step, row["after"], library_root=library._artifact_root)
        result = {**deepcopy(row["result"]), "function_memory_proof": proof}
        validate_local_image_proof(plan, step, row["after"], result, library_root=library._artifact_root)
        verification_seconds += perf_counter() - started
        if proof != row["result"]["function_memory_proof"]:
            raise ValueError("archived_image_proof_changed")
        signatures.append({"step_id": step["step_id"], "before_sha256": row["before"]["sha256"],
            "after_sha256": row["after"]["sha256"], "target": target, "proof": proof, "result": result})
    return {"target_ms": target_seconds * 1000, "verification_ms": verification_seconds * 1000,
            "total_ms": (target_seconds + verification_seconds) * 1000}, signatures


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--rounds", type=int, default=12)
    parser.add_argument("--profile", type=Path)
    parser.add_argument("--compare-recipe-source", type=Path,
                        help="Original target_recipe.py snapshot for the same interleaved comparison")
    parser.add_argument("--all-runs", action="store_true", help="Validate every eligible independent archived reuse run")
    parser.add_argument("--verify-only", action="store_true", help="Check complete results once per run without timing repetitions")
    args = parser.parse_args()
    if args.rounds < 1:
        parser.error("--rounds must be positive")
    if args.all_runs and not args.verify_only:
        parser.error("--all-runs requires --verify-only; timing uses one pinned run per application")
    data_root = args.data_root.resolve()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    if args.profile:
        args.profile.parent.mkdir(parents=True, exist_ok=True)
    selected = samples(data_root, all_runs=args.all_runs)
    if not selected:
        parser.error("no completed archived function-memory reuse samples")
    report = {"scope": "offline_resolver_and_original_after_proof_not_live_executor_or_task_time",
              "data_root": str(data_root), "rounds": args.rounds, "applications": {},
              "verify_only": args.verify_only,
              "environment": {"python": sys.version, "opencv": cv2.__version__, "numpy": np.__version__,
                              "opencv_threads": cv2.getNumThreads(),
                              "pixel_cache_max_bytes": PIXEL_CACHE.max_bytes,
                              "pixel_cache_max_entries": PIXEL_CACHE.max_entries},
              "code_sha256": {name: sha256((Path(__file__).resolve().parents[1] / name).read_bytes()).hexdigest()
                  for name in ("app/core/image_pixels.py", "app/operation/visual_asset_matching.py",
                               "app/learning_memory/target_recipe.py", "app/learning_memory/templates.py",
                               "app/learning_memory/target_resolution.py", "app/learning_memory/image_verification.py")}}
    original_recipe = None
    if args.compare_recipe_source:
        spec = importlib.util.spec_from_file_location("app.learning_memory._benchmark_before_target_recipe",
                                                       args.compare_recipe_source)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        original_recipe = module.load_target_recipe
        report["comparison_recipe_sha256"] = sha256(args.compare_recipe_source.read_bytes()).hexdigest()
    with TemporaryDirectory(prefix="function-memory-hot-path-") as temporary:
        library_root = Path(temporary) / "memory-library"
        shutil.copytree(data_root / "memory-library", library_root)
        with MemoryWorkspace(library_root) as library:
            for app, sample in selected.items():
                if args.verify_only:
                    _, signature = replay(library, sample)
                    if original_recipe is not None:
                        current_recipe = target_resolution.load_target_recipe
                        try:
                            target_resolution.load_target_recipe = original_recipe
                            _, previous = replay(library, sample)
                        finally:
                            target_resolution.load_target_recipe = current_recipe
                        if previous != signature:
                            raise ValueError("before_after_full_results_changed:" + sample["run_id"])
                    content = json.dumps(signature, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
                    group = report["applications"].setdefault(sample["application"], {"independent_run_count": 0,
                        "step_count": 0, "runs": []})
                    group["independent_run_count"] += 1
                    group["step_count"] += len(sample["steps"])
                    group["runs"].append({"source": sample["state_file"], "run_id": sample["run_id"],
                        "step_count": len(sample["steps"]), "signature_sha256": sha256(content).hexdigest(),
                        "before_after_full_results_equal": original_recipe is not None})
                    continue
                PIXEL_CACHE.clear()
                cold, signature = replay(library, sample)
                timings = []
                for _ in range(args.rounds):
                    timing, current = replay(library, sample)
                    if current != signature:
                        raise ValueError("repeat_replay_changed")
                    timings.append(timing)
                content = json.dumps(signature, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
                report["applications"][app] = {"source": sample["state_file"], "run_id": sample["run_id"],
                    "step_count": len(sample["steps"]), "signature_sha256": sha256(content).hexdigest(),
                    "cold_ms": cold, "samples_ms": timings,
                    "median_ms": {key: statistics.median(row[key] for row in timings) for key in cold}}
                if original_recipe is not None:
                    current_cache = image_pixels.PIXEL_CACHE
                    current_recipe = target_resolution.load_target_recipe
                    caches = {name: image_pixels.PixelCache(max_bytes=current_cache.max_bytes,
                              max_entries=current_cache.max_entries) for name in ("before", "after")}
                    recipes = {"before": original_recipe or current_recipe, "after": current_recipe}
                    paired = {"before": [], "after": []}
                    try:
                        for name in paired:  # Warm each independent, equally bounded cache.
                            target_resolution.load_target_recipe = recipes[name]
                            image_pixels.PIXEL_CACHE = caches[name]
                            _, current = replay(library, sample)
                            if current != signature:
                                raise ValueError("before_after_replay_changed")
                        for index in range(args.rounds):
                            for name in (("before", "after") if index % 2 == 0 else ("after", "before")):
                                target_resolution.load_target_recipe = recipes[name]
                                image_pixels.PIXEL_CACHE = caches[name]
                                timing, current = replay(library, sample)
                                if current != signature:
                                    raise ValueError("before_after_replay_changed")
                                paired[name].append(timing)
                    finally:
                        target_resolution.load_target_recipe = current_recipe
                        image_pixels.PIXEL_CACHE = current_cache
                    medians = {name: {key: statistics.median(row[key] for row in rows) for key in cold}
                               for name, rows in paired.items()}
                    report["applications"][app]["paired_comparison"] = {"samples_ms": paired, "median_ms": medians,
                        "total_reduction_percent": (1 - medians["after"]["total_ms"] / medians["before"]["total_ms"]) * 100,
                        "source_signatures_equal": True}
            if args.profile:
                import cProfile
                profiler = cProfile.Profile()
                profiler.enable()
                for _ in range(3):
                    for sample in selected.values():
                        replay(library, sample)
                profiler.disable()
                profiler.dump_stats(str(args.profile))
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({app: ({key: row[key] for key in ("independent_run_count", "step_count")} if args.verify_only
                           else row["median_ms"]) for app, row in report["applications"].items()}, indent=2))


if __name__ == "__main__":
    main()
