"""Jarvis 2.0 boot script with local dependency checks."""

import os

os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")
os.environ.setdefault("OMP_NUM_THREADS", "1")
os.environ.setdefault("MKL_NUM_THREADS", "1")

import asyncio
import subprocess
import sys
import threading
import webbrowser

sys.path.insert(0, os.path.abspath("src"))

try:
    import ctranslate2  # noqa: F401
except ImportError:
    pass


def validate_environment():
    """Validate local packages, models, browser binaries, and Ollama (no hosted AI)."""
    print("--- JARVIS 2.0 BOOT SEQUENCE ---")

    if sys.version_info < (3, 10):
        print(f"ERROR: Python 3.10+ required. Current: {sys.version_info.major}.{sys.version_info.minor}")
        sys.exit(1)

    from jarvis2.config import get_default_output_dir, load_config
    from jarvis2.core.startup_check import check_local_dependencies

    cfg = load_config()
    output_dir = get_default_output_dir(cfg)
    output_dir.mkdir(parents=True, exist_ok=True)

    report = check_local_dependencies(cfg, check_ollama=True)
    print(report.format_summary())

    if not report.ollama_reachable:
        print("ERROR: Start local Ollama before launching Jarvis.")
        sys.exit(1)

    if report.missing_packages or report.missing_binaries:
        print("WARNING: Some required local dependencies are missing (see above).")

    print("--- ENVIRONMENT CHECK COMPLETE ---\n")


async def main():
    ui_process = None
    try:
        validate_environment()

        print("Starting Next.js UI Server...")
        ultron_dir = os.path.join(os.path.dirname(__file__), "ultron", "ultron-by-sagar-builds")
        if os.path.isdir(ultron_dir):
            build_id = os.path.join(ultron_dir, ".next", "BUILD_ID")
            ui_cmd = ["npm", "run", "start"] if os.path.exists(build_id) else ["npm", "run", "dev"]
            ui_process = subprocess.Popen(ui_cmd, cwd=ultron_dir, shell=True)

            def open_browser():
                import time
                time.sleep(3)
                webbrowser.open("http://localhost:3000")

            threading.Thread(target=open_browser, daemon=True).start()

        from jarvis2.core.engine import JarvisEngine
        engine = JarvisEngine()

        try:
            await engine.initialize()
            await engine.run_forever()
        except asyncio.CancelledError:
            print("Shutting down...")
        finally:
            await engine.shutdown()
            if ui_process is not None:
                try:
                    import psutil
                    parent = psutil.Process(ui_process.pid)
                    for child in parent.children(recursive=True):
                        child.terminate()
                    parent.terminate()
                except Exception:
                    ui_process.terminate()

    except Exception as e:
        import traceback
        print(f"CRITICAL BOOT ERROR: {e}", flush=True)
        traceback.print_exc()
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())
