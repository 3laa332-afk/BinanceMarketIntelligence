# AGENTS.md - BinanceMarketIntelligence

## Agent Entry Point

Before making any changes, you MUST:
1. Read `CLAUDE.md` for project rules and architecture
2. Inspect `.claude/skills/` and use relevant skill for the task
3. Follow all safety, testing, and architecture-preservation rules

## Mandatory Rules

### Safety
- NEVER read, modify, stage, commit, or expose `.env` or API keys
- NEVER edit Python source files, tests, or config during documentation-only tasks
- NEVER claim features work without runtime evidence

### Testing
- Use `.\.venv\Scripts\python.exe -m pytest` for testing
- Run targeted tests first, then full suite after changes
- Run `ruff check` before committing

### Architecture
- Inspect existing implementations before creating new modules
- Extend existing services instead of duplicating
- Preserve Phase K and Phase L functionality
- Preserve AI provider fallback: `FreeLLMAPI -> Groq -> Gemini`
- Preserve HTTP 429 retry/backoff behavior

### Git
- Never stage `.env`
- Exclude generated `data/` test artifacts
- Stage only explicitly intended files
- Review diff before committing

## Skills Directory

Check `.claude/skills/` for task-specific guidance:
- `bmi-health-check/` - Runtime health diagnosis procedures
- `bmi-safe-testing/` - Safe testing workflow
- `bmi-binance-analyst/` - AI analyst and editorial system rules