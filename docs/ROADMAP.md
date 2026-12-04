# Roadmap và gates
Mỗi phase chia step riêng 1–5 file code/test mục tiêu; test evidence và handover trước step tiếp.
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

Phase 02 next: 02.01 review docs and endpoints, 02.02 public client + mocked tests, 02.03 explicit public smoke, 02.04 exchange filters, 02.05 candles, 02.06 demo credentials setup, 02.07 read-only account, 02.08 fees, 02.09 integration review. No order placement.
