"""收集独立执行组件真实依赖，生成安装清单并隔离预检；不派发输入。"""
from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.build_component_sources import collect_module_sources, copy_component_sources
from app.learning_memory.execution_installation import build_execution_installation_descriptor


ENTRIES = (
    "scripts/start_instant_mcp.py", "scripts/start_instant_mcp_http.py", "scripts/run_local_step_session.py",
    "scripts/function_learning_studio.py",
    "scripts/start_function_learning.py",
    "scripts/start_instant_mcp_admin.py", "scripts/instant_admin_worker.py",
    "scripts/configure_instant_mcp.py", "scripts/check_instant_entrypoints.py",
    "scripts/check_execution_component.py",
    "scripts/learning_benchmark_client.py",
    "scripts/execution_client.py",
    "scripts/form_batch_client.py",
    "scripts/form_workflow_client.py",
    "scripts/file_dialog_return.py",
    "scripts/current_agent_client.py",
    "scripts/execution_startup.py",
    "scripts/update_runtime.py",
    # PowerShell 启动的维护 worker 不可从 Python 导入图发现，须显式闭合。
    "app/vision/model_workers/vista_openai_server.py",
    # 真实预检动态拼接的兼容入口须明确纳入，不能靠原工作树补包。
    "app/desktop_review/local_direct_step.py", "app/desktop_review/post_action_recovery.py",
    "app/desktop_review/input_sequence.py", "app/desktop_review/form_fill.py",
    "app/desktop_review/conditional_observation.py",
)
RESOURCES = (
    "app/function_memory/web/index.html", "app/function_memory/web/studio.js", "app/function_memory/web/studio.css",
    "docs/development/FUNCTION_LEARNING_STUDIO.md", "docs/development/FUNCTION_MEMORY_API.md",
    "docs/development/GENERAL_FUNCTION_LEARNING_PLAN_20261116.md",
    "docs/FUNCTION_LEARNING_PREVIEW.md", "docs/FUNCTION_LEARNING_PREVIEW.zh-CN.md",
    "docs/development/FUNCTION_LEARNING_FIRST_PREVIEW_20261202.zh-CN.md",
    "docs/verification/ENGLISH_EXCEL_FUNCTION_MEMORY_20261202.md",
    "docs/verification/FUNCTION_LEARNING_PREVIEW_EXCEL_20261203.zh-CN.md",
    "docs/development/FUNCTION_MEMORY_CAPABILITIES_PLAN_20261112.md",
    "docs/development/FUNCTION_MEMORY_INTENT.md",
    "docs/verification/FUNCTION_MEMORY_ORDINARY_CHAT_20261215.md",
    "docs/verification/FORM_REVIEW_HANDOFF.md",
    "docs/verification/FUNCTION_MEMORY_CHART_CAPABILITIES_20261112.md",
    "docs/verification/FUNCTION_MEMORY_EXCEL_LIVE_20261112.md",
    "docs/verification/FUNCTION_MEMORY_SPEED_LIVE_20261115.md",
    "docs/releases/AMADEUS_CONNECTOR_009_20261106.md",
    "docs/assets/downloads/download-trend.en.svg", "docs/assets/downloads/download-trend.zh-CN.svg",
    "docs/data/downloads-by-release.json",
    "scripts/setup_instant.ps1", "scripts/configure_instant.ps1",
    "scripts/start_function_learning.ps1", "scripts/setup_function_learning.ps1",
    "scripts/runtime_maintenance.ps1", "scripts/update_runtime.ps1",
    "requirements/agent-runtime-win311.txt", "requirements/desktop-runtime-constraints.txt",
    "requirements/agent-runtime-api.txt", "requirements/agent-runtime-api-win.lock.txt",
    "requirements/pylock.desktop-runtime-win311.toml", "pyproject.toml", "uv.lock",
    "LICENSE", "README.md", "README.zh-CN.md", "FRIEND_SETUP.md", "AGENT_GUIDE.md", "RELEASE_SCOPE.md",
    "integrations/amadeus/agent-review-instant/README.md",
    "integrations/amadeus/agent-review-instant/README.zh-CN.md",
    "integrations/amadeus/agent-review-instant/README.stdio-0.0.2.md",
    "integrations/amadeus/agent-review-instant/README.stdio-0.0.2.zh-CN.md",
    "integrations/amadeus/agent-review-instant/src/amadeus_agent_gui/skills/gui-execution/SKILL.md",
    "integrations/amadeus/agent-review-instant/src/amadeus_agent_gui/skills/gui-execution/references/runtime.md",
    "docs/development/AMADEUS_MARKETPLACE_HTTP_PLAN.md",
    "docs/verification/AMADEUS_MARKETPLACE_HTTP_20261023.md",
    "docs/verification/AMADEUS_CONNECTOR_005_20261026.md",
    "docs/verification/MAIN_PRE_ACTION_REVIEW_20261023.md",
    "docs/releases/EXECUTION_016_20261023.md",
    "docs/EXECUTION_GUIDE.md", "docs/EXECUTION_GUIDE.zh-CN.md",
    "docs/development/CURRENT_AGENT_MODE.md", "docs/development/CURRENT_AGENT_MODE.zh-CN.md",
    "docs/development/RUNTIME_UPDATE_STRATEGY.md", "docs/development/AMADEUS_UPDATE_STRATEGY.md",
    "docs/RUNTIME_UPDATES.md", "docs/RUNTIME_UPDATES.zh-CN.md",
    "docs/development/AMADEUS_UPDATE_IMPLEMENTATION.md",
    "docs/verification/RUNTIME_UPDATE_20261024.md",
    "docs/verification/CURRENT_AGENT_MODE_20261024.md", "docs/verification/CURRENT_AGENT_LIVE_20261024.md",
    "docs/releases/EXECUTION_017_20261024.md",
    "docs/releases/EXECUTION_018_20261024.md",
    "docs/releases/EXECUTION_019_20261027.md",
    "docs/releases/EXECUTION_0110_20261027.md",
    "docs/releases/EXECUTION_0111_20261028.md",
    "docs/releases/FUNCTION_LEARNING_0114.md", "docs/verification/EXECUTION_CONDITIONAL_WAIT.md",
    "docs/releases/FUNCTION_LEARNING_0112.md", "docs/releases/FUNCTION_LEARNING_0113.md",
    "docs/RUNTIME_018_SETTLEMENT_RECOVERY.md",
    "docs/assets/readme-hero.svg", "docs/assets/readme-hero.mobile.svg",
    "docs/assets/readme-hero.zh-CN.svg", "docs/assets/readme-hero.zh-CN.mobile.svg",
    "docs/verification/FUNCTION_LEARNING_0113_WINDOWS.md",
    "docs/assets/demos/function-learning-0.1.13.en.gif", "docs/assets/demos/function-learning-0.1.13.zh-CN.gif",
    "docs/assets/demos/excel-en-20261108.gif", "docs/assets/demos/excel-zh-CN-20261108.gif",
    "docs/assets/demos/browser-0.1.4.gif", "docs/assets/demos/notepad-0.1.4.gif",
    "docs/assets/demos/7zip-0.1.4.gif", "docs/verification/DEMO_RECORDING_20261015.md",
    "configs/decision-profile.example.json", "configs/decision-profile.adaptive.example.json",
    "configs/decision-profile.visual-execution.example.json", "configs/decision-profile.legacy.example.json",
    "configs/decision-profile.providers.example.json",
    "docs/development/DECISION_API.md",
    "docs/development/DECISION_PROVIDERS.md", "docs/development/DECISION_PROVIDERS.zh-CN.md",
    "docs/development/VISUAL_EXECUTION_INPUT.md", "docs/development/DECISION_CHOICE.md",
    "docs/development/EXTERNAL_VISION_API.md",
    "docs/development/TARGET_CHECK.md", "docs/development/SETTLED_OBSERVATION.md",
    "docs/development/MAIN_FIELD_REVIEW_RESUME.md",
    "docs/development/MAIN_PRE_ACTION_REVIEW.md",
    "docs/development/DECISION_LUNA_REVIEW.md", "docs/development/TARGET_IDENTITY_REVIEW.md",
    "configs/vision-api-openai-luna.example.json", "docs/development/TASK_PLAN.md",
    "docs/development/EXTERNAL_VISION_BENCHMARK.md",
    "docs/verification/CONTINUOUS_EXECUTION_ACCEPTANCE.md",
    "docs/verification/EXECUTION_STABLE_012_20261012.md",
    "docs/verification/DECISION_TARGET_USAGE_20261013.md",
    "docs/verification/EXECUTION_SPEED_20261015.md",
    "docs/verification/EXECUTION_OPERATION_TIMINGS_20261015.md",
    "docs/verification/UNBOUNDED_TASK_PLANS_20261015.md",
    "docs/verification/MULTI_APP_EXECUTION_20261015.md",
    "docs/verification/AMADEUS_PI_MAIN_REVIEW_20261015.md",
    "docs/verification/WAIT_AND_DECISION_LATENCY_20261017.md",
    "docs/verification/EXECUTION_015_REFRESH_20261017.md",
    "docs/verification/DECISION_PROMPT_BENCHMARK_20261015.md",
    "docs/verification/GOOGLE_JAVA_FIXED_20261015.md",
    "docs/verification/TARGET_CHECK_PROMPT_20261014.md",
    "docs/verification/ORDINARY_REVIEW_TIMEOUT_20261014.md",
    "docs/verification/TARGET_CHECK_LIVE_20261014.md",
    "docs/verification/TARGET_CHECK_OFFLINE_20261014.md",
    "docs/verification/TARGET_IDENTITY_LIVE_20261014.md",
    "docs/verification/SYMBOL_CASCADE_CONTROLLED_20261014.md",
    "docs/verification/DECISION_CASCADE_AUDIT_20261014.md",
    "docs/verification/DECISION_CASCADE_REPLAY_20261014.md",
    "docs/verification/VISUAL_SUBMIT_BINDING_20261013.md",
    "docs/verification/RECORDING_OVERLAY_ALLOWLIST_20261012.md",
    "docs/verification/DEFAULT_REPLACE_20261012.md", "docs/LEARNING_PAUSED.md",
    "docs/OPTIONAL_JUDGMENT_AND_MODEL_USAGE.md",
    "configs/model_profiles/vista_4b_transformers.json", "skills/codex-vision-session/SKILL.md",
)


