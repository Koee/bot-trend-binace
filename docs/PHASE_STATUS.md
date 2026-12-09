# Phase status — 2026-12-04

## Phase 00 — DESIGN_DRAFT_COMPLETE

Reviewed project context, architecture, trading rules, data contracts, and governance against the Phase 01 foundation. Risk assumptions are for offline use and still require separate approval.

## Phase 01 — LOCAL_ACCEPTANCE_PASS

Step 01 acceptance on Windows 10 (build 19045), using the existing .venv with Python 3.12.10 and pytest 9.2.0. Previous Linux offline run recorded 10 passing tests and a successful CLI check.

- CLI check-config exited 0 and reported BTCUSDT Demo, execution LOCKED, and risk approval PENDING.
- Full unit suite exited 0 with 10 passed in 0.10s. Earlier sandbox runs hit Windows access errors in the pytest temporary fixture; the successful offline rerun used an isolated base directory under Windows Temp with permission to access it.
- Git branch master had a clean working tree at intake and origin was configured. No network requests, credentials read, or orders during this acceptance.

Next step 02.01, when started separately, is to review official public and Demo API documentation and define verified contracts and allowed files. Execution stays locked. Phase 02 was not started during acceptance.

## Phase 02 — Step 02.01 — DOCUMENTATION_REVIEW_PASS

Reviewed official Binance Spot, Public Market Data, Demo and Testnet documentation on 2026-12-04 (Asia/Saigon). The source register, endpoint inventory and verification plan are in [DATA_CONTRACTS.md](DATA_CONTRACTS.md). Public and Demo contracts are DOCUMENTED at the reference level. Actual deployment behavior, BTCUSDT filters and Demo account details remain UNVERIFIED. No Binance market-data or trading requests, credentials accessed, or orders.

- Windows Python 3.12.10 CLI check-config exited 0 and reported execution LOCKED and risk approval PENDING.
- Full offline pytest with isolated Windows Temp and plugin autoload disabled exited 0 with 10 passed in 0.10s.
- Next eligible step is 02.02, an anonymous Public client with mocked tests, when started separately. Step 02.02 has not started.

## Phase 02 — Step 02.02 — OFFLINE_PASS

Implemented the anonymous Public REST client for GET ping and time on the two allowlisted HTTPS origins. The default is PRODUCTION_PUBLIC with a 5-second socket timeout and a 64 KiB response limit. Environment is exposed on the client. The transport verifies TLS and performs one request per operation. Redirects, retries and environment fallback are disabled.

- Windows Python 3.12.10 CLI check-config exited 0. Execution LOCKED and risk approval PENDING.
- Targeted offline tests exited 0 with 49 passed in 0.42s. Tests blocked DNS and socket connection attempts and substituted the HTTP transport or HTTPS connection.
- Full offline regression exited 0 with 59 passed in 0.32s, using isolated Windows Temp and disabled pytest plugin autoload.
- Binance runtime contracts remain UNVERIFIED. No requests to Binance or credentials accessed. Step 02.03 is a separately authorized read-only Public smoke of ping and time and was not started.

## Phase 02 — Step 02.03 — READY_FOR_LIVE_SMOKE

Added an explicit single-environment smoke runner for anonymous GET ping and time, using the existing TLS-verified transport. Without --live, both operations are skipped. The runner records safe JSON evidence, monotonic RTT and diagnostic wall-clock midpoint offset. Timestamp plausibility uses a 2020-inclusive to 2100-exclusive UTC range and flags wall-clock movement differing by more than 100 ms from monotonic elapsed time or moving backward. These are project diagnostics.

- Windows Python 3.12.10 CLI check-config exited 0. Execution LOCKED and risk approval PENDING.
- Targeted offline tests exited 0 with 31 passed in 0.20s. Full regression with isolated Windows Temp and plugin autoload disabled exited 0 with 90 passed in 0.56s.
- Actual live requests: 0. Production Public and Demo Public ping and time were skipped pending explicit live execution confirmation and required network approval. See [DATA_CONTRACTS.md](DATA_CONTRACTS.md).
- Step 02.04 has not started. Proposed scope after the smoke gate is BTCUSDT exchangeInfo and filter handling, with mocked tests first.

## Phase 02 — Step 02.03B — LIVE_SMOKE_PASS

On 2026-12-04, Windows CLI check-config exited 0 and confirmed execution LOCKED and risk approval PENDING. Full offline regression with isolated Windows Temp and plugin autoload disabled exited 0 with 90 passed in 0.52s.

After explicit user authorization and environment network approval, Production Public and Demo Public each completed one anonymous ping and one time GET. Both runners exited 0, with 4 of 4 requests completed and no skipped checks or errors. Both time samples were plausible Unix milliseconds, with estimated offsets of +230.169 ms and +246.780 ms respectively. See [DATA_CONTRACTS.md](DATA_CONTRACTS.md) for per-endpoint evidence and verification scope.

No credentials, signed requests, account operations or trading. Step 02.04 has not started.

## Phase 02 — Step 02.04A — OFFLINE_PASS

Implemented anonymous GET /api/v3/exchangeInfo?symbol=BTCUSDT on both allowlisted public environments. The parser preserves environment provenance, symbol permissions, typed Decimal filters, rate limits and unsupported rule payloads. Symbol status, baseline filter presence and order validation readiness are distinct. The 64 KiB response cap is retained and exercised with mocked oversized data.

Binance documents zero disabling the corresponding PRICE_FILTER rule and avgPriceMins=0 selecting the last price when the reference price is unavailable. A returned MARKET_LOT_SIZE zero step is preserved and marked for runtime clarification. Public exchangeInfo does not promise assetFilters, so that section is captured only if present and provides no account-level evidence. DATA_CONTRACTS.md is unchanged in this step.

- Windows Python 3.12.10 CLI check-config exited 0. Execution LOCKED and risk approval PENDING.
- Targeted public client tests: 67 passed in 0.68s. Targeted symbol/filter tests: 51 passed in 0.35s. Both exited 0.
- Full offline regression with isolated Windows Temp and plugin autoload disabled: 159 passed in 0.68s, exit 0.
- Exchange fixtures are synthetic. No Binance API requests or credentials accessed. Runtime BTCUSDT metadata and filter values remain UNVERIFIED.
- Step 02.04B, when separately authorized, can capture one anonymous single-symbol exchangeInfo response per approved environment and record provenance, actual filters, unsupported rules and response size. It has not started.

## Phase 02 — Step 02.04B — READY_FOR_LIVE_VERIFICATION

Windows CLI check-config exited 0 with execution LOCKED and risk approval PENDING. Public client tests: 67 passed in 0.59s. Symbol parser tests: 51 passed in 0.27s. Full offline regression: 159 passed in 0.65s, with isolated Windows Temp and plugin autoload disabled. All pytest commands exited 0. The mocked transport verified the exact anonymous BTCUSDT GET on the two allowlisted origins.

Live authorization for this step is pending. Actual Binance requests: 0 of 2. Production Public and Demo Public exchangeInfo were both skipped at the approval gate. Runtime symbol and filter observations remain UNVERIFIED. Notional-only DCA and take-profit assessments have insufficient data. No credential access or source changes. Step 02.05A has not started.

## Phase 02 — Step 02.04B — LIVE_SYMBOL_PASS

Following explicit live approval and network permission, the existing client issued 2 of 2 permitted anonymous single-symbol exchangeInfo GETs, Production Public first and Demo Public second. Both exited 0 and returned valid BTCUSDT metadata. All 11 observed symbol filters matched across the two snapshots. See [DATA_CONTRACTS.md](DATA_CONTRACTS.md) for timings, exact values and verification scope. Actual order validation remains UNVERIFIED.

The existing offline gate passed with check-config exit 0, 67 public client tests, 51 parser tests and 159 regression tests, all exit 0. The observed Demo 5 USDT minimum gives a preliminary notional pass for all five proposed DCA levels. Two through five exits require aggregate theoretical minimums of 10, 15, 20 and 25 USDT.

No credentials, source or configuration changes. Execution LOCKED and risk approval PENDING. Step 02.05A has not started.

## Phase 02 — Step 02.05A — OFFLINE_PASS

Added a single-page anonymous BTCUSDT GET /api/v3/klines client and immutable Decimal candle parser for 4h, 1h, 15m and 5m. Project defaults are H4 and 200 rows. Requests use UTC and optional Unix millisecond bounds. Candles preserve environment, symbol and interval. The parser rejects malformed rows, duplicate timestamps and out-of-order data. It preserves gaps and assigns no closed-candle status.

The bounded kline cap is 256 KiB. Compact synthetic pages measured 36,201 bytes for 200 rows and 181,001 bytes for 1000 rows. Offline tests exercised one byte below, at and one byte above the cap. Other endpoint caps remain 64 KiB. Runtime response sizes are UNVERIFIED.

