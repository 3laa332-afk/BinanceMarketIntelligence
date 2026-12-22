# BinanceMarketIntelligence - Project Rules

## Project Architecture
- FastAPI backend: port `8000`
- Streamlit Arabic RTL dashboard: port `8501`
- FreeLLMAPI local AI router: port `3001`
- Binance Spot and USD-M Futures market intelligence
- AI content generation and editorial pipeline
- Chart Studio and Image Studio
- Binance Square publishing integration

## Safety and Trading Policy
- System is strictly read-only for Binance market intelligence
- Binance Square publishing allowed through existing pipeline
- NEVER implement real trading execution, order placement, or account-changing operations
- NEVER promise profits or guaranteed trading outcomes
- All market analysis must be evidence-based
- Distinguish confirmed signals from hypothetical scenarios
- Never invent market prices, indicators, news, or trading results
- Include invalidation conditions in actionable market analysis
- Protect credentials and private configuration

## Windows and Testing Rules
Always use project's virtual environment:
```
.\.venv\Scripts\python.exe
```
Standard testing commands:
```
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m pytest -q
ruff check
```
Rules:
- Run targeted tests before full suite
- Run full suite after meaningful changes
- Avoid multiline `python -c` scripts in Bash/PowerShell
- Prefer temporary test files or pytest directly
- Clean up temporary files after use
- Never stage `.env`
- Review Git changes before committing
- Exclude generated `data/` test artifacts from commits

## AI Resilience
Preserve existing provider fallback order:
`FreeLLMAPI -> Groq -> Gemini`
- Preserve HTTP 429 retry/backoff in `app/ai/client.py`
- Respect provider rate limits
- Handle provider timeouts and temporary failures safely
- Do not silently report successful AI generation when all providers fail
- Do not expose API keys or sensitive provider information
- Preserve existing fallback tests and integrations

## Architecture Preservation
- Inspect existing implementations before creating new modules
- Prefer extending existing services over duplicating functionality
- Avoid unnecessary refactoring and architecture changes
- Preserve existing Phase K and Phase L functionality
- Do not remove working integrations without explicit authorization