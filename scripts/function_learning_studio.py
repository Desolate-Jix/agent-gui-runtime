"""Run the experimental function-learning UI without activating desktop input."""
from pathlib import Path
import argparse
import socket
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, default=ROOT / "runtime-output" / "function-studio")
    parser.add_argument("--port", type=int, default=0)
    args = parser.parse_args(argv)
    import uvicorn
    from app.function_memory.studio import FunctionStudio
    from app.function_memory.studio_http import create_studio_app
    listener = socket.socket()
    listener.bind(("127.0.0.1", args.port))
    studio = FunctionStudio(ROOT, args.data_root)
    origin = "http://127.0.0.1:" + str(listener.getsockname()[1])
    print("功能学习界面：" + origin, flush=True)
    print("编辑不操作桌面；连接时由用户明确选择本轮操作权限。", flush=True)
    app = create_studio_app(studio, origin=origin)
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
    try:
        server.run(sockets=[listener])
    finally:
        studio.close()
        listener.close()


if __name__ == "__main__":
    main()
