# Roadmap và gates
Mỗi phase chia step riêng 1–5 file code/test mục tiêu; test evidence và handover trước step tiếp.

## Canonical product roadmap — MVP-02R

This table governs the order of the next implementation steps. The phase and step tables below are historical references. Their acceptance evidence remains valid.

| Milestone | Scope | Status and mapping |
| --- | --- | --- |
| MVP-01 — Market Data and Analysis | Reuse validated market data, closed-candle analysis and the read-only monitor | Accepted scope from Phases 00–02, 03.01–03.07A and 03.08A/B/D/E. Dashboard stays read-only. |
| MVP-02 — Demo Execution Foundation | Bounded order construction, intent journal, status and fill reconciliation | `DEMO_EXECUTION_MVP` passed offline. MVP-02R reviewed the actual implementation. No live execution acceptance. |
| MVP-03A — Campaign and Capital Ledger | Campaign state, durable quote/base reservations, cost basis and read-only recovery | Next offline implementation. Extends legacy Phase 05 and the recovery part of Phases 08/12. |
| MVP-03B — Market Regime and Adaptive DCA | Available indicators, deterministic regime and candidate DCA intents | Pending. Legacy Phases 04/06. |
| MVP-03C — Partial TP and Hybrid SL | Exit intents from confirmed, unreserved campaign inventory | Pending. Legacy Phase 07 and the exit-policy part of 08. |
| MVP-04A — Integrated Trading Session | Connect monitor, strategy, ledger, risk checks and order manager | Pending. Legacy Phase 12 integration and prior MVP-02 session controls. Existing read-only UI is sufficient for the gate. |
| MVP-04B — Simulated Trading UAT | Deterministic BUY/DCA/TP/SL lifecycle, recovery and actual-fee simulation | Pending. Integration acceptance before any live execution gate. |
| MVP-05A — Demo Trading Preflight | Current filters, Demo account, commission, permissions and signed order-test | Pending separate approval. Legacy Phase 11 preflight. |
| MVP-05B — Bounded Demo BUY/SELL Round-trip | One separately approved bounded BUY/SELL and confirmed reconciliation | Pending. Prior round-trip execution proposal and legacy Phase 11 Demo execution. |
| MVP-05C — Automated Demo Trading Session | Explicitly approved bounded strategy session | Pending. Prior MVP-04 and Demo-only part of legacy Phase 15. |
| MVP-06 — Performance and Optimization | Historical bootstrap and extended warm-up, advanced backtest, Telegram, news, macro and AI | Deferred. Preserves completed 03.07B/C research and legacy Phases 09/10/13/14 evidence. |

Prior MVP-03 spans MVP-03A through MVP-03C. Prior MVP-02 manual order UI is an optional later interface on the integrated session, with its own approval. The staged product gate is MVP-03A → 03B → 03C → 04A → 04B → 05A → 05B → 05C. Earlier proposed live scopes are retained as historical proposals only.

## Historical phase references

| Phase | Nội dung | Gate |
|---|---|---|
|00|Context, rules, architecture, AGENTS|Review risk assumptions|
|01|Foundation config, CLI, logs, tests|Offline pass; local Windows smoke|
|02|Public API, BTCUSDT filters, candles; demo read-only auth, balance, fees|Verified contracts|
|03|Data validation, indicators H4/H1/M15/M5|Fixture parity|
|04|Regime/outlook, expiry, invalidation|Out-of-sample forecast validation|
|05|Campaign, ledger, allocation|Accounting invariants|
|06|Static DCA baseline, adaptive DCA|DCA tests|
|07|Partial TP, rounding, fee guard|TP tests|
|08|Hybrid stop, order state/reconcile|Risk safety offline|
|09|Backtest, benchmarks, walk-forward|Research metrics and independent review|
|10|Economic calendar/news risk|Timestamp and stale tests|
|11|Demo controlled execution|Explicit approval and order reconciliation|
|12|Scheduler, recovery, protection|Failure injection pass before unattended demo|
|13|Telegram, dashboard|UAT pass|
|14|AI review, strategy evaluation|Read-only evaluation|
|15|Demo UAT / live readiness|Separate approval; no live implementation in starter|

