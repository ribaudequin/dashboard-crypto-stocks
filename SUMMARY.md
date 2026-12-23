# SUMMARY — Current State (1 paragraph)

> Always read at session start. Keep this to about a dozen lines — if it grows, summarize. The other files (MEMORY.md, PLANO.md, TODO.md, /MEMORY/HISTORY.md) are only read when this summary signals more context is needed.

**Project:** Crypto & Stocks Terminal Dashboard (Python + Textual)
**Current version:** 0.1.0 (planning)
**State:** Plan finalised after adversarial review. Key changes vs first draft: non-blocking data layer (httpx async + run_in_executor for yfinance), batched CoinGecko call, retry/backoff + circuit breaker + last-known-value cache, SemVer versioning, mock-based tests, pyproject.toml packaging. No code written yet.
**Focus this phase:** Awaiting user approval of the final plan before scaffolding src/ and installing dependencies.
**Read more if:** technical decision needed → PLANO.md; task list → TODO.md; full context → MEMORY.md.

_Last updated: 2026-12-23_