def reject_gui_dependencies(root, sources):
    root = Path(root).resolve()
    for path in sources:
        path = Path(path).resolve()
        tree = ast.parse(path.read_text(encoding="utf-8-sig"))
        for node in ast.walk(tree):
            names = ([alias.name for alias in node.names] if isinstance(node, ast.Import)
                     else [node.module or ""] if isinstance(node, ast.ImportFrom) else [])
            if any(name.startswith(("PySide", "PyQt")) for name in names):
                raise ValueError("execution GUI dependency: " + path.relative_to(root).as_posix()
                                 + ":" + str(node.lineno))


def collect_execution_sources(root, *, extra_entries=(), extra_resources=()):
    root = Path(root).resolve()
    # 模型服务启动脚本由配置路径加载，不把字符串依赖误当普通导入闭合。
    worker_entries = tuple(path.relative_to(root).as_posix()
                           for path in sorted((root / "scripts/model_servers").glob("*.py")))
    entries = ENTRIES + worker_entries + tuple(extra_entries)
    sources = collect_module_sources(root, entries)
    reject_gui_dependencies(root, sources)
    resources = list(RESOURCES) + list(extra_resources)
    resources += [path.relative_to(root).as_posix() for path in
                  sorted((root / "scripts/model_servers").glob("*.ps1"))]
    resources += [path.relative_to(root).as_posix() for path in
                  sorted((root / "docs/development/runtime-workflows").iterdir())
                  if path.is_file() and path.suffix in {".md", ".html", ".svg"}]
    resources += [path.relative_to(root).as_posix() for path in sorted((root / "schemas").rglob("*.json"))]
    resources += [path.relative_to(root).as_posix() for path in sorted((root / "app").rglob("*.json"))]
    for relative in resources:
        if not (root / relative).is_file():
            raise FileNotFoundError("execution resource missing: " + relative)
    return entries, tuple(sorted(set(resources))), sources


