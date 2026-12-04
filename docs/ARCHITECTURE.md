# Architecture
Modular monolith Python 3.12+, SQLite (sau foundation), FastAPI + HTML/JS (sau runtime). Module chỉ tạo khi cần.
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
