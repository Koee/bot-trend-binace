# Architecture
Modular monolith Python 3.12+. SQLite is implemented for the offline execution journal. The existing Dashboard uses the standard-library loopback HTTP server and local HTML/JS. Module chỉ tạo khi cần.
- core: config, Decimal models, interfaces.
- providers: public market / demo account adapters; tách URL và provenance.
- market: candles, validation, indicators, regimes, outlook.
- strategy: campaign, DCA, partial TP, decisions.
- risk: budget, exposure, fee guard, hybrid stop.
- execution: order intent, approval, idempotency, reconcile, demo adapter.
- storage: ledger, orders, fills, decisions, candles; transactions và unique keys.
- scheduler: event loop, UTC closed candles, reconnect/recovery.
- backtesting/evaluation: replay, benchmarks, metrics.
- intelligence: economic calendar và AI read-only.
- notifications/dashboard: chỉ đọc trạng thái và báo cáo.
Flow: providers → validation → market → strategy → risk → execution → fills → storage → reporting. Strategy không gọi trực tiếp exchange. Khi lỗi hoặc stale data khóa mua, giữ quản lý risk exit nếu khả thi; không khẳng định thoát nếu chưa có fill. Campaign states: IDLE, PLANNING, ACCUMULATING, HOLDING, EXITING, RECONCILING, COMPLETED, PAUSED/ERROR. Chỉ complete khi orders terminal và inventory được đối chiếu, kể cả dust.

## Trading Core integration contract

Market data → technical analysis → market regime → campaign strategy → DCA / TP / SL order intent → risk gate → order manager → Demo execution adapter → confirmed fills → reconciliation → capital ledger → updated campaign state.

Both BUY and SELL follow the same path. Strategy consumes validated data and produces intents; the execution adapter alone handles signing and exchange transport after risk checks on every submission. The ledger applies confirmed fills once and owns campaign capital and inventory projections. Persisted intents reserve capacity without changing settled inventory. An unknown or unreconciled outcome blocks conflicting submissions; stopping a process leaves unresolved orders, reservations and inventory available for recovery.

The implemented execution seam is `DemoExecutionSession` plus SQLite `ExecutionJournal`, with order, fill and accounting models in `market/demo_orders.py`. Both transport and server time are injected, and the current acceptance is offline. The public Market Monitor is separate. The campaign state list above remains a target model; the existing round-trip report is a derived summary. MVP-03A will extend that journal and accounting path with durable reservations and campaign transitions, using the same order and fill records. It must not establish a second mutable capital authority.
