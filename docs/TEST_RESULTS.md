# Test results

**Run date:** 2026-12-04 (Asia/Riyadh)  
**Command:** `.venv\Scripts\python.exe -m pytest -q --basetemp='.test_run_full' --tb=short`  
**Result:** 459 passed, 1 warning in 36.00 seconds.

The first run using pytest's default temporary directory hit Windows `PermissionError` for the existing `%LOCALAPPDATA%\Temp\pytest-of-3laa` directory, and exposed two failures. Re-running with a project-local temporary base removed the environment errors. The two code failures were fixed: review queue scanning now defaults safely when optional operations state is absent, and `system_auto` approval is accepted by the publisher only when runtime mode is explicitly `AUTO` and automatic approval is enabled. The focused regressions passed (3/3), followed by the full suite (459/459).

One non-failing warning remains: Starlette's `TestClient` warns that its current `httpx` integration is deprecated.

Tests exercise local code paths and isolated fixtures. They do not establish live Binance/Square availability, current credentials, successful publication, or long-duration runtime stability. Record those separately as live smoke checks with exact timestamps and sanitized results.

