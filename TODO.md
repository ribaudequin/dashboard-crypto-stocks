# TODO — Crypto & Stocks Terminal Dashboard

## Milestones
- [ ] Project structure + dependencies (pyproject.toml, requirements.txt, pinned versions)
- [ ] Data layer: async HTTP client with timeout/retry/circuit breaker
- [ ] CoinGecko client: batched single call for all 4 cryptos
- [ ] Yahoo Finance client: via run_in_executor (non-blocking)
- [ ] Service layer: refresh orchestration, in-memory cache, per-asset error state, last-known-value fallback
- [ ] Data models for quotes
- [ ] Textual UI: main dashboard layout, neon theme, panels, tables, sparklines
- [ ] Refresh loop at 60s, skipping overlapping cycles
- [ ] Terminal resize handling (narrow terminals)
- [ ] Mock-based unit tests for API clients and service layer
- [ ] Packaging: console_scripts entry point, pip installable
- [ ] Manual testing on terminal

## 🔨 Next Steps
- [ ] Scaffold project: pyproject.toml, src/, tests/, install dependencies
- [ ] Implement data layer (api/, service.py)
- [ ] Implement Textual UI (widgets.py, screens.py, styles.css)

## Progress
- **Done**: PLANO.md and TODO.md drafted and revised after adversarial review
- **Tested**: none yet
- **Current focus**: awaiting user approval of the final plan before scaffolding code
