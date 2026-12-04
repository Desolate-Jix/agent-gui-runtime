"""Build installable Function Learning assets on the existing Runtime upgrade identity."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.build_component_installer import build as build_installer
from scripts.build_execution_component import build as build_component
from scripts.build_function_learning_preview import runtime_version
from scripts.build_runtime_update import build as build_update


def build(root, output, *, python=None):
    root, output = Path(root).resolve(), Path(output).resolve()
    version = runtime_version(root)
    if re.fullmatch(r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)", version) is None:
        raise ValueError("formal_runtime_version_required")
    if output.exists():
        raise FileExistsError(str(output))
    output.mkdir(parents=True)
    component = build_component(root, output / "runtime", version=version, python=python or sys.executable)
    installer = build_installer(component="execution", version=version, payload_dir=output / "runtime",
        manifest=component["installer_manifest"], output_dir=output / "installer")
    update = build_update(output / "installer", output / "assets")
    assets = output / "assets"
    setup = assets / Path(installer["setup_path"]).name
    shutil.copyfile(installer["setup_path"], setup)
    portable = assets / f"AgentGUIRuntime-{version}.zip"
    with zipfile.ZipFile(portable, "x", zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for path in sorted((output / "runtime").rglob("*")):
            if path.is_file():
                archive.write(path, (Path("AgentGUIRuntime") / path.relative_to(output / "runtime")).as_posix())
    facts = [{"name": path.name, "bytes": path.stat().st_size,
              "sha256": sha256(path.read_bytes()).hexdigest()} for path in sorted(assets.iterdir())]
    (assets / "SHA256SUMS.txt").write_text(
        "".join(row["sha256"] + "  " + row["name"] + "\n" for row in facts), encoding="ascii")
    result = {"version": version, "release_tag": "instant-v" + version,
        "product_id": "AgentGUIRuntimeExecutionPreview", "assets": facts,
        "asset_directory": str(assets), "component": component,
        "installer": installer, "update": update,
        "input_executed": False, "published": False}
    (output / "release-build.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="New output directory; never overwritten")
    parser.add_argument("--python", type=Path, default=Path(sys.executable))
    args = parser.parse_args()
    print(json.dumps(build(ROOT, args.output, python=args.python), ensure_ascii=False))
