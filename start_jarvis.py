import asyncio
import sys
import os

# Ensure src is in python path
sys.path.append(os.path.abspath("src"))

from jarvis2.core.engine import JarvisEngine

async def main():
    print("--- STARTING JARVIS 2.0 ---")
    engine = JarvisEngine()
    
    try:
        await engine.initialize()
        print("Jarvis is online and listening. (Ctrl+C to shut down)")
        await engine.run_forever()
    except KeyboardInterrupt:
        print("\nInterrupt received. Shutting down...")
    finally:
        await engine.shutdown()
        print("Jarvis is offline.")

if __name__ == "__main__":
    asyncio.run(main())