Phase 02 connectivity MVP was accepted offline in Step 02.09. The recorded Demo account and commission reads passed in 02.07B-R4 and 02.08B.2. Order execution and the default historical runtime remain locked. See [the acceptance and handover](PHASE_STATUS.md#step-0209--phase_02_connectivity_mvp_complete).

| Step | Scope |
| --- | --- |
| 02.06A | Authentication Contract & Offline Signer — OFFLINE_PASS |
| 02.06B–C | HMAC preflight and offline credential loader. Ed25519 migration remains separate |
| 02.07A–B | Offline private account client, credential remediation and bounded live read. R4 LIVE_DEMO_ACCOUNT_PASS |
| 02.08A–B | Offline commission model and client plus observed live retrieval and smoke. 02.08B.2 LIVE_DEMO_COMMISSION_PASS |
| 02.09 | PHASE_02_CONNECTIVITY_MVP_COMPLETE |

### Step 02.05D refinement

Separate offline integration, live evidence, history acquisition and cross-interval coordination so each step has its own acceptance gate. Historical pagination remains in scope after the single-snapshot data quality contract is verified.

| Step | Scope |
|---|---|
| 02.05D.1 | Market Data Service Integration with deterministic offline tests |
| 02.05D.2 | Controlled Live Data Quality Verification with separately authorized read-only requests |
| 02.05D.3A | Historical Pagination Engine with offline boundary and continuity checks |
| 02.05D.3B | Controlled Live Boundary and Pagination Verification |
| 02.05D.3C | Extended boundary and maximum page verification completed for both public environments |
| 02.05D.3D.1 | Evidence-based Runtime Contract Integration with offline tests |
| 02.05D.3D.2 | Controlled Live Historical Pagination Verification with invocation-scoped approval |
| 02.05E.1 | Multi-Timeframe Market Data Coordinator with offline integration tests |
| 02.05E.2 | Controlled Live Multi-Timeframe Verification with separate authorization |

The pagination engine and the live boundary verification have separate gates because exact exchange query-boundary behavior needs runtime evidence before enabling historical acquisition.

### Phase 03 indicator roadmap

Phase 03.01 has OFFLINE_PASS. The grouped 03.02–03.04 implementation has CORE_INDICATORS_OFFLINE_PASS with independent ATR, RSI and DMI/ADX gates. Step 03.05 has MARKET_STRUCTURE_OFFLINE_PASS. The next separately scoped step is 03.06 Price Zones & Relative Volume, using confirmed event availability and validated OHLCV with an explicit zone clustering and volume lookback contract.

| Step | Scope |
| --- | --- |
| 03.01 | Indicator Foundation & EMA |
| 03.02 | True Range & ATR — ATR_OFFLINE_PASS |
| 03.03 | RSI — RSI_OFFLINE_PASS |
| 03.04 | DMI & ADX — DMI_ADX_OFFLINE_PASS |
| 03.05 | Causal Market Structure — MARKET_STRUCTURE_OFFLINE_PASS |
| 03.06 | Price Zones & Relative Volume |
| 03.07 | Multi-Timeframe Analysis Integration |
| 03.08 | Independent Indicator Reference Validation |
| 03.09 | Phase 03 Acceptance |

Future acquisition planning must provide at least the largest initialization period plus the selected additional warm-up candles per interval at the same analysis cutoff. Current snapshot and historical authorization policies continue to apply.

### Step 03.07B history and warm-up handover

03.07B reached HISTORY_WARMUP_RESEARCH_OFFLINE_PASS. The 800-eligible-candle candidate supports EMA 200 initialization in synthetic research. Candidate count and convergence evidence remain separate from approved warm-up. The current live snapshots still supply 199 eligible candles per timeframe.

Proposed next offline scope is to assemble validated same-source historical and current closed candles, reject conflicting overlaps and gaps, preserve source and cutoff evidence, and verify a synthetic 800-candle handoff without changing acquisition limits or readiness gates. Historical Demo validation, if needed subsequently, is a separate authorization for four exact windows, at most 13 kline requests and one shared same-origin time observation. The historical runtime default remains LOCKED.
