import os
# CRITICAL: Set before ALL library imports.
# Prevents fatal abort when PyQt6 + ctranslate2 (faster-whisper) each
# load their own copy of the OpenMP runtime DLL (libiomp5/libomp) on Windows.
os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")
os.environ.setdefault("OMP_NUM_THREADS", "1")
os.environ.setdefault("MKL_NUM_THREADS", "1")

import sys
import asyncio
import http.client

# Ensure src is in path for package imports
sys.path.append(os.path.abspath("src"))

# PRE-LOAD ctranslate2 BEFORE PyQt6 imports.
# PyQt6 overrides Python's signal handlers (SIGINT). If ctranslate2 loads
# AFTER PyQt6, PyQt6's signal handler kills ctranslate2's bytecode
# compilation thread, causing a fatal exit code 1.
# Pre-loading forces ctranslate2 to initialize its shared libs before PyQt.
try:
    import ctranslate2  # noqa — pre-load the C extension
except ImportError:
    pass  # ctranslate2 not installed, WhisperSTT will use fallback

def validate_environment():
    """Section 13 Step 1: Environment Validation."""
    print("--- JARVIS 2.0 BOOT SEQUENCE ---")
    
    # 1. Python Version
    if sys.version_info < (3, 10):
        print(f"ERROR: Python 3.10+ required. Current: {sys.version_info.major}.{sys.version_info.minor}")
        sys.exit(1)
    
    # 2. Ollama Reachable
    try:
        conn = http.client.HTTPConnection("127.0.0.1", 11434, timeout=3)
        conn.request("GET", "/api/tags")
        res = conn.getresponse()
        if res.status != 200:
            raise Exception(f"Status {res.status}")
    except Exception as e:
        print(f"ERROR: Ollama LLM not reachable at 127.0.0.1:11434. ({e})")
        sys.exit(1)

    # 3. Output Directory
    output_dir = os.path.join(os.path.expanduser("~"), "Downloads", "Jarvis 2.0")
    os.makedirs(output_dir, exist_ok=True)

    # 4. Microphone Check (Soft check)
    try:
        import pyaudio
        p = pyaudio.PyAudio()
        if p.get_device_count() == 0:
            print("WARNING: No microphone found. Voice features will be unavailable.")
        p.terminate()
    except Exception:
        print("WARNING: Could not verify microphone. Ensure PyAudio is installed correctly.")

    print("--- ENVIRONMENT VALIDATED ---\n")

async def start_engine(engine):
    """Bridge to start engine from a generic thread loop."""
    try:
        await engine.initialize()
        await engine.run_forever()
    except Exception as e:
        import traceback
        error_msg = traceback.format_exc()
        print(f"CRITICAL ENGINE FAILURE:\n{error_msg}")
        try:
            with open("boot_error.log", "w") as f:
                f.write(error_msg)
        except Exception:
            pass
        # DO NOT call sys.exit() here.
        # Calling sys.exit() from a background thread (not the main thread)
        # aborts the entire process with exit code 1, killing the PyQt6 UI.

def run_engine_thread(engine):
    """Thread target for Engine."""
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(start_engine(engine))

def main():
    try:
        validate_environment()
        
        # 1. Main Thread UI context (PyQt6 REQUIREMENT)
        from PyQt6.QtWidgets import QApplication
        from jarvis2.ui.glow_bar import GlowBar
        from jarvis2.ui.tray import JarvisTray
        from jarvis2.core.engine import JarvisEngine
        import threading

        app = QApplication(sys.argv)
        
        # Icon path
        icon_path = os.path.join(os.path.dirname(__file__), "src", "jarvis2", "ui", "jarvis_icon.png")
        
        # 2. Pre-initialize UI components in Main Thread (PyQt6 requires this)
        glow_bar = GlowBar(icon_path)
        tray = JarvisTray(icon_path, on_quit=lambda: app.quit())
        tray.run_detached()  # Runs in background thread

        # 3. Initialize Engine with UI components
        ui_components = {
            "glow_bar": glow_bar,
            "tray": tray
        }
        engine = JarvisEngine(ui_components=ui_components)

        # 4. Start Engine in background thread
        t = threading.Thread(target=run_engine_thread, args=(engine,), daemon=True)
        t.start()

        # 5. Block Main Thread with PyQt Event Loop
        glow_bar.show()  # Must be visible for app.exec() to hold the loop open
        exit_code = app.exec()
        print(f"DEBUG [Boot]: UI loop exited cleanly (code {exit_code}).", flush=True)
        sys.exit(exit_code)
    except Exception as e:
        import traceback
        print(f"CRITICAL BOOT ERROR: {e}", flush=True)
        traceback.print_exc()
        sys.exit(1)

if __name__ == "__main__":
    main()