Binance documents UTC defaults, millisecond response timestamps and an inclusive close-time example. Requiring close time to equal open time plus duration minus 1 ms for all four intervals is a project validation assumption pending live verification. The parser uses 2017-inclusive to 2100-exclusive UTC as a plausibility range, without checking candle freshness. No substantive conflict was found with DATA_CONTRACTS.md. The API default limit of 500 differs from the explicit project limit of 200. Sources: [kline schema](https://github.com/binance/binance-spot-api-docs/blob/master/rest-api.md#klinecandlestick-data), [general REST](https://developers.binance.com/en/docs/products/spot/rest-api), [Demo Mode](https://github.com/binance/binance-spot-api-docs/blob/master/demo-mode/general-info.md).

- Windows Python 3.12.10 check-config exited 0, execution LOCKED and risk approval PENDING.
- Targeted client suite 112 passed in 0.84s. Targeted kline parser suite 44 passed in 0.24s. Full regression 248 passed in 1.02s. All exited 0. Tests used mocked transport, disabled plugin autoload and isolated Windows Temp for the regression run.
- No Binance API requests or credentials accessed. Runtime OHLCV remains UNVERIFIED. Step 02.05B is separately authorized runtime verification and has not started.

## Phase 02 — Step 02.05B — LIVE_OHLCV_PASS

Pre-live Windows Python 3.12.10 check-config exited 0 with execution LOCKED and risk approval PENDING. Targeted client tests: 112 passed in 2.59s. Targeted kline tests: 44 passed in 0.70s. Full offline regression: 248 passed in 1.36s. All exited 0. Pytest plugin autoload was disabled and Windows Temp was isolated for regression.

After authorization and network approval, 10 of 10 anonymous GET requests completed, Production Public before Demo Public. Both environments returned 200 valid candles for each of 4h, 1h, 15m and 5m. Both runs exited 0. UTC boundaries and inclusive close-time formula matched all 1,600 rows. No duplicates, out-of-order rows, invalid OHLC/volume relationships or observed gaps. The last row per interval remained uncertain for closure and was excluded from comparison. Historical prices and volumes differed across the two sources. See [DATA_CONTRACTS.md](DATA_CONTRACTS.md) for exact observations and verification limits.

No source or configuration changes, credentials, signed requests or trading. Step 02.05C remains separate and has not started.

## Phase 02 — Step 02.05C — OFFLINE_PASS

Implemented a pure candle-quality evaluator with explicit same-environment reference and snapshot acquisition times, conservative temporal eligibility, interval-relative freshness, gap and integrity checks, configurable sufficiency and fail-closed selection. Project policy is detailed in [DATA_CONTRACTS.md](DATA_CONTRACTS.md).

- Windows Python 3.12.10 check-config exited 0, execution LOCKED and risk approval PENDING.
- Targeted candle-quality tests: 63 passed in 0.23s, exit 0. Full offline regression: 311 passed in 1.03s, exit 0. Pytest plugin autoload and cache provider were disabled; full regression used isolated Windows Temp.
- Tests blocked DNS and socket connections. The evaluator uses no network, credentials, filesystem or clock reads. Provider source and existing empirical evidence were preserved. Runtime freshness and independent candle finalization remain UNVERIFIED.
- Step 02.05D has not started. Proposed scope is to bind caller-collected monotonic request metadata to candle snapshots and consume quality results using offline integration tests.

## Phase 02 — Step 02.05D.1 — OFFLINE_PASS

Integrated the public client and existing Candle Quality Engine in a single-environment market data service. It records measured request and snapshot times, validates the reference before fetching klines, uses at most two API operation attempts and exposes analysis candles only for DATA_READY. Invalid input, API failure, invalid reference and quality failure have distinct service statuses.

- Windows Python 3.12.10 check-config exited 0 with execution LOCKED and risk approval PENDING.
- Targeted service tests: 64 passed in 0.34s. Existing candle quality tests: 63 passed in 0.29s. Full regression: 375 passed in 1.32s. All exited 0. Pytest plugin autoload and cache were disabled and regression used isolated Windows Temp.
- No network or credentials accessed. Provider and quality engine source remained unchanged. Live freshness and independent finalization remain UNVERIFIED.
- Roadmap now separates 02.05D.2 live verification, 02.05D.3 historical pagination and 02.05E multi-timeframe integration. None started.

## Phase 02 — Step 02.05D.2 — LIVE_DATA_QUALITY_PASS

Pre-live Windows Python 3.12.10 check-config exited 0 and confirmed execution LOCKED and risk approval PENDING. Targeted Market Data Service tests: 64 passed in 0.91s. Targeted Candle Quality tests: 63 passed in 0.69s. Full offline regression: 375 passed in 1.84s. All exited 0 with pytest plugin autoload disabled and isolated Windows Temp for regression.

After explicit authorization and network approval, Production Public and Demo Public each completed four service invocations in H4, H1, M15, M5 order. All eight returned DATA_READY, using 16 of 16 permitted anonymous GET requests, all confirmed. Each snapshot returned 200 rows, selected 199 and excluded one forming or timing-uncertain row. No gaps, duplicates, ordering or freshness issues were observed. Both environment commands exited 0. See [DATA_CONTRACTS.md](DATA_CONTRACTS.md) for full timing and readiness evidence.

No credentials, signed requests, trading, source/test/config changes or execution enablement. Independent exchange finalization and long-term freshness remain UNVERIFIED. Step 02.05D.3 has not started.

## Phase 02 — Step 02.05D.3A — OFFLINE_PASS

Added a bounded BTCUSDT Historical Pagination Engine for aligned half-open windows, caller-provided cutoff provenance and exact page continuity. Historical network acquisition remains locked. Synthetic-only tests use the candidate start/end mapping; exact Binance boundaries, 1000-row response behavior and historical pagination remain UNVERIFIED. Roadmap splits offline implementation from 02.05D.3B controlled live boundary verification.

- Windows Python 3.12.10 check-config exited 0, execution LOCKED and risk approval PENDING.
- Targeted pagination tests: 88 passed in 0.92s. Existing candle quality: 63 passed in 0.46s. Existing market data service: 64 passed in 0.88s. Full regression: 463 passed in 1.83s. All exited 0. Pytest plugin autoload and cache were disabled; regression used isolated Windows Temp.
- No exchange calls, credentials, source changes to existing providers or market modules, or persisted historical data. Step 02.05D.3B has not started.

## Phase 02 — Step 02.05D.3B — LIVE_BOUNDARY_PASS

Windows Python 3.12.10 check-config exited 0 with execution LOCKED and risk approval PENDING. Targeted historical tests: 88 passed in 1.48s. Full offline regression: 463 passed in 1.64s. Both exited 0. The pre-live gate verified the UTC base timestamp, exact request shapes and runtime paginator lock.

After authorization and network approval, Production Public and Demo Public each matched all four approved BTCUSDT 5m boundary probes for 2026-12-03 12:00 UTC. Eight of eight anonymous GET responses were observed, all HTTP 200. Both commands exited 0. T1/T2 formed continuous C1–C4 in each environment, and repeated candles within the same environment had no conflicting OHLCV values or trade counts. See [DATA_CONTRACTS.md](DATA_CONTRACTS.md) for exact request and candle evidence.

Historical runtime activation remains LOCKED. No source/test/config/roadmap changes, credential access, or trading. Maximum-page behavior is unverified. Step 02.05E has not started.

## Phase 02 — Step 02.05D.3C — LIVE_EXTENDED_CONTRACT_PASS

Pre-live Windows Python 3.12.10 check-config exited 0 with execution LOCKED and risk approval PENDING. Historical pagination tests: 88 passed in 1.14s. Public client: 112 passed in 1.41s. Full offline regression: 463 passed in 1.69s. All exited 0. The offline matrix check accepted all 13 query shapes per environment and confirmed the unchanged 256 KiB cap. The paginator gate remained locked.

All 26 authorized anonymous kline GETs completed, Production first. Each of the 24 H4/H1/M15 probes matched expectations, including exact adjacent continuity and zero within-environment repeated-candle conflicts. Each M5 maximum-page query returned 1000 continuous valid candles, with observed body sizes of 173433 bytes (Production) and 172625 bytes (Demo), both below the existing cap. Both invocations exited 0. See [DATA_CONTRACTS.md](DATA_CONTRACTS.md) for exact evidence and remaining scope.

Historical runtime activation remains LOCKED. No source/test/config/roadmap changes, credential access or trading. Step 02.05D.3D and Step 02.05E have not started.

## Phase 02 — Step 02.05D.3D.1 — OFFLINE_PASS

Added an immutable eight-entry evidence registry and explicit per-invocation authorization. Default historical runtime remains LOCKED. Registry and authorization scope are checked before using the existing paginator, with effective caps enforced during page acquisition. The synthetic path and provider limits are unchanged. See [DATA_CONTRACTS.md](DATA_CONTRACTS.md) for evidence scope and operating limits.

- Windows Python 3.12.10 check-config exited 0, execution LOCKED and risk approval PENDING.
- Historical paginator: 126 passed in 1.35s. Public client: 112 passed in 1.00s. Candle quality: 63 passed in 0.33s. Market data service: 64 passed in 0.75s. Full regression: 501 passed in 2.00s. All exited 0 with pytest plugin autoload and cache disabled and isolated Windows Temp for regression.
- Offline simulations use the actual paginator, client and parser with injected transport. No Binance API requests, credentials, configuration changes or runtime session activation. End-to-end historical runtime remains UNVERIFIED.
- Step 02.05D.3D.2 is separately authorized controlled live verification and has not started.

## Phase 02 — Step 02.05D.3D.2 — LIVE_HISTORICAL_PAGINATION_PASS

Windows Python 3.12.10 pre-live check-config exited 0, execution LOCKED and risk approval PENDING. Targeted historical paginator: 126 passed in 2.49s; public client: 112 passed in 2.31s; full regression: 501 passed in 4.63s. All exited 0, with pytest plugin autoload disabled and isolated Windows Temp for regression. Offline gates produced zero rejected transport operations and matched both exact queries per environment on dry runs.

Production Public ran first, then Demo Public. Both authorized service invocations exited 0 with HISTORY_READY, two completed pages and four received, validated and selected BTCUSDT M5 candles each. Four of four anonymous HTTPS responses were confirmed. Queries and cursors matched the plan with no gaps, overlap, duplicates, ordering or cutoff violations. All eight candles matched same-environment 02.05D.3B values. See [DATA_CONTRACTS.md](DATA_CONTRACTS.md) for exact scopes, cutoffs and page evidence.

Post-live checks used a guarded transport and confirmed zero attempts without authorization. Historical runtime default LOCKED, order execution LOCKED, risk approval PENDING. No source, configuration, test or roadmap changes. Verification is limited to two pages of two candles in the approved historical window. Step 02.05E has not started.

## Phase 02 — Step 02.05E.1 — OFFLINE_PASS

Added the single-environment multi-timeframe coordinator with fixed sequential H4/H1/M15/M5 acquisition, budget checks, final timing and freshness revalidation, conservative shared cutoff and fail-closed analysis output. See [DATA_CONTRACTS.md](DATA_CONTRACTS.md) for the project policy.

- Windows Python 3.12.10 check-config exited 0, execution LOCKED and risk approval PENDING.
- Targeted coordinator tests: 56 passed in 1.16s. Existing service: 64 passed in 0.64s; candle quality: 63 passed in 0.39s; historical paginator: 126 passed in 1.10s. Full regression: 557 passed in 3.04s. All exited 0. Regression used isolated Windows Temp; pytest plugin autoload and cache were disabled.
- No exchange network or credential access. Existing market-data modules and config remained unchanged. Historical runtime default LOCKED. Multi-timeframe live readiness remains UNVERIFIED. Step 02.05E.2 has not started.

## Phase 02 — Step 02.05E.2 — LIVE_MULTI_TIMEFRAME_PASS

Pre-live Windows Python 3.12.10 check-config exited 0. Targeted coordinator: 56 passed in 5.42s; Market Data Service: 64 passed in 1.88s; Candle Quality: 63 passed in 1.11s; full regression: 557 passed in 6.31s. All exited 0 with pytest plugin autoload disabled and isolated Windows Temp for regression.

Production Public ran first, followed by Demo Public. Both coordinator invocations exited 0 with MULTI_TIMEFRAME_READY across all four intervals. Eight service invocations and 16 of 16 anonymous GET responses were confirmed. Each timeframe selected 199 candles. All references, common-cutoff and final freshness checks passed, with no missing candles, duplicates, ordering issues or skipped timeframes. See [DATA_CONTRACTS.md](DATA_CONTRACTS.md) for exact request and timing evidence.

Post-live check-config and guarded historical negative checks passed with no additional live requests. Historical default LOCKED, order execution LOCKED, risk approval PENDING. No source, test, configuration or roadmap changes. Step 02.05 is complete for the current MVP scope; Phase 02 remains open. Step 02.06 has not started.

## Step 02.06A — OFFLINE_PASS

Reviewed official Binance Demo and signing documentation on 2026-12-04. Added an offline Demo HMAC-SHA256 compatibility signer with typed local errors, deterministic encoded queries and redacted diagnostics. Both published HMAC vectors matched. Ed25519 remains the preferred candidate for 02.06B.

- Windows Python 3.12.10 check-config exited 0. Order execution LOCKED and risk approval PENDING.
- Targeted authentication tests: 53 passed in 0.21 s. Existing public client: 112 passed in 0.81 s. Full offline regression: 610 passed in 4.63 s. All exited 0, with plugin autoload and pytest cache disabled and isolated Windows Temp for regression.
- Guarded tests covered module loading, signer construction and signing with DNS, sockets, environment reads and wall-clock access blocked. No Binance API requests or actual credential access. Historical runtime default remains LOCKED. Demo authentication, balances, permissions and commissions remain UNVERIFIED.

## Step 02.06B — PENDING_UI_EVIDENCE

Preflight and user-reported Demo UI evidence were recorded on 2026-12-04. The UI shows HMAC key issuance and Reading enabled, with Spot/Margin/Stock and Futures trading permissions also enabled. Permission editability, Ed25519 issuance and IP restrictions remain unverified. Propose `HMAC_SHA256` for MVP with the existing signer and standard library. Ed25519 remains a future migration option. See [DATA_CONTRACTS.md](DATA_CONTRACTS.md#step-0206b--demo-authentication-method-and-credential-preflight) for the proposed local loader and Demo-only read contract.

The visible QR makes the displayed credential potentially exposed. Require a newly generated, dedicated Demo key with Trading and other write permissions disabled before any separately approved signed check. If the UI cannot provide read-only permissions, live verification stays blocked. Explicit approval is required before implementation and again before any live verification.

Windows 10 build 19045, CPython 3.12.10 x64 and pip 25.0.1 were observed in local checks. Cryptography is absent. PyPI wheel tag compatibility was confirmed from local pip tags and published metadata. No packages were installed and actual Windows 10 crypto operation remains to be verified.

| Offline validation from the initial preflight | Result | Exit |
| --- | --- | --- |
| CLI check-config | PASS, 0.25 s wall time | 0 |
| Binance auth | 53 passed in 0.20 s | 0 |
| Public client | 112 passed in 0.95 s | 0 |
| Full regression using isolated Windows Temp and approved execution outside the sandbox | 610 passed in 4.02 s | 0 |

Pytest plugin autoload and cache were disabled. Two sandboxed regression attempts exited 1 after Windows Temp permission errors during fixture setup or cleanup. The successful rerun used a unique Temp base and all 610 tests.

Only DATA_CONTRACTS and PHASE_STATUS were edited. No actual credential access, exchange requests, source/config changes or package changes. Historical runtime default LOCKED, order execution LOCKED and risk approval PENDING. Step 02.06 remains open. Step 02.07 has not started.

## Step 02.06C — OFFLINE_PASS

Implemented the explicitly approved HMAC-SHA256 compatibility loader. It accepts a caller-supplied mapping or a strictly parsed, explicitly selected local file and returns the existing redacted DemoCredentials. No runtime entry point invokes the loader. See [DATA_CONTRACTS.md](DATA_CONTRACTS.md#step-0206c--explicit-local-hmac-credential-loader).

Windows venv CPython 3.12.10. All commands below exited 0. Pytest plugin autoload and cache were disabled. Loader and full regression used separate Windows Temp directories under approved execution outside the sandbox.

| Offline validation | Result |
| --- | --- |
| CLI check-config | PASS, 0.22 s wall time |
| Credential loader | 37 passed in 0.30 s |
| Existing Binance authentication | 53 passed in 0.14 s |
| Existing public client | 112 passed in 0.59 s |
| Full regression | 647 passed in 3.20 s, including the existing 610 tests |

Loader tests used synthetic inputs and guarded DNS, sockets, ambient credential environment reads and implicit file access. Git metadata confirmed `.env` is ignored and untracked. Hashes of all 25 pre-existing Python and TOML files under src, tests and config matched. No actual credentials, exchange requests or dependency changes. Historical runtime default LOCKED, order execution LOCKED and risk approval PENDING.

Proposed roadmap refinement pending separate approval. Step 02.07A would implement a dedicated offline Demo account-read client for the fixed `GET /api/v3/account` route, with fake-transport coverage for authorization before loading, signing, exact destination, TLS, redirect and retry handling, and redaction. A later controlled live verification would require explicit authorization and a manually rotated Demo credential with confirmed read-only permissions. Demo authentication and read-only permissions remain UNVERIFIED. Step 02.07A has not started.

## Step 02.07A — OFFLINE_PASS

Reviewed official documentation on 2026-12-04. Binance documents the Demo REST origin and directs users to the general Spot API contract. Spot documents `GET /api/v3/account` as signed `USER_DATA` with weight 20, required `timestamp` (ms or µs), optional `recvWindow` and optional `omitZeroBalances` (default false). The response example reports account type, capability flags, update time, account permissions, balance records with free and locked amounts, rate metadata and identifiers. Demo runtime compatibility and payload size remain UNVERIFIED. [Demo Mode](https://github.com/binance/binance-spot-api-docs/blob/master/demo-mode/general-info.md) · [Spot account endpoint](https://github.com/binance/binance-spot-api-docs/blob/master/rest-api.md#account-information-user_data) · [Timing security](https://github.com/binance/binance-spot-api-docs/blob/master/rest-api.md#timing-security) · [Spot error codes](https://github.com/binance/binance-spot-api-docs/blob/master/errors.md)

- **Invocation.** Construct `BinanceDemoPrivateClient` with a deferred credential loader and a Demo `BinancePublicClient`. Call `get_account(authorization=AccountReadAuthorization())`. The immutable scope fixes Demo origin, GET, `/api/v3/account`, operation and budgets of one anonymous `/api/v3/time` attempt and one private account attempt. Authorization is checked before loading and never retained. It is an application-level check. The loader is invoked once for an accepted operation, and a failure stops before time acquisition. A caller may bind the accepted mapping or file loader in the deferred callable. Development used only synthetic credentials and mock transports.
- **Timing.** Bracket freshly acquired Demo server time with monotonic start and completion, compare elapsed wall and monotonic time within 100 ms and reject reversals or RTT over 2000 ms. Project lower and upper server time from completion and start respectively, with a 2 ms margin for rounding and short-interval clock rate assumptions. Use the signing-time lower bound as the HMAC timestamp. Recheck age (maximum 2000 ms), the strict 1000 ms future limit and 5000 ms recvWindow before transport and again after TLS connection before sending the GET. Require a 2000 ms reserve for send and exchange processing. Projection assumes the Demo sample was generated within its request interval, exchange clocks are coherent and clock rates track over that interval. Local checks cannot guarantee server acceptance.
- **Wire and privacy.** Pass through the existing signer's exact query and put the API key only in the private `X-MBX-APIKEY` header. Omit `omitZeroBalances` to request the documented default. Fixed direct HTTPS uses normal certificate and hostname checks, a 5 s socket timeout and a 256 KiB body cap. Socket timeout does not bound total DNS and HTTP elapsed time. No redirects, retries, fallback or proxy configuration. Strict UTF-8 JSON rejects duplicate keys and non-JSON constants. Ordinary diagnostics omit request credentials, raw account data and identifiers. Safe numeric codes include `-1021` invalid timestamp, `-1022` invalid signature, `-2014` invalid key format and `-2015` rejected key, IP or permissions. HTTP 418 and 429 stop the call. Redaction provides no memory erasure or process-inspection protection.
- **Account result.** The parser requires SPOT account type, boolean capability flags, integer update time, account permissions and balance records. Fixed-point non-negative decimal strings are parsed as Decimal without rounding. Balance totals are exact, duplicate assets fail and a missing asset returns None. Documented `commissionRates` is optional in this project contract and validated if present. Identifiers, legacy integer commission fields and unused fields are discarded. Account flags and GET success do not establish API-key permissions. Account rates do not verify effective BTCUSDT fees. The result exposes only safe status, attempts, timing and error evidence, with a snapshot only on success. An attempt does not confirm request transmission.

Windows venv Python 3.12.10. All final commands exited 0. Plugin autoload and pytest cache were disabled. Existing credential-loader tests and full regression used separate Windows Temp bases.

| Check | Result |
| --- | --- |
| CLI check-config | PASS, 0.18 s wall time |
| Private account client | 56 passed in 0.43 s |
| Account parser | 38 passed in 0.14 s |
| Existing HMAC signer | 53 passed in 0.16 s |
| Existing credential loader | 37 passed in 0.29 s |
| Existing public client | 112 passed in 0.66 s |
| Full offline regression | 741 passed in 3.93 s, preserving all 647 prior tests |

An initial run had two fixture setup errors because the mocked HTTP response lacked context-manager methods. The corrected mock and final full run passed. Hashes matched for all 27 pre-existing Python and TOML files under src, tests and config. Test guards blocked DNS, sockets, dotenv reads and Binance credential environment reads in the new client suite. No exchange requests or actual dotenv access occurred. The pre-existing `.env.example` contained populated credential fields and was outside this step's edit scope. Treat populated values as potentially exposed and exclude them from any live test.

Historical runtime default LOCKED, order execution LOCKED and risk approval PENDING. Authentication, read-only key permissions, balances and effective fees remain UNVERIFIED. Step 02.07B has not started. Proposed scope after explicit approval and manual rotation to a verified read-only Demo key is one anonymous Demo time GET and one signed Demo account GET, with no retries or other endpoints. Record only approved redacted evidence. Consolidate this implementation contract into DATA_CONTRACTS.md in a later documentation or acceptance update.

## Step 02.07A-S — SECURITY_REMEDIATION_OFFLINE_PASS

Restored `.env.example` by deterministic replacement and verified an exact match to the approved HMAC template with empty key and secret placeholders. Telegram remains a separate configuration source. No original credential contents were read, hashed, copied or printed during remediation. Updated AGENTS.md with rules for credential-safe context gathering, diffs, tests, diagnostics and approved application loading.

Git metadata confirms `.env` is ignored and untracked. Across reachable refs inspected by `git log --all --full-history`, `.env.example` appears in one commit and `.env` appears in zero. History contents were not examined. **HISTORY_EXPOSURE_UNVERIFIED.**

| Offline validation on Windows Python 3.12.10 | Result | Exit |
| --- | --- | --- |
| CLI check-config | PASS, 0.18 s wall time | 0 |
| Credential loader | 37 passed in 0.31 s | 0 |
| HMAC authentication | 53 passed in 0.17 s | 0 |
| Private client | 56 passed in 0.52 s | 0 |
| Account parser | 38 passed in 0.11 s | 0 |
| Full regression | 741 passed in 3.69 s | 0 |

Pytest used isolated Windows Temp bases where needed with plugin autoload and cache provider disabled. Hashes matched for all 32 checked files, including Python and TOML files under src, tests and config and the root pyproject.toml. No network access or live authentication occurred.

Historical runtime default LOCKED, order execution LOCKED and risk approval PENDING. Step 02.07B remains locked pending user confirmation of revocation of all potentially exposed keys, a fresh manually created Demo credential, verified Reading and disabled trading/write permissions or separate explicitly approved security exception, and separate authorization for the exact live request scope. Rotation is pending and API-key permissions remain UNVERIFIED.

## Step 02.08A — OFFLINE_PASS

Reviewed general Binance Spot documentation on 2026-12-04. The signed `USER_DATA` commission endpoint uses `GET /api/v3/account/commission`, weight 20, and required `symbol` and `timestamp`. The symbol response contains standard, special and tax groups, each with maker, taker, buyer and seller rates, plus the discount flags, asset and multiplier. The generic account rate metadata is insufficient for this contract. Order-specific rate examples already include side and are outside this parser. The Spot trade list identifies the reported per-fill fee through `commission` and `commissionAsset`. None of these contracts has been verified on Demo in this step. [Commission FAQ](https://github.com/binance/binance-spot-api-docs/blob/master/faqs/commission_faq.md) · [Symbol commission](https://github.com/binance/binance-spot-api-docs/blob/master/rest-api.md#query-commission-rates-user_data) · [Account trade list](https://github.com/binance/binance-spot-api-docs/blob/master/rest-api.md#account-trade-list-user_data)

- `parse_commission_schedule(payload, expected_symbol=..., provenance=...)` returns an immutable symbol schedule. All documented rate components and discount fields are required. Rates must be non-negative fixed-point Decimal strings and the standard multiplier must be within [0, 1]. The accepted provenance is SYNTHETIC or DOCUMENTED. EMPIRICALLY_VERIFIED is reserved for a later verified source. Missing schedules produce COMMISSION_UNVERIFIED without a fee estimate or default rate.
- `estimate_commission(trade, role, schedule, discount=...)` calculates each group separately with the raw liquidity rate plus the raw side rate once. BUY uses received base quantity and SELL uses received quote quantity. The engine supports explicitly identified USDT-quoted pairs. It always preserves the undiscounted case. A conditional discounted case needs both eligibility flags, enough assumed fee-asset balance and a conversion price in received-asset units per discount-asset unit when the assets differ. The multiplier affects only standard commission. Tax and special amounts are converted at full value. Affordability is compared exactly in received units before division. Both cases remain COMMISSION_UNVERIFIED and never execution-ready.
- `account_fill_commission(fill, usdt_per_fee_asset=...)` keeps the original reported amount, asset and provenance and applies the fee once to the matching leg. A base fee reduces BUY BTC received or adds to SELL BTC debit. A quote fee adds to BUY USDT debit or reduces SELL USDT received. Third-asset fees remain separate and require an explicit positive USDT conversion rate. Missing valuation is FEE_VALUATION_UNRESOLVED. BTC valuation uses the executed quote/base ratio. Neither path computes realized profit or mutates balances.
- Addition and multiplication use coefficient-derived precision. Conversion division uses a local ROUND_HALF_EVEN context with at least 50 significant digits and precision at least as large as the numerator coefficient. No exchange rounding or quantity-filter quantization is assumed. The documented BTCUSDT SELL/TAKER example reproduced 0.01049475 USDT standard, 0.040229875 USDT tax before the FAQ display rounding, and 1049.475 USDT special using the stated rates. The FAQ's intermediate special-rate text differs from its inputs. The calculated conditional BNB total rounds to the documented 4.036607129 at the displayed precision.

Windows Python 3.12.10. Final validation used isolated Windows Temp for full regression and disabled plugin autoload and pytest cache.

| Offline validation | Result | Exit |
| --- | --- | --- |
| CLI check-config | PASS, 0.17 s wall time | 0 |
| Commission parser | 30 passed in 0.09 s | 0 |
| Commission engine | 25 passed in 0.15 s | 0 |
| Existing account parser | 38 passed in 0.11 s | 0 |
| Existing private client | 56 passed in 0.40 s | 0 |
| Full regression | 796 passed in 4.73 s, preserving all 741 prior tests | 0 |

The initial run exposed an incorrect expected total in the high-precision test. Independently recomputed the expected amount from the inputs, corrected the assertion and reran successfully. Guards in the engine suite blocked DNS, socket calls, credential environment reads and dotenv access. No actual Binance API requests, credential access or runtime activation. Hashes matched for all 32 pre-existing Python and TOML baseline files, including settings and pyproject.toml.

Historical runtime default LOCKED, order execution LOCKED and risk approval PENDING. Step 02.07B remains locked behind credential rotation, permission verification and separate authorization. Actual Demo commission remains COMMISSION_UNVERIFIED. Proposed Step 02.08B scope, after accepted 02.07B evidence and separate approval, is controlled read-only retrieval of the BTCUSDT symbol schedule from Demo with one fresh time sample and one signed commission GET, no retry, and redacted schema evidence. Fee payment and precision require independently authorized existing fill evidence. No order or order-test endpoints. Consolidate this offline contract into DATA_CONTRACTS.md during Phase 02 acceptance.

## Step 03.01 — OFFLINE_PASS

Reviewed the StockCharts EMA formula on 2026-12-04. For period N, use the first N closes' arithmetic mean as the seed on candle N, then update with alpha = 2 / (N + 1) and EMA = prior EMA + alpha × (current close − prior EMA). The update is algebraically equivalent to the weighted recurrence. The first N−1 points have None and keep their original open/close timestamps. EMA 1 uses each close directly. Calculations use a private 50-significant-digit Decimal context with ROUND_HALF_EVEN. Recursion incurs finite-precision rounding and has no tick-size quantization. [StockCharts EMA calculation](https://chartschool.stockcharts.com/table-of-contents/technical-indicators-and-overlays/technical-overlays/moving-averages-simple-and-exponential#exponential_moving_average_formulas)

- `calculate_ema(validated_input, period=..., policy=...)` consumes BTCUSDT 4h, 1h, 15m or 5m candles from an original ready CandleQualityResult. The caller supplies the original CandleQualityPolicy because upstream results do not retain it. Input retains environment, symbol, interval, exact selected Candle objects, snapshot eligibility, cutoff and grace. The engine checks timestamps, source consistency, positive finite Decimal closes, continuity through the latest due slot and close + 1 ms + grace against both original acquisition and approved cutoff. Invalid data produces no indicator points.
- `input_from_multitimeframe(result, interval, quality_policy=...)` validates completeness and provenance of all four entries before returning one interval. It preserves the coordinator's original aligned objects and common cutoff. Blocked or inconsistent results are rejected. It does not invoke any data service. Temporal eligibility under supplied evidence does not prove historical point-in-time availability.
- IndicatorResult records source, period, input and output counts, seed requirement, first and latest valid close timestamps, cutoff, applied grace, warm-up and readiness. A period N needs N closed candles to initialize. After k further updates, the initial seed's influence decays as (1 − alpha)^k in exact arithmetic. No strategy warm-up threshold is approved. An omitted threshold produces WARMUP_POLICY_UNSET even when values are initialized. A provided research threshold governs only indicator readiness.
- The current coordinator requests 200 raw candles and requires at least 199 eligible. With 199, EMA 20 and EMA 50 initialize and EMA 200 reports INSUFFICIENT_CANDLES. With 200, EMA 200 produces one initialized value. Offline tests through 240 rows verified subsequent values. Future acquisition must provide N plus the chosen warm-up count per interval at a common cutoff. No acquisition policies or runtime authorization changed.

Windows venv Python 3.12.10. Final pytest runs disabled plugin autoload and cache. Full regression used isolated Windows Temp.

| Offline validation | Result | Exit |
| --- | --- | --- |
| CLI check-config | PASS, 0.17 s wall time | 0 |
| Indicators | 50 passed in 0.57 s | 0 |
| Existing candle quality | 63 passed in 0.29 s | 0 |
| Existing market-data service | 64 passed in 0.40 s | 0 |
| Existing multi-timeframe | 56 passed in 1.21 s | 0 |
| Full regression | 846 passed in 4.04 s, including all 796 prior tests | 0 |

Corrected an initial high-precision SMA test expectation using an independent exact-fraction calculation. Existing tests reload selected modules, so the new integration uses module-qualified types and fixtures to avoid stale class references in the full suite. Final tests verified prefix invariance, future-close independence and rejected restoration of a forming candle. They used synthetic candles and mock transport with DNS, sockets, dotenv, credential environment access and historical acquisition guarded. Hashes matched all 36 pre-existing Python and TOML baseline files. No Binance API requests or credential access.

Phase 02 remains open. Step 02.07B stays locked pending confirmed rotation, verified API-key permissions and authorization of the exact live scope. Historical runtime default LOCKED, order execution LOCKED and risk approval PENDING. Step 03.02 has not started.

## Step 02.07B — PARTIAL

On 2026-12-04, the user explicitly confirmed that exposed credentials were revoked, the current key was newly issued by Spot Demo, Reading was enabled and all trade/write permissions were disabled. The user then separately approved one client invocation with at most one credential load, one anonymous Demo `GET /api/v3/time` and one HMAC-signed Demo `GET /api/v3/account`, two attempts total and no retry. Balance disclosure was outside the approved scope.

| Verification | Observed |
| --- | --- |
| Actual attempts and confirmed responses | 2 attempts, 2 confirmed responses |
| Credential loading | 1 successful load through the existing application flow |
| Demo time GET | HTTP 200, RTT 422 ms |
| Timestamp checks | Passed locally before send, sample age 0 ms at signing and 234 ms at final dispatch check |
| Signed Demo account GET | HTTP 200, 313 ms from post-TLS send gate through response body |
| Account parsing | `invalid_account_balance`, no typed snapshot and no Binance error code |
| Account metadata and BTC/USDT presence | Unverified because no snapshot was returned |

HMAC read authentication was accepted for the observed request. The parser rejection prevents LIVE_DEMO_ACCOUNT_PASS. API-key settings are user-confirmed UI evidence. HTTP 200 provides no independent proof of read-only key permissions. The failed balance check could not be narrowed further from the retained diagnostic. Stop without retries. A separate offline correction should add safe balance-validation subreasons and synthetic coverage before any separately authorized live recheck.

Windows venv Python 3.12.10. Preflight `check-config` exited 0 in 0.18 s wall time. Authentication 53 passed in 0.18 s, credential loader 37 passed in 0.33 s, private client 56 passed in 0.65 s, account parser 38 passed in 0.12 s, and full offline regression 846 passed in 4.21 s, including the previous 796-test baseline. All exited 0. Pytest plugin autoload and cache were disabled, and the loader and full runs used isolated Windows Temp bases.

Post-run `check-config` exited 0. The default private call returned `authorization_missing` with zero loads and zero API attempts using blocked transports. The historical default-lock test passed in 0.31 s, exit 0. Git metadata confirmed `.env` is ignored and untracked. Historical runtime default LOCKED, order execution LOCKED and risk approval PENDING. Phase 02 remains open. Step 02.08B has not started. Proposed later scope after account verification acceptance and separate approval is one fresh Demo time sample and one signed BTCUSDT commission GET, without retries or order endpoints.

## Step 02.07B-R1 — OFFLINE_DIAGNOSTICS_PASS

The prior HTTP 200 response reached account balance validation. Its retained `invalid_account_balance` code cannot identify the failed rule. Live root cause remains unconfirmed and Step 02.07B remains PARTIAL. The Spot reference reviewed on 2026-12-04 shows a balance array with string asset identifiers and fixed-point string amounts. Omit-zero filtering defaults to false. Demo uses the Spot contract with Demo endpoints and documents no separate balance schema. The examples do not specify a complete asset alphabet, precision/exponent limits or a uniqueness policy. Local uppercase ASCII alphanumeric asset validation, unsigned fixed-point amounts, duplicate rejection and complete snapshot validation remain in place. No evidenced acceptance defect was corrected. [Spot account information](https://github.com/binance/binance-spot-api-docs/blob/master/rest-api.md#account-information-user_data) · [Demo general information](https://github.com/binance/binance-spot-api-docs/blob/master/demo-mode/general-info.md)

| Prior parser condition | Prior classification | Existing test coverage | Contract basis | New diagnostic field / rule |
| --- | --- | --- | --- | --- |
| Missing balances | invalid_response_schema | Yes | Spot example, required locally | balances / missing_field |
| Balances is not a list | invalid_response_schema | Yes | Spot array structure | balances / invalid_container |
| Item is not a dict | invalid_account_balance | Yes | Spot example object shape | balances / invalid_item |
| Missing asset | invalid_account_balance | Yes, empty row | Spot example, required locally | asset / missing_field |
| Asset is not a string | invalid_account_balance | No direct case | Spot example string representation | asset / invalid_type |
| Asset is empty or fails local regex | invalid_account_balance | Yes | Local identifier constraint | asset / invalid_asset_format |
| Duplicate asset after all rows parse | invalid_account_balance | Yes | Local uniqueness constraint | asset / duplicate_asset |
| Missing free or locked | invalid_account_balance | Locked only | Spot example, required locally | free or locked / missing_field |
| Free or locked is not a string | invalid_account_balance | Free only | Spot example string representation | free or locked / invalid_type |
| Amount fails unsigned fixed-point syntax, including exponent notation | invalid_account_balance | Free only | Spot examples and local strict grammar | free or locked / invalid_decimal_format |
| Non-finite or negative-signed fixed-point text | invalid_account_balance via the same regex | Free only | Local unsigned finite policy | free or locked / non_finite or negative_sign |
| Decimal conversion raises after syntax passes | No explicit parser reason. Client maps unexpected errors to internal_error | No | Defensive branch, fault-injected offline | free or locked / decimal_conversion_failed |

There is no independent precision limit check for ordinary fixed-point input. `AccountBalance.total` is evaluated on demand, has existing precision coverage and cannot cause the observed parser rejection. Unknown keys are ignored, identifiers are discarded and an empty balance list is accepted. The client retains the original top-level reason, HTTP status and attempt counts. It forwards only the fixed-enum field and rule for balance diagnostics and returns no snapshot after a rejection. It exposes no item index, raw values, body or conversion exception in normal diagnostics. Asset text is also excluded from balance repr.

| Offline validation on Windows Python 3.12.10 | Result | Exit |
| --- | --- | --- |
| CLI check-config | PASS, 0.17 s wall time | 0 |
| Account parser | 78 passed in 0.19 s | 0 |
| Private client | 60 passed in 0.54 s | 0 |
| Existing authentication | 53 passed in 0.14 s | 0 |
| Existing credential loader | 37 passed in 0.25 s | 0 |
| Full regression | 890 passed in 4.60 s, preserving all 846 prior tests | 0 |

Tests used synthetic payloads with guards against networking, dotenv and credential environment access. Pytest plugin autoload and cache were disabled with separate Windows Temp bases for the loader and full runs. No actual API or credential access. Historical runtime default LOCKED, order execution LOCKED and risk approval PENDING.

Step 02.07B-R2 has not started. Proposed scope after fresh explicit approval is one Demo client invocation, one approved credential load, at most one anonymous GET /api/v3/time and one HMAC-signed GET /api/v3/account against https://demo-api.binance.com, with no retry or fallback. Retain only status, attempts, the safe diagnostic field/rule if rejected and previously agreed sanitized metadata. Do not retain account payloads or disclose amounts.

## Step 02.07B-R2 — PARTIAL

On 2026-12-04, the user reconfirmed the Spot Demo credential and previously reported Reading-only permissions were unchanged with no new exposure. New explicit approval covered one client invocation, one credential load, one anonymous GET /api/v3/time and one HMAC-signed GET /api/v3/account at https://demo-api.binance.com, with no retries, fallback or balance disclosure.

| Verification | Observed |
| --- | --- |
| Credential and API accounting | One successful load, one attempt per route, two confirmed HTTP responses |
| Time GET | HTTP 200, RTT 375 ms |
| Timestamp validation | Passed, sample age 0 ms at signing and 219 ms at final send gate |
| Signed account GET | HTTP 200, 265 ms from send gate through body receipt |
| Authentication and JSON | HMAC read accepted and JSON parsed |
| Account parser | Rejected at balance validation, top-level invalid_account_balance |
| Safe diagnostic | asset / invalid_asset_format |
| AccountSnapshot | None. Account flags, asset count and BTC/USDT presence unverified |

No Binance numeric error code was present. The diagnostic identifies the local rule that rejected the R2 response. It does not establish which value shape failed, whether the response violates Binance's contract or whether the same rule caused the preceding 02.07B rejection. No second invocation was made. The base step remains PARTIAL.

Preflight passed on Windows Python 3.12.10 with pytest plugin autoload and cache disabled and isolated Windows Temp for full regression. Check-config exited 0 in 0.16 s wall time. Account parser 78 passed in 0.22 s, private client 60 passed in 0.43 s and full regression 890 passed in 4.34 s, all exit 0. Git metadata confirmed .env exists, is ignored and is untracked.

Post-run check-config exited 0. A default client call with blocked transports returned authorization_missing and made zero credential loads and zero API attempts. The historical default-lock test passed in 0.33 s, exit 0. No persistent authorization, source changes, configuration changes or diagnostic files. Historical runtime default LOCKED, order execution LOCKED and risk approval PENDING. Phase 02 stays open and Step 02.08B has not started.

## Step 02.07B-R3 — OFFLINE_COMPATIBILITY_PASS

Confirmed a local incompatibility between the account parser's `[A-Z0-9]+` fullmatch restriction and Binance's documented UTF-8 support. The synthetic mixed-ASCII/Chinese asset test failed with `invalid_account_balance` before the parser change, exit 1, and passed after it. Official sources and the exact identifier policy reviewed on 2026-12-04 are recorded in [DATA_CONTRACTS.md](DATA_CONTRACTS.md#step-0207b-r3--asset-identifier-contract).

Permitted identifiers retain their exact code points. Exact duplicate Unicode identifiers are rejected, while case-distinct, canonically equivalent and visually similar strings remain separate. Synthetic `BTC USD` and `X-Y` moved from rejection fixtures to successful round-trip fixtures because the old ASCII alphabet lacked contract support. Empty identifiers and newline-bearing strings remain rejected with more specific fixed diagnostics. Added coverage for whitespace-only strings, controls, format characters, separators and lone surrogates. Unsafe asset values remain redacted from errors and ordinary diagnostics. The client still propagates the existing field/rule structure, top-level reason, status and request accounting. Financial validation is unchanged. Synthetic HTTP 200 UTF-8 JSON now yields a complete snapshot through the unchanged private client.

| Offline validation on Windows Python 3.12.10 | Result | Exit |
| --- | --- | --- |
| CLI check-config | PASS, 0.24 s wall time | 0 |
| Account parser | 105 passed in 0.29 s | 0 |
| Private client | 62 passed in 0.71 s | 0 |
| Authentication | 53 passed in 0.24 s | 0 |
| Credential loader | 37 passed in 0.38 s | 0 |
| Full regression | 919 passed in 5.38 s | 0 |

Pytest plugin autoload and cache were disabled with separate Windows Temp bases for the loader and full runs. Synthetic private transport tests guard against DNS, sockets, credential environment access and dotenv reads. Hashes confirmed the account parser and two in-scope test files were the only changes across the 39 checked source, test and configuration files. No actual API request or credential access.

R2 identified the local asset-format gate. The rejected value and whether R3 resolves the live case remain unverified. Step 02.07B remains PARTIAL. Historical runtime default LOCKED, order execution LOCKED and risk approval PENDING.

Step 02.07B-R4 has not started. Proposed scope after reconfirmed credential/security state and fresh explicit approval is one client invocation and at most one credential load, one anonymous GET /api/v3/time and one HMAC-signed GET /api/v3/account on https://demo-api.binance.com, two attempts total, no retries or fallback. Report safe field/rule or sanitized account validation and presence only. No balance amounts or rejected input values.

## Step 02.07B-R4 — LIVE_DEMO_ACCOUNT_PASS

On 2026-12-04 the user reconfirmed the unchanged credential, prior revocation, Reading enabled, all trading/write permissions disabled and no new exposure. Fresh R4 approval covered one client invocation, one load and two GET attempts at most at https://demo-api.binance.com, with no retries, fallback or balance disclosure.

| Verification | Observed |
| --- | --- |
| Credential and request accounting | One load, one attempt per route, two confirmed HTTP responses |
| Anonymous GET /api/v3/time | HTTP 200, RTT 360 ms |
| Timestamp validation | PASS, sample age 0 ms at signing and 234 ms at final send gate |
| HMAC-signed GET /api/v3/account | HTTP 200, 266 ms from send gate through body receipt |
| Authentication, JSON, parser and balance checks | ACCEPTED, PASS, PASS, PASS |
| AccountSnapshot | CREATED, SPOT, 889 validated balance assets |
| Account flags | canTrade=true, canWithdraw=true, canDeposit=true |
| BTC and USDT | Both present by exact match, each balance row validated |
| Non-ASCII assets | Present (true). No asset identifiers disclosed |

Preflight on Windows Python 3.12.10 used isolated Windows Temp for full regression with plugin autoload and cache disabled. Check-config passed in 0.18 s wall time. Account parser 105 passed in 0.30 s, private client 62 passed in 0.45 s and full regression 919 passed in 4.33 s, all exit 0. Git metadata confirmed .env exists, is ignored and is untracked.

Post-run check-config exited 0. A call without authorization returned authorization_missing, with zero loads or API attempts using blocked transports. The historical default-lock test passed in 0.32 s, exit 0. Historical runtime default LOCKED, order execution LOCKED and risk approval PENDING. No persistent authorization or source, test or configuration changes.

Step 02.07B account verification passed for this observed response with the R3 parser. The original R2 asset remains unidentified. Effective commission, order execution, fills and continuous connectivity remain unverified. Proposed Step 02.08B is separately approved Demo-only integration and verification of the BTCUSDT symbol commission schedule, using the offline parser and a bounded signed-read scope. Step 02.08B has not started.

## Step 02.08B.1 — OFFLINE_COMMISSION_INTEGRATION_PASS

Reviewed official documentation on 2026-12-04. Spot defines signed USER_DATA GET /api/v3/account/commission, weight 20, with required symbol and timestamp. Its response includes the symbol, standard/special/tax groups (maker, taker, buyer, seller) and discount fields (account and symbol eligibility, asset and multiplier). The endpoint table omits recvWindow. General signed timing documentation explicitly defines optional recvWindow, so the existing signer supplies the documented general 5000 ms window, exactly BTCUSDT as symbol, a fresh millisecond timestamp and the computed signature. No other parameters are sent. Acceptance of that explicit window and the response schema on Demo commission remain unverified. [Spot endpoint](https://github.com/binance/binance-spot-api-docs/blob/master/rest-api.md#query-commission-rates-user_data) · [Commission FAQ](https://github.com/binance/binance-spot-api-docs/blob/master/faqs/commission_faq.md) · [Demo origin](https://github.com/binance/binance-spot-api-docs/blob/master/demo-mode/general-info.md) · [General signed timing](https://developers.binance.com/en/docs/products/spot/rest-api#timing-security)

`BinanceDemoPrivateClient.get_commission(symbol="BTCUSDT", authorization=CommissionReadAuthorization())` requires exact Demo origin, method, route, symbol and operation budgets. The account and commission authorization classes cannot substitute for one another. Default and mismatched calls stop before credential loading or network attempts. An accepted invocation permits one credential load, one anonymous Demo time GET and one signed commission GET, with a maximum of two API attempts. It shares the existing loader, HMAC signer, timing checks, verified TLS, direct HTTPS transport, body cap and safe error handling with the existing account read. It makes no implicit account request, retries or fallbacks.

The immutable commission result preserves scope, credential status and load attempts, public/private attempt counts, timing and safe HTTP/Binance/parser reasons. Its confirmed HTTP count is a lower bound based on validated time and an observed private status. A parsed schedule is published only after the existing symbol-level parser validates it. Explicit zero rates are preserved and missing rates are rejected. A schema-valid result remains COMMISSION_UNVERIFIED with RETRIEVAL_UNVERIFIED provenance even if the transport reports HTTP 200. SYNTHETIC and DOCUMENTED fixtures retain their labels. The parser still rejects EMPIRICALLY_VERIFIED, and no application label authenticates origin. BUY/SELL and MAKER/TAKER estimates, standard/special/tax components, and conditional or unavailable discount inputs were exercised with the existing commission engine. They provide no evidence of actual fill fees or execution readiness.

| Offline validation on Windows Python 3.12.10 | Result | Exit |
| --- | --- | --- |
| CLI check-config | PASS, 0.15 s wall time | 0 |
| Private client | 98 passed in 0.69 s | 0 |
| Commission parser | 31 passed in 0.09 s | 0 |
| Existing commission engine | 25 passed in 0.17 s | 0 |
| Existing account parser | 105 passed in 0.50 s | 0 |
| Existing authentication | 53 passed in 0.14 s | 0 |
| Existing credential loader | 37 passed in 0.24 s | 0 |
| Full regression | 956 passed in 5.07 s, including all 919 prior tests | 0 |

Fixture tests used synthetic credentials, deterministic clocks and mocked transports with networking, dotenv and credential environment access guarded. Pytest plugin autoload and cache were disabled. Loader and full regression used separate Windows Temp bases. No actual credentials, API requests or commission data were accessed. Historical runtime default LOCKED, order execution LOCKED and risk approval PENDING.

Step 02.08B.2 has not started. Proposed live scope after confirmation of unchanged read-only Demo credentials and separate explicit approval is one invocation on https://demo-api.binance.com, at most one credential load, one anonymous GET /api/v3/time and one HMAC-signed GET /api/v3/account/commission for BTCUSDT with the existing explicit 5000 ms window. No retries, fallback or account/order calls. An operator-approved run using the actual guarded HTTPS transport must separately record safe scope and HTTP/schema evidence to attest to the observed Demo response. Effective commission and realized fee asset remain outside that verification.

## Step 02.08B.2 — LIVE_DEMO_COMMISSION_PASS

On 2026-12-04 the user reconfirmed the unchanged Spot Demo credential, revocation of exposed keys, Reading enabled, all write/trading permissions disabled and no new exposure. Fresh approval covered exactly one commission invocation, one credential load at most, one anonymous GET /api/v3/time and one HMAC-signed GET /api/v3/account/commission for BTCUSDT with recvWindow=5000 at https://demo-api.binance.com. No account request, retry, fallback or exact fee disclosure.

| Verification | Observed |
| --- | --- |
| Accounting | One load, one attempt per route, two confirmed HTTP responses |
| Demo time GET | HTTP 200, RTT 328 ms |
| Local timestamp checks | PASS, sample age 0 ms at signing and 250 ms at the final send gate |
| Signed commission GET | HTTP 200, 110 ms from the final send gate through body receipt |
| Authentication and explicit recvWindow | ACCEPTED for this observation |
| JSON, schema and symbol | PASS, BTCUSDT exact match, schedule available |
| Standard fields | Maker/taker nonzero, buyer/seller explicitly zero |
| Special and tax fields | All four fields in each group explicitly zero |
| Discount metadata | All four fields valid, account and symbol flags true |
| Engine smoke | BUY MAKER, BUY TAKER, SELL MAKER and SELL TAKER passed with synthetic 0.001 BTC and 100 USDT. Undiscounted only, discount UNRESOLVED, execution_ready false |

No Binance numeric error code and no account-specific rate values or fee amounts disclosed. Runtime RETRIEVAL_UNVERIFIED and COMMISSION_UNVERIFIED are preserved; no provenance promotion. Effective order-specific commission, fills, fee asset, discount funding, rounding and continuous connectivity remain unverified.

Windows Python 3.12.10 preflight exited 0 for CLI check-config (0.19 s wall), private client (98 passed in 0.73 s), commission parser (31 in 0.12 s), commission engine (25 in 0.18 s), full regression (956 in 5.60 s) and historical default-lock test (1 in 0.34 s). Plugin autoload and pytest cache were disabled and full regression used isolated Windows Temp. Git metadata confirmed .env exists, is ignored and is untracked.

Post-live check-config and all three blocked-transport authorization checks exited 0. The default commission call and both account/commission cross-authorization calls made zero credential loads and zero API attempts. Historical default-lock test passed again (0.33 s, exit 0). No persistent authorization, source, test or configuration changes. Historical runtime default LOCKED, order execution LOCKED and risk approval PENDING.

Step 02.09 has not started. Proposed scope is offline integration acceptance of Phase 02 coverage, redacted Demo evidence, provenance and default locks, with open execution and financial verification limitations recorded.

## Step 02.09 — PHASE_02_CONNECTIVITY_MVP_COMPLETE

Accepted on 2026-12-04. The BTCUSDT connectivity MVP covers public market-data reads on the two approved origins and bounded signed Spot Demo account and commission reads. Historical runtime defaults to LOCKED, order execution is LOCKED and risk approval is PENDING. Production execution, continuous availability and actual fill economics remain unresolved.

| Milestone | Evidence accepted | Boundary |
| --- | --- | --- |
| 02.01 | Official documentation review and endpoint/provenance contract | Reference evidence |
| 02.02–02.03B | Public REST fixture tests and live ping/time on both public origins | Two observed anonymous reads per origin |
| 02.04A–B | Decimal symbol filters and one successful live BTCUSDT ExchangeInfo read per origin | Filter enforcement and current values remain open |
| 02.05A–B | OHLCV parser and 200-row observations on 4h/1h/15m/5m, each origin | Last row closure uncertain at that stage |
| 02.05C, 02.05D.1–D.2 | Quality evaluator, service mocks and eight live DATA_READY snapshots with 199 closed candles each | Same-environment timing and freshness on sampled runs |
| 02.05D.3A–D.3D.2 | Mocked paginator, direct boundary probes, M5 maximum-page observation and two authorized live paginator runs | Exact ranges and page sizes in [DATA_CONTRACTS.md](DATA_CONTRACTS.md#step-0209--accepted-connectivity-scope) |
| 02.05E.1–E.2 | Coordinator mocks and one four-timeframe live run per origin, each 199 selected candles per interval | Same-environment common cutoff with no source mixing |
| 02.06A–C | Documented HMAC vector tests and exact query encoding, credential preflight and explicit offline loader | HMAC compatibility mode. Ed25519 migration and IP restriction capability remain separate |
| 02.07A and 02.07A-S | Scoped private client tests and credential hygiene remediation | Default denied, HISTORY_EXPOSURE_UNVERIFIED |
| 02.07B and R1–R4 | Initial/R2 rejections, offline diagnostics and UTF-8 correction, then R4 LIVE_DEMO_ACCOUNT_PASS | One SPOT snapshot with 889 validated entries and exact BTC/USDT presence. R2 rejected value remains unknown |
| 02.08A and 02.08B.1–B.2 | Commission parser and engine fixtures, signed client mocks and LIVE_DEMO_COMMISSION_PASS | Observed BTCUSDT schedule and four calculation-only estimates. Runtime provenance unchanged |

The existing README still describes the starter stage. It was reviewed and lies outside this step's approved edit scope. The accepted scope and current phase status are recorded here, in DATA_CONTRACTS and in ROADMAP.

### Outstanding verification register

| Future phase or gate | Open items and dependencies |
| --- | --- |
| 03 and 09 | Permanent research-data source policy, approved warm-up length and upstream quality-policy provenance. Obtain independently checkable point-in-time historical availability and validate data sufficiency before backtests. Keep the four-interval and per-origin evidence boundaries. |
| 04–06 and 09 | Validate regime/outlook, strategy thresholds, campaign logic and historical performance out of sample. Available campaign capital requires current balances, reserved funds, fees and approved risk limits. Operator-confirmed API permissions and observed asset presence provide neither capital nor risk approval. |
| 05 and 07, before strategy uses retrieved fees | Design controlled runtime commission provenance, freshness and invalidation. Establish fee-asset valuation, actual fill commission and effective discount from separately authorized evidence. Check order precision, fee rounding and current filters on the approved environment before order submission. |
| 08 and 11 | Risk approval is pending. Demo order submission, exchange filter enforcement, partial fills, cancellation, idempotency and order reconciliation require separate gates and controlled write authorization. |
| 11–12 | Verify recovery and restart with orders/fills, sustained connectivity and clock reliability, scheduler failure handling and continuous operation. |
| 13 | Verify dashboard and Telegram against read-only evidence and isolate notification failures. |
| 15 and later | Production execution readiness remains outside this project MVP and requires a separate scope and approval. |

### Phase 03 handover

03.01 EMA stays OFFLINE_PASS. Current coordinator requests 200 raw candles per timeframe and typically selects 199 closed candles in the recorded snapshots. EMA 200 needs at least 200 eligible candles to initialize. Additional warm-up history is not approved. Market data readiness and indicator readiness are separate. Review quality-policy provenance because the adapter requires the original policy from the caller. Historical point-in-time availability and the permanent research-data source are undecided.

Recommend starting 03.02 True Range and ATR separately, followed by 03.03 RSI and 03.04 DMI/ADX. These indicators can share the existing validated input, Decimal precision and causal alignment conventions. They can be grouped only if the approved objective, required seeding and warm-up tests, and file limit fit. No additional indicators were implemented.

### Acceptance validation

Windows venv Python 3.12.10. All commands ran offline. Pytest plugin autoload and cache were disabled and full regression used isolated Windows Temp.

| Check | Result | Exit |
| --- | --- | --- |
| CLI check-config | PASS, 0.20 s wall time | 0 |
| Existing account, commission and historical authorization/scope cases | 29 passed in 0.75 s | 0 |
| Full regression | 956 passed in 5.62 s | 0 |
| Git path metadata | .env exists, ignored and untracked. History counts: .env.example 1, .env 0 across reachable refs | 0 |
| git diff --check and git status --short | Completed without emitting raw credential patches | 0 |

No Binance API request, credential access, historical acquisition or source/test/configuration change in 02.09. Hashes matched all 39 checked source, test and configuration files. Existing fixture guards and authorization tests support network and secret isolation for the exercised code paths. The acceptance result applies to connectivity only. Runtime commission states remain RETRIEVAL_UNVERIFIED and COMMISSION_UNVERIFIED.

## Steps 03.02–03.04 — CORE_INDICATORS_OFFLINE_PASS

Reviewed StockCharts on 2026-12-04. The project uses Wilder arithmetic seeds with explicit candle alignment; matching another implementation requires the same initial history, seed indices and zero handling. StockCharts' chart examples use additional history for convergence. Those example history lengths do not define project readiness thresholds. [True Range](https://chartschool.stockcharts.com/table-of-contents/technical-indicators-and-overlays/technical-indicators/true-range) · [ATR](https://chartschool.stockcharts.com/table-of-contents/technical-indicators-and-overlays/technical-indicators/average-true-range-atr) · [RSI](https://chartschool.stockcharts.com/table-of-contents/technical-indicators-and-overlays/technical-indicators/relative-strength-index-rsi) · [ADX and DMI](https://chartschool.stockcharts.com/table-of-contents/technical-indicators-and-overlays/technical-indicators/average-directional-index-adx)

| Series | Seed and recurrence | Minimum closed candles / first zero-based index | Period 14 alignment |
| --- | --- | --- | --- |
| TR | First high minus low. Then max of spread and absolute gaps from prior close | 1 / 0 | Candle 1 |
| ATR | Mean of N TR observations, including the first candle. Wilder average update | N / N-1 | Candle 14 |
| RSI | Mean gain and loss over N transitions, followed by Wilder average updates and 100 - 100/(1 + gain/loss) | N+1 / N | Candle 15 |
| Raw +DM and -DM | From adjacent candle highs/lows; only the larger positive movement survives. Ties and inside bars give zero | 2 / 1 | Candle 2 |
| +DI, -DI, DX | Sum N transition-aligned TR/+DM/-DM observations, then Wilder summed updates. DI is 100 times smoothed DM divided by smoothed TR. DX is 100 times absolute DI difference divided by DI sum | N+1 / N | Candle 15 |
| ADX | Mean of first N initialized DX values, followed by Wilder average updates | 2N / 2N-1 | Candle 28 |

Shared smoothing updates an average as (previous * (N-1) + current)/N and a sum as previous - previous/N + current. Arithmetic uses an isolated 50-significant-digit Decimal context with ROUND_HALF_EVEN and no exchange tick rounding. Intermediate operations can round and convergence depends on seed history. RSI is 100 with gains and no losses, 0 with losses and no gains, and 50 when both are zero. The last case is a project neutral convention. Zero smoothed TR yields zero DI and zero DI sum yields zero DX. A flat ATR can be zero. Uninitialized points are None. ADX quantifies strength and produces no direction classification.

Wilder indicators reuse the original quality-approved candle objects and cutoff, and validate positive finite OHLC and open/close bounds before calculation. IndicatorResult uses minimum required candles to align seeds and report valid values independently of period length. DmiResult exposes separate raw movements, DI and DX results with independent readiness. Warm-up is configurable or explicitly unset. Caller-supplied quality policy remains unauthenticated and numerical causality does not verify historical point-in-time availability. The 199-candle tests are integration evidence. Strategy warm-up and EMA 200 acquisition remain separate.

Independent hand and rational references verified the TR gap example 4/6/7/3, ATR period-2 5/6/4.5, RSI period-2 200/3, 800/9 and 800/17, and transition-based period-2 ADX seed 25 followed by 32.5. Prefix and future-suffix revision tests verified all Wilder series. Existing EMA expectations were unchanged.

| Offline validation on Windows Python 3.12.10 | Result | Exit |
| --- | --- | --- |
| CLI check-config | PASS, 0.17 s wall | 0 |
| 03.02 ATR_OFFLINE_PASS | 3 targeted passed in 0.22 s | 0 |
| 03.03 RSI_OFFLINE_PASS | 7 targeted passed in 0.23 s | 0 |
| 03.04 DMI_ADX_OFFLINE_PASS | 4 targeted passed in 0.22 s | 0 |
| Cross-indicator checks | 20 passed in 0.33 s | 0 |
| Existing EMA | 50 passed in 0.45 s | 0 |
| Candle Quality | 63 passed in 0.26 s | 0 |
| Multi-Timeframe Coordinator | 56 passed in 1.26 s | 0 |
| Full regression | 990 passed in 5.00 s, includes all 956 existing tests | 0 |

Pytest plugin autoload and cache were disabled, with isolated Windows Temp for regression. Synthetic tests guarded DNS, sockets, credential environment values, dotenv and data acquisition, and checked for hidden clock access in indicator calculation. No Binance requests, credentials or runtime activation. Phase 02 connectivity acceptance and commission provenance remain intact. Historical runtime default LOCKED, order execution LOCKED and risk approval PENDING.

Step 03.05 has not started. Proposed scope is offline causal market structure from the existing validated candle input, with explicit swing confirmation timing, unchanged provenance and cutoff, and independent tests that distinguish a confirmed swing from an unconfirmed candidate. No trading signals.

## Step 03.05 — MARKET_STRUCTURE_OFFLINE_PASS

Implemented strict-window market structure for validated BTCUSDT 4h, 1h, 15m and 5m inputs. Defaults are two left and two right candles as research settings. Positive integer validation rejects booleans. The engine uses original eligible candles and the approved cutoff, with full OHLC validation, and retains separate candidate and confirmed event tuples. See [DATA_CONTRACTS.md](DATA_CONTRACTS.md#step-0305--causal-market-structure-contract).

Only completed right windows produce confirmed events. The pivot and confirmation indices and open/close timestamps are distinct. The modeled availability includes the inclusive close boundary plus the applicable close grace. Exact same-side comparisons yield INITIAL, HH, LH, EH, HL, LL or EL. Equal neighboring values disqualify that side of a pivot. The engine preserves consecutive same-side pivots and both sides of a simultaneous pivot, with intrabar order unknown.

Independent fixtures verified the ordered INITIAL high, INITIAL low, HH, HL, LH, LL, EH, EL labels and consecutive same-side events. An asymmetric one-left/two-right fixture verified the pending candidate one millisecond before eligibility and confirmation exactly at the boundary. Prefix and future-revision checks compared confirmed histories by modeled availability. A separate fixture demonstrated invalidation of an unresolved candidate on a right-side tie. Valid empty histories and insufficient structure history have distinct reasons. Strategy readiness is always false.

| Offline validation on Windows Python 3.12.10 | Result | Exit |
| --- | --- | --- |
| CLI check-config | PASS, 0.17 s wall time | 0 |
| Market Structure | 32 passed in 0.29 s | 0 |
| Existing EMA | 50 passed in 0.42 s | 0 |
| Existing Wilder indicators | 34 passed in 0.33 s | 0 |
| Existing Candle Quality | 63 passed in 0.23 s | 0 |
| Existing Multi-Timeframe | 56 passed in 0.96 s | 0 |
| Full regression | 1022 passed in 5.10 s, including all 990 prior tests | 0 |

All fixtures were synthetic. Guards covered DNS, socket calls, dotenv, credential environment access, acquisition services and private calls. Pytest plugin autoload and cache were disabled with isolated Windows Temp for regression. Existing source, test and configuration hashes matched. No Binance API access or runtime activation. Phase 02 remains PHASE_02_CONNECTIVITY_MVP_COMPLETE. Historical runtime default LOCKED, order execution LOCKED and risk approval PENDING.

Caller-supplied quality-policy provenance and historical point-in-time availability remain open. Step 03.06 has not started. Proposed scope is offline price-zone clustering based on events visible at the requested cutoff, with an explicit tolerance policy, and relative volume from validated OHLCV using a documented historical lookback. No market-regime classification, order logic or live acquisition.

## Step 03.06 — PRICE_ZONES_VOLUME_OFFLINE_PASS

### Price Zones — PRICE_ZONES_OFFLINE_PASS

`analyze_price_zones(validated_input, structure_result=structure, atr_result=atr, policy=ZonePolicy())` produces a research snapshot for BTCUSDT in 4h, 1h, 15m or 5m. It retains the original IndicatorInput, including candle objects, source, exact cutoff, close grace, quality result and supplied quality policy. The shared OHLC preflight rejects invalid, mixed, ineligible, incomplete or future candle input. The structure result must refer to the same original quality result, have a matching quality policy and reproduce the canonical structure from the supplied candle sequence and swing policy. Duplicate (side, pivot index) identities and invalid swing prices are rejected. The current ATR result does not carry source candle objects. The engine calculates canonical Wilder ATR on the exact validated sequence and compares the complete supplied result with it, including source metadata, cutoff, timestamps, initialization and values. It only uses the canonical latest point. Numerically identical ATR results cannot establish the original producer's candle lineage. Caller-supplied quality-policy authenticity also remains open.

The frozen research defaults are lookback_bars=100, atr_period=14, atr_tolerance_multiplier=Decimal("0.5"), min_confirmed_swings=2 and max_zones_per_side=5. Integer fields must be positive and cannot be booleans. The multiplier must be a finite nonnegative Decimal. The full configured lookback must be present. Eligible swings are confirmed events available by the cutoff with pivot index in the final N eligible candle slots. Confirmation inside the lookback alone is insufficient. Numerical tolerance is latest aligned ATR times the multiplier in the local 50-digit Decimal context. Zero ATR is valid and implies only exactly equal prices can cluster. Indicator warm-up approval is separate from numerical availability.

Cluster the highs and lows separately. Sort by ascending price, pivot open timestamp and pivot index. Each successive member must fit within tolerance of the cluster minimum, with inclusive comparison, so neighboring distances cannot chain wider clusters. The comparison rounds spans upward at the working precision. A zone preserves support/resistance candidate type, exact member extrema, Decimal arithmetic mean, width, event membership and count, earliest/latest pivot opens, latest member confirmation availability, source, policy, cutoff, ATR and tolerance. Rank by descending member count, descending latest confirmation availability and ascending minimum then maximum price. Apply the side limit after qualifying clusters and report per-side qualified counts and truncation. The ranking is a deterministic research ordering. Optional current-price relationship is deferred.

The result distinguishes invalid input or policy, incompatible provenance, invalid swing events, missing or invalid ATR, insufficient lookback, no eligible confirmed swings, no qualifying clusters, Decimal failure and available research zones. Empty outcomes yield no fabricated zones. Historical reconstruction requires the same initialization history, cutoff, policy and eligible prefix. The caller supplies the aligned prefix when starting with a longer observation history. Later snapshots can change as swings confirm, pivots expire, ATR changes and clusters are recomputed. Confirmation availability is modeled by the structure engine and is separate from historical publication or ingestion. Strategy and execution readiness are always false.

### Relative Volume — RELATIVE_VOLUME_OFFLINE_PASS

`calculate_relative_volume(validated_input, period=20, policy=IndicatorPolicy())` uses the shared OHLC/cutoff/source preflight and retains the original IndicatorInput for validated calculations. Every base_volume must be a finite nonnegative Decimal. BTCUSDT uses BTC; quote volume does not enter the calculation. For candle t, baseline is the mean base volume of candles t-N through t-1. The ratio is current base volume divided by that baseline. The local 50-digit ROUND_HALF_EVEN context matches the existing Wilder settings. Before index N, baseline and RVOL are unavailable because of insufficient candles. A zero baseline yields ZERO_VOLUME_BASELINE and an unavailable ratio for that point. A zero current volume with positive baseline yields zero. Later positive baselines resume calculation.

Each point retains open/close timestamps, base volume, baseline, value, reason, availability and warm-up status. Initialization means a preceding window exists, including zero-baseline windows. Optional additional warm-up counts elapsed candle slots from that first window. Latest numerical availability and completion of the supplied research warm-up are separate. Strategy and execution readiness are false. The result retains period, base-volume unit, input count, source and cutoff. Appending or revising future values does not change earlier points.

### Offline acceptance

Independent fixtures cover known extrema and centers, separate sides, exact boundaries, anti-chaining, equal prices and zero ATR, ranking and limits, pivot cutoff and lookback, mismatched histories and as-of reconstruction. RVOL fixtures verify volumes 2, 6, 12, 9 with period 2 yield baselines 4 and 9 and ratios 3 and 1. They also exercise zero-baseline recovery and first initialization at candle 21. Both engines were tested on all four timeframes under guards against DNS, sockets, acquisition, credential reads and dotenv opens.

| Validation on Windows Python 3.12.10 | Result | Exit |
| --- | --- | --- |
| CLI check-config | OFFLINE_CONFIG_PASS | 0 |
| Price Zones | 25 passed | 0 |
| Relative Volume | 22 passed | 0 |
| Market Structure | 32 passed | 0 |
| EMA | 50 passed | 0 |
| Wilder indicators | 34 passed | 0 |
| Full offline regression | 1069 passed in 5.67 s, including all 1022 baseline tests | 0 |

Pytest ran with plugin autoload and cache provider disabled and per-suite Windows Temp isolation. An initial sandboxed full-suite attempt exited 1 because pytest lacked access to its Temp fixtures. The offline rerun with Temp access passed. Four files were added and only this phase status file was modified. No Binance API requests, credential access or data acquisition were performed. Phase 02 remains PHASE_02_CONNECTIVITY_MVP_COMPLETE. Commission runtime remains unverified for execution. Historical runtime default is LOCKED, order execution is LOCKED and risk approval is PENDING.

Proposed Step 03.07 is offline multi-timeframe analysis integration. It would align existing outputs at the validated common cutoff for H4, H1, M15 and M5, retaining per-timeframe provenance and missing-output reasons. It has not started.

## Early Demo UAT — EARLY_DEMO_UAT_OFFLINE_PASS

The working tree already contained Step 03.06 with a 1,069-test baseline. The read-only dashboard scope covers the accepted public coordinator and candle validation, account and commission display projections, EMA, Wilder indicators, and market structure. Existing formulas, request limits, and private authorization contracts are unchanged. Price Zones and Relative Volume are outside this dashboard scope.

Run from the workspace with `$env:PYTHONPATH = (Join-Path (Get-Location).Path 'src')` and `.\.venv\Scripts\python.exe -B -m trading_bot.demo_uat --port 8765`. The standard-library server listens only on 127.0.0.1 and prints an alternate loopback URL if the requested port is occupied. The default is a deterministic synthetic feed through the accepted coordinator and analyzer stack. Use `--empty` to see the unavailable state. The chart and timeframe navigation operate on the prebuilt in-memory JSON snapshot. HTTP GET and browser refresh only read local resources. The dashboard projects status, observation metadata and safe reason codes. The balance projection defaults to hidden and allows only exact BTC and USDT balances when the caller explicitly opts in. Commission provenance and verification labels are carried through without exposing fee rates.

Offline evidence on Windows Python 3.12.10 includes CLI configuration exit 0, eight targeted tests passed in 1.17 s and 1,077 full regression tests passed in 6.24 s, both pytest runs exit 0. Plugin autoload and the cache provider were disabled and Windows Temp was isolated. The mocked public coordinator used four time and four kline operations with 200 raw candles per timeframe. The dashboard displayed 199 eligible closed candles in each of H4, H1, M15 and M5. EMA 20/50, ATR 14, RSI 14, +DI, -DI and ADX 14 were timestamp-aligned research outputs. EMA 200 stayed unavailable. Swing confirmation and modeled availability were checked separately from unconfirmed candidates. Mocked account and commission each used one synthetic credential load and two transport calls. Tests checked balance opt-in, missing values, payload and credential redaction, invalid market input, loopback-only routes and Windows port fallback.

Headless Chrome automation verified the chart pixels, all four timeframe views, indicator and swing display against the snapshot, the unavailable state and absence of browser console errors. The dashboard used loopback resources only and timeframe selection made no HTTP requests. The screenshot was synthetic and held no account amounts. In-app browser automation was unavailable during this run. No Playwright dependency was added.

Actual Binance operations and credential loads were both zero. The startup command is offline only. Live orchestration and on-exchange UAT await new explicit authorization for the single Demo coordinator, account and commission invocations, with 12 attempts and two credential loads maximum and zero retries, fallbacks or order requests. Local display of actual BTC and USDT amounts requires separate explicit permission. Phase 02 acceptance is unchanged. Historical runtime is LOCKED, order execution is LOCKED and risk approval is PENDING.

## Early Demo UAT — EARLY_DEMO_UAT_PASS

The operator confirmed the existing read-only credential and approved one Demo-only live invocation of each component. The market coordinator completed eight operation attempts and validated 199 closed candles in each of H4, H1, M15 and M5. Account and commission each completed two attempts and returned HTTP 200 for the signed endpoint with validated output. The total was 12 operation attempts and two credential loads, with no retries, fallback, order operations or polling. Commission provenance remains RETRIEVAL_UNVERIFIED and execution verification remains COMMISSION_UNVERIFIED.

The live process serves a single fixed in-memory snapshot on http://127.0.0.1:8767. The operator approved loopback display of BTC and USDT balances and symbol-level commission data. These fields are absent from console diagnostics and this record. Headless Chrome verified all four timeframes, rendered candles, indicator availability, account and fee projections, lock labels, and a reload that accessed only loopback resources. An initial UI check used an overly narrow numeric format assertion. The corrected check compared the displayed private fields to the in-browser snapshot without emitting the values. No live screenshot was captured.

CLI configuration and nine targeted tests passed. The full offline suite passed 1,078 tests in 8.09 s. Historical runtime remains LOCKED, order execution remains LOCKED and risk approval remains PENDING. An offline default startup or browser refresh does not contact Binance. Running the live startup again creates another observation and requires a new approved invocation.

## Step 03.07A — MULTI_TIMEFRAME_ANALYSIS_OFFLINE_PASS

Implemented a deterministic four-timeframe analysis snapshot using the existing candle and analysis contracts. Each frame retains its original eligible candles and validated cutoff metadata. All EMA, ATR, RSI, DMI/DX/ADX, market structure, Price Zones and RVOL outputs are produced internally. The engine recomputes the coordinator's timing evidence and never accepts caller-calculated indicator results. The caller still supplies the original candle quality policy, and upstream policy authenticity and historical ingestion time remain unverified. See [DATA_CONTRACTS.md](DATA_CONTRACTS.md#step-0307a--integrated-multi-timeframe-research-snapshot).

Synthetic 199-candle fixtures produced four frames with aligned EMA 20/50, ATR, RSI, DMI/DX/ADX and RVOL. EMA 200 remained INSUFFICIENT_CANDLES on all four frames. Synthetic 200- and 240-candle fixtures initialized EMA 200 on candle 200 with POLICY_UNSET and no strategy readiness. Fixtures verified qualified support and resistance at 94 and 106, legitimate empty swings and zones, explicit zero ATR/ADX, undefined zero-baseline RVOL, same-cutoff zone reproducibility, and causal indicator and swing behavior under longer history. Rejected inputs included a forged cutoff, copied history, and forming candles inserted into the selected dataset.

| Windows Python 3.12.10 offline validation | Passed | Exit |
| --- | --- | --- |
| CLI check-config | OFFLINE_CONFIG_PASS | 0 |
| Integrated analysis | 22 | 0 |
| EMA | 50 | 0 |
| Wilder | 34 | 0 |
| Market Structure | 32 | 0 |
| Price Zones | 25 | 0 |
| Relative Volume | 22 | 0 |
| Multi-Timeframe Coordinator | 56 | 0 |
| Full regression | 1100 in 8.71 s | 0 |

Full regression includes the actual 1078-test workspace baseline, including the earlier 1069 baseline plus Early Demo UAT tests. Pytest plugin autoload and cache were disabled and the suites used isolated Windows Temp. Integrated tests guard network, dotenv and credential environment access. They also verify the analysis path with acquisition, private clients and clock reads disabled. No exchange requests, credential access, trades or changes to the existing Dashboard occurred. Phase 02 remains PHASE_02_CONNECTIVITY_MVP_COMPLETE. Historical runtime LOCKED, order execution LOCKED, risk approval PENDING and commission execution readiness false.

Proposed Step 03.07B is an offline history and warm-up contract review. Establish per-component initialization versus research warm-up requirements and test separately sourced, sufficient closed histories under the existing acquisition locks and limits. Keep strategy warm-up unapproved until there is independent reference evidence and a separate decision. A later Dashboard MVP can adapt the typed snapshot into the existing loopback server to render charts, EMA overlays, summary, swing and zone markers, volume, RVOL and reason codes. The existing account and commission projections remain separate. Neither follow-up has started.

## Step 03.08A — DASHBOARD_INTEGRATION_OFFLINE_PASS

The existing loopback Dashboard now projects the accepted 03.07A MultiTimeframeAnalysisSnapshot through demo_uat.py and dashboard.html. The standard-library HTTP server and static snapshot routes are unchanged. Each timeframe shows the closed OHLCV chart with EMA overlays, base volume in BTC, latest aligned EMA/ATR/RSI/+DI/-DI/DX/ADX/RVOL values and reasons, confirmed swing markers at the first closed slot at or after modeled availability, distinct unconfirmed candidates, and qualified zone bounds. Source, common cutoff and market observation time are distinct. EMA 200 remains INSUFFICIENT_CANDLES at 199 eligible candles and numerical research values retain WARMUP_POLICY_UNSET. Missing or undefined values remain unavailable and legitimate zero values remain numeric.

SYNTHETIC, UNAVAILABLE and BLOCKED snapshots are distinct. A live-origin snapshot is a one-time observation and the browser marks it STALE after the configured maximum snapshot age from the market observation, or if the browser clock precedes that observation. The local freshness timer makes no HTTP requests. Account and commission use existing read-only projections with opt-in for exact BTC/USDT balances and commission rates. Private account data was unavailable in this step's browser run. Commission readiness remains unverified for execution.

Verified startup from the workspace using the existing Python 3.12.10 venv, PYTHONPATH pointing to src, and module trading_bot.demo_uat with --port 8768. The synthetic UI listened at http://127.0.0.1:8768. A separate --empty startup at port 8769 was tested. Playwright verified all four tabs, one navigation group, EMA 200 and RVOL labels, price zone presence and unavailable account values. Headless Chrome also verified canvas drawing, exact projected values and boundaries, confirmed swing placement, freshness states using browser-only fixtures, local-only refresh and no browser console errors. A synthetic screenshot was captured. No Binance requests, credential loads, dependency additions or order operations occurred.

CLI check-config exit 0. Existing Dashboard 9 passed, new Dashboard integration 4 passed, Integrated Analysis 22 passed and full regression 1104 passed in 15.09 s, all exit 0. Pytest used isolated Windows Temp, disabled plugin autoload and disabled the cache provider. The 1069 to 1078 baseline increase is explained by nine Early Demo UAT cases in tests/test_demo_uat.py, including three parameterized invalid market cases. Step 03.07A added 22 cases to reach 1100. Git history does not contain a separate commit for the UAT test file. Only the expected indicator inventory assertion was expanded in that suite.

Phase 02 remains PHASE_02_CONNECTIVITY_MVP_COMPLETE. Historical runtime LOCKED, order execution LOCKED and risk approval PENDING. Step 03.07B is deferred. Proposed 03.08B requires a separate explicit authorization for one BTCUSDT Demo coordinator invocation with four anonymous time GETs and four kline GETs at 200 raw candles each, one account invocation with one time GET and one signed account GET, and one commission invocation with one time GET and one signed BTCUSDT account/commission GET. The ceiling is 12 attempts and two credential loads, with zero retry, fallback, polling or order operations. Prior approvals do not carry over.

Scope verification used the pre-step and final Git inventories and the explicit write paths. The pre-step hash capture was unavailable after the session changed, so no before/after hash comparison is claimed. The Playwright-generated repository snapshot was removed after verification.

## Step 03.08B — LIVE_DEMO_DASHBOARD_UAT_PASS

On 2026-12-07 the operator confirmed the unchanged read-only Demo credential and revocation status, approved one bounded invocation at https://demo-api.binance.com, and authorized local-only BTC/USDT balance and commission display. Preflight used Python 3.12.10 and verified the dotenv file exists, is ignored and is untracked through metadata only. CLI check-config succeeded. The Dashboard and Integrated Analysis suites passed 35 tests and full offline regression passed 1,104 in 9.03 s, exit 0, using isolated Windows Temp with plugin autoload and cache disabled.

The BTCUSDT coordinator completed eight attempts and eight confirmed HTTP responses, returning 199 eligible closed candles each on 4h, 1h, 15m and 5m. Account and commission each completed two attempts and two confirmed HTTP responses, including HTTP 200 for each signed GET. Total was 12 attempts, 12 confirmed responses and two credential loads. There were zero retries, fallbacks, polling calls or order requests. Market, account and commission observations were 2026-12-07 09:19:13.106, 09:19:13.996 and 09:19:14.635 respectively in ICT. No private account amounts, fee rates, credentials or raw responses are recorded here. Commission remains RETRIEVAL_UNVERIFIED and COMMISSION_UNVERIFIED for execution.

The one-time snapshot used the existing local server at http://127.0.0.1:50704 after binding at the preferred port 8768 was unavailable. Playwright verified the four timeframes, candle and EMA canvas rendering, values and missing indicators, causal swing markers, zone boundaries or explicit empty results, approved balances and fee projections, discount status, the three independent observation clocks and freshness transitions, lock indicators, and local-only reload without console errors. The browser check returned booleans only. No private screenshot was saved. Expired data remains visible as a prior observation with STALE status. Reload never reacquires Binance data.

Strategy and execution readiness are false. Historical runtime remains LOCKED, order execution remains LOCKED and risk approval remains PENDING. Phase 02 acceptance is unchanged and 03.07B remains deferred. The snapshot is in memory and terminates with the process. A fresh observation requires a separate approval; this authorization has been consumed.

## Step 03.08D — CONTROLLED_REFRESH_OFFLINE_PASS

The existing loopback Dashboard now offers Start Monitor, Stop Monitor and Refresh Market in explicit --synthetic-monitor mode. MarketMonitor uses the existing 200-raw-candle MultiTimeframeCoordinator and integrated analysis through the in-memory synthetic transport. The monitor starts STOPPED with no acquisition. Its states are STOPPED, RUNNING, REFRESHING, STOPPING and BLOCKED. Displayed market freshness is independent from the scheduler, account and commission. Account and commission observations are carried forward without new requests.

The synthetic session grant is in memory and scoped to public Demo BTCUSDT on 4h, 1h, 15m and 5m. It expires after 20 minutes and allows at most three cycles and 24 simulated API attempts. The controller reserves capacity for all eight possible operations before starting a cycle, charges reported attempts, and conservatively charges eight when accounting is unavailable. At most one cycle may run. The default timer aligns to the next 300-second boundary plus existing close grace, and manual refresh postpones the next scheduled opportunity by at least one interval. Injected clocks and timers make scheduler tests deterministic. Stop cancels pending callbacks, prevents new acquisitions, and discards a result if a cycle was already in flight. The in-flight cycle finishes and remains counted. Failure, rate limiting, invalid accounting, clock uncertainty, expiry and exhausted budgets stop scheduling. Material failures remain latched for that session. No retry or fallback is available.

A verified result atomically replaces the serialized in-memory market view, while a failure retains the previous valid snapshot and records a safe reason. Freshness continues to expire independently. The existing HTTP server binds to 127.0.0.1. Control POSTs require the exact local Host and Origin and a per-server token. GET routes only read state. The browser polls the local state endpoint in monitor mode and never schedules exchange requests. Static and one-shot modes expose no active monitor controls. No actual market or private API was called, and no credential or dotenv was accessed.

On Windows Python 3.12.10, CLI check-config and the test suites all exited 0. Refresh controller 19, existing Dashboard 9, Dashboard integration 4, Integrated Analysis 22, Multi-Timeframe Coordinator 56 and full regression 1,123 passed. Full regression took 13.00 s and includes all 1,104 baseline tests. Pytest autoload and the cache provider were disabled, with isolated Windows Temp. The synthetic monitor started at http://127.0.0.1:8771. Playwright verified start, stop, manual refresh, eight simulated attempts, 199 displayed closed candles, transition to synthetic stale status and a GET-only reload that did not increment the cycle count. All browser requests were loopback, with zero console errors.

Phase 02 acceptance remains unchanged. Historical runtime LOCKED, order execution LOCKED, risk approval PENDING, strategy readiness false and execution readiness false. A later explicitly authorized live gate may propose exactly three refresh cycles, each capped at eight anonymous GET operations, with at most 24 attempts against the Demo public time and klines routes for BTCUSDT. Require a finite authorization expiry and automatic stop at exhaustion. Zero credential loads, private requests, order calls, retries or fallbacks. Live adapter wiring and authorization remain outside this step.

## Step 03.08E — Live public monitor adapter

Offline adapter acceptance is LIVE_MONITOR_ADAPTER_OFFLINE_PASS. The live monitor uses the established Demo public client, MarketDataService, four-timeframe coordinator and integrated analysis. A transport wrapper admits only the exact anonymous time and BTCUSDT klines request sequence with the existing 200-row limits. Each cycle reserves eight attempts and records actual dispatches and complete HTTP responses separately. Authorization is in memory, uses a monotonic expiry and does not cross modes or process restarts. A stop or deadline reached in flight prevents the next request and discards the late snapshot. A reported HTTP response count is a count of completed bounded transport responses. No private client or credential loader participates.

Windows Python 3.12.10 preflight passed CLI check-config, 119 targeted tests and 1,132 full regression tests in 13.26 seconds. This preserves all 1,123 baseline tests. Pytest used the existing virtual environment with plugin autoload and cache provider disabled and Windows Temp isolation. Mocked tests covered three cycles on a shared budget, exact URLs and headers, no GET-triggered acquisition, rejection of synthetic or overbroad grants, and stop or expiry between requests. The default startup remains offline.

### Live UAT — CONTROLLED_LIVE_MONITOR_UAT_PASS

The user approved one 20-minute session for BTCUSDT at https://demo-api.binance.com with one manual then two scheduled cycles, fixed four timeframes and 200 raw candles per timeframe. Activated 2026-12-07 09:57:10.038 ICT with authorization deadline 10:17:10.038 ICT. Startup at http://127.0.0.1:8772 reported STOPPED and zero attempts. Live cycles ran against the actual clock.

| Cycle | Start ICT | Observation ICT | Common cutoff ICT | Attempts / confirmed HTTP |
| --- | --- | --- | --- | --- |
| 1 manual | 09:57:28.532 | 09:57:31.490 | 09:57:31.696 | 8 / 8 |
| 2 scheduled | 10:05:05.036 | 10:05:07.950 | 10:05:08.143 | 8 / 8 |
| 3 scheduled | 10:10:05.033 | 10:10:08.117 | 10:10:08.286 | 8 / 8 |

Each cycle published a complete validated snapshot with 199 closed candles on H4, H1, M15 and M5. The monitor stopped scheduling at 3 cycles and 24 attempts with CYCLE_LIMIT_REACHED. A fourth local refresh POST returned HTTP 409 and left the ledger unchanged. Authorization expiry was tested offline; live ended earlier due to budget exhaustion. No credential loads, private requests, order operations, retries or fallbacks occurred.

Playwright verified the LIVE_DEMO label, four timeframe views, aligned research indicators and EMA 200 insufficiency, the second and third cutoff replacements, budget counters, disabled controls at exhaustion, and loopback-only navigation and reload with no critical console errors. The in-app browser connection was unavailable, and the existing Playwright integration provided the browser evidence. With the unchanged 30-second deadline, the two gaps between expiration and the next acquisition start were 423.546 and 267.083 seconds. This policy accurately distinguishes a prior observation, but the snapshot spends most of a five-minute cadence in STALE status. It supports research inspection without providing continuously fresh data. Dashboard remains available for the final fixed snapshot while the process runs.

Four project files changed. Phase 02 acceptance is preserved. Historical runtime LOCKED, order execution LOCKED, risk approval PENDING and strategy and execution readiness false. Proposed 03.07B is offline history and warm-up analysis using sufficient validated histories, with explicit per-indicator initialization and warm-up requirements and no limit or runtime changes. No new live session is authorized.

## Step 03.07B — HISTORY_WARMUP_RESEARCH_OFFLINE_PASS

Added an immutable research count model and an offline historical page estimator using the existing contract registry. EMA 200 requires 200 eligible closed candles to initialize and its 800-candle candidate permits 600 recursive updates. The existing 199-candle live snapshot still cannot initialize EMA 200. No indicator warm-up configuration changed. For the nine paired synthetic fixtures, 83 comparisons passed the experimental tolerance, six missed it and one RVOL comparison was undefined on both histories. The reference used 2,400 candles at the same final candle. Failures and evidence are recorded in [DATA_CONTRACTS.md](DATA_CONTRACTS.md#step-0307b--offline-history-and-warm-up-research).

Windows Python 3.12.10 CLI check-config exited 0. Final targeted results were History Requirements 44, EMA 50, Wilder 34, Market Structure 32, Price Zones 25, Relative Volume 22, Historical Pagination 126, Integrated Analysis 22 and Market Monitor 28, all exit 0. Full regression was 1,176 passed in 15.62 seconds, including all 1,132 baseline tests. Plugin autoload and cache were disabled and each run used isolated Windows Temp. The first final-gate attempt caught an ineffective Price Zones fixture whose earlier region did not vary. The corrected fixture included an earlier swing outside the candidate history and verified the intended ATR difference. Convergence FAIL cells are experimental observations checked by passing tests.

No API requests, credential access or dotenv reads were performed. The new tests reuse offline DNS, socket, credential and historical service guards. Phase 02 and 03.08E acceptance are preserved. Historical runtime LOCKED, order execution LOCKED, risk approval PENDING, strategy and execution readiness false. Proposed next step is offline same-source history assembly with overlap conflict rejection, timestamp and cutoff validation, provenance by segment, and a synthetic 800-candle handoff. No next step or live acquisition is authorized by this record.

## Step 03.07C — HISTORY_ASSEMBLY_OFFLINE_PASS

Implemented immutable history assembly and a separate integrated-analysis handover. Historical pagination evidence, original cutoff and contract, recent selected candle identity and original quality metadata remain linked to each retained candle. Identical overlaps retain both observations, while any field conflict or gap blocks the result. Rolling windows retain the latest configured number of eligible candles and report dropped leading entries, valid unchanged results and insufficient history. Failed inputs leave previously retained history untouched. No Dashboard, API client, pagination limit, indicator formula or warm-up policy changed. See [DATA_CONTRACTS.md](DATA_CONTRACTS.md#step-0307c--historical-assembly-and-analysis-handover).

Mocked coordinator and evidence-backed paginator fixtures verified 800 candles on H4, H1, M15 and M5 at one cutoff, with EMA 200 first initialized exactly at candle 200 and warm-up remaining POLICY_UNSET. Against a longer 1,000-candle fixed start at the same cutoff, the synthetic 800-candle output differed by about 0.00100632 for EMA 200 and 3.85006e-26 for ATR 14. Numerical initialization does not resolve the six prior convergence exceptions.

Windows Python 3.12.10 check-config, targeted suites and final regression exited 0. History Assembly 24, History Requirements 44, Historical Pagination 126, Candle Quality 63, Coordinator 56, Integrated Analysis 22, EMA 50, Wilder 34, Market Structure 32, Price Zones 25, RVOL 22 and Market Monitor 28 passed. The final full regression passed 1,200 in 15.17 s, including all 1,176 baseline tests. Pytest used isolated Windows Temp with plugin autoload and cache provider disabled. Intermediate checks corrected fixture setup and enum identity comparisons across existing public provider module reload tests. The combined module reload and Assembly verification passed 25 tests.

No API calls, credential access, dotenv reads or historical runtime activation occurred. DNS/socket and credential access were guarded; retrieval tests used injected synthetic transports. Phase 02 and prior live UAT evidence remain unchanged. Historical runtime LOCKED, order execution LOCKED, risk approval PENDING, strategy and execution readiness false. No future live acquisition is authorized.

## DEMO_TRADING_EXECUTION_MVP — DEMO_EXECUTION_MVP_OFFLINE_PASS

Product priority is one BTCUSDT Spot Demo round trip: BUY, fills, campaign inventory, SELL, reconciliation and net P&L where fees are valued. Defer historical bootstrap and rolling live history integration, EMA 200 warm-up promotion, additional indicators, Dashboard cosmetic work, news, macro, AI and Telegram. Step 03.07C was already accepted and remains preserved. The actual prior regression baseline was 1,200, including the 1,176 cited before that step.

The isolated execution session constructs and HMAC-signs MARKET BUY with quoteOrderQty, MARKET SELL with quantity, POST order/test, POST order, GET order by original client ID, GET myTrades by exchange order ID and GET openOrders scoped to BTCUSDT. Its only sender and time source are injected. There is no live network transport, credential loader, CLI or Dashboard order route for this execution workflow. Default execution and global risk locks remain unchanged. Offline authority is explicit, Binance Spot Demo only, up to 20 minutes, a single campaign and at most 10 USDT including reserved quote fees. Request budgets are persistently reserved for a public time request and one signed request per operation. A pre-dispatch freshness and timing check runs again before the injected sender.

The SQLite journal commits unique client order IDs and one submission slot per side before dispatch, including when a response may never arrive. Timeouts, malformed or ambiguous responses retain UNKNOWN and block new orders. No resubmission or automatic retry is available. Terminal order identity and cumulative quantities must agree with complete reconciled fill totals, including fees and trade IDs. If the bounded trade list cannot reconcile expected totals, stop and preserve prior confirmed information. Actual fill fees are used once. BTC fees affect net owned inventory, USDT fees affect quote cash flow, and unvalued third-asset fees withhold realized P&L. Residual inventory and unresolved order outcomes prevent labeling the round trip closed. The SELL leg is limited by net campaign BTC, current free balance, base fee allowance, quantity steps and applicable notional rules. Unknown or unsupported filter evidence blocks submission. The simulated filter inputs and order book bounds do not guarantee live execution prices, fee rates or budget feasibility.

CLI check-config exited 0 on Windows Python 3.12.10. The focused execution/private/auth/symbol/commission suites passed 282 tests and full regression passed 1,224 in 18.90 seconds with all 1,200 prior tests. Pytest used isolated Windows Temp with autoload and cache disabled. No actual Binance API requests, credential loads, dotenv access or live orders occurred. Historical runtime LOCKED, order execution LOCKED and risk approval PENDING.

A separate bounded UAT integration must supply verified Demo-only TLS transport, current symbol filters, permission and account evidence, reference price and depth evidence, fee reserves and an independently approved temporary Demo risk gate. Use a dedicated Demo key with Reading and Spot Trading, with withdrawal, transfer, Margin and Futures authority disabled. The account canTrade flag alone is insufficient. The current key is read-only. Pause if the confirmed minimum notional including necessary fee headroom exceeds the 10 USDT proposed budget or if any filter or price dependency remains unresolved.

Proposed stage A, preflight with no order placement, is at most 11 requests. One each of public exchangeInfo, referencePrice and depth, then one signed account, account/commission, BTCUSDT openOrders and order/test, with one anonymous time GET for each signed request. If the reference price is unavailable or Demo does not support the route, stop and separately approve any alternative. No fallback or retry is included.

Proposed stage B, requiring new approval, is at most 34 requests. Before each of the single BUY and SELL submissions, take one Demo exchangeInfo, referencePrice and depth, and signed account, commission and openOrders observations (nine per leg with three time GETs). Each leg then has one signed order POST, one GET order by the journaled ID and one GET myTrades by exchange order ID (six per leg with time GETs). Finish with one signed account and one signed openOrders (four including time GETs). Stop on unresolved execution, insufficient or stale evidence, unavailable order capacity, or insufficient campaign-owned inventory. Do not add reconciliation polls, resubmission, cancellation or extra orders without separately scoped approval. Apply an explicit expiry and report residual BTC and actual fees. No stage is authorized by this record.

After a verified Demo round trip, MVP-02 wires manual controls to the existing loopback Dashboard and adds order history, position display, capital ledger and session controls. MVP-03 covers separately approved deterministic entry/exit, risk limits, DCA/partial TP and Hybrid SL. MVP-04 is a bounded automated Demo session with reconciliation and net P&L.

## MVP-02R — ROADMAP_EXECUTION_ALIGNMENT_PASS

Case A applies. The previous DEMO_EXECUTION_MVP is complete at its mocked offline gate. The workspace contains the order and fill models and validation in market/demo_orders.py, the injected DemoExecutionSession and SQLite ExecutionJournal in providers/binance_demo_execution.py, and tests/test_demo_execution.py. No duplicate order client or competing capital ledger was found. No source or test files changed in this review. The product sequence above is superseded by the canonical table in ROADMAP.md, with business assumptions and integration ownership in DECISIONS.md and ARCHITECTURE.md.

| Capability | Current status | Evidence or open condition |
| --- | --- | --- |
| Demo-only execution adapter | IMPLEMENTED_AND_TESTED offline; live BLOCKED | Fixed-origin signed injected transport and server time. No native trade transport, live loader, CLI or order route. |
| MARKET BUY, MARKET SELL, signed order-test | IMPLEMENTED_AND_TESTED | DemoExecutionSession.submit and test_order exercise BUY quoteOrderQty and SELL rounded BTC quantity on mock transport. |
| Current symbol filter validation | PARTIAL | validate_market_order checks supported filters and freshness of supplied evidence, balances, quantity, notional and evidence for order capacity. A live preflight and evidence for unsupported/current filters remain pending. |
| Order intent, authorization, client order ID, durable journal | IMPLEMENTED_AND_TESTED offline | Order, OfflineExecutionApproval, generated client ID, ExecutionJournal.orders and transactional reservation of the one-per-side order slot and request budget before sending. |
| Integrated risk gate | PARTIAL | Offline bounded authorization and MarketEvidence validation exist. No campaign risk state, per-intent strategy risk decisions or approved live grant. |
| Order status query, fill retrieval, partial fills and unknown submission | IMPLEMENTED_AND_TESTED within the existing offline grant | DemoExecutionSession.reconcile queries original client ID and then order-scoped trades, checks totals and preserves previous confirmed fills if the response is inconsistent. |
| Recovery after expiry or scope/budget exhaustion | PARTIAL | SQLite preserves the intent, IDs and fills. The wire path rejects expired grants and the same journal rejects a replacement grant. There is no distinct read-only recovery authority to resolve a journal after that point. |
| Duplicate order prevention | IMPLEMENTED_AND_TESTED for the one-round-trip model | Unique client ID, one slot per side and unresolved-order block serialize competing submissions and prevent blind retries following failure or restart. |
| Cancellation | NOT_IMPLEMENTED | No cancel operation. Before live use, decide the bounded behavior for active orders and STOP with existing exposure. |
| Campaign-owned BTC, actual fees, P&L and residual inventory | IMPLEMENTED_AND_TESTED for one round trip | campaign_report uses confirmed fills and the commission accounting function once. SELL is capped by owned and free BTC; dust is tracked and unvalued third-asset fees withhold P&L. |
| Capital reservation, SELL inventory reservation, weighted cost basis and campaign state | PARTIAL | BUY budget and SELL limits are checked and intent amounts are journaled with a global unresolved-order block. The round-trip report allocates weighted BUY cost to disposed BTC. There is no durable quote/base reservation ledger, multi-entry cost-basis state or persisted campaign state machine. |
| Execution tests | IMPLEMENTED_AND_TESTED | Existing 24 execution tests and related regression below. |

Re-use signer, account/symbol/commission parsers and account_fill_commission unchanged. Preserve Order and Fill identity, journaled status and trade reconciliation. Extend the existing SQLite journal and pure report math for multi-order campaign reservations and ledger projection. No incompatible core warrants replacement. Missing layers are deterministic regime and DCA intents, partial TP and Hybrid SL intents, the integrated session and STOP/recovery orchestration. All BUY and SELL decisions must enter through the same risk/order/reconciliation path.

Next implementation recommendation is MVP-03A — Campaign and Capital Ledger, offline only. In the existing journal, atomically record campaign identity, order reservations and state transitions. Reserve quote including fee allowance and base including potential BTC fees while orders are unresolved. Apply verified fills once by source/symbol/trade ID, release only proven unused reservations after terminal reconciliation, carry residual inventory and third-asset valuation status, and preserve cash/proceeds restrictions until complete reconciliation. Add a bounded, explicit read-only recovery scope for old order IDs after grant expiry or budget exhaustion; it cannot authorize a new submit. Preserve existing one-round-trip behavior and database contents through a compatible migration. Use synthetic multi-order scenarios to test partial fills, restart, expiry, duplicate fills, overspend, oversell and cost basis. Proposed five-file allocation is src/trading_bot/market/demo_orders.py, src/trading_bot/providers/binance_demo_execution.py, tests/test_campaign_ledger.py, docs/DATA_CONTRACTS.md and docs/PHASE_STATUS.md. No implementation was started. The five-entry interpretation and other strategy thresholds remain unapproved as documented in DECISIONS.md.

Windows Python 3.12.10 check-config exited 0. Execution tests 24 and related private-client, auth, symbol and commission/fee tests 258 passed. Full regression passed 1,224 in 18.29 s, exit 0. The checkpoint delta is 24 tests from 03.07C (1,176 → 1,200) and 24 from DEMO_EXECUTION_MVP (1,200 → 1,224). Pytest used Windows Temp isolation with plugin autoload and cache provider disabled. No actual API requests, credential loads, dotenv access, order-test requests or trades occurred. Observed configuration keeps execution disabled. Historical runtime LOCKED, order execution LOCKED and risk approval PENDING. Live transport wiring, current market evidence, a dedicated permission-verified Demo key, recovery behavior and separate stage approvals remain blockers before Demo trading.

## MVP-03A — CAMPAIGN_CAPITAL_LEDGER_OFFLINE_PASS

Extended the existing SQLite execution journal and order/fill models for a multi-order synthetic campaign. The deterministic 100 USDT fixture submitted two BUY and two SELL intents through the same mocked Demo execution path. It settled 17.01 USDT acquisition cost for 0.00179 BTC net, locked 7.68 USDT after partial TP, and reached CLOSED after the final reconciled SELL with 20.73 USDT total net proceeds, 3.72 USDT realized P&L and zero residual BTC. Fees were 0.00001 BTC and 0.06 USDT. A separate fixture verified that residual BTC and an unresolved third-asset fee prevent closure and valued P&L.

Intent and quote/base commitments are committed atomically. Confirmed fills reduce outstanding commitments, and terminal reconciliation releases unused capacity. Pending quote, reserved BTC and locked proceeds are separately reported. Persistent tests verified simultaneous submission rejection when appropriate, coexistence of known pending buys subject to the cap, partial and duplicate fills, conflicting IDs, stale observations, one-campaign binding, pause/resume and the legacy schema migration. The expired-grant case retained 9.018 USDT pending across SQLite reopen, then reconciled one partial and one terminal observation using a separate bounded read-only grant. The original write authority stayed expired. The 100 USDT capital, 80/20 exposure/reserve and allocation schedule used by the fixture remain research policy values only.

Windows Python 3.12.10 check-config exited 0. Campaign Ledger passed 15 tests; existing Demo Execution passed 24; fee and filter tests passed 107. Full regression passed 1,239 in 25.13 s, preserving all 1,224 baseline tests. Pytest used Windows Temp isolation, disabled plugin autoload and cache provider. An initial targeted run omitted the imported symbol fixture dependency; after correcting the fixture import, all checks passed. No actual Binance requests, actual submissions, credentials or dotenv reads occurred. Historical runtime LOCKED, order execution LOCKED and risk approval PENDING.

Next proposed scope is MVP-03B offline only: classify market regimes deterministically from available H4/H1 analysis, consume M15 context and M5 timing, and produce bounded INITIAL_BUY/DCA_BUY intent candidates with explicit skip reasons against a read-only campaign projection. Cover insufficient/stale data, unfavorable regime, allocation/reserve limits and duplicate logical entries using synthetic fixtures. Retain research thresholds as explicit unapproved policy. Suggested five-file allocation is analysis/market_regime.py, strategy/adaptive_dca.py, tests/test_adaptive_dca.py, docs/DATA_CONTRACTS.md and docs/PHASE_STATUS.md. It does not wire execution, select TP/SL targets or begin a live gate. MVP-03C and later approvals remain pending.

## MVP-03A — Trading Core configuration update

Applied the user-confirmed offline configuration without changing the accepted roadmap or execution architecture. BTCUSDT Spot Demo research uses 100 USDT campaign capital, 80 USDT maximum exposure, 20 USDT reserve, one initial BUY and up to five additional DCA BUYs, flexible 2–5 partial TP levels, full exit when necessary and Hybrid SL. The opt-in six-entry allocation candidate is 10/10/12/14/16/18 USDT, fee-inclusive. Existing stored campaign policies are preserved. No live risk thresholds were approved.

Durable BUY slot assignment separates six occupied logical entries from independently bounded submissions. A terminal reconciled zero-fill attempt frees its slot without freeing its intent identity or restoring its submission budget; an unresolved or partially filled entry retains its slot. A partial TP order pending reconciliation blocks opposing BUYs. A reconciled zero-fill partial TP does not permanently disable DCA. Once a partial TP fill is confirmed, new BUYs for this campaign are blocked and proceeds stay out of the BUY budget. Final TP and risk-exit intent locks remain intact.

Windows Python 3.12.10 check-config exited 0. The final focused suites passed 43 tests (19 campaign, 24 prior execution) and full regression passed 1,243 in 27.25 seconds including the 1,239 prior tests, exit 0. Tests verified six filled entries then blocked a seventh despite a spare attempt, included fee headroom and pending commitments, protected 20 USDT reserve, preserved partial-fill slot counting and tested a no-fill TP, confirmed TP and journal schema migration. Pytest used isolated Windows Temp with plugin autoload and cache disabled.

MVP-03B is ready to consume the candidate allocation and explicit initial-entry, spacing and invalidation requirements in DECISIONS.md. MVP-03C and the MVP-04A 60-minute research session target are documentation only. No future implementation was started. Zero API calls, credential access or orders. Historical runtime LOCKED, order execution LOCKED and risk approval PENDING.
## MVP-03B — MARKET_REGIME_ADAPTIVE_DCA_OFFLINE_PASS

Added a pure BTCUSDT Spot Demo research decision path using H4/H1 regime, M15 confirmed support and volatility, and M5 timing. The strategy consumes the existing integrated closed-candle analysis and read-only Campaign Ledger. It returns at most one slot-bound candidate with an allocation ceiling, policy version and evidence, or an explicit WAIT, BLOCKED or CAMPAIGN_INVALIDATED result. EMA200 can remain insufficient at 199 candles on all frames. See DATA_CONTRACTS.md for the numeric research policy, provenance constraints and trade-ID ordering assumption.

The six-entry synthetic scenario evaluated one INITIAL_BUY then five DCA_BUYs through the existing journal and mocked fills. Confirmed spend was 79.40 USDT, excluding any future spending, with 0.60 USDT remaining under the 80 USDT cap and the 20 USDT reserve intact. Pending reservations fit the cap, the seventh entry was blocked, and candidate identity stayed constant for the same campaign and slot across cutoffs. Separate tests covered partial fill counting, duplicate intent, stale and mixed data, unavailable timing, support failure, insufficient spacing, adverse regime and support breaks, pending SELL, confirmed partial TP, locked proceeds, UNKNOWN orders and ledger immutability.

Windows Python 3.12.10 check-config exited 0. Adaptive DCA 10, Campaign Ledger 19, Demo Execution 24 and Integrated Analysis 22 passed. Full regression passed 1,253 in 26.64 seconds, preserving all 1,243 baseline tests. Pytest used isolated Windows Temp with plugin autoload and cache disabled. No API requests, credential loads, dotenv access, order submissions to Binance or historical acquisition occurred. Historical runtime LOCKED, order execution LOCKED and risk approval PENDING.

Next proposed MVP-03C scope is offline Partial TP and Hybrid SL in src/trading_bot/strategy/exit_policy.py, src/trading_bot/strategy/adaptive_dca.py only if evidence must be extended, tests/test_exit_policy.py, docs/DATA_CONTRACTS.md and docs/PHASE_STATUS.md. Use reconciled position, unreserved BTC, fee-aware weighted cost basis, verified zones and ATR, and the BUY engine's invalidation evidence to produce exit intents. TP/SL policy, session and recovery orchestration, approved risk limits and execution-time evidence, live Demo transport and credentials, and separate live authorization remain pending. MVP-03C has not started.
## MVP-03C — PARTIAL_TP_HYBRID_SL_OFFLINE_PASS

Added pure BTCUSDT Spot Demo exit research over the accepted analysis snapshot, order purposes and Campaign Ledger. Exit decisions include immutable plan and level identity, available inventory, actual fees, separate estimated fee and P&L fields, market and session triggers, and explicit review states. The shared BUY structure-invalidation rule now also supplies SELL risk evidence. Neither strategy can grant execution readiness.

Synthetic tests exercised an INITIAL_BUY and DCA from the BUY engine, 18.02 USDT confirmed acquisition cost, partial and final TP with locked proceeds and 0.000005 BTC residual, and a separate fully reconciled exit with 1.60 USDT realized P&L. The capital and structure stop fixture marked −3.6144 USDT before selling, then reconciled a synthetic risk exit with −3.61 USDT realized P&L. Filter tests covered 2–5 levels, a one-level fallback, min/max notional, lot rounding, estimated BTC fees, actual BTC/USDT fees and unvalued third-asset fees. Pending BUY/SELL, UNKNOWN, terminal partial fills, duplicate/altered plan evidence, stale prices, emergency and expiry preserve inventory and reservations as applicable.

Next proposed MVP-04A scope is offline only. Use src/trading_bot/strategy/trading_session.py for the session clock, priority and STOP/recovery orchestration, src/trading_bot/providers/binance_demo_execution.py for journal-local retention of plan and intent evidence if needed, tests/test_trading_session.py for mocked activation, arbitration, expiry and restart, and docs/DATA_CONTRACTS.md plus docs/PHASE_STATUS.md for the interface and gate. Model the 60-minute session explicitly. Keep monitoring, submission and recovery permissions separate. Revalidate price, balances, venue filters and risk at dispatch. Provide an explicit recovery path for uncertain orders, post-session inventory and terminal residuals. The plan must survive restart before its next TP level can be selected. The existing 300-second monitor remains insufficient as a continuous execution-price feed. Fill timestamp provenance, execution-time observations, native Demo trading transport and live risk thresholds remain unverified or unapproved.

Windows Python 3.12.10 check-config exited 0. Exit Policy 12, Adaptive DCA 10, Campaign Ledger 19, Demo Execution 24, Commission Engine 25 and Binance Commission 31 passed. Full regression passed 1,265 in 42.19 seconds, preserving all 1,253 baseline tests. Pytest used isolated Windows Temp with plugin autoload and cache disabled. Git diff whitespace checks passed.

Historical runtime LOCKED, order execution LOCKED and risk approval PENDING. No actual Binance request, credential load, dotenv access, historical acquisition or order submission. MVP-04A has not started.
## MVP-04A — INTEGRATED_TRADING_SESSION_OFFLINE_PASS

Added an offline TradingSession callable that coordinates the existing typed Market Monitor refresh, accepted BUY and SELL strategies, campaign journal, intent preflight and synthetic execution. It takes independent bid/ask and account/filter observations under separate freshness checks. The fixture clock advances without sleeps. A session can run for 60 synthetic minutes while the original write grant remains capped at 20 minutes. Pause stops entries, Stop stops automatic actions, and expiry preserves positions and outstanding orders. Explicit order-bound read-only recovery remains available.

The profitable fixture ran INITIAL_BUY, DCA, partial TP, restart and final TP through the existing adapter. It settled 20 USDT acquisition cost, locked 11.132 USDT after partial TP, restored the same TP plan and level identities, and reached CLOSED after final reconciliation with 2.264 USDT simulated realized P&L. The capital-stop fixture used a current bid with stale candles, and reconciled a synthetic −2.50 USDT result. Further cases covered no trade, UNKNOWN, interrupted operation markers, overlapping ticks, missing/stale prices, independent account/filter evidence, expiry, and a stop below minimum notional.

Proposed MVP-04B scope is simulated UAT only in tests/test_trading_session.py, docs/DATA_CONTRACTS.md and docs/PHASE_STATUS.md. Verify a full 60-minute fake-clock timeline, accounting and actual synthetic fees, pending/UNKNOWN/post-expiry recovery, price and acquisition budgets, residual positions, and fail-closed behavior during monitoring gaps and after the shorter write grant. Keep the current transport, credential, runtime and approval boundaries. A future live gate would need independently approved endpoint and rate-weight budgets, executable bid/ask and depth or slippage evidence, account/filter/fee freshness, proven fill-time provenance, a verified Demo order transport and approved risk policy.

Windows Python 3.12.10 check-config exited 0. Trading Session 8, Exit Policy 12, Adaptive DCA 10, Campaign Ledger 19, Demo Execution 24 and Market Monitor 28 passed. Full regression passed 1,273 in 48.31 seconds and preserved all 1,265 baseline tests. Pytest disabled plugin autoload and the cache provider and used isolated Windows Temp. Git diff whitespace checks passed. Hashes for 77 out-of-scope project files matched. Credential paths were excluded from hashing.

Historical runtime LOCKED, order execution LOCKED and risk approval PENDING. No actual Binance calls, credential or dotenv reads, historical acquisition or orders. MVP-04B has not started.
## MVP-04B — RUNNABLE_TRADING_BOT_SIMULATED_UAT_PASS

`python -B -m trading_bot.simulated_trading --scenario ladder --dashboard --port 8765` runs the actual controller and publishes its completed report on the existing loopback Dashboard. Run with `PYTHONPATH=src` and the Windows Python 3.12.10 virtual environment. CLI scenarios are ladder, stop, no-trade, expiry and unknown. The Dashboard displays synthetic fills and accounting and exposes no trading controls. Start is the CLI invocation. The existing controller's Pause, Resume and Stop remain covered offline. The runtime plus UI and the UAT plus handover changes use six files together because the CLI, execution grant gate, controller grant recognition, existing HTML, test coverage and phase report each have an existing separate responsibility.

The schedule is half-open. A regular first observation occurs at activation and none occurs at the 60-minute expiry. Expiry is a state-only tick. The no-trade run consumed 48 simulated time and 48 kline endpoint attempts, 720 simulated bid/ask observations and 720 local preflight observations, with zero signed attempts. Early closure and reconciliation can reduce those counts. Signed order/status/fill attempts are reported separately. The 60-minute simulation grant accepts only the in-memory venue, permits submit/order/fills, keeps durable aggregate and reconciliation limits, and uses the injected synthetic clock for signing. The standard grant retains its 20-minute maximum and its original persisted format. Neither grant is a live authorization.

The ladder run used one Initial BUY, five DCA fills and two exits. It blocked the seventh logical BUY, kept fee-inclusive cost at 79.970090200 USDT, paid 0.172430700 USDT in simulated fees and realized +12.477869300 USDT. The first TP survived journal reopen and the final TP closed the campaign. Its counts were 72 public market attempts, 474 independent price observations, eight mock POST order, eight mock GET order and eight mock GET myTrades. The signed operation budget reserves the equivalent time request per operation. The extended grant's time evidence is a synthetic clock read and generates zero GET /time beyond the independent market refresh. Stop from an independent fresh bid with stale candles realized −2.514982500 USDT in the stop fixture.

The ordinary 20-minute grant produced one BUY, stopped submissions at grant expiry and preserved 0.000999 BTC at session expiry with SESSION_EXIT_REQUIRED. A separate process reopened a journal containing an UNKNOWN order after write-grant expiry and verified the deadline, original order and 10 USDT reservation. The separate recovery grant settled it without additional submission or grant renewal. Browser UAT at http://127.0.0.1:8765 showed SIMULATED, the 60-minute deadline, the eight order and fill rows and the ledger P&L. Reload retained the same eight attempts. Normal requests remained loopback and the explicit negative POST probe returned 501. Browser controls and progress are outside the completed-report Dashboard; those lifecycle commands run in the synthetic controller.

Windows Python 3.12.10 check-config exited 0. The targeted suite run passed 10 Trading Session, 12 Exit Policy, 10 Adaptive DCA, 19 Campaign Ledger, 24 Demo Execution, 28 Market Monitor and 4 Dashboard Integration checks. The added cross-process check passed separately. Final full regression passed 1,276 in 104.28 seconds, preserving all 1,273 baseline tests. Pytest used isolated Windows Temp, disabled plugin autoload and disabled the cache provider. Git diff whitespace checks passed and hashes of 77 out-of-scope files matched. Historical runtime LOCKED, order execution LOCKED, risk approval PENDING.

### MVP-05A proposed preflight budget, no authority granted

Record attempt counts, confirmed responses and IP request weight per route and applicable window. Record order-count budgets separately. Price observations can be derived from book updates, so the observation count alone does not determine request count. If using one single-symbol REST bookTicker each five seconds, budget 720 requests and 1,440 weight, plus 96 requests and 144 weight for 48 time and 48 klines. A stream design needs its own connection/message limits, gap handling and reference-time validation. Depth snapshots and authenticated reads are independently budgeted. Validate exchange timestamps and freshness, bid/ask and quantity coverage, stale/disconnected behavior, server time, verified fill time, endpoint availability, actual Demo permissions, IP weights and throttling headers before any proposal is activated. Synthetic trade IDs are assigned in logical order. Offline results do not establish exchange fill chronology.

Provisional public Spot documentation weights queried 2026-12-07 are time 1, klines 2, single-symbol bookTicker 2, depth limit ≤100 5, exchangeInfo 20, referencePrice 2, account 20, commission 20, symbol-scoped openOrders 6, order/test without commission calculation 1, POST order 1, GET order 4 and myTrades with orderId 5. Under those assumptions the historical 11-request preflight costs 78 weight. Adding explicit bookTicker while keeping referencePrice and depth makes 12 requests and 80 weight. The historical 34-request round trip costs 206 weight, or 36 requests and 210 weight with a bookTicker before each leg. These totals include one time request per signed call. One separately authorized reconciliation of a bounded existing order by client ID and one order-scoped fills page costs at most four requests and 11 weight, with time. Full-session monitoring is outside those stage budgets. If a route, provenance or permission is unverified, stop and reassess that budget. Zero retries and fallback in these proposed gates. Source: [Binance Spot REST API](https://github.com/binance/binance-spot-api-docs/blob/master/rest-api.md).

Proposed MVP-05A scope is a review of the Spot Demo bid/ask, depth, symbol, fee and fill timestamp contracts, a least-privilege credential and permissions review, and preflight plan updates in docs/PHASE_STATUS.md and docs/DATA_CONTRACTS.md. A future account-read/recovery credential would require only applicable read permissions. Order-test or submission needs a separately authorized Spot trade credential with reading plus the minimum applicable Spot TRADE permission. Verify available Demo permissions and keep withdrawal, transfer, Futures and Margin disabled where controls permit. The existing read-only credential is not a trade grant. For later authorization, propose up to 60 minutes entry scope, an explicit sell-only management grant up to 15 minutes after the entry deadline, and separate bounded order-scoped read-only recovery. Existing live and shorter execution locks are unchanged. No actual request, credential or dotenv access, historical fetch, order, or automatic stage progression occurred.
## MVP-05A.1 — DEMO_TRANSPORT_PREFLIGHT_OFFLINE_PASS

The native transport in binance_demo_execution.py uses an explicit, expiring typed grant, a fixed HTTPS host, TLS certificate and hostname verification, an ordered method/path/parameter list, bounded timeouts and response bodies, and per-attempt request and weight limits. Redirects, fallback, cancellations and retries are disabled. Separate scopes cover public reads, private reads, order-test, submission and read-only recovery. The preflight grant cannot submit. The existing synthetic approvals cannot select this transport. The production session remains execution locked. Native submission request construction is available at the transport boundary only, pending the separate durable submission integration gate. Native recovery is bound to existing order identities and the existing journal read budget.

Offline command from the workspace with PYTHONPATH=src is .venv/Scripts/python.exe -B -m trading_bot.demo_preflight --dry-run. The --live option exits 2 with zero requests and no credential lookup. The application seam run_authorized_preflight(grant, credential_file) accepts only the exact preflight plan before explicitly loading a separately configured Spot Demo credential. MVP-05A.2 must supply a one-invocation approval and connect the locked CLI to that approval. The existing read-only verification credential stays separate. Require Reading and the minimum applicable Spot TRADE permission for order-test, with withdrawal, transfer, Futures and Margin disabled where verifiable. Account canTrade is an account property, not proof of API-key permission.

The runner requires scoped BTCUSDT bookTicker and depth evidence, a non-crossed book with consistent top levels and enough quantity on the correct side, plus request timing, fresh account/fee/filter evidence and exchange reference when required. The request sequence does not retry or silently substitute an average or a close when reference evidence is unavailable. The price-range rule uses bid multipliers for BUY and ask multipliers for SELL. MARKET notional checks use the exchange reference when available. The account-filter response is merged with current exchange metadata. Conflicts and unknown applicable filters fail closed. Known filters for parameters absent from the plain MARKET request are excluded from this validation scope. Exchange-wide caps that need an account-wide order count are blocked if only the BTCUSDT count is available. The single test is MARKET BUY quoteOrderQty=9 USDT, with fee-inclusive validation against 10 USDT and no inventory or journal mutation.

The recovery parser preserves Binance myTrades time as integer Unix milliseconds. Existing SQLite rows without time continue to decode. Identical repeats are idempotent, while conflicting fill identities or timestamps fail closed. A compatible open legacy fill can gain its timestamp during reconciliation. Latest logical BUY is based on confirmed fill time. Equal latest times on different BUY orders or mixed timestamp availability block DCA. All-timestampless synthetic legacy runs use the serial journal order. Exchange behavior and provenance still need empirical verification in MVP-05B.

### Proposed separate MVP-05A.2 preflight scope

| Method | Endpoint | Parameters beyond signing | Security | Max count | Weight each |
| --- | --- | --- | --- | ---: | ---: |
| GET | /api/v3/exchangeInfo | symbol=BTCUSDT | NONE | 1 | 20 |
| GET | /api/v3/executionRules | symbol=BTCUSDT | NONE | 1 | 2 |
| GET | /api/v3/time | no parameters, immediately before each signed leg | NONE | 5 | 1 |
| GET | /api/v3/account | no symbol | USER_DATA | 1 | 20 |
| GET | /api/v3/account/commission | symbol=BTCUSDT | USER_DATA | 1 | 20 |
| GET | /api/v3/openOrders | symbol=BTCUSDT | USER_DATA | 1 | 6 |
| GET | /api/v3/myFilters | symbol=BTCUSDT | USER_DATA | 1 | 40 |
| GET | /api/v3/referencePrice | symbol=BTCUSDT | NONE | 1 | 2 |
| GET | /api/v3/ticker/bookTicker | symbol=BTCUSDT | NONE | 1 | 2 |
| GET | /api/v3/depth | symbol=BTCUSDT, limit=100 | NONE | 1 | 5 |
| POST | /api/v3/order/test | BTCUSDT, BUY, MARKET, quoteOrderQty=9, fixed client ID, RESULT; omit computeCommissionRates | TRADE | 1 | 1 |
| **Total** | | | | **15** | **123** |

All signed legs use recvWindow=5000. The plan adds one executionRules and one signed myFilters plus time to the prior 12 requests/80 weight. Order-test does not enter the matching engine. The planned live-order count increment is zero. Stop on invalid/expired grant, timing, TLS, redirect, HTTP 418/429, schema/identity, quote/depth disagreement, missing reference or filter evidence, fee/headroom, balance, request-budget failure, or non-successful test. No order submit or fallback is in this scope.

The former 36-request/210-weight BUY/SELL proposal included bookTicker. Adding executionRules and myFilters plus time to each leg changes it to **42 requests / 296 weight**. Before each leg budget 13 requests / 121 weight for one each exchangeInfo, executionRules, referencePrice, bookTicker and depth, four signed reads (account, commission, openOrders and myFilters), and four time calls. Then 6 requests / 13 weight per leg cover one signed submit, GET order and order-scoped myTrades, with time before each. Final account/openOrders and two time calls are 4 requests / 28 weight. Two accepted submit requests add at most two to timed unfilled-order count. Additional status/paging operations, order-rate queries and recovery require separate budgets and grants. One read-only recovery cycle with order-scoped fills is 4 requests / 11 weight. Monitor traffic is outside these bounds. No order round trip is authorized here.

Official documentation reviewed 2026-12-07: [Demo general information](https://github.com/binance/binance-spot-api-docs/blob/master/demo-mode/general-info.md), [Spot REST contract](https://github.com/binance/binance-spot-api-docs/blob/master/rest-api.md), [filters](https://github.com/binance/binance-spot-api-docs/blob/master/filters.md), and [price-range execution rules](https://github.com/binance/binance-spot-api-docs/blob/master/faqs/price_range_execution_rules.md). These establish contract assumptions, not current Spot Demo observations. Transport, recovery and timestamp tests used synthetic responses only. Historical runtime LOCKED, order execution LOCKED, risk approval PENDING.

Windows Python 3.12.10 check-config exited 0. Dry-run completed 15 mock requests / 123 weight and --live exited 2 at zero attempts. Focused suites passed 28 preflight, 24 Demo Execution, 19 Campaign Ledger, 10 Adaptive DCA, 11 Trading Session, 25 commission engine, 31 commission parsing, 112 public client, 51 symbol and 98 private client tests. Full regression passed 1,304 in 94.08 seconds and preserved all 1,276 baseline tests. Pytest used isolated Windows Temp with plugin autoload and cache provider disabled. Git diff whitespace checks passed. Integrity hashes matched on 78 out-of-scope project files with credential paths excluded. The seven-file update comprises transport/preflight, existing fill and chronology integration, focused tests and this handover. No actual Binance API call, credential or dotenv read, submitted order-test, submitted order or historical acquisition occurred. MVP-05A.2 has not started.
## MVP-05A.2 — Offline CLI authorization ready, actual preflight blocked on local credential

Resume on 2026-12-07 — PARTIAL. The workspace's ignored, untracked .env.demo-trade was loaded once by the approved application runner. The earlier unused authorization was activated for five minutes and consumed. The runner made 13 attempts and received 13 HTTP responses, including four GET time and one each for exchangeInfo, executionRules, account, commission, openOrders, myFilters, referencePrice, bookTicker and depth. Expected weight was 121; the returned X-MBX-USED-WEIGHT and X-MBX-USED-WEIGHT-1M counters both reported 121. Symbol, execution rules, account schema/balance, commission, open-orders and account-filter schema checks passed. The book-validation gate returned BOOK_OBSERVATIONS_DISAGREE and exited 1. The diagnostic is shared by crossed books and differing top-of-book observations. No order-test, order submission, cancellation, retry or fallback occurred. Historical runtime LOCKED, order execution LOCKED, risk approval PENDING. No MVP-05B work was started.

Implemented \`--live --approval-id <id>\` with a five-minute exact-scope receipt in ignored workspace storage. An exclusive marker consumes the receipt before credential load or dispatch, including failure. \`--live\` without a valid receipt exits 2 with zero requests and zero credential loads. Offline tests exercised all 15 routes, one mocked order-test, replay rejection, invalid/expired scope, and consumption despite a missing credential. The transport now exposes safe endpoint attempt/response counts and allowlisted numeric rate headers.

The operator confirmed the dedicated Spot Demo key scope and approved one invocation against demo-api.binance.com with the 15-request / 123-weight ceiling, one credential load, one MARKET BUY order-test at 9 USDT and 10 USDT fee-inclusive cap, recvWindow=5000, and zero orders, cancellations, retries or fallback. The dedicated credential file was absent on metadata checks. An empty, ignored \`.env.demo-trade\` template was created with exclusive creation. A subsequent metadata check still matched the empty template size after the operator reported saving it. No receipt was minted or activated. Zero actual HTTP attempts and responses, credential loads, order-test requests and order submissions. No current symbol, account/filter, book, depth, balance or commission result was observed.

Windows Python 3.12.10 check-config and offline dry run exited 0. The default live invocation exited 2 as required. Preflight 34, Demo Execution 24 and Campaign Ledger 19 passed. Full offline regression passed 1,310 in 98.20 seconds, preserving all 1,304 baseline tests. Pytest disabled plugin autoload and cache, with Windows Temp isolation.

MVP-05B remains pending. The proposal remains one separately authorized BTCUSDT MARKET BUY and one campaign-owned SELL, with current preflight evidence and one reconciliation per order plus final account/open-order checks. The provisional ceiling is 42 requests / 296 weight, broken down as two legs of 13 requests / 121 weight for evidence and 6 / 13 for submit and reconciliation, plus 4 / 28 for final reads. A potential recovery pass needs separate order-bound read-only authorization. The calculation uses documented weights only and cannot be recalculated against actual MVP-05A.2 behavior until that invocation succeeds. Historical runtime LOCKED, order execution LOCKED, risk approval PENDING.
## MVP-05A.2-R1 — DEMO_BOOK_CONSISTENCY_OFFLINE_PASS

The original branch was \`bid >= ask or bids[0][0] >= asks[0][0] or bids[0] != (bid, bid_qty) or asks[0] != (ask, ask_qty)\`. It reported BOOK_OBSERVATIONS_DISAGREE for either internal crossing or any price or quantity difference across independent REST observations. Binance's documented schemas provide no way to pair the responses by event timestamp or update ID. The exact live subtype from the prior run remains unknown, and the synthetic cases do not replay that response. See DATA_CONTRACTS.md for the source evidence, timing thresholds and safe diagnostic fields.

Execution uses one independently validated depth snapshot. bookTicker may differ in quantity or by up to 10 bps on either side and must be individually valid. The 1,000 ms maximum conservative observation separation is measured from ticker request start through depth response completion. Both research limits are configurable downward. The request sequence is unchanged at no more than 15 attempts and planned weight 123. R1 itself issues no actual Binance request and loads no credentials. The previous approval was consumed. Repeating the live preflight requires a new five-minute, one-use approval for the same Demo BTCUSDT plan, including one credential load and one MARKET BUY order-test at 9 USDT, capped at 10 USDT including fees, with zero submits, cancels, retries, fallback, Production or historical requests. Historical runtime LOCKED, order execution LOCKED, risk approval PENDING.

Windows Python 3.12.10 check-config exited 0. Preflight 54, Demo Execution 24 and Campaign Ledger 19 passed. Final full regression passed 1,330 in 118.95 seconds and preserved the 1,310 baseline tests. The dry run used 15 mock attempts and planned weight 123. Pytest used isolated Windows Temp with plugin autoload and cache disabled. Git whitespace checks passed, and hashes of 81 files outside scope matched with credential paths excluded.
## MVP-05A.2 — LIVE_DEMO_PREFLIGHT_PASS after R1 (2026-12-07)

A fresh five-minute, one-use approval was consumed. The accepted CLI exited 0 with ORDER_TEST_ACCEPTED after exactly 15 attempts and 15 HTTP responses. One local credential load. Endpoint counts were five GET time and one each for exchangeInfo, executionRules, account, account/commission, openOrders, myFilters, referencePrice, bookTicker and depth (limit 100), plus one POST order/test. Expected request weight 123. X-MBX-USED-WEIGHT and X-MBX-USED-WEIGHT-1M both reported 123. No actual orders, cancels, retries, fallback, Production or historical requests.

Ticker monotonic timing was 27811171 to 27811468 ms (297 ms). Depth was 27811468 to 27811796 ms (328 ms). Gap zero, conservative span 625 ms. Ticker bid/ask 48414.58/48414.59; depth bid/ask 48411.70/48414.59. Bid divergence approximately 0.5949 bps; ask divergence zero. Depth lastUpdateId 6970525484. Depth supplied execution evidence. Symbol, execution rules, account, commission, balance, open orders, account filters, bid/ask, depth and price rules and fee-inclusive validation passed. One BTCUSDT MARKET BUY order-test for 9 USDT returned HTTP 200 with empty JSON object. No fill or campaign change.

MVP-05B remains a separate proposal: one Demo BTCUSDT MARKET BUY of 9 USDT, maximum 10 USDT fee-inclusive, and one MARKET SELL limited to reconciled campaign-owned available BTC, including any base fee allowance. Each leg requires fresh evidence (13 attempts / 121 weight) and at most one submit and one order-status plus order-scoped fills read with individual time calls (6 attempts / 13 weight). Final account/openOrders and their time calls add 4 attempts / 28 weight. Total proposed 42 attempts / 296 weight, two submits maximum, no cancellation, retry, fallback, Production or historical acquisition. Stop on failed validation or unknown outcome; recovery requires separate order-bound read-only approval. This live result verifies the preflight routes only. Historical runtime LOCKED, order execution LOCKED, risk approval PENDING. No progression to MVP-05B.
## MVP-05B — DEMO_ROUND_TRIP_OFFLINE_PASS

Added the separate one-use native round-trip runner while preserving the accepted preflight, strategy rules and global locks. CLI dry-run validates and prints the fixed 42-request / 296-weight plan. The live CLI without a new exact-scope receipt exits 2 and attempts zero requests or credential loads. The prior order-test receipt does not authorize this runner. Both synthetic and ordinary offline approval types remain blocked on the native order path.

Proposed separate approval is one invocation within five minutes of activation, only at https://demo-api.binance.com and only for BTCUSDT. Authorize one load of the dedicated local credential, a MARKET BUY of 9 USDT capped at 10 USDT including fees, then at most one MARKET SELL of rounded available reconciled campaign-owned BTC with fee allowance. Each side has 13 / 121 for evidence and 6 / 13 for submit and one order/fill reconciliation. Final verification adds 4 / 28. No DCA, retries, cancellation, fallback, order-test, Production or history. Stop for invalid or stale evidence, insufficient projected exit, ambiguity, partial fills or unreconciled outcomes. Separate read-only authorization is required for recovery.

No live approval was activated, no actual credential or dotenv was read, and no actual Binance request or order occurred. This step stops before live execution. Historical runtime LOCKED, general order execution LOCKED, risk approval PENDING. MVP-05C has not started.

Windows Python 3.12.10 check-config and the round-trip dry-run exited 0. Ungranted live CLI exited 2 with zero attempts and loads. A complete simulated round-trip used 42/296 and persisted both order and fill identities, timestamps and commissions, verified final balances, and reported 0.000001 BTC residual on the fee fixture. Failure cases covered ambiguous and rejected submissions, partial fills, expiry, insufficient exit evidence, duplicate journal startup, final balance mismatch and third-asset fees with unavailable realized P&L. Targeted results were 15 round-trip, 54 preflight, 24 Demo Execution and 19 Campaign Ledger PASS. Full isolated Windows Temp regression passed 1,345 in 117.50 seconds, preserving all 1,330 baseline tests. Git diff whitespace and status checks exited 0.

### MVP-05B approval-gate review (2026-12-08)

Verified the existing native runner and CLI plan. The 42 attempts include 16 unsigned time calls and 16 signed calls. Each evidence stage uses 13 / 121, each execution stage uses 6 / 13, and final account and open orders use 4 / 28. Added explicit classification for residual BTC below the observed SELL minimum notional, with coverage on the existing fee fixture and zero additional requests.

The proposed one-use receipt expires no later than five minutes after issuance. The CLI consumes it before the one permitted credential-load attempt. No actual HTTP request, approval activation, or real credential load occurred in this review. Actual execution awaits a fresh explicit approval for this exact scope.

Offline gate verified again. Targeted pytest passed 112 in 30.33 seconds. Full pytest passed 1,345 in 95.84 seconds with an absolute PYTHONPATH inherited by the existing subprocess regression and isolated Windows Temp. Check-config and CLI dry-run exited 0. Ungranted CLI exited 2 with zero attempts and loads. Git whitespace checks passed.

### MVP-05B — LIVE_DEMO_ROUND_TRIP_PASS (2026-12-08)

Ran `python -m trading_bot.demo_round_trip --live --approval-id 17a7ab26c6914be2a1aec05f1051a337` once using the workspace venv. The fresh five-minute receipt was consumed and its used marker verified. The CLI loaded the approved Demo credential once and exited 0 with ROUND_TRIP_RECONCILED. No recovery requests were made.

Attempts and confirmed responses in plan order were 13/13 BUY preflight, 6/6 BUY execution and reconciliation, 13/13 SELL preflight, 6/6 SELL execution and reconciliation, and 4/4 final verification. Total 42/42, planned weight 296. Final reported X-MBX-USED-WEIGHT and X-MBX-USED-WEIGHT-1M were both 294. Exactly two submissions. Zero retries, cancellations, fallbacks, order-tests, DCA, Production or historical requests.

BUY preflight passed projected SELL feasibility and fee-inclusive validation. BUY 89545135328, trade 374444747, FILLED and reconciled. Requested 9 USDT and reserved 9.00900000 USDT. Fill was 0.00019000 BTC for 8.95599770 USDT with 0.00000019 BTC commission at exchange time 1796695933910 (09:12:13.910 UTC+07). Net campaign BTC was 0.00018981.

Fresh SELL preflight passed account balance, depth, execution rules, and fee-inclusive order validation. Sizing capped available BTC by the net campaign position and applied the 0.1% base fee allowance and lot rounding. The journal records 0.00018000 BTC submitted and 0.00018018 BTC reserved. SELL 89545157383, trade 374444889, FILLED and reconciled. Gross proceeds were 8.48793060 USDT and commission was 0.00848793 USDT at exchange time 1796695940619 (09:12:20.619 UTC+07). Net proceeds were 8.47944267 USDT. Exact free balance and raw filter values were not retained in the report.

Final account matched campaign deltas of +0.00000981 BTC and -0.47655503 USDT. Neither round-trip order remained open. Realized P&L on the sold quantity was approximately -0.01367985 USDT. Remaining 0.00000981 BTC was below the observed sell lot, with indicative notional 0.4625922177 USDT at the SELL preflight bid of 47155.17. Campaign state PARTIAL_EXIT, with zero pending BUY quote, zero reserved SELL BTC, and no unresolved orders. The execution UAT passed and the campaign remains open with residual inventory.

The ignored local journal and CLI report are retained under data/demo-round-trip-approvals for this approval ID. MVP-05C remains pending separate automation and risk authorization, with residual inventory from this campaign excluded from any new campaign's sellable BTC. Historical runtime LOCKED, general order execution LOCKED, risk approval PENDING.

## MVP-05C.1 — PARTIAL OFFLINE

Added a read-only below-lot residual review and offline authorization-budget CLI. The synthetic journal scenario reuses the round-trip fixture at 0.00000981 BTC and checks cost-basis carry, duplicate journal admission, separate-journal inventory isolation and rejection of stale, unresolved or larger inventory. No change to the retained actual campaign or its evidence. A separate journal begins with zero campaign BTC. The existing singleton campaign policy applies within a journal, and an account-level admission gate is still required.

`python -m trading_bot.demo_automated --dry-run` reports the proposed 60-minute envelope of 1048 attempts and weight 3220. Adding `--propose-exit-extension` reports the optional 15-minute SELL-only case, 1252 attempts and weight 3616. The proposal allows up to six BUY and six SELL attempts and one credential load in a future authorized run. `--live` exits 2 with zero requests and zero credential loads. The request breakdown, lifecycle, risk, stop, recovery and disposition proposals are in DATA_CONTRACTS.md.

Actual automated wiring remains outstanding. TradingSession still constructs a synthetic credential path, obtains MarketEvidence before deciding and guards all writes at the entry deadline. The accepted HTTPS grant is exact-sequence, limited to 20 minutes, 200 attempts and weight 2000, and lacks automated klines support. The order preflight is specialized for the round-trip BUY at 9 USDT and its paired SELL. The next offline implementation must add an isolated, persisted, conditional automated grant and shared accounting across market and execution paths, carry intent-specific R1 preflight evidence through dispatch, enforce cross-journal admission and direction-specific deadlines, and test real strategy decisions through mocked HTTPS. The proposal arithmetic is not runtime-enforced. There is no authorized actual startup command.

No actual Binance requests, credential loads, historical acquisition, orders or cancellations. Historical runtime LOCKED, general order execution LOCKED, risk approval PENDING. MVP-05C.2 has not started.

Windows Python 3.12.10 check-config and both offline CLI variants exited 0. The locked actual CLI exited 2. Targeted pytest (Trading Session, Round Trip, Preflight, Adaptive DCA, Exit Policy, Campaign Ledger, Demo Execution) passed 148 in 92.92 seconds. Full offline pytest passed 1,348 in 101.62 seconds with absolute PYTHONPATH, isolated Windows Temp and plugin autoload and cache disabled. Git status and whitespace checks were recorded. The pre-edit copies of the four existing scoped files are retained in the ignored local MVP-05C.1 baseline directory.

### MVP-05C.1 — Automated runtime integration

Connected TradingSession to the existing Demo execution adapter and HTTPS sender through a distinct automated approval. Intent-specific fee-inclusive BUY and owned-quantity SELL preflight reuse R1. The wire path checks exact scoped methods, routes and parameters before durable request accounting and dispatch. Category budgets protect exit, reconciliation and final reads. The entry and final deadlines are independent, with an explicit optional SELL-only period. The workspace admission database enforces one active governed account scope across processes and journals. Restart can read the journal without reactivating or repeating submissions. See DATA_CONTRACTS.md for account-scope limits, prior residual ownership, and the independent recovery contract.

The CLI uses `--dry-run` for the accelerated mocked HTTPS path, `--live --approval-id <new-id>` for the separately approved actual entry path, and `--status <campaign-id>` for local read-only inspection. Ungranted `--live` exits 2. The cumulative normal envelope remains 1048/3220 or 1252/3616 with optional exit management. Approved predecessor coexistence requires a separate 2/22 current-lot and bid probe. The revised proposed rolling cap is 340 weight per minute to preserve a complete SELL and final verification allowance alongside normal BUY work.

The retained MVP-05B journal and evidence were not changed during offline validation. No actual Binance requests, credential loading, submissions, cancellations or historical acquisition. Historical runtime LOCKED, general order execution LOCKED, risk approval PENDING. MVP-05C.2 has not started.

Acceptance: `AUTOMATED_DEMO_RUNTIME_OFFLINE_PASS`. The accelerated 60-minute mocked HTTPS run used 979 attempts and weight 2794. Six fee-inclusive BUY entries (one initial, five DCA) and three TP SELLs (two partial, one final) reconciled with exchange-style fixture timestamps and fees. Final verification passed and remaining dust kept the campaign in PARTIAL_EXIT. The mocked Hybrid SL CLI run used 61/61 responses and weight 330, with one initial BUY and one reconciled risk exit. Additional tests verified no-trade behavior, the SELL-only deadline, persistent UNKNOWN reservation and submission accounting, and the mock-approved actual entry path with unchanged predecessor journal, 2/22 coexistence evidence and duplicate activation rejection.

Windows Python 3.12.10 check-config, offline CLI, and Git whitespace checks passed. The focused suite passed 156, and all nine short automated checks passed separately. The final full offline regression passed 1358 in 204.87 seconds with all 1348 baseline tests preserved. An earlier full run exposed a stale PublicEnvironment enum reference when a baseline test reloaded the public provider module. The integration now resolves the enum and response type from the current provider module, and the final full run passed.

## MVP-05C.2 — Authorization prepared, activation blocked

Proposed approval 097af9b71e044b09b04dc1efa6ae6fea, session 8f06a8afe1234e62beaf51f0157659e4, campaign 23559fed83a84f0997e26b367782575e. One designated workspace Demo BTCUSDT invocation. Proposed entry deadline is activation plus 60 minutes and final write and read deadline is activation plus 75 minutes, with SELL-only management after entry expiry and final verification reserved inside the final deadline. The proposed caps including coexistence are 1,254 attempts, weight 3,638, and rolling weight 340. No approval receipt was issued or consumed.

Read-only inspection of predecessor 17a7ab26c6914be2a1aec05f1051a337 confirmed PARTIAL_EXIT, 0.00000981 BTC, 0.4628751775 USDT approximate remaining cost basis, 8.47944267 USDT locked proceeds, zero pending reservations and no unresolved orders. The existing runtime excludes predecessor BTC from SELL sizing, but its BUY account-balance check covers the candidate allocation and the 20 USDT reserve without deducting the predecessor's locked proceeds. This cannot establish independently available funding under the requested authorization. Activation requires resolution of this gap and explicit confirmation of the named record. No code changes, Binance requests, credential loads or actual session occurred in preparation.

### MVP-05C.2 — Offline funding correction

Automated BUY now reads the protected proceeds from the current and predecessor campaign ledgers and validates independent capital against the existing fresh exchange free USDT observation before the execution adapter receives the preflight. Initial entry requires the full 100 USDT allocation. Subsequent BUY checks cover unspent capital, the fee-inclusive candidate plus the 20 USDT reserve, and remaining exposure. Missing, changed, stale or unreconciled evidence blocks entry. The active admission registry durably records the verified allocation and obligations, and SELL sizing remains unchanged.

The prepared approval, session and campaign identifiers remain unissued and unchanged. The proposed receipt now binds predecessor_campaign_ids to 17a7ab26c6914be2a1aec05f1051a337 so a missing journal blocks activation before credential access. No strategy, risk or campaign policy identifier changed. No request budget increased. The actual free balance has not been checked. No actual Binance requests, credential loads, receipt issuance or activation occurred. Final user confirmation is still required. Historical runtime LOCKED, general order execution LOCKED, risk approval PENDING.

Acceptance: `AUTOMATED_DEMO_FUNDING_ISOLATION_OFFLINE_PASS`. With fixture locked proceeds of 8.47944267 USDT, free balances of 100 and 108.47944266 blocked entry. Exactly 108.47944267 passed. Tests covered multi-campaign and current-campaign locked proceeds, spent-capital accounting, ledger freshness, concurrent admission, registry reopen, and the exact-balance mocked route with a separate exchange-locked balance. Windows predecessor readers close explicitly, which the missing-journal integration case verifies.

Check-config passed. The targeted automated, Campaign Ledger, Demo Preflight and Round Trip run passed 112. The final funding-focused run passed 14, and the final full regression passed 1,371 in 219.84 seconds, preserving all 1,358 baseline tests. The ungranted CLI exited 2 with zero requests and credential loads. Git whitespace check passed.

### MVP-05C.2 — Approved authorization, stopped before issuance

The operator explicitly approved the named authorization, residual coexistence and 15-minute SELL-only extension. Offline inspection confirmed the policy identifiers and capital parameters and recomputed all fourteen endpoint ceilings at 1,254 attempts, 3,638 planned weight and 340 rolling weight. The approved receipt and automated admission registry were absent.

The accepted application cannot retain required live-session evidence. `AutomatedApplication.run` reads each tick report but retains only a set of distinct reason codes. The journal and read-only status retain the latest state rather than the tick history. The final CLI omits the market-regime distribution, strategy decision counts, blocked-reason frequencies, a history of independently available reserve and observed rate-limit headers. A wrapper around the existing CLI or status cannot reconstruct these values after a one-use session. Under the operator's instruction to stop on a material blocker, no receipt was issued, no approval was consumed, no runtime code was modified, and no actual Binance request, credential load or order occurred. No session or actual funding result exists.

### MVP-05C.2 — Actual start attempted, blocked at residual admission (2026-12-08)

The P0 instruction deferred optional analytics and directed use of the still-unconsumed named Demo approval. Added journal telemetry, read-only CLI status and cooperative stop. The mocked stop scenario retained 61/61 HTTP responses at weight 330, and six targeted automated readiness tests passed. Check-config and Git whitespace passed. The full regression was not rerun for this P0 change.

Issued the exact named receipt once and invoked the existing live CLI once. Windows launcher PID 15824 exited. T0 was 10:38:35.290 UTC+07, with entry deadline 11:38:35.290 and final deadline 11:53:35.290. The registry persisted the consumed approval with one credential-load attempt and admission state 2 (residual verification pending).

Application reached Binance Spot Demo at 10:38:36.798 UTC+07. The only attempts were GET exchangeInfo and GET ticker/bookTicker, each HTTP 200, total 2/2 and planned weight 22. Last observed X-MBX-USED-WEIGHT and X-MBX-USED-WEIGHT-1M were both 22. The admission was never confirmed and the process reported AUTOMATED_DEMO_ADMISSION_OR_RUNTIME_FAILED at approximately 10:38:38.011. The retained evidence does not distinguish the exact post-response coexistence validation condition. There is no TradingSession row, strategy evaluation, signed account read, order or fill. Funding and actual strategy behavior remain unverified.

Approval 097af9b71e044b09b04dc1efa6ae6fea is consumed. No retry, second session, cancellation or recovery request. Retained evidence is in data/demo-automated-admission.sqlite, data/demo-automated-approvals/23559fed83a84f0997e26b367782575e.sqlite, and data/demo-automated-approvals/8f06a8afe1234e62beaf51f0157659e4.report.json. Resolving the failed coexistence check and using a fresh authorization are required for another launch. Historical runtime and general order execution remain locked.

### P0 — Startup diagnostics and safe retirement

The actual source and retained records narrow the failure to processing after the bookTicker response was received and before the residual admission committed. exchangeInfo parsing had already progressed far enough to issue the second request. The record contains neither response bodies nor the original exception. It cannot distinguish a bookTicker body or spread failure, stale evidence, an unmet residual/filter condition, or an admission commit error. The historical exchange-side cause remains undetermined. No residual eligibility or trading rule was relaxed.

Two local restart blockers were confirmed. Pending admission state 2 still held the workspace slot, and the predecessor scan would try to load the empty startup journal as a campaign. Added explicit local retirement for a receipt-bound pending admission with an empty execution journal, only public coexistence attempts and no quote allocation. This changes the slot state to retired while preserving the consumed approval and recorded attempts. The predecessor scan skips only explicitly retired empty journals. Startup errors now emit a safe stage, condition, expected condition, observed values where available, exception type and source. Mocked CLI tests reproduced a crossed book, stale coexistence evidence and executable residual; rejected candidates did not start a TradingSession.

Retired the failed actual admission using the local lifecycle command after verifying the original process had exited. Registry now shows zero live admission slots, zero quote allocations, and the original consumed row with one credential load and two attempts at weight 22. Both the failed startup journal and the actual predecessor journal matched their pre-retirement hashes. No actual Binance requests, credentials or orders occurred during this correction.

The mocked CLI restart passed with a new approval, session and campaign after the failed startup was retired. It reached RUNNING, acquired four-timeframe market data, evaluated the strategy, confirmed funding, submitted and reconciled the initial BUY and Hybrid SL SELL, and completed final verification after a cooperative stop. Eight targeted tests passed. Fresh proposed IDs are approval e6f774f33d5940a8a91251517c142446, session fc3bd18512324a5a94979409dd64b3ae and campaign ba827634844542f9b7c88cf46d626a7f. The named predecessor, policy versions, budgets, scope, 60-minute entry and 15-minute SELL-only extension are unchanged. No fresh receipt was issued. Explicit approval is required before another actual Demo invocation.

Check-config and Git whitespace checks passed. Full offline regression passed 1,374 in 330.42 seconds with absolute PYTHONPATH and isolated Windows Temp, preserving the 1,371-test baseline.

### P0 — Approved Demo restart blocked by symbol filters (2026-12-08)

Issued and invoked approved receipt e6f774f33d5940a8a91251517c142446 once. PID 13620 exited. The two public coexistence requests returned HTTP 200 at total planned weight 22. The startup report identifies COEXISTENCE_SYMBOL_FILTERS_REJECTED in coexistence_filters. BTCUSDT was eligible for MARKET with baseline filters present and four unsupported filters. Admission remains pending (state 2), with one credential load and no verified residual exposure. No TradingSession, campaign, strategy decision, order, fill or funding verification occurred. The approval is consumed. No retry or retirement was performed.

### P0 — Standalone MARKET filter applicability

Residual admission now uses the standalone MARKET filter projection from Demo preflight and records the names excluded by that rule. The failed actual response retained a count of four. The previously verified Demo snapshot lists ICEBERG_PARTS, TRAILING_DELTA, MAX_NUM_ORDER_LISTS and MAX_NUM_ORDER_AMENDS among its unsupported filters. The failed invocation's four names cannot be recovered from the retained records. Unknown and applicable unsupported filters still block.

An in-memory replay of the admission database reproduced one_live_account while the prior row was pending, including with three fresh IDs. After simulated retirement the same identities still failed UNIQUE on admission.session. The existing retirement command retired e6f774f33d5940a8a91251517c142446 after PID 13620 exited. Both journal hashes matched. The registry contains two retired consumed admissions, zero active admissions and zero allocations.

Eight focused CLI tests passed. The corrected path reached RUNNING and recorded a strategy decision and reconciled MARKET BUY and SELL through mocked HTTPS. The named proposed approval is 5a2b980b7a154d60931ada46d01b8e52, session 58b6780b56614059861825190af4f7a5 and campaign 465774c004e1403e8101f18dad1b8020. The scope and predecessor are the same as the prior approved invocation. The fresh receipt awaits explicit approval.
Offline verification passed. CLI-focused pytest passed 8, the automated, preflight and round-trip suites passed 100, and full pytest passed 1,376 in 327.95 seconds, preserving the 1,374-test baseline. Check-config and Git whitespace checks passed.

### P0 - Authorized automated BTCUSDT Spot Demo startup (2026-12-09)

Issued approval 5a2b980b7a154d60931ada46d01b8e52 once and invoked the existing live CLI once. Windows launcher PID 17276 remained active at handover. TradingSession 58b6780b56614059861825190af4f7a5 reached RUNNING for campaign 465774c004e1403e8101f18dad1b8020. Grant time was 09:13:04.161 UTC+07, with entry deadline 10:13:04.161 and final deadline 10:28:04.161. Existing inventory disposition and authorization limits apply.

Admission confirmed residual coexistence with predecessor 17a7ab26c6914be2a1aec05f1051a337. The actual standalone MARKET projection excluded ICEBERG_PARTS, MAX_NUM_ALGO_ORDERS, MAX_NUM_ORDER_AMENDS, MAX_NUM_ORDER_LISTS and TRAILING_DELTA. The retained startup telemetry does not enumerate the remaining filter values. All 11 startup requests returned HTTP 200 at total planned weight 36. Demo H4/H1/M15/M5 analysis was valid with regime TRANSITION. The confirmed BTCUSDT bid/ask was 47542.83 / 47542.84 USDT. Initial exit evaluation was WAIT (NO_OPEN_POSITION) and initial BUY evaluation was BLOCKED (REGIME_BLOCKED). No orders or fills were recorded at startup. The automated process continued under the approved grant. No runtime changes or restart occurred.

### P0-A — Continuous signal availability review (2026-12-09)

At 09:46:04 UTC+07 the named actual session was RUNNING with campaign PLANNED. Read-only journal evidence showed seven valid snapshots, all TRANSITION. Of 303 BUY evaluations, 35 reached REGIME_BLOCKED and 268 returned STALE_OR_UNVERIFIED_MARKET. All 303 exit evaluations returned NO_OPEN_POSITION. There were 361 successful public requests at planned weight 712. The campaign had zero orders, fills, inventory, pending BUY quote, reserved SELL BTC and locked proceeds. Funding was NOT_OBSERVED and final reconciliation remained pending. The earlier MVP-05B residual and proceeds belong to their original campaign.

The 300-second analysis cadence and strict 30-second cutoff-age checks in entry, exit and native order dispatch leave most ticks without usable analysis even when the cached closed-bar set is still current. The telemetry stores aggregate regime outcomes and snapshot identities. It does not retain the frame-level values required to isolate structure, EMA, ADX or RSI causes of TRANSITION. Support-zone and M5 entry confirmation gates were not reached. No intent, funding check or order preflight ran.

Proposed offline implementation after this session ends: retain the verified per-timeframe closed-bar identities and derive a conservative monotonic expiry at the next expected bar publication (existing five-second grace and exchange-clock uncertainty). Start refresh by the relevant publication boundary within the existing request budget. Fail closed on expiry, invalid batches, missing expected bars, or clock discontinuity. Use the same decision-validity check for entry, market-dependent exit, dispatch and telemetry. Keep fresh clock validation for acquisitions and signed requests, and the independent bid/ask, account and preflight checks. When startup and a boundary compete for a refresh slot, coalesce within the existing quota or leave the gap blocked. For a one-hour offline schedule with 5-second ticks, 12 aligned refreshes and healthy candles, cutoff-age gating allows 72 of 720 checks in the zero-latency baseline. Boundary validity with a two-second refresh delay allows 708 of 720 in the model. These are timing calculations, with no runtime change or claim of additional eligible entries.

The next gate is the isolated offline P0-A correction after verified process exit. The UAT and sequential campaign lifecycle remain pending. This step issued no receipt, requested no stop, loaded no credentials and made no Binance requests.

Focused offline pytest covered Candle Quality, Multi-Timeframe Data and Analysis, Adaptive DCA, Exit Policy, TradingSession and Demo Automated. It passed 188 tests with 14 integration/scenario cases deselected. The initial test attempts hit Windows pytest temporary directory permission errors. A process-local test harness used ordinary Windows directory permissions for the isolated pytest basetemp and left project code unchanged. The extended run was stopped during the accelerated mocked session test. The full regression was not rerun. Git whitespace check passed.

The unissued UAT proposal uses two ordered 15-minute slots in a single bounded approval, one TradingSession campaign at a time, and an isolated FUNCTIONAL_UAT intent origin. Each slot allows one BUY by minute 5, one SELL by minute 13 and final reads before minute 15. The UAT exit is triggered automatically after confirmed BUY reconciliation and a fresh owned-position observation. Each slot receives an independently funded 100 USDT allocation, including 20 USDT reserve, with a fixed 9 USDT MARKET BUY and a 10 USDT fee-inclusive cap. Admission requires 200 USDT independent of predecessor obligations (208.47944267 USDT free with only the known prior locked proceeds). Fresh R1 checks must prove projected owned and lot-rounded SELL feasibility at the conservative price bound. No escalation of size, retries, DCA or cancellations. The two slots are capped at four total submits, 512 total requests, weight 1452 and rolling weight 340. Per slot: 180/360 monitoring, 32/48 for four analysis batches, 38/268 for two preflights, submits and reconciliations, 4/28 final, 2/22 coexistence. The slot and intent limits require offline enforcement before approval. UNKNOWN, failed funding or reconciliation, executable residual, or unresolved inventory classification ends progression. If the first cycle yields verified below-lot residual, proceeding requires explicit scope for separate ownership and cost basis preservation with no proceeds or inventory counted as second-cycle funding. The production campaign-ledger release policy remains undecided.

### P0-FEE-A — Accounting review and December 8 regression (2026-12-09)

The December 9 actual automated session finished STOPPED at 09:49:40.167 UTC+07. Its journal records final verification VERIFIED, eight valid TRANSITION snapshots, 40 REGIME_BLOCKED and 293 STALE_OR_UNVERIFIED_MARKET BUY evaluations. All 333 exit evaluations returned NO_OPEN_POSITION. The campaign remains PLANNED with zero orders, fills, inventory, reservations, locked proceeds and unresolved orders. The final account and open-orders reads were present. Entry funding was NOT_OBSERVED. All 403 requests returned HTTP 200 at planned weight 812. Both session process IDs had exited before edits.

The ledger exposes gross bought BTC, gross SELL proceeds and allocated cost of disposed inventory. The December 8 reference fixture uses the two confirmed Demo fills and asserts gross/net acquisition, net proceeds, weighted cost allocation, negative realized P&L despite higher SELL price, residual BTC and retained cost basis. Actual evidence files and trading logic are unchanged.

Targeted offline pytest passed 160 tests in 72.86 seconds across Campaign Ledger, Commission Engine, Binance Commission, Exit Policy, Demo Preflight and Demo Round Trip. The pytest harness used an isolated Windows temporary directory. Git whitespace check passed. The full regression was not rerun.

The next offline group should share R1 projected exit feasibility with automated BUY using its actual fee-inclusive allocation and existing data budget. Assess economic viability at independently supported resistance, with quantity-specific depth, exact lot rounding, applicable notional, conservative SELL price and separately marked dust. Replan partial quantities with the existing level reduction policy. Current exit planning can extend targets by ATR when no resistance qualifies, so such a synthetic target cannot justify entry. The 0.5% threshold is a research baseline. Risk-reducing exits remain governed by the existing risk and execution controls. Full end-to-end third-asset valuation requires verified price provenance and separation of economic cost from settled quote cash and reservations.

Sequence: isolated accounting validation, closed-candle freshness correction and fee-aware preflight in separate offline steps, bounded multiple-order MARKET UAT with fresh approval, then separately approved normal strategy Demo sessions. Use normal strategy evidence for net expectancy, profit factor, drawdown and capital utilization. Compare passive limit execution offline only when fee savings, fill probability and opportunity cost can be supported by evidence. No new receipt, Binance request or execution authorization was used in this review.

### P0-A — Automated candle freshness correction (2026-12-09)

The retained December 9 run report includes OPERATOR_STOP_REQUESTED. The campaign stop marker was last written at 09:49:32 UTC+07. The process exited after the local cooperative stop check and final verification at 09:49:40.167, ahead of both deadlines. The retained records identify the stop mechanism and do not identify the person who created the marker. Actual execution evidence stayed read-only.

Automated TradingSession binds verified closed-candle identity to a monotonic validity window. The coordinator's tight exchange upper bound determines expiry and its lower bound determines publication-based refresh, with existing grace. A 300-second session slot coalesces bootstrap and formal publication work without extra calls. An expired, incomplete, invalid or clock-discontinuous snapshot withholds analysis-dependent decisions and dispatch. Protecting inventory with a fresh bid still uses the existing risk exit and preflight. Telemetry retains expected closed identities, expiry, freshness, combined regime reason and H4/H1 PASS/FAIL/NOT_EVALUATED condition evidence.

Integrated mocked HTTPS A/B used the same off-boundary startup, 161 BUY evaluations and three full analysis batches on both paths. Legacy freshness passed 18/161 and candle-aware freshness passed 101/161. The corrected batch offsets were 0, 485 and 785 seconds. The initial snapshot expired at 185 seconds and the first ineligible refresh slot accounts for the 300-second bootstrap gap. Both paths used 24 analysis requests and weight 36. Observed combined TRANSITION was CONFLICTING_TIMEFRAMES, with H4 BULLISH and H1 BEARISH. H1's bullish structure, EMA, DI and RSI checks failed while its bullish ADX check passed. This is integrated fixture evidence. The earlier 72/720 and 708/720 figures were aligned scheduling model results.

Focused mocked HTTPS pytest passed seven tests in 167.21 seconds, with 27 unrelated automated-session tests deselected. Coverage includes delayed publication, missing and invalid candles, exchange-clock discontinuity, a preflight crossing snapshot expiry, and a price-protected risk exit during invalid analysis.

Full offline pytest passed 1,383 tests in 473.44 seconds, preserving the 1,376-test baseline and the P0-FEE-A reference regression. The mocked MARKET ladder recorded nine filled orders, final verification VERIFIED, 12 analysis batches and 978 total attempts at weight 2,792. Test runs used isolated Windows temporary directories. Git whitespace check passed.

Economic entry remains proposed. Measure expected net proceeds against the cost allocated to executable BTC, measure total campaign economics separately with an explicit residual mark, and record immediately recoverable quote cash separately. With the December 8 acquisition and an assumed 0.1% quote SELL fee, the sold-quantity break-even is about 47,231.25 and its 0.5% research target is 47,467.40 USDT/BTC. Recovering all acquisition cash from the same rounded SELL requires 49,805.35, or 50,054.37 with 0.5% applied to all acquisition cash. A sell target must come from independent strategy evidence, with depth, fees, lot sizing and notional validated independently.

The former two-allocation UAT proposal is superseded for review. A bounded proof can use two explicitly approved fee-inclusive suballocations carved from one operating pool while protecting reserve and leaving all proceeds locked. Ongoing sequential operation would require an explicit rule to return reconciled and attributable quote cash to the designated pool after a terminal disposition, a policy for verified below-lot residual with separate ownership and cost basis, and a serialized handoff. Strictly retaining the existing 100-USDT per-campaign admission and locked-proceeds rules permits neither automatic handoff after a nonflat cycle nor a second independently funded cycle with the same funds. No economic gate, UAT authorization or capital-release policy was implemented.

### P0-FEE-B — Fee-aware automated entry and executable exit projection

Automated INITIAL_BUY and DCA_BUY now require the R1 projected MARKET SELL before the existing funding check and preflight binding. The BUY amount is derived from the approved candidate ceiling and observed commission. The projection reuses checked depth, account, symbol filters and commission, with no additional requests. It sweeps ask depth for expected rounded acquisition cost, sizes a SELL conservatively with the least favorable covered ask and SELL base-fee allowance, and revalidates bid depth, lot, price bands and notional. DCA combines current campaign-owned BTC with its remaining cost basis. Protective SELL follows its existing path.

Estimate telemetry separates executable P&L, residual cost and indicative value, immediately executable quote proceeds, break-even, 0.5% research target, and full-acquisition cash recovery. The projection also records an alternative BTC SELL commission case. Only verified resistance can provide target diagnostics. Profitability remains diagnostic and thresholds remain unchanged.

A mocked HTTPS comparison held the BUY preflight at 13 attempts and weight 121 in both cases. With the projection disabled it submitted INITIAL_BUY. With the projection enabled, a 9.97 USDT minimum rejected the fee- and lot-adjusted SELL before any order or reservation. Missing and stale commission cases also blocked entry. A separate mocked case exceeded MARKET_LOT_SIZE after projecting a DCA. It paused entries, retained monitoring and reconciled a later protective RISK_EXIT. The December 8 replay kept 0.00000981 BTC and about 0.46287518 USDT residual basis, projected 0.00018000 BTC executable, and yielded about -0.01367985 USDT for that observed later SELL price. Break-even, the 0.5% research target, and cash recovery were 47,231.25, 47,467.40 and 49,805.35 USDT/BTC respectively. Targeted offline pytest passed 142 tests in 88.93 seconds with 15 deselected.

The isolated UAT proposal uses two 10 USDT fee-inclusive slots inside a single 100 USDT operating pool, with 20 protected reserve and 60 unallocated. Normal strategy funding still requires full independent 100 USDT for each campaign. A distinct operator-approved UAT funding policy would bind both slot IDs, prove the independent pool after protected obligations, reserve both slots and the protected reserve at opening, and permit the second slot only after final BUY/SELL reconciliation and an explicitly permitted residual disposition. First-cycle proceeds stay locked and first-cycle BTC stays in its campaign. No lifecycle, residual transfer, capital-release policy or actual UAT is authorized by this step.

Acceptance: FEE_AWARE_EXIT_FEASIBILITY_OFFLINE_PASS. Full offline pytest passed 1,389 tests in 566.87 seconds, preserving all 1,383 baseline tests. The mocked MARKET ladder recorded an initial projection and five DCA projections, nine filled orders, and final verification VERIFIED. Its 978 attempts and planned weight 2,792 match the P0-A mocked baseline. Whitespace checks passed. The retained December 8 and December 9 journals and December 9 report matched their recorded SHA-256 values. No actual Binance request, real credential load, receipt issuance or trading session occurred.

### P0-UAT — Fixed-capital sequential FUNCTIONAL_UAT (2026-12-09)

The separate FUNCTIONAL_UAT CLI path uses one durable admission and credential claim for two TradingSession campaign journals. It persists independent 100 USDT capital, two 10 USDT allocations, the 20 USDT protected reserve and 60 USDT unallocated. It reuses R1 fee-aware BUY and SELL projection, actual order reconciliation and the existing campaign ledger without DCA or partial TP. B can only follow two filled and reconciled A orders, successful final account/open-order verification and fresh below-lot residual classification. A proceeds remain protected even if its ledger is flat. A failed transition or interrupted grant retains the registry lock and refuses automatic replay.

Mocked HTTPS CLI produced four reconciled orders, with IDs and trade IDs 1 through 4. A and B each spent 9.90000 USDT, received 9.79020000 USDT net SELL proceeds, retained 0.00000901 BTC with about 0.09019019 USDT cost basis, and recorded about -0.01960981 USDT realized P&L as functional testing cost. B excluded A's 9.79020000 USDT proceeds from its independent cash check. Aggregate actual fixture BUY spend was 19.80. The fixture used 92 requests at weight 626. The 448/1,356 scoped ceiling replaces the earlier 512/1,452 proposal because UAT does not load strategy candles. Targeted pytest passed 113 tests in 123.19 seconds with seven deselected.

Unissued actual proposal: approval 08f8f55463dc40adb9c39ff7af3e2e2a, fund b4f6b0f6b48f460ebc88b48e5574a898, session 5f3ceec932bd497fb9ee211eda719447, campaign A 176ad1a2241544b0be6e146c5d68127b, campaign B 38de2dc9539a4861b15872e548dde48c, external predecessor 17a7ab26c6914be2a1aec05f1051a337. Pin the absolute UTC activation T0 in the approved receipt. A BUY/SELL/final deadlines are T0 + 5/13/15 minutes and B deadlines are T0 + 20/28/30 minutes. Only one credential-load attempt and four total submits. With the currently retained 8.47944267 USDT predecessor obligation, the independent 100 USDT would require at least 108.47944267 USDT of exchange free quote if no other obligations apply. The local registry had zero active admissions. The actual funding, book, commission and residual probes remain pending. No receipt, actual credentials, actual exchange requests or actual orders were used.

Acceptance: FIXED_CAPITAL_MULTI_ORDER_UAT_OFFLINE_PASS. Full offline pytest passed all 1,397 tests in 528.50 seconds, preserving the 1,389-test baseline. The CLI completion and refusal paths were exercised through mocked HTTPS or an absent receipt. SHA-256 values for the retained December 8 and December 9 journals and December 9 report were preserved. The next gate is the explicitly approved actual Spot Demo FUNCTIONAL_UAT at the contracted scope.

### P0-UAT — Actual Demo attempt stopped before submission (2026-12-09)

The operator explicitly approved 08f8f55463dc40adb9c39ff7af3e2e2a and its fixed fund, two slots, deadlines and residual coexistence policy. The pre-start read found zero active admissions, identity conflicts or launch artifact conflicts, and exactly the named predecessor. The exact receipt was issued once and the existing live FUNCTIONAL_UAT CLI was invoked once. Windows launcher PID 10320 exited. T0 was 11:12:49.029 UTC+07. A BUY, SELL and final deadlines were 11:17:49.029, 11:25:49.029 and 11:27:49.029. B deadlines were 11:32:49.029, 11:40:49.029 and 11:42:49.029.

Admission confirmed residual coexistence and recorded one credential-load claim. Campaign A started at 11:12:52.332 UTC+07. At 11:12:53.311 it created the actual FUNCTIONAL_UAT INITIAL_BUY intent with a 10 USDT fee-inclusive ceiling and confirmed BTCUSDT bid/ask 47493.47/47493.48. All 13 BUY preflight requests returned HTTP 200. Their recorded monotonic request durations sum to 5.234 seconds, already beyond R1's strict five-second total freshness limit before processing time. The preflight was blocked. The journal retained PREFLIGHT_UNAVAILABLE and SESSION_INPUT_BLOCKED and did not retain the original exception, so the first failing validator cannot be identified. Signed free USDT was observed, but the independent fund proof and projected exit were not committed.

The final account and open-orders checks returned VERIFIED. The session stopped at 11:13:05.989 UTC+07. Total actual HTTP attempts/responses were 20/20 at weight 173, all HTTP 200: coexistence 2/22, price 1/2, BUY preflight 13/121 and final reads 4/28. There were zero order submissions, fills, BUY spend, realized trading cost, reservations, unresolved orders or new BTC. Slot B was never started. Approval is consumed and the registry retains its admission lock. No retry, retirement, release or additional execution was performed. The earlier actual evidence hashes matched. The requested actual acceptance condition was not met.
