"""Legacy entry point: use the safe local demonstration instead of bypassing the queue."""
import asyncio
from scripts.demo_simulated import run

if __name__ == "__main__":
    asyncio.run(run())
