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

import subprocess
import webbrowser

async def main():
    try:
        validate_environment()
        
        print("Starting Next.js UI Server...")
        ultron_dir = os.path.join(os.path.dirname(__file__), "ultron", "ultron-by-sagar-builds")
        
        # We start the UI server via shell
        ui_process = subprocess.Popen(
            ["npm", "run", "dev"], 
            cwd=ultron_dir, 
            shell=True
        )
        
        from jarvis2.core.engine import JarvisEngine
        engine = JarvisEngine()
        
        def open_browser():
            import time
            time.sleep(4)
            webbrowser.open("http://localhost:3000")
        
        import threading
        threading.Thread(target=open_browser, daemon=True).start()
        
        try:
            await engine.initialize()
            await engine.run_forever()
        except asyncio.CancelledError:
            print("Shutting down...")
        finally:
            ui_process.terminate()
            
    except Exception as e:
        import traceback
        print(f"CRITICAL BOOT ERROR: {e}", flush=True)
        traceback.print_exc()
        sys.exit(1)

if __name__ == "__main__":
    asyncio.run(main())
