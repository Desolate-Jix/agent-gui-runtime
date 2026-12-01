"""Build an editable local example data-root from explicitly selected revisions.

Copies archived evidence, never live sessions or catalog approval/activation.
This is an offline developer packaging tool, not a runtime input command.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
import json
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.desktop_review.external_mapping import canonical_json_bytes
from app.desktop_review.interface_content import InterfaceContentService
from app.function_memory.catalog import FunctionMemoryCatalog
from app.function_memory.image_editor import read_step_edit_context
from app.learning_memory.content_source import descriptor_path, image_path
from app.learning_memory.image_verification import load_reference_image
from app.learning_memory.target_recipe import load_target_recipe
from app.learning_memory.workspace import MemoryWorkspace


def _checks(definition):
    plan = definition["plan"]
    for row in [*plan["steps"], plan["completion"]]:
        check = row["verification"].get("image_check")
        if check is not None:
            yield check


def _validate(library_root, definitions):
    # Use the same archive readers as the editor and execution image verifier.
    for definition in definitions:
        for step in definition["plan"]["steps"]:
            read_step_edit_context(library_root, definition, step["step_id"])
    with MemoryWorkspace(library_root) as library:
        for definition in definitions:
            for check in _checks(definition):
                load_reference_image(library, check)


def _collect(library_root, definitions):
    assets = {}

    def take(relative):
        path = (library_root / relative).resolve()
        if not path.is_relative_to(library_root):
            raise ValueError("example_asset_outside_library")
        raw = path.read_bytes()
        prior = assets.setdefault(relative, raw)
        if prior != raw:
            raise ValueError("example_source_changed_during_build")
        return raw

    with MemoryWorkspace(library_root) as library:
        contents = InterfaceContentService(library)
        interfaces = set()
        for definition in definitions:
            for step in definition["plan"]["steps"]:
                recipe = load_target_recipe(library, step["action"]["target_memory"])
                take("desktop-review/target-recipes/" + recipe["recipe_id"] + ".json")
                interfaces.add(recipe["interface_id"])
                for locator in [*recipe["strategies"], *recipe["scope"].get("anchors", [])]:
                    if locator["kind"] != "template":
                        raise ValueError("example_requires_image_templates")
                    template = library.load_control_template_evidence(locator["template_id"])
                    take("desktop-review/control-templates/" + locator["template_id"] + ".json")
                    take(template["image_path"])
            for check in _checks(definition):
                load_reference_image(library, check)
                take("desktop-review/evidence-objects/" + check["reference_sha256"] + ".png")

        # The existing reader validates current -> every ancestor even when a
        # recipe pins an older revision. Retain that chain, not unrelated interfaces.
        for identity in sorted(interfaces):
            contents._require_active(identity)
            versions = contents._versions(identity)
            base = "desktop-review/interface-contents/" + identity + "/"
            take(base + "current.json")
            for version in versions:
                take(base + "revisions/" + version["content_sha256"] + ".json")
                source = version["source"]
                # The descriptor's old review_record binds original evidence;
                # it does not approve the new example's function catalog entry.
                take(descriptor_path(source))
                take(image_path(source))
        registry = contents._registry()
        selected = {"contract_version": registry["contract_version"],
            "sources": {key: value for key, value in registry["sources"].items() if value in interfaces},
            "interface_ids": sorted(interfaces)}
        assets["desktop-review/interface-contents/registry.json"] = canonical_json_bytes(selected) + b"\n"
    return assets


def build_examples(library_root, bindings, output):
    """Return a new data-root; refusal/failure never replaces an existing one."""
    library_root, output = Path(library_root).resolve(), Path(output).resolve()
    if output.exists():
        raise FileExistsError(output)
    if output.is_relative_to(library_root):
        raise ValueError("example_output_inside_source_library")
    if not isinstance(bindings, list) or not bindings:
        raise ValueError("example_bindings_required")
    catalog, entries, seen = FunctionMemoryCatalog(library_root / "function-memory"), [], set()
    for binding in bindings:
        if (type(binding) is not dict or set(binding) != {"memory_id", "revision_sha256"}
                or type(binding["revision_sha256"]) is not str
                or re.fullmatch(r"[0-9a-f]{64}", binding["revision_sha256"]) is None):
            raise ValueError("example_requires_pinned_revision")
        if binding["memory_id"] in seen:
            raise ValueError("example_duplicate_memory")
        seen.add(binding["memory_id"])
        entries.append(catalog.get(binding["memory_id"], binding["revision_sha256"]))
    definitions = [deepcopy(entry["definition"]) for entry in entries]
    _validate(library_root, definitions)
    assets = _collect(library_root, definitions)
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".function-examples-", dir=output.parent) as temporary:
        stage = Path(temporary) / "examples"
        target = stage / "memory-library"
        for relative, raw in assets.items():
            path = target / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(raw)
        destination = FunctionMemoryCatalog(target / "function-memory")
        for entry in entries:
            saved = destination.save(entry["definition"])
            if saved["revision_sha256"] != entry["revision_sha256"] or saved["status"] != "draft":
                raise ValueError("example_definition_changed")
        _validate(target, definitions)
        titles = "\n".join("- " + entry["definition"]["title"] for entry in entries)
        (stage / "README.md").write_text(
            "# 功能学习样例 / Function-learning examples\n\n" + titles + "\n\n"
            "把此文件夹作为 `--data-root` 打开。无需连接桌面即可查看、编辑原图和流程。\n"
            "所有功能均为草稿；原机的审核、启用和试运行记录未迁入。使用前核对应用版本、"
            "语言、窗口尺寸及入口状态，审核并在本机试运行后再启用。\n\n"
            "Open this folder with `--data-root`. Inspect or edit the archived images and steps without "
            "connecting to the desktop. Every function is a draft. Review and run a new local trial "
            "before enabling it; match the application's version, language, window size and entry state.\n\n"
            "```powershell\npython scripts/function_learning_studio.py --data-root \"<this folder>\"\n```\n\n"
            "截图与来源描述是原示范记录，可能包含本机路径；它们不是当前窗口证据。"
            "本包不包含 API 密钥、会话授权或试运行成功状态，也不自动操作桌面。\n"
            "Archived screenshots and source descriptors may contain original local paths; they are "
            "not observations of your current window. No API credentials, session authorization or "
            "successful trial state is included, and opening this folder does not operate the desktop.\n",
            encoding="utf-8")
        stage.rename(output)
    return {"data_root": str(output), "memories": [{"memory_id": entry["memory_id"],
        "revision_sha256": entry["revision_sha256"], "status": "draft"} for entry in entries],
        "asset_count": len(assets), "input_executed": False}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--library-root", type=Path, required=True)
    parser.add_argument("--bindings", type=Path, required=True, help="JSON array of memory_id + revision_sha256")
    parser.add_argument("--output", type=Path, required=True, help="New example data-root (must not exist)")
    args = parser.parse_args(argv)
    print(json.dumps(build_examples(args.library_root, json.loads(args.bindings.read_bytes()), args.output),
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
