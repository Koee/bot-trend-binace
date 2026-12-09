# Decisions
- User confirmed: Binance Spot Demo, BTCUSDT first, 100 USDT, max 5 DCA, 2–5 TP, Hybrid SL, 24/7, H4/H1/M15/M5, Conservative V1, capital protection/net profit/entry optimization.
- Proposed, not separately approved: one campaign, 80 USDT exposure, 20 reserve, 10/10/15/20/25 allocation, loss limits 2/3/5 USDT, 48h timeout. Offline only.
- Engineering defaults: separate new repo, standard library foundation, TOML, pytest, no secrets read, no network/execution. Python 3.12 target; actual sandbox test runtime documented in status.
- Later: gold token, hybrid reinvestment, AI news, MCP/Plugin only on need; no direct AI order access.
- Step 02.09 accepted Phase 02 for BTCUSDT connectivity on the scoped public and Demo read paths. Acceptance uses prior bounded live evidence and the offline regression gate. Historical runtime defaults to LOCKED, execution is LOCKED and risk approval is PENDING.
- HMAC-SHA256 remains the implemented Demo compatibility method. Ed25519 remains a separately scoped migration consideration. Each later private live observation requires its own authorization and current credential-security confirmation.
- Observed live commission retrieval and calculation evidence is recorded separately from runtime schedule provenance. Keep RETRIEVAL_UNVERIFIED and COMMISSION_UNVERIFIED. Before strategy use, design and verify controlled provenance and freshness handling. Campaign capital, actual fills and effective fees remain open.
- Preserve Phase 03.01 OFFLINE_PASS. Additional EMA warm-up history and the permanent research-data source are pending decisions. Maintain separate Production and Demo provenance.

## Prior priority — DEMO_TRADING_EXECUTION_MVP

Prioritize a bounded BTCUSDT Demo BUY → FILL → POSITION → SELL → RECONCILIATION → P&L round trip before Dashboard order controls (MVP-02), deterministic strategy implementation (MVP-03), and a bounded automated Demo session (MVP-04). Defer further historical bootstrap and rolling-history wiring, EMA 200 strategy warm-up, additional indicators, Dashboard cosmetics, news, macro, AI and Telegram. Preserve accepted Phase 02, 03.07C and read-only Demo UAT work. EMA 200, historical bootstrap and supporting research are outside the initial execution UAT prerequisites.

The first implementation gate is offline. Subsequent signed order-test and actual Demo order stages each require separate explicit authorization and a separately approved temporary Demo risk scope. Proposed initial round trip is one campaign, one MARKET BUY capped at 10 USDT including fee allowance, and up to one MARKET SELL restricted to confirmed campaign-owned BTC. Preserve global Historical runtime LOCKED, Order execution LOCKED and Risk approval PENDING. No live permission is carried forward or implied by this decision. Request budgets and current blockers are recorded in PHASE_STATUS.md.

## Canonical execution handover — MVP-02R

Use the canonical product ordering in [ROADMAP.md](ROADMAP.md#canonical-product-roadmap--mvp-02r). The offline execution foundation is accepted for reuse. MVP-03A campaign and ledger work, strategy intents and simulated UAT precede the separately authorized Demo preflight and live round trip. The existing journal is the single authority for order identities and confirmed fills.

Preserve BTCUSDT Spot Demo, the 100 USDT campaign target, maximum DCA target of five, flexible 2–5 partial TP, Hybrid SL, Conservative V1, H4 planning, H1 outlook, M15 entry context, M5 timing and the eventual 24/7 operating target. Capital preservation and profit net of actual fees take priority. Futures, margin, short selling, Martingale, Production trading and reinvestment of campaign proceeds before complete reconciliation remain outside the contract.

The five-total-BUY proposal and 10/10/15/20/25 USDT allocation were superseded for offline research by the configuration below. The proposed 10 USDT first live verification cap remains a separate UAT scope and provides no campaign authority.

## MVP-03A configuration update — offline research

User-confirmed offline requirements are BTCUSDT on Binance Spot Demo, 100 USDT campaign capital, 80 USDT maximum exposure, 20 USDT reserve, one initial BUY plus up to five additional DCA entries, flexible 2–5 partial TP levels, full exit when needed and Hybrid SL. Block new DCA after the first confirmed partial TP fill. Preserve unresolved BUY commitments and exclude sale proceeds from the same campaign's BUY capacity. These requirements grant no live permissions and approve no live risk thresholds.

The configurable candidate fee-inclusive ceilings are 10/10/12/14/16/18 USDT. This is a proposed offline allocation, separate from confirmed research requirements and existing stored campaign policies.

- MVP-03B will specify initial entry eligibility, adaptive spacing and market invalidation for at most five additional DCA entries under the six-slot allocation, with no Martingale or unconditional averaging down.
- MVP-03C will specify fee-adjusted weighted cost basis, flexible 2–5 partial TP levels, valid SELL quantities and notional, Hybrid SL and risk-exit priority, with no new DCA after confirmed partial TP.
- MVP-04A will define a configurable session duration with a 60-minute initial automated Demo target, block new entries at expiry and preserve inventory and unresolved orders. Monitoring and execution authorizations remain separate. Post-session exits require an explicit policy and authorization. The 60-minute target does not extend any currently implemented execution or recovery grant.

## P0 standalone MARKET filter applicability

Automated residual admission and Demo order preflight use the same standalone MARKET filter projection. The existing list of filters specific to iceberg, trailing, algorithmic, order-list and amendment operations is excluded from that projection. Residual admission records the observed excluded names. Unknown filters and unsupported rules still in the projection block. The generic symbol parser retains the original rules and classification.

## P0-A automated candle freshness

Automated Demo strategy decisions reuse the validated closed-candle set up to its conservative next-publication deadline. Use exchange-clock bounds and the existing publication grace to separate expiry from refresh scheduling. Keep the existing acquisition, price, preflight and request ceilings. Apply the same strategy freshness contract at evaluation and submission. Protective exits retain their independent fresh-price path. Economic entry thresholds and residual capital release remain proposals requiring explicit approval.

## P0-FEE-B executable exit gate

Use the existing R1 MARKET preflight to establish executable SELL feasibility for automated BUY and DCA before binding the BUY. Derive quantities and costs from the candidate allocation, undiscounted account commission, verified depth and applicable filters. Preserve campaign ownership and conservative fee allowances. Record profit and cash recovery diagnostics separately from operational feasibility. Economic return thresholds, funding exceptions for a two-cycle UAT and any proceeds release remain approval-gated proposals.

## P0-UAT offline authorization and funding isolation

FUNCTIONAL_UAT is a separate fixed-fund mode with two sequential 10 USDT fee-inclusive slots, a protected 20 USDT reserve and 60 USDT unallocated. The first BUY requires an independent 100 USDT proof. Slot B uses the remaining independent fund after actual A spending and excludes A proceeds. Require final exchange reconciliation and fresh evidence of below-lot residual before coexistence. Preserve ownership and cost basis without transfers or proceeds reuse. A consumed or interrupted grant cannot automatically resume. This implementation supplies no actual receipt or authority to trade.
