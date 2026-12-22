# BMI Safe Testing Skill

Purpose: Establish a consistent and safe testing workflow.

## Testing Workflow

### 1. Inspect Git Status Before Changes
```powershell
git status
git diff --name-only
```

### 2. Identify Affected Module and Relevant Tests
- Map changes to specific modules in `app/`
- Find corresponding test files in `tests/`
- Look for integration tests that cover the affected area

### 3. Run Targeted Pytest Tests First
```powershell
.\.venv\Scripts\python.exe -m pytest tests/<relevant_test_file>.py -v
```

### 4. Review Failures
- Distinguish regressions from pre-existing failures
- Check if failures existed before changes by running tests on clean branch
- Document any pre-existing failures

### 5. Run Complete Test Suite
```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

### 6. Run Ruff Check
```powershell
ruff check
```

### 7. Review Final Git Diff and Status
```powershell
git status
git diff
git diff --staged
```

### 8. Verify No Unauthorized Files Changed
- Ensure `.env` is not staged or modified
- Ensure no generated `data/` test artifacts are staged
- Ensure no Python source files modified during documentation-only tasks

## Git Safety Rules

- NEVER read, stage, or commit `.env`
- Exclude generated `data/` test artifacts from commits
- Do not blindly use `git add .`
- Stage only explicitly intended source/documentation files
- NEVER commit without reviewing the staged diff
- Do not discard unrelated user changes
- Do not rewrite Git history

## Final Test Report Format

```
=== BMI Test Report ===
Timestamp: (Get-Date -Format "yyyy-MM-dd HH:mm:ss")

Targeted Tests:
- Module: <module_name>
- Test File: <test_file>
- Results: <PASSED|FAILED|SKIPPED> - Details

Full Test Suite:
- Total: <count>
- Passed: <count>
- Failed: <count>
- Skipped: <count>
- Pre-existing Failures: <list or "none">

Ruff Check:
- Status: <CLEAN|ISSUES>
- Issues: <count> - <details if any>

Changed Files:
- <file1>: <MODIFIED|CREATED|DELETED>
- <file2>: <MODIFIED|CREATED|DELETED>

Unexpected Modifications:
- <file>: <description> (should be "none" if all expected)

Git Status:
- Staged: <files>
- Unstaged: <files>
- Untracked: <files (excluding data/)>

Overall: <CLEAN|ISSUES_FOUND>
```