def verify_component(output, report, *, python):
    output, report = Path(output).resolve(), Path(report).resolve()
    environment = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    environment.pop("PYTHONPATH", None)
    environment.pop("PYTHONHOME", None)
    with tempfile.TemporaryDirectory(prefix="execution-isolated-preflight-") as working:
        isolated_root = Path(working) / "payload"
        shutil.copytree(output, isolated_root)
        result = subprocess.run([str(python), "-I", "-B", "-X", "utf8", str(isolated_root / "scripts/check_execution_component.py"),
            "--root", str(isolated_root), "--report", str(report)], cwd=working, env=environment,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
    evidence = json.loads(report.read_text(encoding="utf-8")) if report.is_file() else None
    if result.returncode != 0 or not isinstance(evidence, dict) or evidence.get("passed") is not True:
        raise RuntimeError("execution isolated entrypoint check failed: " + str(report)
                           + "\n" + str(evidence.get("error") if isinstance(evidence, dict) else "report missing")
                           + "\n" + result.stderr.decode("utf-8", errors="strict"))
    return evidence


def build(root, output, *, version, python=None, extra_entries=(), extra_resources=()):
    root, output = Path(root).resolve(), Path(output).resolve()
    if output.exists():
        raise FileExistsError(str(output))
    if not isinstance(version, str) or not version.strip():
        raise ValueError("execution component version is required")
    entries, resources, _ = collect_execution_sources(root,
        extra_entries=extra_entries, extra_resources=extra_resources)
    source_manifest = copy_component_sources(root, output, entries, resources=resources)
    installation_files = [row["path"] for row in source_manifest["files"]]
    installation_files.append("COMPONENT_SOURCE_MANIFEST.json")
    descriptor = build_execution_installation_descriptor(output, version=version, files=installation_files)
    (output / "execution-installation.json").write_text(
        json.dumps(descriptor, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    report = output.with_name(output.name + "-entrypoint-verification.json")
    evidence = verify_component(output, report, python=python or sys.executable)
    # 安装器严格要求 size 字段；清单置于载荷外，避免自包含摘要和多余文件。
    rows = [{"path": path.relative_to(output).as_posix(), "size": path.stat().st_size,
             "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
            for path in sorted(output.rglob("*")) if path.is_file()]
    manifest = output.with_name(output.name + "-payload-manifest.json")
    manifest.write_text(json.dumps({"files": rows}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"directory": str(output), "version": version, "source_files": len(source_manifest["files"]),
        "payload_files": len(rows), "bytes": sum(row["size"] for row in rows),
        "installer_manifest": str(manifest), "verification_report": str(report),
        "input_executed": evidence["input_executed"]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--python", type=Path, default=Path(sys.executable))
    arguments = parser.parse_args()
    print(json.dumps(build(Path(__file__).resolve().parents[1], arguments.output,
        version=arguments.version, python=arguments.python), ensure_ascii=False))
