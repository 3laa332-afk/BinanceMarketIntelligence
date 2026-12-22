#!/usr/bin/env python3
"""
Memory profiling script for --collect-only mode.
Measures memory at import time and after runtime.start() completes.
"""
import asyncio
import gc
import sys
import tracemalloc
from pathlib import Path

# Add project root to path
project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))


def get_memory_mb():
    """Get current memory usage in MB using tracemalloc."""
    current, peak = tracemalloc.get_traced_memory()
    return current / (1024 * 1024), peak / (1024 * 1024)


async def main():
    print("=" * 60)
    print("Memory Profile: --collect-only mode")
    print("=" * 60)

    # Start tracemalloc
    tracemalloc.start()

    # 1. Measure import memory
    print("\n[1] Importing app modules...")
    gc.collect()
    import_mem, import_peak = get_memory_mb()
    print(f"    Import current: {import_mem:.2f} MB, Peak: {import_peak:.2f} MB")

    # Import runtime and settings
    from app.config import get_settings
    from app.runtime import MarketRuntime

    gc.collect()
    after_import_mem, after_import_peak = get_memory_mb()
    print(f"    After imports:  {after_import_mem:.2f} MB, Peak: {after_import_peak:.2f} MB")

    # 2. Create runtime instance
    print("\n[2] Creating MarketRuntime instance...")
    settings = get_settings()
    runtime = MarketRuntime(settings)

    gc.collect()
    after_runtime_mem, after_runtime_peak = get_memory_mb()
    print(f"    Runtime created: {after_runtime_mem:.2f} MB, Peak: {after_runtime_peak:.2f} MB")
    print(f"    Delta from import: {after_runtime_mem - after_import_mem:.2f} MB")

    # 3. Start runtime (this spawns all the async tasks)
    print("\n[3] Starting runtime (spawning ~25 async tasks)...")
    await runtime.start()

    # Give tasks a moment to fully initialize
    await asyncio.sleep(2)

    gc.collect()
    after_start_mem, after_start_peak = get_memory_mb()
    print(f"    After start():   {after_start_mem:.2f} MB, Peak: {after_start_peak:.2f} MB")
    print(f"    Delta from runtime creation: {after_start_mem - after_runtime_mem:.2f} MB")
    print(f"    Delta from import: {after_start_mem - after_import_mem:.2f} MB")

    # 4. Wait a bit longer for any lazy initialization
    print("\n[4] Waiting for lazy initialization (5 seconds)...")
    await asyncio.sleep(5)

    gc.collect()
    after_wait_mem, after_wait_peak = get_memory_mb()
    print(f"    After wait:      {after_wait_mem:.2f} MB, Peak: {after_wait_peak:.2f} MB")
    print(f"    Delta from start: {after_wait_mem - after_start_mem:.2f} MB")

    # 5. Check task count
    print("\n[5] Active tasks:")
    tasks = asyncio.all_tasks()
    print(f"    Total tasks: {len(tasks)}")
    for task in tasks:
        if not task.done():
            name = task.get_name()
            print(f"      - {name}")

    # 6. Clean shutdown
    print("\n[6] Stopping runtime...")
    await runtime.stop()

    gc.collect()
    after_stop_mem, after_stop_peak = get_memory_mb()
    print(f"    After stop():    {after_stop_mem:.2f} MB, Peak: {after_stop_peak:.2f} MB")

    # Summary
    print("\n" + "=" * 60)
    print("MEMORY PROFILE SUMMARY")
    print("=" * 60)
    print(f"  Import baseline:        {after_import_mem:>8.2f} MB")
    print(f"  Runtime instance:       {after_runtime_mem:>8.2f} MB  (+{after_runtime_mem - after_import_mem:.2f} MB)")
    print(f"  After runtime.start():  {after_start_mem:>8.2f} MB  (+{after_start_mem - after_runtime_mem:.2f} MB)")
    print(f"  After 5s stabilization: {after_wait_mem:>8.2f} MB  (+{after_wait_mem - after_start_mem:.2f} MB)")
    print(f"  Peak memory observed:   {after_wait_peak:>8.2f} MB")
    print(f"  Total delta (import->stable): {after_wait_mem - after_import_mem:.2f} MB")
    print("=" * 60)


if __name__ == "__main__":
    asyncio.run(main())