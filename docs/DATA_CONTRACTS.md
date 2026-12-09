# Binance Spot REST API contracts — Step 02.01

Reviewed 2026-12-04 (Asia/Saigon). **DOCUMENTED** means supported by an official source. **UNVERIFIED** means a value, deployment behavior, or capability has not been established. **EMPIRICALLY_VERIFIED** requires captured runtime evidence. This review produced documentation evidence only. Project policies below describe future design.

## Official sources

| Source reviewed | Sections used / revision |
|---|---|
| [Binance Spot API docs](https://github.com/binance/binance-spot-api-docs) | Official repository and environment index, master |
| [Spot REST](https://github.com/binance/binance-spot-api-docs/blob/master/rest-api.md) and [Developer Portal REST](https://developers.binance.com/en/docs/products/spot/rest-api) | General API, HTTP, limits, security, general/market/account endpoints. Repository baseline [Spot changelog, updated 2026-12-03](https://github.com/binance/binance-spot-api-docs/blob/master/CHANGELOG.md). Portal has no revision recorded here. |
| [Public Market Data FAQ](https://github.com/binance/binance-spot-api-docs/blob/master/faqs/market_data_only.md) | REST allowlist, master |
| [Demo general info](https://github.com/binance/binance-spot-api-docs/blob/master/demo-mode/general-info.md), [Demo changelog](https://github.com/binance/binance-spot-api-docs/blob/master/demo-mode/CHANGELOG.md) | REST host substitution, Demo vs Testnet, maintenance. Changelog marked updated 2026-11-11, including 2026-10-14 REST kline staleness notice. |
| [Testnet general info](https://github.com/binance/binance-spot-api-docs/blob/master/testnet/general-info.md) | REST and reset behavior, master |
| [Filters](https://github.com/binance/binance-spot-api-docs/blob/master/filters.md), [Commission FAQ](https://github.com/binance/binance-spot-api-docs/blob/master/faqs/commission_faq.md), [Errors](https://github.com/binance/binance-spot-api-docs/blob/master/errors.md) | Symbol/exchange/asset filters, rate components and fee examples, errors, master |

## Environment contract

| Environment | Canonical HTTPS origin | Application scope |
|---|---|---|
| Production Public (P) | `https://data-api.binance.vision` | Anonymous research and market data. First seven GET routes below are explicitly listed in the Market Data FAQ. |
| Spot Demo (D) | `https://demo-api.binance.com` | Separate simulated account and realistic market feed. Demo docs direct consumers to the Spot API contracts with Demo URL substitution. Public market reads and future signed read-only account reads use this origin. |
| Spot Testnet | `https://testnet.binance.vision` | Separate testing service with independent market data, test keys and periodic resets. Out of project scope. |
| Production Trading | `https://api.binance.com` | Real-account service. Production private API access and trading are prohibited by project policy. |

All origins and scope references above follow the official FAQ, Demo, Testnet and REST sources listed. Build URLs from the origin plus the full path in the inventory. Binance's Demo and Testnet tables include `/api` in their REST base. Under the origin convention, the Demo time URL is `https://demo-api.binance.com/api/v3/time` exactly once. Reject paths such as `/api/api/v3/time`. Keep environment, host, credentials, storage and rate tracking separate. Demo market data, filters and fills are authoritative for Demo decisions. Keep Production research data in its own namespace.

## Endpoint inventory

All methods are GET. **P/D** denotes the documented public endpoint and its Demo counterpart via the documented host substitution. **D** denotes the project's future Demo-only use of a signed Spot account contract. All rows are **DOCUMENTED** at the Spot contract level. Demo-specific deployment, schema parity, exact weights, optional parameters and permissions remain **UNVERIFIED** at runtime for every row. Production access to the signed routes exists in Binance's Spot contract and is prohibited by project policy.

Prices are decimal strings in quote/base (USDT/BTC). Base and quote quantities are decimal strings in BTC and USDT where the symbol is BTCUSDT. IDs and counts are unitless. Timestamps default to Unix milliseconds. Every route may return HTTP failures or JSON `{code,msg}`. Common cases include HTTP 403, 429, 418 and 5xx and Binance `-1003` throttling. Signed requests additionally require `X-MBX-APIKEY`, `signature` and `timestamp`. Relevant signed errors include `-1021` timing, `-1022` signature and `-2015` key/IP/permission. Parameter errors below are representative rather than an exhaustive per-route guarantee. See [HTTP and Request Security](https://developers.binance.com/en/docs/products/spot/rest-api) and [Errors](https://github.com/binance/binance-spot-api-docs/blob/master/errors.md).

| Full path / official section | Env / security | Required / optional query | Response and units | Weight / known errors |
|---|---|---|---|---|
| [`/api/v3/ping`](https://github.com/binance/binance-spot-api-docs/blob/master/rest-api.md#test-connectivity) | P/D / NONE | None | Empty object, no data units | 1 / common errors |
| [`/api/v3/time`](https://github.com/binance/binance-spot-api-docs/blob/master/rest-api.md#check-server-time) | P/D / NONE | None | Object with integer `serverTime` | 1 / common errors |
| [`/api/v3/exchangeInfo`](https://github.com/binance/binance-spot-api-docs/blob/master/rest-api.md#exchange-information) | P/D / NONE | None / `symbol`, `symbols`, `permissions`, `showPermissionSets` (default true), `symbolStatus`. Use `symbol=BTCUSDT` alone. `permissions` and `symbolStatus` each conflict with `symbol` or `symbols`. | Object with timezone, serverTime, rateLimits, exchangeFilters and symbols. Symbol entries carry status, assets, precision, order types, Spot permissions and filters. Limits are counts per interval, filter units depend on rule. | 20 / `-1121` invalid symbol |
| [`/api/v3/klines`](https://github.com/binance/binance-spot-api-docs/blob/master/rest-api.md#klinecandlestick-data) | P/D / NONE | `symbol`, `interval` / `startTime`, `endTime`, `timeZone`, `limit` | Array of 12-field arrays, see OHLCV below | 2 / `-1120` interval, `-1121` symbol, `-1102` missing/invalid required input |
| [`/api/v3/ticker/price`](https://github.com/binance/binance-spot-api-docs/blob/master/rest-api.md#symbol-price-ticker) | P/D / NONE | None / `symbol` or `symbols`, `symbolStatus` | `{symbol,price}` object for `symbol`, otherwise array | 2 for `symbol`, 4 otherwise / `-1121` symbol, `-1220` single-symbol status mismatch. Multi/all mismatches excluded. |
| [`/api/v3/ticker/bookTicker`](https://github.com/binance/binance-spot-api-docs/blob/master/rest-api.md#symbol-order-book-ticker) | P/D / NONE | None / `symbol` or `symbols`, `symbolStatus` | `{symbol,bidPrice,bidQty,askPrice,askQty}` or array as above. Quantities in base. | 2 for `symbol`, 4 otherwise / same symbol and status cases as price ticker |
| [`/api/v3/depth`](https://github.com/binance/binance-spot-api-docs/blob/master/rest-api.md#order-book) | P/D / NONE | `symbol` / `limit` (default 100, max 7500), `symbolStatus` | Snapshot `{lastUpdateId,bids,asks}`, each level is [price, base quantity] | 5/25/50/250/500 for 1–100/101–500/501–1000/1001–5000/5001–7500 / `-1121`, `-1220` mismatch |
| [`/api/v3/account`](https://github.com/binance/binance-spot-api-docs/blob/master/rest-api.md#account-information-user_data) | D / USER_DATA | Common signed fields / `recvWindow`, `omitZeroBalances` (default false) | Object with balance entries `{asset,free,locked}` in each named asset and account type, permissions, flags, updateTime, commission rates and UID. Use decimal rate fields for fee estimates. | 20 / signed errors |
| [`/api/v3/account/commission`](https://github.com/binance/binance-spot-api-docs/blob/master/rest-api.md#query-commission-rates-user_data) | D / USER_DATA | Common signed fields and `symbol`. Endpoint table lists no optional parameters. General signed docs describe `recvWindow`; omission and Demo acceptance of an explicit value are separate verification cases. | Object with symbol, three commission groups (dimensionless decimal rates) and discount object | 20 / signed errors and `-1121` |
| [`/api/v3/openOrders`](https://github.com/binance/binance-spot-api-docs/blob/master/rest-api.md#current-open-orders-user_data) | D / USER_DATA | Common signed fields / `symbol`, `recvWindow`. Project uses BTCUSDT. | Array of open orders with IDs, status, side, type, time in force, prices, original and executed base qty, quote amounts and timestamps; conditional fields vary by order. | 6 with symbol, 80 without / signed errors and `-1121` |
| [`/api/v3/myTrades`](https://github.com/binance/binance-spot-api-docs/blob/master/rest-api.md#account-trade-list-user_data) | D / USER_DATA | Common signed fields and `symbol` / `orderId`, `fromId`, `startTime`, `endTime`, `limit` (default 500, max 1000), `recvWindow` | Array with trade/order IDs, price, qty, quoteQty, commission, commissionAsset, time, buyer/maker/match flags | 20 without orderId, 5 with / signed errors, `-1121`, invalid combinations or range |

For `myTrades`, the supported selectors with symbol are none, orderId, startTime, endTime, fromId, startTime plus endTime, or orderId plus fromId. Both time bounds span at most 24 hours. `fromId` is inclusive. On reconciliation, deduplicate by environment, symbol and trade ID. Order-list IDs and balance timestamps must be interpreted in their own environment. See [Account trade list](https://github.com/binance/binance-spot-api-docs/blob/master/rest-api.md#account-trade-list-user_data).

## OHLCV contract

**DOCUMENTED.** The project selects BTCUSDT and intervals `4h`, `1h`, `15m`, `5m`. Open time identifies a bar within a symbol and interval. Interval boundaries default to UTC (`timeZone=0`), and both time bounds are interpreted in UTC even if `timeZone` changes. REST defaults to Unix milliseconds unless a microsecond response header is selected. General REST ordering applies. With neither bound, get the latest bars. With start only, get the oldest results from that time. With end only, get the latest up to that time. Both bounds start from the lower bound and stop at the upper bound, subject to limit. Default 500, maximum 1000 rows per request. See [Klines](https://github.com/binance/binance-spot-api-docs/blob/master/rest-api.md#klinecandlestick-data) and [General REST](https://developers.binance.com/en/docs/products/spot/rest-api).

| Index | Field | Unit / meaning |
|---|---|---|
| 0 | Open time | Integer ms, first instant of interval |
| 1 | Open | Decimal string, USDT/BTC |
| 2 | High | Decimal string, USDT/BTC |
| 3 | Low | Decimal string, USDT/BTC |
| 4 | Close | Decimal string, USDT/BTC |
| 5 | Volume | Decimal string, BTC |
| 6 | Close time | Integer ms, end of interval as represented by API, example is next opening minus 1 ms |
| 7 | Quote asset volume | Decimal string, USDT |
| 8 | Number of trades | Integer count |
| 9 | Taker buy base asset volume | Decimal string, BTC |
| 10 | Taker buy quote asset volume | Decimal string, USDT |
| 11 | Unused field | Ignore, no domain unit |

**Project policy.** Use UTC and ms explicitly at the integration boundary, decode prices/volumes as Decimal and keep source origin and fetch time. Use a trusted same-environment server-time estimate and accept only rows whose close time is strictly earlier than that estimate after allowing for clock uncertainty. Treat the current bar as provisional and re-fetch after the boundary. Use (environment, symbol, interval, open time) as the key. Identical closed duplicates are idempotent, conflicting duplicates invalidate the batch pending re-fetch. Validate field count, units, OHLC ordering, cadence and progress. Page forward using last accepted open time plus the interval; enforce requested bounds locally and stop on no progress, exhausted range or empty page. Boundary inclusivity and Demo completeness should be exercised later. Missing intervals are detected from sorted open times against expected UTC cadence. Re-fetch gaps, preserve provenance, and fail closed for buys when gaps or stale data remain. Require the last expected closed bar within a future verified publication grace period. A successful HTTP response can contain stale candles, as the [Demo changelog](https://github.com/binance/binance-spot-api-docs/blob/master/demo-mode/CHANGELOG.md) documents. Never fill Demo gaps with Production rows.

## Trading filters

**DOCUMENTED.** Evaluate every applicable rule using metadata for the relevant environment. Obtain current filters from `exchangeInfo` and consider account-relevant filters where required. Read status, spot permissions and allowed order types as well. Live values for BTCUSDT in either origin and applicability to the specific Demo account are **UNVERIFIED**. See [Filters](https://github.com/binance/binance-spot-api-docs/blob/master/filters.md) and [Query relevant filters](https://github.com/binance/binance-spot-api-docs/blob/master/rest-api.md#query-relevant-filters-user_data).

| Filter | Contract and project impact |
|---|---|
| PRICE_FILTER | Enabled minimum, maximum and tick constrain price and stop price. Zero disables the corresponding price rule. Snap Decimal prices to tick using intent-aware rounding and recheck. |
| LOT_SIZE, MARKET_LOT_SIZE | Minimum, maximum and step constrain quantity for the applicable order type. Round down available sell quantity to compliant steps. Recheck after rounding and after fees. |
| MIN_NOTIONAL | Minimum price × quantity in quote. Market applicability uses applyToMarket and a reference/average per exchange rules. Small buys or partial TPs may be infeasible. |
| NOTIONAL | Minimum and maximum quote notional, with separate market applicability flags and average window. Check both limits after rounding. |
| PERCENT_PRICE, PERCENT_PRICE_BY_SIDE | Dynamic price bands based on the exchange reference or weighted average and multipliers. The side-specific filter has separate bid/ask bands. A valid tick may still fail the band. |
| MAX_NUM_ORDERS, EXCHANGE_MAX_NUM_ORDERS | Symbol and exchange open-order ceilings. Count pending buys and exits; retain capacity for exit. These are separate from timed unfilled-order limits. |
| Other relevant filters | MAX_POSITION includes base balance and open buy quantity. MAX_ASSET can limit per-order asset amounts. Algo, iceberg and order-list ceilings apply when using those order types. Unknown applicable filters block approval until understood. |

**Project policy.** Respect the 100 USDT cap across filled exposure, reserved orders and fees. Skip a DCA level when no compliant size fits and keep at most five. Allow compliant TP consolidation within the strategy rules or one full risk exit. Never round the sale above free BTC or increase a buy to meet a minimum at the expense of budget. On emergency exit, reconcile pending buys and fills first, evaluate market-order rules where applicable, and record residual BTC as dust when it cannot be sold. An attempted exit requires fills and reconciliation before it is treated as complete.

## Commission

**DOCUMENTED.** Symbol rates have standard, special and tax components. For each applicable group, the maker/taker liquidity role is combined with buyer/seller side. Compute estimates on the received amount (buy in base, sell in quote) following the FAQ. Account/symbol discount flags, discount asset and fraction describe eligibility. The FAQ applies the discount to standard commission when the applicable BNB payment is possible; tax and special commissions are excluded from the discount. Fee payment can fall back to the received asset. Actual per-fill amount and asset come from Demo fills or `myTrades`. Actual Demo rates, discount behavior and fee asset remain **UNVERIFIED**. There is no assumed 0.1% rate. See [Commission FAQ](https://github.com/binance/binance-spot-api-docs/blob/master/faqs/commission_faq.md) and [Account trade list](https://github.com/binance/binance-spot-api-docs/blob/master/rest-api.md#account-trade-list-user_data).

**Project accounting.** A fee in BTC on a buy reduces BTC received and raises effective average cost per net BTC. Quote fees increase acquisition cost or reduce sell proceeds. Third-asset fees are valued in USDT with timestamped provenance. Average entry is total acquisition cost divided by net inventory; do not add the equivalent of a base fee again if already reflected through net inventory. Realized PnL uses net proceeds less allocated average cost basis and any fees not already included. Unrealized PnL uses remaining inventory and its carrying basis, with estimated fees/slippage for a net exit view. Replace estimates with actual fees on reconciliation.

## Security and reliability

- **DOCUMENTED.** Public requests use NONE. Account reads use signed USER_DATA. Spot REST lists HMAC, RSA and Ed25519 keys. The project proposes HMAC-SHA256 and a Demo-only key with minimum read permissions in a later approved step. Accepted Demo key types and actual key scopes remain **UNVERIFIED**. See [Request Security](https://developers.binance.com/en/docs/products/spot/rest-api#request-security) and [Demo general info](https://github.com/binance/binance-spot-api-docs/blob/master/demo-mode/general-info.md).
- **DOCUMENTED.** Signed timestamps identify the current request time. General `recvWindow` default is 5000 ms, max 60000 ms with up to three decimal places. Server logic also bounds client timestamps to less than one second ahead. **Project policy.** Estimate offset and uncertainty using samples of same-origin server time and round-trip latency, refresh it and fail closed on excessive skew. Use ms timestamps and a small window rather than masking clock errors. See [Timing security](https://developers.binance.com/en/docs/products/spot/rest-api#timing-security).
- **DOCUMENTED.** `exchangeInfo.rateLimits` advertises the request and order windows; weight is IP-based and consumption is reported in `X-MBX-USED-WEIGHT-*`. Order-count limits are account scoped. On 429 back off; on 418 suspend that route/origin's traffic for the ban interval, and respect `Retry-After` in seconds for both. **Project policy.** Coordinate a per-IP budget across clients where applicable. If a throttling response lacks a usable header, suspend or apply a conservative cooldown. Retry transient read-only GET failures with bounded backoff, jitter and a deadline. Re-sign retries with fresh time where appropriate. Do not blindly retry malformed requests, permission failures or bad signatures. See [Limits](https://developers.binance.com/en/docs/products/spot/rest-api#limits).
- **DOCUMENTED.** A server processing timeout can return `-1007`; HTTP 5xx or a timeout after a write may leave execution unknown. **Project policy.** Future authorized execution must persist a stable client order ID and reconcile via Demo order status, user-data events and fills before considering a retry. Missing open orders alone cannot establish no fill. A local connection/read timeout is transport evidence and does not settle execution state. Keep new buys locked while a write is unresolved. See [General API Information](https://developers.binance.com/en/docs/products/spot/rest-api#general-api-information).
- **Project policy.** Allowlist exact HTTPS hosts and full paths, keep TLS validation on and prevent credential forwarding through redirects. Separate Demo-only secret storage, public research and Demo records. Redact API key, signing material, signatures, signed URLs and sensitive account payloads from logs and evidence. Never fall back across environments. Execution remains LOCKED and risk approval PENDING.

## Future verification cases

These were open verification cases at the initial contract review. See the individual observations below and the 02.09 acceptance summary for current scope. Runtime checks require separate authorization. Record environment, UTC time, request shape without credentials, HTTP status, sanitized response or schema and relevant weight headers. Only observed results can become **EMPIRICALLY_VERIFIED**.

| Case | Expected evidence |
|---|---|
| Public connectivity | Anonymous ping on the allowlisted origin returns success and empty JSON object. |
| Server timestamp | Check time in P and D independently, confirm epoch ms, compare to measured round-trip and estimate drift. |
| BTCUSDT availability | P/D exchangeInfo for BTCUSDT, compare actual status, base/quote, Spot permissions and order types. |
| Symbol filters | Capture current symbol, exchange and relevant asset rules in D, retain P separately, exercise Decimal rounding and impossible sizes offline. |
| OHLCV schema | P/D sample for all four intervals, verify 12 positions, asset units, timestamp bounds, pagination/limits and provenance. |
| Closed candles | Sample on both sides of a UTC interval boundary, check provisional versus closed behavior, continuity, duplicates and acceptable publication delay. |
| Demo authentication | After explicit authorization, verify Demo-only read permissions and HMAC compatibility with signed account GET, validate timing and redaction. |
| Demo balance | Confirm Demo account type and BTC/USDT free/locked schema, including treatment of zero balances. |
| Account commission | Verify BTCUSDT commission groups, discount fields, signed parameters and weight on Demo. Validate fee asset and amounts later against authorized Demo fills or existing recorded fills. |
| Other reads | Compare Demo ticker, bookTicker, depth, openOrders and myTrades fields, optional arguments and observed weights. Use existing order/fill history or record empty responses with their limits. |

Proposed Step 02.02 scope, pending a separate start: `src/trading_bot/providers/__init__.py`, `src/trading_bot/providers/binance_public.py`, `tests/test_binance_public.py`. Anonymous Public client with mocked transport and offline tests, including URL composition, no credentials, error and weight handling. Public runtime smoke belongs to Step 02.03.

## Step 02.03 runtime evidence — 2026-12-04

Offline tests passed. Live execution awaits explicit confirmation and required network approval. Actual Binance HTTP requests: 0 of 4. There are no observed HTTP statuses, response headers, server timestamps, RTTs, or clock offsets.

| Environment | Method and path | Runtime evidence |
|---|---|---|
| PRODUCTION_PUBLIC | GET /api/v3/ping | UNVERIFIED, skipped at approval gate |
| PRODUCTION_PUBLIC | GET /api/v3/time | UNVERIFIED, skipped at approval gate |
| DEMO_PUBLIC | GET /api/v3/ping | UNVERIFIED, skipped at approval gate |
| DEMO_PUBLIC | GET /api/v3/time | UNVERIFIED, skipped at approval gate |

The documented endpoint contracts remain DOCUMENTED. All other runtime fields remain UNVERIFIED. A future run can infer HTTP 200 from client success; success headers are unavailable through the client interface. The runner emits exit code 3 for a stop-all condition, so an operator must skip the second environment when the first returns 3.

## Step 02.03B live evidence — 2026-12-04

**LIVE_SMOKE_PASS.** Executed Production Public first, then Demo Public after the Production runner exited 0 without a global stop. Both runners exited 0. Exactly four anonymous GET requests completed, one per row. Each success implies HTTP 200 under the client contract. Success headers, including request weight and Retry-After, are unavailable from the existing client. No API errors, stop conditions, retries or skipped checks occurred.

| Environment / hostname | Method and path | Attempt | Start UTC | End UTC | RTT ms | Schema | Runtime status |
|---|---|---:|---|---|---:|---|---|
| PRODUCTION_PUBLIC / data-api.binance.vision | GET /api/v3/ping | 1 | 2026-12-04T03:59:09.798747+00:00 | 2026-12-04T03:59:10.174429+00:00 | 375 | PASS | EMPIRICALLY_VERIFIED |
| PRODUCTION_PUBLIC / data-api.binance.vision | GET /api/v3/time | 1 | 2026-12-04T03:59:10.174429+00:00 | 2026-12-04T03:59:10.491232+00:00 | 328 | PASS | EMPIRICALLY_VERIFIED |
| DEMO_PUBLIC / demo-api.binance.com | GET /api/v3/ping | 1 | 2026-12-04T03:59:17.925897+00:00 | 2026-12-04T03:59:18.282371+00:00 | 359 | PASS | EMPIRICALLY_VERIFIED |
| DEMO_PUBLIC / demo-api.binance.com | GET /api/v3/time | 1 | 2026-12-04T03:59:18.282371+00:00 | 2026-12-04T03:59:18.636070+00:00 | 360 | PASS | EMPIRICALLY_VERIFIED |

| Environment | Raw serverTime (ms) | Server UTC | Local before / after (ms) | Midpoint (ms) | Estimated offset (ms) | Unit diagnostic |
|---|---:|---|---|---:|---:|---|
| PRODUCTION_PUBLIC | 1796356750563 | 2026-12-04T03:59:10.563000+00:00 | 1796356750174.429 / 1796356750491.232 | 1796356750332.831 | +230.169 | Plausible Unix ms, normal offset |
| DEMO_PUBLIC | 1796356758706 | 2026-12-04T03:59:18.706000+00:00 | 1796356758282.371 / 1796356758636.070 | 1796356758459.220 | +246.780 | Plausible Unix ms, normal offset |

Verification covers anonymous connectivity and the empty ping object and positive, plausible millisecond serverTime observed on these hosts. Neither time sample indicated a wall-clock discontinuity. Midpoint offsets are single-sample diagnostics. Permanent clock synchronization, observed success response headers, and all other runtime contracts (including BTCUSDT availability, filters, candles, Demo authentication, balances and commission) remain UNVERIFIED.

## Step 02.04B live BTCUSDT exchange information — 2026-12-04

**LIVE_SYMBOL_PASS.** One anonymous GET per approved origin, Production first. Both commands exited 0. The complete path was `/api/v3/exchangeInfo?symbol=BTCUSDT`. Both responses passed schema and parser validation. HTTP 200 is inferred from the client success contract. Response byte size, successful HTTP weight headers and Retry-After are NOT_OBSERVABLE through this client. No Binance error code, retries, redirects, global stop or skipped requests.

| Environment | Hostname | Requests | Start UTC | Retrieved UTC | Monotonic RTT |
|---|---|---:|---|---|---:|
| PRODUCTION_PUBLIC | data-api.binance.vision | 1 | 2026-12-04T04:11:28.580228+00:00 | 2026-12-04T04:11:29.069738+00:00 | 485 ms |
| DEMO_PUBLIC | demo-api.binance.com | 1 | 2026-12-04T04:11:38.290754+00:00 | 2026-12-04T04:11:38.637417+00:00 | 359 ms |

### Public symbol comparison

| Field | Production Public | Demo Public | Comparison |
|---|---|---|---|
| Symbol, base and quote | BTCUSDT, BTC, USDT | BTCUSDT, BTC, USDT | MATCH |
| Status and Spot flag | TRADING, true | TRADING, true | MATCH |
| Base and quote asset precision | 8, 8 | 8, 8 | MATCH |
| Order types | LIMIT, LIMIT_MAKER, MARKET, STOP_LOSS, STOP_LOSS_LIMIT, TAKE_PROFIT, TAKE_PROFIT_LIMIT | LIMIT, LIMIT_MAKER, MARKET, STOP_LOSS, STOP_LOSS_LIMIT, TAKE_PROFIT, TAKE_PROFIT_LIMIT | MATCH |
| permissions | [] | [] | MATCH |
| permissionSets | One group, 224 entries | One group, 224 entries | MATCH |
| Exchange filters | [] | [] | MATCH |
| Asset filters | Absent | Absent | NOT_AVAILABLE |
| Missing project baseline filters | None | None | MATCH |
| Account permissions and order acceptance | Unverified | Unverified | UNVERIFIED |

Full public permissionSets, independently observed and identical across the two snapshots:

```json
[["SPOT","MARGIN","TRD_GRP_004","TRD_GRP_005","TRD_GRP_006","TRD_GRP_015","TRD_GRP_016","TRD_GRP_017","TRD_GRP_018","TRD_GRP_019","TRD_GRP_020","TRD_GRP_021","TRD_GRP_022","TRD_GRP_023","TRD_GRP_024","TRD_GRP_025","TRD_GRP_049","TRD_GRP_050","TRD_GRP_051","TRD_GRP_052","TRD_GRP_053","TRD_GRP_054","TRD_GRP_055","TRD_GRP_056","TRD_GRP_057","TRD_GRP_058","TRD_GRP_059","TRD_GRP_060","TRD_GRP_061","TRD_GRP_062","TRD_GRP_063","TRD_GRP_064","TRD_GRP_065","TRD_GRP_066","TRD_GRP_067","TRD_GRP_068","TRD_GRP_069","TRD_GRP_070","TRD_GRP_071","TRD_GRP_072","TRD_GRP_073","TRD_GRP_074","TRD_GRP_075","TRD_GRP_076","TRD_GRP_077","TRD_GRP_078","TRD_GRP_079","TRD_GRP_080","TRD_GRP_081","TRD_GRP_082","TRD_GRP_083","TRD_GRP_084","TRD_GRP_085","TRD_GRP_086","TRD_GRP_087","TRD_GRP_088","TRD_GRP_089","TRD_GRP_090","TRD_GRP_091","TRD_GRP_092","TRD_GRP_093","TRD_GRP_094","TRD_GRP_095","TRD_GRP_096","TRD_GRP_097","TRD_GRP_098","TRD_GRP_099","TRD_GRP_100","TRD_GRP_101","TRD_GRP_102","TRD_GRP_103","TRD_GRP_104","TRD_GRP_105","TRD_GRP_106","TRD_GRP_107","TRD_GRP_108","TRD_GRP_109","TRD_GRP_110","TRD_GRP_111","TRD_GRP_112","TRD_GRP_113","TRD_GRP_114","TRD_GRP_115","TRD_GRP_116","TRD_GRP_117","TRD_GRP_118","TRD_GRP_119","TRD_GRP_120","TRD_GRP_121","TRD_GRP_122","TRD_GRP_123","TRD_GRP_124","TRD_GRP_125","TRD_GRP_126","TRD_GRP_127","TRD_GRP_128","TRD_GRP_129","TRD_GRP_130","TRD_GRP_131","TRD_GRP_132","TRD_GRP_133","TRD_GRP_134","TRD_GRP_135","TRD_GRP_136","TRD_GRP_137","TRD_GRP_138","TRD_GRP_139","TRD_GRP_140","TRD_GRP_141","TRD_GRP_142","TRD_GRP_143","TRD_GRP_144","TRD_GRP_145","TRD_GRP_146","TRD_GRP_147","TRD_GRP_148","TRD_GRP_149","TRD_GRP_150","TRD_GRP_151","TRD_GRP_152","TRD_GRP_153","TRD_GRP_154","TRD_GRP_155","TRD_GRP_156","TRD_GRP_157","TRD_GRP_158","TRD_GRP_159","TRD_GRP_160","TRD_GRP_161","TRD_GRP_162","TRD_GRP_163","TRD_GRP_164","TRD_GRP_165","TRD_GRP_166","TRD_GRP_167","TRD_GRP_168","TRD_GRP_169","TRD_GRP_170","TRD_GRP_171","TRD_GRP_172","TRD_GRP_173","TRD_GRP_174","TRD_GRP_175","TRD_GRP_176","TRD_GRP_177","TRD_GRP_178","TRD_GRP_179","TRD_GRP_180","TRD_GRP_181","TRD_GRP_182","TRD_GRP_183","TRD_GRP_184","TRD_GRP_185","TRD_GRP_186","TRD_GRP_187","TRD_GRP_188","TRD_GRP_189","TRD_GRP_190","TRD_GRP_191","TRD_GRP_192","TRD_GRP_193","TRD_GRP_194","TRD_GRP_195","TRD_GRP_196","TRD_GRP_197","TRD_GRP_198","TRD_GRP_199","TRD_GRP_200","TRD_GRP_201","TRD_GRP_202","TRD_GRP_203","TRD_GRP_204","TRD_GRP_205","TRD_GRP_206","TRD_GRP_207","TRD_GRP_208","TRD_GRP_209","TRD_GRP_210","TRD_GRP_211","TRD_GRP_212","TRD_GRP_213","TRD_GRP_214","TRD_GRP_215","TRD_GRP_216","TRD_GRP_217","TRD_GRP_218","TRD_GRP_219","TRD_GRP_220","TRD_GRP_221","TRD_GRP_222","TRD_GRP_223","TRD_GRP_224","TRD_GRP_225","TRD_GRP_226","TRD_GRP_227","TRD_GRP_228","TRD_GRP_229","TRD_GRP_230","TRD_GRP_231","TRD_GRP_232","TRD_GRP_233","TRD_GRP_234","TRD_GRP_235","TRD_GRP_236","TRD_GRP_237","TRD_GRP_238","TRD_GRP_239","TRD_GRP_240","TRD_GRP_242","TRD_GRP_243","TRD_GRP_244","TRD_GRP_245","TRD_GRP_246","TRD_GRP_247","TRD_GRP_248","TRD_GRP_249","TRD_GRP_250","TRD_GRP_251","TRD_GRP_252","TRD_GRP_253","TRD_GRP_256","TRD_GRP_258","TRD_GRP_259","TRD_GRP_271"]]
```

### Complete observed symbol filter comparison

| Filter | Production Public parameters | Demo Public parameters | Comparison | Parser coverage or additional input |
|---|---|---|---|---|
| PRICE_FILTER | minPrice=`0.01000000`, maxPrice=`1000000.00000000`, tickSize=`0.01000000` | minPrice=`0.01000000`, maxPrice=`1000000.00000000`, tickSize=`0.01000000` | MATCH | Parsed |
| LOT_SIZE | minQty=`0.00001000`, maxQty=`9000.00000000`, stepSize=`0.00001000` | minQty=`0.00001000`, maxQty=`9000.00000000`, stepSize=`0.00001000` | MATCH | Parsed |
| ICEBERG_PARTS | limit=100 | limit=100 | MATCH | Unsupported |
| MARKET_LOT_SIZE | minQty=`0.00000000`, maxQty=`176.95063602`, stepSize=`0.00000000` | minQty=`0.00000000`, maxQty=`176.95063602`, stepSize=`0.00000000` | MATCH | market_quantity_step_semantics |
| TRAILING_DELTA | minTrailingAboveDelta=10, maxTrailingAboveDelta=2000, minTrailingBelowDelta=10, maxTrailingBelowDelta=2000 | minTrailingAboveDelta=10, maxTrailingAboveDelta=2000, minTrailingBelowDelta=10, maxTrailingBelowDelta=2000 | MATCH | Unsupported |
| PERCENT_PRICE_BY_SIDE | bidMultiplierUp=`1.2`, bidMultiplierDown=`0.5`, askMultiplierUp=`2`, askMultiplierDown=`0.8`, avgPriceMins=5 | bidMultiplierUp=`1.2`, bidMultiplierDown=`0.5`, askMultiplierUp=`2`, askMultiplierDown=`0.8`, avgPriceMins=5 | MATCH | reference_or_average_price |
| NOTIONAL | minNotional=`5.00000000`, applyMinToMarket=true, maxNotional=`9000000.00000000`, applyMaxToMarket=false, avgPriceMins=5 | minNotional=`5.00000000`, applyMinToMarket=true, maxNotional=`9000000.00000000`, applyMaxToMarket=false, avgPriceMins=5 | MATCH | reference_or_average_price |
| MAX_NUM_ORDERS | maxNumOrders=200 | maxNumOrders=200 | MATCH | open_order_counts |
| MAX_NUM_ORDER_LISTS | maxNumOrderLists=20 | maxNumOrderLists=20 | MATCH | Unsupported |
| MAX_NUM_ALGO_ORDERS | maxNumAlgoOrders=5 | maxNumAlgoOrders=5 | MATCH | open_order_counts |
| MAX_NUM_ORDER_AMENDS | maxNumOrderAmends=10 | maxNumOrderAmends=10 | MATCH | Unsupported |

No additional unknown filter type appeared. Standalone MIN_NOTIONAL and PERCENT_PRICE were absent in both snapshots (NOT_AVAILABLE); NOTIONAL and PERCENT_PRICE_BY_SIDE were present. The market minimum quantity and market step are both exactly zero, displayed at eight decimal places from the Decimal values. This observation establishes no zero-value enforcement semantics.

Both responses returned the same rate-limit metadata. This is configuration metadata, not the observed request weight of either call.

| Rate limit type | Interval | Interval count | Limit | Comparison |
|---|---|---:|---:|---|
| REQUEST_WEIGHT | MINUTE | 1 | 6000 | MATCH |
| ORDERS | SECOND | 10 | 100 | MATCH |
| ORDERS | DAY | 1 | 200000 | MATCH |
| RAW_REQUESTS | MINUTE | 5 | 300000 | MATCH |

### Demo notional-only assessment

Demo NOTIONAL reported a 5 USDT minimum, applied to market orders, and a 9,000,000 USDT maximum, not applied to market orders. Against the observed minimum, proposed DCA levels 1–5 at 10, 10, 15, 20, 25 USDT are each PRELIMINARY_PASS. The total is 80 USDT with the proposed 20 USDT reserve. For 2, 3, 4 or 5 exit orders the theoretical minimum aggregate notionals are 10, 15, 20 or 25 USDT respectively, with each exit at or above 5 USDT. Proposed buy notional cannot establish available exit notional. Executable prices, quantity rounding, fees, balances, open-order counts and dynamic price inputs remain necessary for actual validation.

Connectivity, successful schema and the captured symbol/filter/rate-limit values are EMPIRICALLY_VERIFIED for the two specific snapshots. Binance filter semantics remain DOCUMENTED where sourced. Actual enforcement, account permission, order acceptance and execution remain UNVERIFIED. Future Demo evaluation must obtain Demo-specific rules. Order validation readiness remains false.

## Step 02.05B live BTCUSDT OHLCV evidence — 2026-12-04

**LIVE_OHLCV_PASS.** Production Public (`data-api.binance.vision`) ran first, followed by Demo Public (`demo-api.binance.com`). Ten anonymous HTTPS GET requests completed, five per environment, with no errors, retries, redirects, fallback or skipped requests. Both diagnostic invocations exited 0. Every row below passed response schema and the existing parser. HTTP 200 is inferred from client success. Original response body bytes, successful weight headers and Retry-After are NOT_OBSERVABLE via the existing client. No additional requests were issued.

| Environment | GET target | Attempts | Start UTC | End UTC | Monotonic RTT ms |
|---|---|---:|---|---|---:|
| PRODUCTION_PUBLIC | `/api/v3/time` | 1 | 2026-12-04T04:23:48.746079+00:00 | 2026-12-04T04:23:49.447426+00:00 | 703 |
| PRODUCTION_PUBLIC | `/api/v3/klines?symbol=BTCUSDT&interval=4h&limit=200` | 1 | 2026-12-04T04:23:49.448427+00:00 | 2026-12-04T04:23:50.100236+00:00 | 640 |
| PRODUCTION_PUBLIC | `/api/v3/klines?symbol=BTCUSDT&interval=1h&limit=200` | 1 | 2026-12-04T04:23:50.112243+00:00 | 2026-12-04T04:23:50.846832+00:00 | 734 |
| PRODUCTION_PUBLIC | `/api/v3/klines?symbol=BTCUSDT&interval=15m&limit=200` | 1 | 2026-12-04T04:23:50.855834+00:00 | 2026-12-04T04:23:51.909441+00:00 | 1047 |
| PRODUCTION_PUBLIC | `/api/v3/klines?symbol=BTCUSDT&interval=5m&limit=200` | 1 | 2026-12-04T04:23:51.912438+00:00 | 2026-12-04T04:23:52.698103+00:00 | 797 |
| DEMO_PUBLIC | `/api/v3/time` | 1 | 2026-12-04T04:24:03.540288+00:00 | 2026-12-04T04:24:03.924199+00:00 | 391 |
| DEMO_PUBLIC | `/api/v3/klines?symbol=BTCUSDT&interval=4h&limit=200` | 1 | 2026-12-04T04:24:03.924199+00:00 | 2026-12-04T04:24:04.343782+00:00 | 421 |
| DEMO_PUBLIC | `/api/v3/klines?symbol=BTCUSDT&interval=1h&limit=200` | 1 | 2026-12-04T04:24:04.350780+00:00 | 2026-12-04T04:24:04.836041+00:00 | 485 |
| DEMO_PUBLIC | `/api/v3/klines?symbol=BTCUSDT&interval=15m&limit=200` | 1 | 2026-12-04T04:24:04.844040+00:00 | 2026-12-04T04:24:05.283791+00:00 | 438 |
| DEMO_PUBLIC | `/api/v3/klines?symbol=BTCUSDT&interval=5m&limit=200` | 1 | 2026-12-04T04:24:05.292779+00:00 | 2026-12-04T04:24:05.706363+00:00 | 406 |

### Same-environment server-time reference

| Environment | Raw serverTime ms | Server UTC | Local wall before/after ms | Estimated midpoint offset ms |
|---|---:|---|---|---:|
| PRODUCTION_PUBLIC | 1796358229401 | 2026-12-04T04:23:49.401000+00:00 | 1796358228746.0789 / 1796358229447.4263 | 304.248 |
| DEMO_PUBLIC | 1796358243980 | 2026-12-04T04:24:03.980000+00:00 | 1796358243540.288 / 1796358243924.199 | 247.756 |

A candle is temporally closed relative to the sampled server time only if its close time is strictly earlier than that sample. Sample age below is elapsed monotonic time from the time request completion to the kline request start/end. It does not advance the reference or account for the time request's own latency. The newest candle in every collection was uncertain under this rule. This classification establishes neither finalization nor freshness.

### Collection validation

All results are BTCUSDT. Gaps count discontinuities between observed opens; missing bars counts expected bars inside those gaps.

| Environment | Interval | Duration ms | Actual/requested | Sample age start/end ms | Closed relative/uncertain | Duplicate/out of order/gaps/missing bars | Invalid OHLC/volume | UTC alignment/close formula/Decimal |
|---|---|---:|---|---|---|---|---|---|
| PRODUCTION_PUBLIC | 4h | 14400000 | 200/200 | 0/640 | 199/1 | 0/0/0/0 | 0/0 | PASS/PASS/PASS |
| PRODUCTION_PUBLIC | 1h | 3600000 | 200/200 | 656/1390 | 199/1 | 0/0/0/0 | 0/0 | PASS/PASS/PASS |
| PRODUCTION_PUBLIC | 15m | 900000 | 200/200 | 1406/2453 | 199/1 | 0/0/0/0 | 0/0 | PASS/PASS/PASS |
| PRODUCTION_PUBLIC | 5m | 300000 | 200/200 | 2453/3250 | 199/1 | 0/0/0/0 | 0/0 | PASS/PASS/PASS |
| DEMO_PUBLIC | 4h | 14400000 | 200/200 | 0/421 | 199/1 | 0/0/0/0 | 0/0 | PASS/PASS/PASS |
| DEMO_PUBLIC | 1h | 3600000 | 200/200 | 421/906 | 199/1 | 0/0/0/0 | 0/0 | PASS/PASS/PASS |
| DEMO_PUBLIC | 15m | 900000 | 200/200 | 921/1359 | 199/1 | 0/0/0/0 | 0/0 | PASS/PASS/PASS |
| DEMO_PUBLIC | 5m | 300000 | 200/200 | 1375/1781 | 199/1 | 0/0/0/0 | 0/0 | PASS/PASS/PASS |

### Exact first and last candle observations

Prices are in USDT/BTC, base volumes in BTC and quote volumes in USDT according to the documented contract. Values below are preserved from the parsed snapshots.

| Environment | Interval / sample | Open/close Unix ms | Open/close UTC | Open/high/low/close | Base/quote volume | Trades | Taker-buy base/quote volume |
|---|---|---|---|---|---|---:|---|
| PRODUCTION_PUBLIC | 4h first | 1793491200000 / 1793505599999 | 2026-11-01T00:00:00.000Z / 2026-11-01T03:59:59.999Z | 77582.02000000 / 77897.03000000 / 77517.20000000 / 77802.00000000 | 776.61958000 / 60357468.19728420 | 146370 | 411.38986000 / 31971322.95417270 |
| PRODUCTION_PUBLIC | 4h last | 1796356800000 / 1796371199999 | 2026-12-04T04:00:00.000Z / 2026-12-04T07:59:59.999Z | 52050.00000000 / 52144.47000000 / 51650.00000000 / 51845.26000000 | 1432.88619000 / 74346158.19035710 | 214834 | 793.78023000 / 41177339.02216250 |
| PRODUCTION_PUBLIC | 1h first | 1795640400000 / 1795643999999 | 2026-11-25T21:00:00.000Z / 2026-11-25T21:59:59.999Z | 60267.51000000 / 60497.36000000 / 60166.00000000 / 60237.86000000 | 559.06228000 / 33719060.39394180 | 102663 | 321.10973000 / 19367624.65656210 |
| PRODUCTION_PUBLIC | 1h last | 1796356800000 / 1796360399999 | 2026-12-04T04:00:00.000Z / 2026-12-04T04:59:59.999Z | 52050.00000000 / 52144.47000000 / 51650.00000000 / 51848.37000000 | 1433.30436000 / 74367838.40471060 | 214918 | 794.19600000 / 41198894.80779600 |
| PRODUCTION_PUBLIC | 15m first | 1796178600000 / 1796179499999 | 2026-12-02T02:30:00.000Z / 2026-12-02T02:44:59.999Z | 59710.00000000 / 60122.85000000 / 59692.64000000 / 60019.17000000 | 305.76250000 / 18336713.77222630 | 69228 | 166.54861000 / 9985004.75758950 |
| PRODUCTION_PUBLIC | 15m last | 1796357700000 / 1796358599999 | 2026-12-04T04:15:00.000Z / 2026-12-04T04:29:59.999Z | 51859.09000000 / 51879.69000000 / 51650.00000000 / 51848.38000000 | 584.37883000 / 30258357.23254980 | 81419 | 339.10226000 / 17557868.42936320 |
| PRODUCTION_PUBLIC | 5m first | 1796298300000 / 1796298599999 | 2026-12-03T11:45:00.000Z / 2026-12-03T11:49:59.999Z | 52933.20000000 / 53005.20000000 / 52800.03000000 / 52917.07000000 | 334.56229000 / 17698195.72174160 | 62233 | 203.97924000 / 10789946.10561970 |
| PRODUCTION_PUBLIC | 5m last | 1796358000000 / 1796358299999 | 2026-12-04T04:20:00.000Z / 2026-12-04T04:24:59.999Z | 51739.35000000 / 51878.02000000 / 51702.97000000 / 51848.38000000 | 169.92442000 / 8803681.81144660 | 30081 | 92.93380000 / 4814759.68130080 |
| DEMO_PUBLIC | 4h first | 1793491200000 / 1793505599999 | 2026-11-01T00:00:00.000Z / 2026-11-01T03:59:59.999Z | 77582.03000000 / 77898.14000000 / 77517.20000000 / 77802.00000000 | 784.54589000 / 60973457.74713700 | 47837 | 416.42585000 / 32362465.87098480 |
| DEMO_PUBLIC | 4h last | 1796356800000 / 1796371199999 | 2026-12-04T04:00:00.000Z / 2026-12-04T07:59:59.999Z | 52050.00000000 / 52144.03000000 / 51666.77000000 / 51872.20000000 | 1439.24042000 / 74676554.89082110 | 40190 | 798.08283000 / 41399805.00874840 |
| DEMO_PUBLIC | 1h first | 1795640400000 / 1795643999999 | 2026-11-25T21:00:00.000Z / 2026-11-25T21:59:59.999Z | 60267.51000000 / 60489.88000000 / 60161.08000000 / 60237.86000000 | 561.57379000 / 33869875.65966710 | 22800 | 322.31716000 / 19440084.41378390 |
| DEMO_PUBLIC | 1h last | 1796356800000 / 1796360399999 | 2026-12-04T04:00:00.000Z / 2026-12-04T04:59:59.999Z | 52050.00000000 / 52144.03000000 / 51666.77000000 / 51872.20000000 | 1439.24042000 / 74676554.89082110 | 40190 | 798.08283000 / 41399805.00874840 |
| DEMO_PUBLIC | 15m first | 1796178600000 / 1796179499999 | 2026-12-02T02:30:00.000Z / 2026-12-02T02:44:59.999Z | 59710.00000000 / 60122.85000000 / 59694.01000000 / 60019.17000000 | 306.55074000 / 18383304.29918990 | 7395 | 167.08238000 / 10016625.35308230 |
| DEMO_PUBLIC | 15m last | 1796357700000 / 1796358599999 | 2026-12-04T04:15:00.000Z / 2026-12-04T04:29:59.999Z | 51859.09000000 / 51879.69000000 / 51666.77000000 / 51872.20000000 | 589.28959000 / 30513952.20130940 | 16349 | 342.43724000 / 17730819.09259550 |
| DEMO_PUBLIC | 5m first | 1796298300000 / 1796298599999 | 2026-12-03T11:45:00.000Z / 2026-12-03T11:49:59.999Z | 52933.20000000 / 53003.57000000 / 52800.03000000 / 52903.02000000 | 334.98467000 / 17721275.78460000 | 10063 | 204.21705000 / 10802723.34411130 |
| DEMO_PUBLIC | 5m last | 1796358000000 / 1796358299999 | 2026-12-04T04:20:00.000Z / 2026-12-04T04:24:59.999Z | 51739.35000000 / 51887.23000000 / 51700.11000000 / 51833.18000000 | 178.43379000 / 9245119.74141260 | 6270 | 98.21794000 / 5088921.66296690 |

### Production versus Demo

Compared independently parsed rows by BTCUSDT, interval and open time. Every interval has identical timestamp coverage, shown by the per-environment first/last rows above, and contains 200 common open times. One last row per interval was excluded from the historical comparison because its close was uncertain relative to the two local server-time samples. Counts and differences below use Decimal values among the other 199 common rows. Differences are observations from two distinct environments.

| Interval | Overlap/compared/excluded | Production-only/Demo-only timestamps | Different open/high/low/close | Different base/quote/taker-base/taker-quote/trades | Max absolute open/high/low/close difference (USDT/BTC) |
|---|---|---|---|---|---|
| 4h | 200/199/1 | 0/0 | 17/113/121/60 | 199/199/199/199/199 | 326.05000000/249.41000000/568.62000000/329.32000000 |
| 1h | 200/199/1 | 0/0 | 16/113/117/77 | 199/199/199/199/199 | 22.85000000/34.30000000/47.41000000/28.19000000 |
| 15m | 200/199/1 | 0/0 | 32/131/130/104 | 199/199/199/199/199 | 153.31000000/22.89000000/71.66000000/147.46000000 |
| 5m | 200/199/1 | 0/0 | 31/151/164/162 | 199/199/199/199/199 | 63.52000000/33.62000000/61.26000000/86.00000000 |

| Interval | Max absolute base-volume difference | Quote-volume difference | Taker-buy base-volume difference | Taker-buy quote-volume difference | Trade-count difference |
|---|---:|---:|---:|---:|---:|
| 4h | 6472.59457000 | 416721206.46998890 | 4090.06481000 | 263340031.20778550 | 3210129 |
| 1h | 18.98053000 | 1151626.33567090 | 14.39933000 | 874461.79661960 | 882399 |
| 15m | 6.63044000 | 498309.08397220 | 3.95222000 | 350866.47849570 | 296403 |
| 5m | 2.05282000 | 112067.69931270 | 1.25643000 | 83756.11124140 | 107663 |

**EMPIRICALLY_VERIFIED** for the sampled 200-row queries only: observed values, successful parser path, millisecond timestamp plausibility, UTC interval alignment, inclusive close-time formula, chronological uniqueness and observed gap counts. Price and volume units remain **DOCUMENTED**. No independent economic validation was performed. Maximum 1000-row behavior, startTime and endTime semantics, pagination, original response size, sustained freshness, clock synchronization, WebSocket closure and order execution remain **UNVERIFIED**. Keep Production and Demo series separate.

## Step 02.05C — project candle quality policy

The offline evaluator consumes validated immutable Candle rows for one BTCUSDT environment and one UTC interval, together with a ServerTimeReference, associated CandleSnapshotMetadata and injected evaluation monotonic milliseconds. The caller must retain the exact reference object used for that acquisition. Request start/end, snapshot start/end and evaluation must use one integer-millisecond monotonic timeline. The time request must complete before or at snapshot start. Its RTT must equal end minus start. An indicated wall-clock discontinuity, invalid timing or provenance, impossible sample time or excessive RTT blocks readiness. An unavailable wall discontinuity indicator is accepted as unknown. Server timestamps must fall within the project plausibility window from 2017 inclusive to 2100 exclusive.

| Configurable setting | Initial value |
|---|---:|
| Close grace | 5000 ms |
| Max server-time sample age at evaluation | 30000 ms |
| Max snapshot age at evaluation | 30000 ms |
| Max server-time request RTT | 5000 ms |
| Minimum eligible candles | 199 |

Age limits are inclusive. Sample age is measured from time-request completion; snapshot age is measured from acquisition completion. The model assumes the exchange sampled serverTime during the observed time request and that server and local monotonic elapsed rates are comparable over the permitted short window. It uses serverTime plus elapsed from time-request completion as a lower bound and serverTime plus elapsed from time-request start as an upper bound. Midpoint offsets and local wall time are not used for eligibility.

A candle is eligible when snapshot-start lower bound >= close time + 1 ms + grace. A candle open later than the snapshot-end upper bound is rejected as future. Forming, in-grace and other uncertain candles are excluded. A later evaluation cannot make a provisional snapshot row eligible. At evaluation, floor the lower bound minus grace to a UTC interval boundary and subtract one interval to obtain the latest expected eligible open. Readiness requires that exact row and the minimum count of continuously spaced eligible rows.

Missing ranges report internal historical gaps between ordered, unique eligible rows, with inclusive first/last missing opens and slot counts. Missing latest eligibility is reported separately as STALE_CANDLES, including when a row became due after snapshot acquisition. Insufficient leading history is reported by the minimum count check. The evaluator rejects duplicates and descending timestamps rather than repairing the input. It leaves retry, deduplication, gap recovery and finalization outside this stage. Existing record identity and exchange observations remain unchanged.

The result carries readiness, a primary reason and all assessable issues in fixed order. It also carries provenance, raw/eligible/uncertain/excluded/selected counts, missing ranges and counts, duplicate and ordering counts, eligible range, expected latest open, both ages and snapshot metadata. Only DATA_READY exposes selected candles. A blocking result provides diagnostics with an empty selected collection. All thresholds and clock assumptions are project policy. Offline results establish neither live freshness nor independent exchange finalization.

## Step 02.05D.1 — market data acquisition contract

MarketDataService binds one existing public client environment and the existing CandleQualityPolicy. It accepts only BTCUSDT on the four supported intervals and a limit from 1 to 1000, defaulting to 200 H4 rows. Invalid inputs stop before any request. It attempts one server-time operation and, only after the time reference passes the engine's timing rules, one kline operation. A failed operation ends the invocation. There is no retry, alternate environment, pagination or cached substitute.

The service measures the server-time request on one integer-millisecond monotonic clock and derives RTT from the measured endpoints. It sets the wall discontinuity flag when wall time moves backward or differs from monotonic elapsed time by more than 100 ms, matching the smoke diagnostic. It measures the kline acquisition separately, uses the exact same reference object in the snapshot and injects the evaluation time. A wall discontinuity during kline acquisition blocks readiness with SNAPSHOT_TIMING_UNCERTAIN because the existing snapshot model has no separate wall discontinuity field. The existing conservative eligibility calculation and policy defaults are retained. The preflight uses the engine's internal timing check without constructing a provisional snapshot.

The immutable result records request provenance, attempt count, service status, reason, time reference, snapshot metadata, quality result and safe API error fields when available. Acquisition succeeds when both API calls return, independently of quality. If quality never runs, its result is absent. Only DATA_READY exposes selected analysis candles. Existing PublicAPIError codes are preserved; TLS certificate failures currently surface through the provider as CONNECTION_FAILURE, and redirects as INVALID_HTTP_RESPONSE with their HTTP status. No empirical runtime freshness or finalization claim is made.

## Step 02.05D.2 live market data quality evidence — 2026-12-04

**LIVE_DATA_QUALITY_PASS.** The unchanged service ran four times on Production Public (`data-api.binance.vision`) and then four times on Demo Public (`demo-api.binance.com`). Each invocation used one anonymous GET `/api/v3/time` and one anonymous GET `/api/v3/klines?symbol=BTCUSDT&interval={interval}&limit=200`, in that order. Eight service invocations, 16 client operation attempts and 16 HTTP responses were confirmed, with eight requests per environment. Both environment commands exited 0. The inline allowlist forwarded requests through the existing HTTPS transport and counted returned statuses. Successful header values, original body bytes and Retry-After were NOT_OBSERVABLE in this evidence. There were no API failures, skipped operations, retries, redirects, fallback or safety stops.

Used the unchanged default policy: 5000 ms close grace and max reference RTT, 30000 ms max server-time sample age and snapshot age, 199 minimum eligible rows. Each selected set retained its input environment, symbol and interval.

### Acquisition and timing

The two operation columns and the two HTTP status entries are time/klines in request order. HTTP statuses were observed at the existing transport boundary.

| Environment | Interval | Start UTC | Completion UTC | Service duration ms | Attempts/confirmed HTTP | Operation results | HTTP statuses |
|---|---|---|---|---:|---|---|---|
| PRODUCTION_PUBLIC | 4h | 2026-12-04T04:43:04.263698+00:00 | 2026-12-04T04:43:05.236275+00:00 | 968.000 | 2/2 | PASS/PASS | 200/200 |
| PRODUCTION_PUBLIC | 1h | 2026-12-04T04:43:05.236275+00:00 | 2026-12-04T04:43:06.162820+00:00 | 922.000 | 2/2 | PASS/PASS | 200/200 |
| PRODUCTION_PUBLIC | 15m | 2026-12-04T04:43:06.162820+00:00 | 2026-12-04T04:43:07.094284+00:00 | 938.000 | 2/2 | PASS/PASS | 200/200 |
| PRODUCTION_PUBLIC | 5m | 2026-12-04T04:43:07.094284+00:00 | 2026-12-04T04:43:08.119113+00:00 | 1015.000 | 2/2 | PASS/PASS | 200/200 |
| DEMO_PUBLIC | 4h | 2026-12-04T04:43:19.049755+00:00 | 2026-12-04T04:43:19.869514+00:00 | 812.000 | 2/2 | PASS/PASS | 200/200 |
| DEMO_PUBLIC | 1h | 2026-12-04T04:43:19.869514+00:00 | 2026-12-04T04:43:20.691028+00:00 | 829.000 | 2/2 | PASS/PASS | 200/200 |
| DEMO_PUBLIC | 15m | 2026-12-04T04:43:20.691028+00:00 | 2026-12-04T04:43:21.563144+00:00 | 875.000 | 2/2 | PASS/PASS | 200/200 |
| DEMO_PUBLIC | 5m | 2026-12-04T04:43:21.563144+00:00 | 2026-12-04T04:43:22.350748+00:00 | 781.000 | 2/2 | PASS/PASS | 200/200 |

| Environment | Interval | Raw serverTime ms | Time request start/end monotonic ms | Snapshot start/end/evaluation monotonic ms | Reference age/snapshot age ms | Acquisition lower/upper and evaluation lower (server ms) | Wall discontinuity |
|---|---|---:|---|---|---|---|---|
| PRODUCTION_PUBLIC | 4h | 1796359384768 | 11376453/11376890 | 11376890/11377421/11377421 | 531/0 | 1796359384768/1796359385736/1796359385299 | false |
| PRODUCTION_PUBLIC | 1h | 1796359385682 | 11377421/11377812 | 11377812/11378343/11378343 | 531/0 | 1796359385682/1796359386604/1796359386213 | false |
| PRODUCTION_PUBLIC | 15m | 1796359386619 | 11378343/11378750 | 11378750/11379281/11379281 | 531/0 | 1796359386619/1796359387557/1796359387150 | false |
| PRODUCTION_PUBLIC | 5m | 1796359387608 | 11379281/11379734 | 11379734/11380296/11380296 | 562/0 | 1796359387608/1796359388623/1796359388170 | false |
| DEMO_PUBLIC | 4h | 1796359399468 | 11391234/11391593 | 11391593/11392046/11392046 | 453/0 | 1796359399468/1796359400280/1796359399921 | false |
| DEMO_PUBLIC | 1h | 1796359400246 | 11392046/11392375 | 11392375/11392875/11392875 | 500/0 | 1796359400246/1796359401075/1796359400746 | false |
| DEMO_PUBLIC | 15m | 1796359401085 | 11392875/11393250 | 11393250/11393750/11393750 | 500/0 | 1796359401085/1796359401960/1796359401585 | false |
| DEMO_PUBLIC | 5m | 1796359401944 | 11393750/11394078 | 11394078/11394531/11394531 | 453/0 | 1796359401944/1796359402725/1796359402397 | false |

Each time reference and snapshot had the same environment, and the snapshot referenced the same time object. All timings satisfied time completion <= acquisition start <= acquisition completion <= evaluation. Bounds are the engine's documented calculations from recorded inputs, rather than independent clock measurements.

### Readiness comparison

Counts are raw/eligible/forming or uncertain/excluded/selected. The last expected and available values are UTC Unix millisecond opens. Comparisons concern readiness and coverage only; the snapshots were acquired at different times and were kept separate.

| Environment | Interval | Acquired | Counts | Server RTT ms | Snapshot age ms | Latest expected eligible open | Latest available eligible open | Primary reason | Ready |
|---|---|---|---|---:|---:|---:|---:|---|---|
| PRODUCTION_PUBLIC | 4h | true | 200/199/1/1/199 | 437 | 0 | 1796342400000 | 1796342400000 | DATA_READY | true |
| PRODUCTION_PUBLIC | 1h | true | 200/199/1/1/199 | 391 | 0 | 1796353200000 | 1796353200000 | DATA_READY | true |
| PRODUCTION_PUBLIC | 15m | true | 200/199/1/1/199 | 407 | 0 | 1796357700000 | 1796357700000 | DATA_READY | true |
| PRODUCTION_PUBLIC | 5m | true | 200/199/1/1/199 | 453 | 0 | 1796358900000 | 1796358900000 | DATA_READY | true |
| DEMO_PUBLIC | 4h | true | 200/199/1/1/199 | 359 | 0 | 1796342400000 | 1796342400000 | DATA_READY | true |
| DEMO_PUBLIC | 1h | true | 200/199/1/1/199 | 329 | 0 | 1796353200000 | 1796353200000 | DATA_READY | true |
| DEMO_PUBLIC | 15m | true | 200/199/1/1/199 | 375 | 0 | 1796357700000 | 1796357700000 | DATA_READY | true |
| DEMO_PUBLIC | 5m | true | 200/199/1/1/199 | 328 | 0 | 1796358900000 | 1796358900000 | DATA_READY | true |

| Environment | Interval | First eligible open ms (UTC) | Last eligible open ms (UTC) | Duplicates/missing/out of order | Missing ranges | All quality issues |
|---|---|---|---|---|---|---|
| PRODUCTION_PUBLIC | 4h | 1793491200000 (2026-11-01T00:00:00.000Z) | 1796342400000 (2026-12-04T00:00:00.000Z) | 0/0/0 | [] | [] |
| PRODUCTION_PUBLIC | 1h | 1795640400000 (2026-11-25T21:00:00.000Z) | 1796353200000 (2026-12-04T03:00:00.000Z) | 0/0/0 | [] | [] |
| PRODUCTION_PUBLIC | 15m | 1796179500000 (2026-12-02T02:45:00.000Z) | 1796357700000 (2026-12-04T04:15:00.000Z) | 0/0/0 | [] | [] |
| PRODUCTION_PUBLIC | 5m | 1796299500000 (2026-12-03T12:05:00.000Z) | 1796358900000 (2026-12-04T04:35:00.000Z) | 0/0/0 | [] | [] |
| DEMO_PUBLIC | 4h | 1793491200000 (2026-11-01T00:00:00.000Z) | 1796342400000 (2026-12-04T00:00:00.000Z) | 0/0/0 | [] | [] |
| DEMO_PUBLIC | 1h | 1795640400000 (2026-11-25T21:00:00.000Z) | 1796353200000 (2026-12-04T03:00:00.000Z) | 0/0/0 | [] | [] |
| DEMO_PUBLIC | 15m | 1796179500000 (2026-12-02T02:45:00.000Z) | 1796357700000 (2026-12-04T04:15:00.000Z) | 0/0/0 | [] | [] |
| DEMO_PUBLIC | 5m | 1796299500000 (2026-12-03T12:05:00.000Z) | 1796358900000 (2026-12-04T04:35:00.000Z) | 0/0/0 | [] | [] |

Every snapshot selected 199 rows and excluded one forming or timing-uncertain row. No invocation had a blocking quality rejection, so live fail-closed rejection behavior was not sampled; it remains covered by offline tests. No duplicate, gap, ordering or freshness issue was observed within the sampled policy windows.

**EMPIRICALLY_VERIFIED:** live acquisition, measured timing metadata and resulting DATA_READY decisions for the eight specific snapshots. **DOCUMENTED:** conservative eligibility, age, freshness and minimum-count policy. **UNVERIFIED:** live blocked-result behavior, independent exchange finalization, long-term freshness, permanent clock synchronization, continuous reliability, pagination and request-boundary semantics. DATA_READY applies to the sampled snapshot under the current project policy.

## Step 02.05D.3A — historical pagination policy

The historical service accepts an explicit public environment, BTCUSDT, one of the four existing UTC intervals, a HistoricalWindow and a HistoricalCutoff. The requested internal window is [start_open_time_ms, end_exclusive_ms), with both boundaries aligned and expected count computed from interval duration. The cutoff is a caller-provided Unix-ms reference with explicit same-environment provenance. The last expected candle and each returned row must satisfy close_time_ms + 1 + close_grace_ms <= cutoff. The default grace inherits the existing quality policy. No current freshness test is applied to historical rows. The cutoff establishes temporal eligibility under the supplied assumption; point-in-time availability, subsequent revisions and complete look-ahead protection remain unverified.

Default limits are 200 rows per page, 100 requests and 20000 total candles. Page size is configurable from 1 to 1000. Counts must be finite positive integers. The planner rejects windows exceeding either configured budget before acquisition. Each request limit is the smaller of page size and remaining slots. Validation checks exact page count, first and last opens, provenance, UTC alignment, close formula, cutoff, chronological continuity, duplicates and missing slots. A repeated, overlapping or regressing page is rejected. Only an accepted page advances to last open plus one interval. No final probe, short-page recovery, retry, alternate environment or extra time request is performed.

Runtime acquisition is gated. The default contract is UNVERIFIED, and the SYNTHETIC_CANDIDATE can run only with an injected offline client; BinancePublicClient instances remain blocked even when the candidate is selected. The offline candidate maps startTime to cursor and endTime to page end exclusive minus 1 ms. Binance documents UTC bounds and the 1000-row request maximum but has not been tested here for exact kline boundary inclusivity, a full 1000-row response or boundary-driven pagination. These behaviors remain UNVERIFIED. Sources: [Spot REST](https://github.com/binance/binance-spot-api-docs/blob/master/rest-api.md#klinecandlestick-data), [Demo general info](https://github.com/binance/binance-spot-api-docs/blob/master/demo-mode/general-info.md).

Only HISTORY_READY exposes candles. Failed results provide request attempts, page diagnostics, the accepted cursor and bounds, missing ranges for the failed bounded page when assessable, and safe API metadata. An oversized page is rejected before inspecting or retaining its rows. Confirmed HTTP counts are unavailable on the synthetic path. No partial recovery or persistent checkpoints are supported.

## Step 02.05D.3B live historical boundary probes — 2026-12-04

**LIVE_BOUNDARY_PASS.** Production Public (`data-api.binance.vision`) ran before Demo Public (`demo-api.binance.com`). Both commands exited 0. Eight operation attempts returned eight observed HTTP responses, all 200. No skipped tests, API errors, safety stops, retries or additional endpoints. All requests were anonymous GET `/api/v3/klines` with `symbol=BTCUSDT` and `interval=5m`. Body size, successful response headers and Retry-After are NOT_OBSERVABLE in this evidence.

### Exact test plan and responses

Timezone-aware UTC calculation gave T = 1796299200000 (2026-12-03 12:00:00.000 UTC); I = 300000 ms. The existing client's allowlist accepted all four exact query shapes offline. C1 through C5 are T plus 0 through 4 intervals. C5 was not expected or returned by an authorized query.

| Test | startTime | endTime | limit | Expected open times |
|---|---:|---:|---:|---|
| T1 | 1796299200000 | 1796299799999 | 3 | 1796299200000, 1796299500000 |
| T2 | 1796299800000 | 1796300399999 | 2 | 1796299800000, 1796300100000 |
| T3 | 1796299200001 | 1796299799999 | 3 | 1796299500000 |
| T4 | 1796299200000 | 1796299800000 | 3 | 1796299200000, 1796299500000, 1796299800000 |

| Environment | Test | Operations/confirmed HTTP | HTTP status | Start UTC | End UTC | Monotonic RTT ms | Schema/parser | Expected/actual count | Actual opens | Result |
|---|---|---|---|---|---|---:|---|---|---|---|
| PRODUCTION_PUBLIC | T1 | 1/1 | 200 observed | 2026-12-04T04:55:19.497179+00:00 | 2026-12-04T04:55:19.949126+00:00 | 454.000 | PASS/PASS | 2/2 | C1, C2 | MATCH_EXPECTATION |
| PRODUCTION_PUBLIC | T2 | 1/1 | 200 observed | 2026-12-04T04:55:19.949126+00:00 | 2026-12-04T04:55:20.408929+00:00 | 453.000 | PASS/PASS | 2/2 | C3, C4 | MATCH_EXPECTATION |
| PRODUCTION_PUBLIC | T3 | 1/1 | 200 observed | 2026-12-04T04:55:20.408929+00:00 | 2026-12-04T04:55:20.822945+00:00 | 422.000 | PASS/PASS | 1/1 | C2 | MATCH_EXPECTATION |
| PRODUCTION_PUBLIC | T4 | 1/1 | 200 observed | 2026-12-04T04:55:20.822945+00:00 | 2026-12-04T04:55:21.237002+00:00 | 406.000 | PASS/PASS | 3/3 | C1, C2, C3 | MATCH_EXPECTATION |
| DEMO_PUBLIC | T1 | 1/1 | 200 observed | 2026-12-04T04:55:31.978350+00:00 | 2026-12-04T04:55:32.342899+00:00 | 359.000 | PASS/PASS | 2/2 | C1, C2 | MATCH_EXPECTATION |
| DEMO_PUBLIC | T2 | 1/1 | 200 observed | 2026-12-04T04:55:32.342899+00:00 | 2026-12-04T04:55:32.661619+00:00 | 313.000 | PASS/PASS | 2/2 | C3, C4 | MATCH_EXPECTATION |
| DEMO_PUBLIC | T3 | 1/1 | 200 observed | 2026-12-04T04:55:32.661619+00:00 | 2026-12-04T04:55:33.009893+00:00 | 359.000 | PASS/PASS | 1/1 | C2 | MATCH_EXPECTATION |
| DEMO_PUBLIC | T4 | 1/1 | 200 observed | 2026-12-04T04:55:33.009893+00:00 | 2026-12-04T04:55:33.383430+00:00 | 359.000 | PASS/PASS | 3/3 | C1, C2, C3 | MATCH_EXPECTATION |

### Complete parsed candle observations

OHLC follows open/high/low/close. Volume pairs are base/quote. Provenance is BTCUSDT 5m and the environment of each row. All decimal values are preserved as parsed.

| Environment | Test / candle | Open/close Unix ms | Open/close UTC | OHLC | Total volumes | Trades | Taker-buy volumes |
|---|---|---|---|---|---|---:|---|
| PRODUCTION_PUBLIC | T1 / C1 | 1796299200000/1796299499999 | 2026-12-03T12:00:00+00:00 / 2026-12-03T12:04:59.999000+00:00 | 52511.68000000 / 52583.29000000 / 52365.05000000 / 52506.45000000 | 483.51940000 / 25377624.51756360 | 63909 | 259.21247000 / 13604968.70998030 |
| PRODUCTION_PUBLIC | T1 / C2 | 1796299500000/1796299799999 | 2026-12-03T12:05:00+00:00 / 2026-12-03T12:09:59.999000+00:00 | 52506.45000000 / 52506.45000000 / 51671.60000000 / 51737.48000000 | 1791.71403000 / 93369188.17235880 | 102143 | 663.37065000 / 34565918.22376270 |
| PRODUCTION_PUBLIC | T2 / C3 | 1796299800000/1796300099999 | 2026-12-03T12:10:00+00:00 / 2026-12-03T12:14:59.999000+00:00 | 51738.78000000 / 51990.93000000 / 51101.00000000 / 51331.26000000 | 2628.68118000 / 135449997.72460330 | 160696 | 1143.92143000 / 58944878.27522880 |
| PRODUCTION_PUBLIC | T2 / C4 | 1796300100000/1796300399999 | 2026-12-03T12:15:00+00:00 / 2026-12-03T12:19:59.999000+00:00 | 51330.96000000 / 52587.14000000 / 50989.80000000 / 52313.53000000 | 2606.16384000 / 134941998.40684850 | 135521 | 1185.50357000 / 61538691.60595840 |
| PRODUCTION_PUBLIC | T3 / C2 | 1796299500000/1796299799999 | 2026-12-03T12:05:00+00:00 / 2026-12-03T12:09:59.999000+00:00 | 52506.45000000 / 52506.45000000 / 51671.60000000 / 51737.48000000 | 1791.71403000 / 93369188.17235880 | 102143 | 663.37065000 / 34565918.22376270 |
| PRODUCTION_PUBLIC | T4 / C1 | 1796299200000/1796299499999 | 2026-12-03T12:00:00+00:00 / 2026-12-03T12:04:59.999000+00:00 | 52511.68000000 / 52583.29000000 / 52365.05000000 / 52506.45000000 | 483.51940000 / 25377624.51756360 | 63909 | 259.21247000 / 13604968.70998030 |
| PRODUCTION_PUBLIC | T4 / C2 | 1796299500000/1796299799999 | 2026-12-03T12:05:00+00:00 / 2026-12-03T12:09:59.999000+00:00 | 52506.45000000 / 52506.45000000 / 51671.60000000 / 51737.48000000 | 1791.71403000 / 93369188.17235880 | 102143 | 663.37065000 / 34565918.22376270 |
| PRODUCTION_PUBLIC | T4 / C3 | 1796299800000/1796300099999 | 2026-12-03T12:10:00+00:00 / 2026-12-03T12:14:59.999000+00:00 | 51738.78000000 / 51990.93000000 / 51101.00000000 / 51331.26000000 | 2628.68118000 / 135449997.72460330 | 160696 | 1143.92143000 / 58944878.27522880 |
| DEMO_PUBLIC | T1 / C1 | 1796299200000/1796299499999 | 2026-12-03T12:00:00+00:00 / 2026-12-03T12:04:59.999000+00:00 | 52506.67000000 / 52580.22000000 / 52365.98000000 / 52504.01000000 | 484.13082000 / 25410031.38766080 | 12865 | 259.59994000 / 13625566.88595790 |
| DEMO_PUBLIC | T1 / C2 | 1796299500000/1796299799999 | 2026-12-03T12:05:00+00:00 / 2026-12-03T12:09:59.999000+00:00 | 52506.45000000 / 52506.45000000 / 51675.26000000 / 51675.26000000 | 1792.70844000 / 93447282.96355730 | 30748 | 663.93060000 / 34615422.34880780 |
| DEMO_PUBLIC | T2 / C3 | 1796299800000/1796300099999 | 2026-12-03T12:10:00+00:00 / 2026-12-03T12:14:59.999000+00:00 | 51675.26000000 / 51990.92000000 / 51121.37000000 / 51323.74000000 | 2630.12724000 / 135554964.48373100 | 53033 | 1144.96601000 / 59028634.38647020 |
| DEMO_PUBLIC | T2 / C4 | 1796300100000/1796300399999 | 2026-12-03T12:15:00+00:00 / 2026-12-03T12:19:59.999000+00:00 | 51330.96000000 / 52585.78000000 / 51000.00000000 / 52324.30000000 | 2607.18850000 / 134987384.45106700 | 39703 | 1186.10160000 / 61572300.79026820 |
| DEMO_PUBLIC | T3 / C2 | 1796299500000/1796299799999 | 2026-12-03T12:05:00+00:00 / 2026-12-03T12:09:59.999000+00:00 | 52506.45000000 / 52506.45000000 / 51675.26000000 / 51675.26000000 | 1792.70844000 / 93447282.96355730 | 30748 | 663.93060000 / 34615422.34880780 |
| DEMO_PUBLIC | T4 / C1 | 1796299200000/1796299499999 | 2026-12-03T12:00:00+00:00 / 2026-12-03T12:04:59.999000+00:00 | 52506.67000000 / 52580.22000000 / 52365.98000000 / 52504.01000000 | 484.13082000 / 25410031.38766080 | 12865 | 259.59994000 / 13625566.88595790 |
| DEMO_PUBLIC | T4 / C2 | 1796299500000/1796299799999 | 2026-12-03T12:05:00+00:00 / 2026-12-03T12:09:59.999000+00:00 | 52506.45000000 / 52506.45000000 / 51675.26000000 / 51675.26000000 | 1792.70844000 / 93447282.96355730 | 30748 | 663.93060000 / 34615422.34880780 |
| DEMO_PUBLIC | T4 / C3 | 1796299800000/1796300099999 | 2026-12-03T12:10:00+00:00 / 2026-12-03T12:14:59.999000+00:00 | 51675.26000000 / 51990.92000000 / 51121.37000000 / 51323.74000000 | 2630.12724000 / 135554964.48373100 | 53033 | 1144.96601000 / 59028634.38647020 |

### Boundary and continuity assessment

| Probe | Production Public observation | Demo Public observation |
|---|---|---|
| Aligned start (T1) | MATCH_EXPECTATION, C1 included | MATCH_EXPECTATION, C1 included |
| Start shifted +1 ms (T3) | MATCH_EXPECTATION, C1 excluded, C2 returned | MATCH_EXPECTATION, C1 excluded, C2 returned |
| End one ms before C3 (T1) | MATCH_EXPECTATION, C3 excluded; count 2 < limit 3 | MATCH_EXPECTATION, C3 excluded; count 2 < limit 3 |
| End exactly at C3 (T4) | MATCH_EXPECTATION, C3 included | MATCH_EXPECTATION, C3 included |
| Adjacent T1/T2 | Continuous C1–C4 | Continuous C1–C4 |
| Identical opens across probes | Four repeated observations, zero conflicting OHLCV or trade-count fields | Four repeated observations, zero conflicting OHLCV or trade-count fields |

In each environment, T1 returned C1–C2 and T2 C3–C4, ordered and without duplicates, overlap or missing slots. T2 first open 1796299800000 equals T1 last open 1796299500000 + 300000. Every observed candle is UTC aligned and satisfies close = open + 299999. T1 and T4 isolate the end transition with sufficient request limit. Counts and coverage matched across environments. OHLCV and trade-count values differ between environments on the same opens; values were preserved separately without substitution.

**EMPIRICALLY_VERIFIED** for these BTCUSDT 5m probes in the 2026-12-03 UTC window on the two tested hosts: start equality inclusion, +1 ms start exclusion of the preceding open, end equality inclusion, immediately preceding end exclusion, and adjacent direct-query continuity. The results support the candidate mapping for this case. **DOCUMENTED** covers the general endpoint and UTC units. Offline pagination-engine behavior was tested separately. Runtime HistoricalPaginationService was not invoked, and the runtime gate remains locked. Other intervals and date ranges, 1000-row response behavior, large pages, long-range availability, long-term consistency, independent finalization and order execution remain **UNVERIFIED** for this use.

## Step 02.05D.3C extended historical boundary and maximum page evidence — 2026-12-04

**LIVE_EXTENDED_CONTRACT_PASS.** Production Public (`data-api.binance.vision`) ran before Demo Public (`demo-api.binance.com`). Each ran H4 T1–T4, H1 T1–T4, M15 T1–T4, then M5 MAX. Both commands exited 0. All 26 approved operations produced 26 observed HTTP responses, all 200. No skipped probes, API errors, retries, redirects, fallback or unapproved endpoints. Each operation was an anonymous GET `/api/v3/klines` for BTCUSDT, through the unchanged public client and parser.

### Exact approved matrix and transport observations

Timezone-aware UTC arithmetic yielded T = 1796256000000 (2026-12-03 00:00:00.000 UTC). Each row below was validated offline against the client request-target allowlist and executed once per environment. Expected opens are first through last inclusive at the requested interval. The MAX internal end exclusive is 1796210400000 (2026-12-02 11:20:00 UTC).

| Probe | startTime ms | startTime UTC | endTime ms | endTime UTC | Limit | Expected opens ms | Expected count |
|---|---:|---|---:|---|---:|---|---:|
| 4h T1 | 1796256000000 | 2026-12-03T00:00:00+00:00 | 1796284799999 | 2026-12-03T07:59:59.999000+00:00 | 3 | 1796256000000 … 1796270400000 | 2 |
| 4h T2 | 1796284800000 | 2026-12-03T08:00:00+00:00 | 1796313599999 | 2026-12-03T15:59:59.999000+00:00 | 2 | 1796284800000 … 1796299200000 | 2 |
| 4h T3 | 1796256000001 | 2026-12-03T00:00:00.001000+00:00 | 1796284799999 | 2026-12-03T07:59:59.999000+00:00 | 3 | 1796270400000 … 1796270400000 | 1 |
| 4h T4 | 1796256000000 | 2026-12-03T00:00:00+00:00 | 1796284800000 | 2026-12-03T08:00:00+00:00 | 3 | 1796256000000 … 1796284800000 | 3 |
| 1h T1 | 1796256000000 | 2026-12-03T00:00:00+00:00 | 1796263199999 | 2026-12-03T01:59:59.999000+00:00 | 3 | 1796256000000 … 1796259600000 | 2 |
| 1h T2 | 1796263200000 | 2026-12-03T02:00:00+00:00 | 1796270399999 | 2026-12-03T03:59:59.999000+00:00 | 2 | 1796263200000 … 1796266800000 | 2 |
| 1h T3 | 1796256000001 | 2026-12-03T00:00:00.001000+00:00 | 1796263199999 | 2026-12-03T01:59:59.999000+00:00 | 3 | 1796259600000 … 1796259600000 | 1 |
| 1h T4 | 1796256000000 | 2026-12-03T00:00:00+00:00 | 1796263200000 | 2026-12-03T02:00:00+00:00 | 3 | 1796256000000 … 1796263200000 | 3 |
| 15m T1 | 1796256000000 | 2026-12-03T00:00:00+00:00 | 1796257799999 | 2026-12-03T00:29:59.999000+00:00 | 3 | 1796256000000 … 1796256900000 | 2 |
| 15m T2 | 1796257800000 | 2026-12-03T00:30:00+00:00 | 1796259599999 | 2026-12-03T00:59:59.999000+00:00 | 2 | 1796257800000 … 1796258700000 | 2 |
| 15m T3 | 1796256000001 | 2026-12-03T00:00:00.001000+00:00 | 1796257799999 | 2026-12-03T00:29:59.999000+00:00 | 3 | 1796256900000 … 1796256900000 | 1 |
| 15m T4 | 1796256000000 | 2026-12-03T00:00:00+00:00 | 1796257800000 | 2026-12-03T00:30:00+00:00 | 3 | 1796256000000 … 1796257800000 | 3 |
| 5m MAX | 1795910400000 | 2026-11-29T00:00:00+00:00 | 1796210399999 | 2026-12-02T11:19:59.999000+00:00 | 1000 | 1795910400000 … 1796210100000 | 1000 |

All body sizes are original buffered HTTP body bytes directly measured through the existing transport. The unchanged transport completed a bounded read in each case. Header metadata and Retry-After are NOT_OBSERVABLE in these success records. MAX open lists are represented as the exact validated range rather than storing a historical dataset.

| Environment | Probe | Attempts/confirmed HTTP | HTTP | Request start UTC | Request end UTC | Monotonic RTT ms | Schema/parser | Actual count | Body bytes | Actual opens ms | Result |
|---|---|---|---|---|---|---:|---|---:|---:|---|---|
| PRODUCTION_PUBLIC | 4h T1 | 1/1 | 200 observed | 2026-12-04T05:00:59.370888+00:00 | 2026-12-04T05:00:59.846365+00:00 | 484 | PASS/PASS | 2 | 370 | 1796256000000, 1796270400000 | MATCH_EXPECTATION |
| PRODUCTION_PUBLIC | 4h T2 | 1/1 | 200 observed | 2026-12-04T05:00:59.846365+00:00 | 2026-12-04T05:01:00.266815+00:00 | 422 | PASS/PASS | 2 | 376 | 1796284800000, 1796299200000 | MATCH_EXPECTATION |
| PRODUCTION_PUBLIC | 4h T3 | 1/1 | 200 observed | 2026-12-04T05:01:00.266815+00:00 | 2026-12-04T05:01:00.676720+00:00 | 406 | PASS/PASS | 1 | 187 | 1796270400000 | MATCH_EXPECTATION |
| PRODUCTION_PUBLIC | 4h T4 | 1/1 | 200 observed | 2026-12-04T05:01:00.676720+00:00 | 2026-12-04T05:01:01.093850+00:00 | 422 | PASS/PASS | 3 | 557 | 1796256000000, 1796270400000, 1796284800000 | MATCH_EXPECTATION |
| PRODUCTION_PUBLIC | 1h T1 | 1/1 | 200 observed | 2026-12-04T05:01:01.093850+00:00 | 2026-12-04T05:01:01.507541+00:00 | 406 | PASS/PASS | 2 | 360 | 1796256000000, 1796259600000 | MATCH_EXPECTATION |
| PRODUCTION_PUBLIC | 1h T2 | 1/1 | 200 observed | 2026-12-04T05:01:01.507541+00:00 | 2026-12-04T05:01:01.934245+00:00 | 422 | PASS/PASS | 2 | 359 | 1796263200000, 1796266800000 | MATCH_EXPECTATION |
| PRODUCTION_PUBLIC | 1h T3 | 1/1 | 200 observed | 2026-12-04T05:01:01.934245+00:00 | 2026-12-04T05:01:02.346291+00:00 | 422 | PASS/PASS | 1 | 180 | 1796259600000 | MATCH_EXPECTATION |
| PRODUCTION_PUBLIC | 1h T4 | 1/1 | 200 observed | 2026-12-04T05:01:02.346291+00:00 | 2026-12-04T05:01:02.782166+00:00 | 438 | PASS/PASS | 3 | 539 | 1796256000000, 1796259600000, 1796263200000 | MATCH_EXPECTATION |
| PRODUCTION_PUBLIC | 15m T1 | 1/1 | 200 observed | 2026-12-04T05:01:02.782166+00:00 | 2026-12-04T05:01:03.221100+00:00 | 437 | PASS/PASS | 2 | 356 | 1796256000000, 1796256900000 | MATCH_EXPECTATION |
| PRODUCTION_PUBLIC | 15m T2 | 1/1 | 200 observed | 2026-12-04T05:01:03.221100+00:00 | 2026-12-04T05:01:03.683682+00:00 | 453 | PASS/PASS | 2 | 357 | 1796257800000, 1796258700000 | MATCH_EXPECTATION |
| PRODUCTION_PUBLIC | 15m T3 | 1/1 | 200 observed | 2026-12-04T05:01:03.683682+00:00 | 2026-12-04T05:01:04.130916+00:00 | 453 | PASS/PASS | 1 | 178 | 1796256900000 | MATCH_EXPECTATION |
| PRODUCTION_PUBLIC | 15m T4 | 1/1 | 200 observed | 2026-12-04T05:01:04.130916+00:00 | 2026-12-04T05:01:04.563904+00:00 | 438 | PASS/PASS | 3 | 534 | 1796256000000, 1796256900000, 1796257800000 | MATCH_EXPECTATION |
| PRODUCTION_PUBLIC | 5m MAX | 1/1 | 200 observed | 2026-12-04T05:01:04.563904+00:00 | 2026-12-04T05:01:05.325568+00:00 | 766 | PASS/PASS | 1000 | 173433 | 1795910400000…1796210100000, step 300000 | MATCH_EXPECTATION |
| DEMO_PUBLIC | 4h T1 | 1/1 | 200 observed | 2026-12-04T05:01:18.478013+00:00 | 2026-12-04T05:01:18.862014+00:00 | 391 | PASS/PASS | 2 | 369 | 1796256000000, 1796270400000 | MATCH_EXPECTATION |
| DEMO_PUBLIC | 4h T2 | 1/1 | 200 observed | 2026-12-04T05:01:18.862014+00:00 | 2026-12-04T05:01:19.159859+00:00 | 297 | PASS/PASS | 2 | 374 | 1796284800000, 1796299200000 | MATCH_EXPECTATION |
| DEMO_PUBLIC | 4h T3 | 1/1 | 200 observed | 2026-12-04T05:01:19.159859+00:00 | 2026-12-04T05:01:19.460427+00:00 | 297 | PASS/PASS | 1 | 186 | 1796270400000 | MATCH_EXPECTATION |
| DEMO_PUBLIC | 4h T4 | 1/1 | 200 observed | 2026-12-04T05:01:19.460427+00:00 | 2026-12-04T05:01:19.779056+00:00 | 328 | PASS/PASS | 3 | 555 | 1796256000000, 1796270400000, 1796284800000 | MATCH_EXPECTATION |
| DEMO_PUBLIC | 1h T1 | 1/1 | 200 observed | 2026-12-04T05:01:19.779056+00:00 | 2026-12-04T05:01:20.103489+00:00 | 312 | PASS/PASS | 2 | 358 | 1796256000000, 1796259600000 | MATCH_EXPECTATION |
| DEMO_PUBLIC | 1h T2 | 1/1 | 200 observed | 2026-12-04T05:01:20.103489+00:00 | 2026-12-04T05:01:20.456662+00:00 | 360 | PASS/PASS | 2 | 357 | 1796263200000, 1796266800000 | MATCH_EXPECTATION |
| DEMO_PUBLIC | 1h T3 | 1/1 | 200 observed | 2026-12-04T05:01:20.456662+00:00 | 2026-12-04T05:01:20.788901+00:00 | 328 | PASS/PASS | 1 | 179 | 1796259600000 | MATCH_EXPECTATION |
| DEMO_PUBLIC | 1h T4 | 1/1 | 200 observed | 2026-12-04T05:01:20.788901+00:00 | 2026-12-04T05:01:21.113537+00:00 | 328 | PASS/PASS | 3 | 536 | 1796256000000, 1796259600000, 1796263200000 | MATCH_EXPECTATION |
| DEMO_PUBLIC | 15m T1 | 1/1 | 200 observed | 2026-12-04T05:01:21.114508+00:00 | 2026-12-04T05:01:21.454532+00:00 | 344 | PASS/PASS | 2 | 354 | 1796256000000, 1796256900000 | MATCH_EXPECTATION |
| DEMO_PUBLIC | 15m T2 | 1/1 | 200 observed | 2026-12-04T05:01:21.454532+00:00 | 2026-12-04T05:01:21.795847+00:00 | 343 | PASS/PASS | 2 | 355 | 1796257800000, 1796258700000 | MATCH_EXPECTATION |
| DEMO_PUBLIC | 15m T3 | 1/1 | 200 observed | 2026-12-04T05:01:21.795847+00:00 | 2026-12-04T05:01:22.118817+00:00 | 313 | PASS/PASS | 1 | 177 | 1796256900000 | MATCH_EXPECTATION |
| DEMO_PUBLIC | 15m T4 | 1/1 | 200 observed | 2026-12-04T05:01:22.118817+00:00 | 2026-12-04T05:01:22.450654+00:00 | 344 | PASS/PASS | 3 | 531 | 1796256000000, 1796256900000, 1796257800000 | MATCH_EXPECTATION |
| DEMO_PUBLIC | 5m MAX | 1/1 | 200 observed | 2026-12-04T05:01:22.450654+00:00 | 2026-12-04T05:01:23.055378+00:00 | 593 | PASS/PASS | 1000 | 172625 | 1795910400000…1796210100000, step 300000 | MATCH_EXPECTATION |

### Complete parsed boundary candles and representative MAX candles

All rows are BTCUSDT with their observed environment and interval. Prices are open/high/low/close; volume pairs are base/quote. The MAX rows represent the first and last candle only.

| Environment | Probe | Open/close Unix ms | Open/close UTC | OHLC | Total volumes | Trades | Taker-buy volumes |
|---|---|---|---|---|---|---:|---|
| PRODUCTION_PUBLIC | 4h T1 | 1796256000000/1796270399999 | 2026-12-03T00:00:00+00:00 / 2026-12-03T03:59:59.999000+00:00 | 58934.83000000 / 59639.82000000 / 58934.83000000 / 59379.71000000 | 3276.59955000 / 194349607.64801370 | 765141 | 1953.58943000 / 115855566.12620690 |
| PRODUCTION_PUBLIC | 4h T1 | 1796270400000/1796284799999 | 2026-12-03T04:00:00+00:00 / 2026-12-03T07:59:59.999000+00:00 | 59379.72000000 / 59457.15000000 / 55866.00000000 / 56173.55000000 | 18165.52122000 / 1038350117.87639950 | 2371247 | 8775.99926000 / 501295836.60149180 |
| PRODUCTION_PUBLIC | 4h T2 | 1796284800000/1796299199999 | 2026-12-03T08:00:00+00:00 / 2026-12-03T11:59:59.999000+00:00 | 56173.55000000 / 56476.92000000 / 52200.00000000 / 52510.76000000 | 35032.87879000 / 1891249515.12457290 | 3591260 | 16350.15233000 / 882211614.47510430 |
| PRODUCTION_PUBLIC | 4h T2 | 1796299200000/1796313599999 | 2026-12-03T12:00:00+00:00 / 2026-12-03T15:59:59.999000+00:00 | 52511.68000000 / 54790.65000000 / 50855.00000000 / 54682.14000000 | 37176.95837000 / 1950634891.76115000 | 4172747 | 19082.28616000 / 1002611578.03985230 |
| PRODUCTION_PUBLIC | 4h T3 | 1796270400000/1796284799999 | 2026-12-03T04:00:00+00:00 / 2026-12-03T07:59:59.999000+00:00 | 59379.72000000 / 59457.15000000 / 55866.00000000 / 56173.55000000 | 18165.52122000 / 1038350117.87639950 | 2371247 | 8775.99926000 / 501295836.60149180 |
| PRODUCTION_PUBLIC | 4h T4 | 1796256000000/1796270399999 | 2026-12-03T00:00:00+00:00 / 2026-12-03T03:59:59.999000+00:00 | 58934.83000000 / 59639.82000000 / 58934.83000000 / 59379.71000000 | 3276.59955000 / 194349607.64801370 | 765141 | 1953.58943000 / 115855566.12620690 |
| PRODUCTION_PUBLIC | 4h T4 | 1796270400000/1796284799999 | 2026-12-03T04:00:00+00:00 / 2026-12-03T07:59:59.999000+00:00 | 59379.72000000 / 59457.15000000 / 55866.00000000 / 56173.55000000 | 18165.52122000 / 1038350117.87639950 | 2371247 | 8775.99926000 / 501295836.60149180 |
| PRODUCTION_PUBLIC | 4h T4 | 1796284800000/1796299199999 | 2026-12-03T08:00:00+00:00 / 2026-12-03T11:59:59.999000+00:00 | 56173.55000000 / 56476.92000000 / 52200.00000000 / 52510.76000000 | 35032.87879000 / 1891249515.12457290 | 3591260 | 16350.15233000 / 882211614.47510430 |
| PRODUCTION_PUBLIC | 1h T1 | 1796256000000/1796259599999 | 2026-12-03T00:00:00+00:00 / 2026-12-03T00:59:59.999000+00:00 | 58934.83000000 / 59284.15000000 / 58934.83000000 / 59261.05000000 | 1184.30927000 / 70095534.97963880 | 187817 | 834.11815000 / 49371174.27169370 |
| PRODUCTION_PUBLIC | 1h T1 | 1796259600000/1796263199999 | 2026-12-03T01:00:00+00:00 / 2026-12-03T01:59:59.999000+00:00 | 59261.05000000 / 59610.61000000 / 59124.40000000 / 59526.10000000 | 990.61798000 / 58825765.89583910 | 249310 | 589.61021000 / 35016376.87332200 |
| PRODUCTION_PUBLIC | 1h T2 | 1796263200000/1796266799999 | 2026-12-03T02:00:00+00:00 / 2026-12-03T02:59:59.999000+00:00 | 59526.10000000 / 59639.82000000 / 59289.09000000 / 59312.85000000 | 406.91264000 / 24187746.32795420 | 147323 | 222.64006000 / 13233230.51913840 |
| PRODUCTION_PUBLIC | 1h T2 | 1796266800000/1796270399999 | 2026-12-03T03:00:00+00:00 / 2026-12-03T03:59:59.999000+00:00 | 59312.85000000 / 59452.41000000 / 59264.97000000 / 59379.71000000 | 694.75966000 / 41240560.44458160 | 180691 | 307.22101000 / 18234784.46205280 |
| PRODUCTION_PUBLIC | 1h T3 | 1796259600000/1796263199999 | 2026-12-03T01:00:00+00:00 / 2026-12-03T01:59:59.999000+00:00 | 59261.05000000 / 59610.61000000 / 59124.40000000 / 59526.10000000 | 990.61798000 / 58825765.89583910 | 249310 | 589.61021000 / 35016376.87332200 |
| PRODUCTION_PUBLIC | 1h T4 | 1796256000000/1796259599999 | 2026-12-03T00:00:00+00:00 / 2026-12-03T00:59:59.999000+00:00 | 58934.83000000 / 59284.15000000 / 58934.83000000 / 59261.05000000 | 1184.30927000 / 70095534.97963880 | 187817 | 834.11815000 / 49371174.27169370 |
| PRODUCTION_PUBLIC | 1h T4 | 1796259600000/1796263199999 | 2026-12-03T01:00:00+00:00 / 2026-12-03T01:59:59.999000+00:00 | 59261.05000000 / 59610.61000000 / 59124.40000000 / 59526.10000000 | 990.61798000 / 58825765.89583910 | 249310 | 589.61021000 / 35016376.87332200 |
| PRODUCTION_PUBLIC | 1h T4 | 1796263200000/1796266799999 | 2026-12-03T02:00:00+00:00 / 2026-12-03T02:59:59.999000+00:00 | 59526.10000000 / 59639.82000000 / 59289.09000000 / 59312.85000000 | 406.91264000 / 24187746.32795420 | 147323 | 222.64006000 / 13233230.51913840 |
| PRODUCTION_PUBLIC | 15m T1 | 1796256000000/1796256899999 | 2026-12-03T00:00:00+00:00 / 2026-12-03T00:14:59.999000+00:00 | 58934.83000000 / 59151.32000000 / 58934.83000000 / 59053.35000000 | 273.51968000 / 16158739.22762500 | 54000 | 172.53665000 / 10192854.99937870 |
| PRODUCTION_PUBLIC | 15m T1 | 1796256900000/1796257799999 | 2026-12-03T00:15:00+00:00 / 2026-12-03T00:29:59.999000+00:00 | 59053.34000000 / 59258.14000000 / 59050.00000000 / 59200.02000000 | 174.13870000 / 10302241.50832250 | 50802 | 129.15372000 / 7640271.49883980 |
| PRODUCTION_PUBLIC | 15m T2 | 1796257800000/1796258699999 | 2026-12-03T00:30:00+00:00 / 2026-12-03T00:44:59.999000+00:00 | 59200.01000000 / 59259.01000000 / 59187.46000000 / 59246.22000000 | 328.11705000 / 19432715.63117580 | 43773 | 212.90883000 / 12610084.62093450 |
| PRODUCTION_PUBLIC | 15m T2 | 1796258700000/1796259599999 | 2026-12-03T00:45:00+00:00 / 2026-12-03T00:59:59.999000+00:00 | 59246.22000000 / 59284.15000000 / 59189.15000000 / 59261.05000000 | 408.53384000 / 24201838.61251550 | 39242 | 319.51895000 / 18927963.15254070 |
| PRODUCTION_PUBLIC | 15m T3 | 1796256900000/1796257799999 | 2026-12-03T00:15:00+00:00 / 2026-12-03T00:29:59.999000+00:00 | 59053.34000000 / 59258.14000000 / 59050.00000000 / 59200.02000000 | 174.13870000 / 10302241.50832250 | 50802 | 129.15372000 / 7640271.49883980 |
| PRODUCTION_PUBLIC | 15m T4 | 1796256000000/1796256899999 | 2026-12-03T00:00:00+00:00 / 2026-12-03T00:14:59.999000+00:00 | 58934.83000000 / 59151.32000000 / 58934.83000000 / 59053.35000000 | 273.51968000 / 16158739.22762500 | 54000 | 172.53665000 / 10192854.99937870 |
| PRODUCTION_PUBLIC | 15m T4 | 1796256900000/1796257799999 | 2026-12-03T00:15:00+00:00 / 2026-12-03T00:29:59.999000+00:00 | 59053.34000000 / 59258.14000000 / 59050.00000000 / 59200.02000000 | 174.13870000 / 10302241.50832250 | 50802 | 129.15372000 / 7640271.49883980 |
| PRODUCTION_PUBLIC | 15m T4 | 1796257800000/1796258699999 | 2026-12-03T00:30:00+00:00 / 2026-12-03T00:44:59.999000+00:00 | 59200.01000000 / 59259.01000000 / 59187.46000000 / 59246.22000000 | 328.11705000 / 19432715.63117580 | 43773 | 212.90883000 / 12610084.62093450 |
| PRODUCTION_PUBLIC | 5m MAX first | 1795910400000/1795910699999 | 2026-11-29T00:00:00+00:00 / 2026-11-29T00:04:59.999000+00:00 | 59373.34000000 / 59373.34000000 / 59313.78000000 / 59348.99000000 | 13.01034000 / 772005.49733830 | 4675 | 5.14000000 / 304957.55706400 |
| PRODUCTION_PUBLIC | 5m MAX last | 1796210100000/1796210399999 | 2026-12-02T11:15:00+00:00 / 2026-12-02T11:19:59.999000+00:00 | 59790.02000000 / 59790.03000000 / 59719.70000000 / 59767.71000000 | 43.98663000 / 2628570.31994720 | 8566 | 25.49278000 / 1523255.16081070 |
| DEMO_PUBLIC | 4h T1 | 1796256000000/1796270399999 | 2026-12-03T00:00:00+00:00 / 2026-12-03T03:59:59.999000+00:00 | 58934.83000000 / 59639.82000000 / 58934.83000000 / 59379.71000000 | 3290.50747000 / 195175164.39360950 | 114183 | 1962.96617000 / 116411728.21052230 |
| DEMO_PUBLIC | 4h T1 | 1796270400000/1796284799999 | 2026-12-03T04:00:00+00:00 / 2026-12-03T07:59:59.999000+00:00 | 59379.72000000 / 59454.21000000 / 55863.00000000 / 56183.46000000 | 18193.31818000 / 1039983354.08271850 | 447310 | 8794.09217000 / 502360834.44094290 |
| DEMO_PUBLIC | 4h T2 | 1796284800000/1796299199999 | 2026-12-03T08:00:00+00:00 / 2026-12-03T11:59:59.999000+00:00 | 56183.46000000 / 56478.01000000 / 52200.00000000 / 52503.82000000 | 35073.28801000 / 1893693886.51749990 | 958250 | 16376.44516000 / 883949558.34898060 |
| DEMO_PUBLIC | 4h T2 | 1796299200000/1796313599999 | 2026-12-03T12:00:00+00:00 / 2026-12-03T15:59:59.999000+00:00 | 52506.67000000 / 54787.19000000 / 50853.51000000 / 54704.63000000 | 37230.87554000 / 1953503981.07570500 | 962618 | 19115.95999000 / 1004444539.97695530 |
| DEMO_PUBLIC | 4h T3 | 1796270400000/1796284799999 | 2026-12-03T04:00:00+00:00 / 2026-12-03T07:59:59.999000+00:00 | 59379.72000000 / 59454.21000000 / 55863.00000000 / 56183.46000000 | 18193.31818000 / 1039983354.08271850 | 447310 | 8794.09217000 / 502360834.44094290 |
| DEMO_PUBLIC | 4h T4 | 1796256000000/1796270399999 | 2026-12-03T00:00:00+00:00 / 2026-12-03T03:59:59.999000+00:00 | 58934.83000000 / 59639.82000000 / 58934.83000000 / 59379.71000000 | 3290.50747000 / 195175164.39360950 | 114183 | 1962.96617000 / 116411728.21052230 |
| DEMO_PUBLIC | 4h T4 | 1796270400000/1796284799999 | 2026-12-03T04:00:00+00:00 / 2026-12-03T07:59:59.999000+00:00 | 59379.72000000 / 59454.21000000 / 55863.00000000 / 56183.46000000 | 18193.31818000 / 1039983354.08271850 | 447310 | 8794.09217000 / 502360834.44094290 |
| DEMO_PUBLIC | 4h T4 | 1796284800000/1796299199999 | 2026-12-03T08:00:00+00:00 / 2026-12-03T11:59:59.999000+00:00 | 56183.46000000 / 56478.01000000 / 52200.00000000 / 52503.82000000 | 35073.28801000 / 1893693886.51749990 | 958250 | 16376.44516000 / 883949558.34898060 |
| DEMO_PUBLIC | 1h T1 | 1796256000000/1796259599999 | 2026-12-03T00:00:00+00:00 / 2026-12-03T00:59:59.999000+00:00 | 58934.83000000 / 59284.15000000 / 58934.83000000 / 59261.05000000 | 1187.21593000 / 70268450.13497470 | 30133 | 836.27892000 / 49499678.46936410 |
| DEMO_PUBLIC | 1h T1 | 1796259600000/1796263199999 | 2026-12-03T01:00:00+00:00 / 2026-12-03T01:59:59.999000+00:00 | 59261.05000000 / 59610.61000000 / 59124.40000000 / 59526.10000000 | 993.58181000 / 59000917.89140860 | 38398 | 591.64583000 / 35136940.82336330 |
| DEMO_PUBLIC | 1h T2 | 1796263200000/1796266799999 | 2026-12-03T02:00:00+00:00 / 2026-12-03T02:59:59.999000+00:00 | 59526.10000000 / 59639.82000000 / 59289.10000000 / 59312.85000000 | 410.36470000 / 24392708.68230220 | 17897 | 224.61231000 / 13350112.50896420 |
| DEMO_PUBLIC | 1h T2 | 1796266800000/1796270399999 | 2026-12-03T03:00:00+00:00 / 2026-12-03T03:59:59.999000+00:00 | 59312.85000000 / 59455.59000000 / 59265.27000000 / 59379.71000000 | 699.34503000 / 41513087.68492400 | 27755 | 310.42911000 / 18424996.40883070 |
| DEMO_PUBLIC | 1h T3 | 1796259600000/1796263199999 | 2026-12-03T01:00:00+00:00 / 2026-12-03T01:59:59.999000+00:00 | 59261.05000000 / 59610.61000000 / 59124.40000000 / 59526.10000000 | 993.58181000 / 59000917.89140860 | 38398 | 591.64583000 / 35136940.82336330 |
| DEMO_PUBLIC | 1h T4 | 1796256000000/1796259599999 | 2026-12-03T00:00:00+00:00 / 2026-12-03T00:59:59.999000+00:00 | 58934.83000000 / 59284.15000000 / 58934.83000000 / 59261.05000000 | 1187.21593000 / 70268450.13497470 | 30133 | 836.27892000 / 49499678.46936410 |
| DEMO_PUBLIC | 1h T4 | 1796259600000/1796263199999 | 2026-12-03T01:00:00+00:00 / 2026-12-03T01:59:59.999000+00:00 | 59261.05000000 / 59610.61000000 / 59124.40000000 / 59526.10000000 | 993.58181000 / 59000917.89140860 | 38398 | 591.64583000 / 35136940.82336330 |
| DEMO_PUBLIC | 1h T4 | 1796263200000/1796266799999 | 2026-12-03T02:00:00+00:00 / 2026-12-03T02:59:59.999000+00:00 | 59526.10000000 / 59639.82000000 / 59289.10000000 / 59312.85000000 | 410.36470000 / 24392708.68230220 | 17897 | 224.61231000 / 13350112.50896420 |
| DEMO_PUBLIC | 15m T1 | 1796256000000/1796256899999 | 2026-12-03T00:00:00+00:00 / 2026-12-03T00:14:59.999000+00:00 | 58934.83000000 / 59153.59000000 / 58934.83000000 / 59053.35000000 | 274.29291000 / 16204748.74093030 | 7579 | 173.15372000 / 10229406.04779180 |
| DEMO_PUBLIC | 15m T1 | 1796256900000/1796257799999 | 2026-12-03T00:15:00+00:00 / 2026-12-03T00:29:59.999000+00:00 | 59053.34000000 / 59258.14000000 / 59050.00000000 / 59200.02000000 | 174.72054000 / 10336657.02262280 | 6600 | 129.57491000 / 7665142.07406210 |
| DEMO_PUBLIC | 15m T2 | 1796257800000/1796258699999 | 2026-12-03T00:30:00+00:00 / 2026-12-03T00:44:59.999000+00:00 | 59200.01000000 / 59277.09000000 / 59187.48000000 / 59246.22000000 | 328.90512000 / 19479896.69328810 | 9732 | 213.51156000 / 12646187.64971170 |
| DEMO_PUBLIC | 15m T2 | 1796258700000/1796259599999 | 2026-12-03T00:45:00+00:00 / 2026-12-03T00:59:59.999000+00:00 | 59246.22000000 / 59284.15000000 / 59188.93000000 / 59261.05000000 | 409.29736000 / 24247147.67813350 | 6222 | 320.03873000 / 18958942.69779850 |
| DEMO_PUBLIC | 15m T3 | 1796256900000/1796257799999 | 2026-12-03T00:15:00+00:00 / 2026-12-03T00:29:59.999000+00:00 | 59053.34000000 / 59258.14000000 / 59050.00000000 / 59200.02000000 | 174.72054000 / 10336657.02262280 | 6600 | 129.57491000 / 7665142.07406210 |
| DEMO_PUBLIC | 15m T4 | 1796256000000/1796256899999 | 2026-12-03T00:00:00+00:00 / 2026-12-03T00:14:59.999000+00:00 | 58934.83000000 / 59153.59000000 / 58934.83000000 / 59053.35000000 | 274.29291000 / 16204748.74093030 | 7579 | 173.15372000 / 10229406.04779180 |
| DEMO_PUBLIC | 15m T4 | 1796256900000/1796257799999 | 2026-12-03T00:15:00+00:00 / 2026-12-03T00:29:59.999000+00:00 | 59053.34000000 / 59258.14000000 / 59050.00000000 / 59200.02000000 | 174.72054000 / 10336657.02262280 | 6600 | 129.57491000 / 7665142.07406210 |
| DEMO_PUBLIC | 15m T4 | 1796257800000/1796258699999 | 2026-12-03T00:30:00+00:00 / 2026-12-03T00:44:59.999000+00:00 | 59200.01000000 / 59277.09000000 / 59187.48000000 / 59246.22000000 | 328.90512000 / 19479896.69328810 | 9732 | 213.51156000 / 12646187.64971170 |
| DEMO_PUBLIC | 5m MAX first | 1795910400000/1795910699999 | 2026-11-29T00:00:00+00:00 / 2026-11-29T00:04:59.999000+00:00 | 59373.34000000 / 59373.34000000 / 59313.79000000 / 59348.99000000 | 13.07054000 / 775589.95997620 | 766 | 5.19114000 / 307988.91233300 |
| DEMO_PUBLIC | 5m MAX last | 1796210100000/1796210399999 | 2026-12-02T11:15:00+00:00 / 2026-12-02T11:19:59.999000+00:00 | 59790.02000000 / 59790.03000000 / 59719.70000000 / 59767.71000000 | 44.33182000 / 2649197.10804200 | 1732 | 25.82585000 / 1543153.17247890 |

### Boundary and historical overlap assessment

For each of H4, H1 and M15, in each environment, T1 included the equal-start open and excluded the open 1 ms after the end. T3 excluded the open 1 ms before its start. T4 included the equal-end open. These are all MATCH_EXPECTATION. T1/T2 returned consecutive non-overlapping pairs with no gaps, duplicate opens or order violations. UTC alignment and the inclusive close-time formula matched every observed row. The six environment/interval groups each had four repeated candle observations, all equal within the same environment across probes. No conflicting repeated OHLCV or trade-count fields were found.

For comparison with earlier steps, each environment's 12 distinct H4/H1/M15 opens fall within the corresponding Step 02.05B ranges. None matches a retained full first/last sample, so 12 previous values per environment are unavailable for exact comparison. The 1000-row M5 window ends before the retained M5 range from Step 02.05B and before the M5 probes from Step 02.05D.3B. No cross-step OHLCV equality or change is established. Production and Demo snapshots stay separate.

### M5 maximum-page enforcement

All 1000 positions in each response were checked against `open[n] = 1795910400000 + n * 300000`. Both expected and actual coverage run from 2026-11-29 00:00:00 UTC to 2026-12-02 11:15:00 UTC by open time, with the last candle closing 2026-12-02 11:19:59.999 UTC. Both pages were accepted by the unchanged 262144-byte cap and parser.

| Environment | Actual count | First open/close ms | Last open/close ms | Missing/extra/duplicate/order | Invalid timestamp/OHLC/volume | Body bytes | Bytes below cap |
|---|---:|---|---|---|---|---:|---:|
| PRODUCTION_PUBLIC | 1000 | 1795910400000/1795910699999 | 1796210100000/1796210399999 | 0/0/0/0 | 0/0/0 | 173433 | 88711 |
| DEMO_PUBLIC | 1000 | 1795910400000/1795910699999 | 1796210100000/1796210399999 | 0/0/0/0 | 0/0/0 | 172625 | 89519 |

### Runtime contract evidence matrix

E = EMPIRICALLY_VERIFIED for the exact scope listed, U = UNVERIFIED. General REST endpoint, UTC units and maximum request parameter are DOCUMENTED. Candidate compatibility refers to direct queries, never runtime paginator execution.

| Environment | Interval | Start | End | Adjacent continuity | UTC alignment | Close formula | 200 rows | 1000 rows | Candidate compatible | Exact evidence scope |
|---|---|---|---|---|---|---|---|---|---|---|
| PRODUCTION_PUBLIC | 4h | E | E | E | E | E | E | U | E | 3C four probes starting 2026-12-03 00:00 UTC; 200-row evidence from 02.05B |
| PRODUCTION_PUBLIC | 1h | E | E | E | E | E | E | U | E | 3C four probes starting 2026-12-03 00:00 UTC; 200-row evidence from 02.05B |
| PRODUCTION_PUBLIC | 15m | E | E | E | E | E | E | U | E | 3C four probes starting 2026-12-03 00:00 UTC; 200-row evidence from 02.05B |
| PRODUCTION_PUBLIC | 5m | E | E | E | E | E | E | E | E | 3B M5 2026-12-03 12:00 UTC small probes; 3C fixed 1000-row 2026-11-29 to 2026-12-02 window; 200-row evidence from 02.05B |
| DEMO_PUBLIC | 4h | E | E | E | E | E | E | U | E | 3C four probes starting 2026-12-03 00:00 UTC; 200-row evidence from 02.05B |
| DEMO_PUBLIC | 1h | E | E | E | E | E | E | U | E | 3C four probes starting 2026-12-03 00:00 UTC; 200-row evidence from 02.05B |
| DEMO_PUBLIC | 15m | E | E | E | E | E | E | U | E | 3C four probes starting 2026-12-03 00:00 UTC; 200-row evidence from 02.05B |
| DEMO_PUBLIC | 5m | E | E | E | E | E | E | E | E | 3B M5 2026-12-03 12:00 UTC small probes; 3C fixed 1000-row 2026-11-29 to 2026-12-02 window; 200-row evidence from 02.05B |

HistoricalPaginationService was never invoked for these probes. Runtime activation remains LOCKED with UNVERIFIED as the default. Long-range availability and consistency, exchange finalization, execution, and untested maximum pages/intervals remain UNVERIFIED.

## Step 02.05D.3D.1 — evidence-backed historical runtime contract policy

The paginator still defaults to UNVERIFIED. SYNTHETIC_CANDIDATE remains offline-only and rejects BinancePublicClient. EVIDENCE_BACKED selects an immutable registry entry for the requested environment and interval. Entries distinguish Production and Demo origins, use the existing inclusive query mapping, and refer to the sampled evidence in 02.05B, 02.05D.3B and 02.05D.3C as applicable. BTCUSDT 4h, 1h and 15m each have an operational page cap of 200 per environment. BTCUSDT 5m has a cap of 1000 per environment. The evidence classification applies to the sampled observations recorded in each entry, not to a future page or historical date range. Default policy values and the provider response cap are unchanged.

Each fetch_history call on the evidence-backed path requires a HistoricalRuntimeAuthorization with the matching contract identifier, environment, fixed origin, symbol, interval and exact HistoricalWindow. The scope also includes positive integer page, request and candle limits. No authority is stored on the service or read from configuration. The scope implements application-level validation and is not authentication or protection against malicious local Python. The runtime path uses the existing BinancePublicClient and checks its fixed origin table before and around page acquisition.

The requested page size must fit both the registry cap and the authorization cap. Effective request and candle budgets are the minima of policy and authorization limits. The exact requested window, its page count, same-environment cutoff and temporal eligibility are checked before any request. No policy page size is silently reduced. The final partial page still uses the remaining number of slots. The existing validator enforces exact progress, continuity and provenance, with no analysis-ready candles on partial acquisition or failure.

HistoricalDataResult carries the resolved contract, evidence scope, authorization, requested page size and effective limits, in addition to its existing result diagnostics. Runtime preflight adds CONTRACT_SCOPE_MISMATCH, RUNTIME_AUTHORIZATION_REQUIRED, AUTHORIZATION_SCOPE_MISMATCH and PAGE_SIZE_NOT_SUPPORTED. Existing budget and provenance reasons remain applicable. This implementation was exercised only through offline transport. No runtime session, end-to-end historical pagination, independent finalization or continuous availability was empirically verified here.

## Step 02.05D.3D.2 live historical paginator evidence — 2026-12-04

**LIVE_HISTORICAL_PAGINATION_PASS.** Production Public ran first and Demo Public followed after review. The existing HistoricalPaginationService used EVIDENCE_BACKED and a separate invocation-scoped authorization for each environment. Both commands exited 0. Two authorized service invocations generated four client operation attempts and four confirmed anonymous HTTPS responses, all observed HTTP 200. No errors, retries, redirects, unnecessary third pages, skipped operations, or scope violations.

### Authorization and historical cutoff

Both scopes were BTCUSDT 5m, exactly [1796299200000, 1796300400000), or [2026-12-03 12:00, 12:20 UTC), with max page size 2, max requests 2 and max candles 4. The invocation policy used these same three limits and 5000 ms close grace. The final candle becomes eligible at 1796300405000. Both cutoff timestamps are the same-environment serverTime observations recorded in Step 02.05B, under Same-environment server-time reference above. No new time request was issued.

| Environment | Approved origin | Contract ID | Cutoff Unix ms | Cutoff UTC | Margin after latest eligibility ms |
|---|---|---|---:|---|---:|
| PRODUCTION_PUBLIC | https://data-api.binance.vision | `binance-production_public-btcusdt-5m-v1` | 1796358229401 | 2026-12-04T04:23:49.401Z | 57824401 |
| DEMO_PUBLIC | https://demo-api.binance.com | `binance-demo_public-btcusdt-5m-v1` | 1796358243980 | 2026-12-04T04:24:03.980Z | 57838980 |

### Exact live requests and pages

| Environment | Page | Request | Attempt/confirmed HTTP | Status | Start UTC | End UTC | Monotonic RTT ms | Body bytes read |
|---|---|---|---|---|---|---|---:|---:|
| PRODUCTION_PUBLIC | 1 | GET `/api/v3/klines?symbol=BTCUSDT&interval=5m&limit=2&startTime=1796299200000&endTime=1796299799999` | 1/1 | 200 observed | 2026-12-04T05:15:13.034683+00:00 | 2026-12-04T05:15:13.469820+00:00 | 438 | 359 |
| PRODUCTION_PUBLIC | 2 | GET `/api/v3/klines?symbol=BTCUSDT&interval=5m&limit=2&startTime=1796299800000&endTime=1796300399999` | 1/1 | 200 observed | 2026-12-04T05:15:13.470820+00:00 | 2026-12-04T05:15:13.903196+00:00 | 437 | 365 |
| DEMO_PUBLIC | 1 | GET `/api/v3/klines?symbol=BTCUSDT&interval=5m&limit=2&startTime=1796299200000&endTime=1796299799999` | 1/1 | 200 observed | 2026-12-04T05:15:25.900014+00:00 | 2026-12-04T05:15:26.262447+00:00 | 360 | 358 |
| DEMO_PUBLIC | 2 | GET `/api/v3/klines?symbol=BTCUSDT&interval=5m&limit=2&startTime=1796299800000&endTime=1796300399999` | 1/1 | 200 observed | 2026-12-04T05:15:26.262447+00:00 | 2026-12-04T05:15:26.634666+00:00 | 375 | 363 |

The original bounded body reads are directly observed. Successful request-weight headers and Retry-After are NOT_OBSERVABLE through this diagnostic. There were no API errors. Confirmed HTTP response counts were measured at the transport boundary; the existing service result alone leaves that field unavailable.

| Environment | Page | Requested/received/validated | First/last open ms | Close times ms | Cursor before → after ms | Missing/duplicate/order violations |
|---|---|---|---|---|---|---|
| PRODUCTION_PUBLIC | 1 | 2/2/2 | 1796299200000 / 1796299500000 | 1796299499999 / 1796299799999 | 1796299200000 → 1796299800000 | 0/0/0 |
| PRODUCTION_PUBLIC | 2 | 2/2/2 | 1796299800000 / 1796300100000 | 1796300099999 / 1796300399999 | 1796299800000 → 1796300400000 | 0/0/0 |
| DEMO_PUBLIC | 1 | 2/2/2 | 1796299200000 / 1796299500000 | 1796299499999 / 1796299799999 | 1796299200000 → 1796299800000 | 0/0/0 |
| DEMO_PUBLIC | 2 | 2/2/2 | 1796299800000 / 1796300100000 | 1796300099999 / 1796300399999 | 1796299800000 → 1796300400000 | 0/0/0 |

Each result was HISTORY_READY with matching contract and authorization, two completed pages, four received and validated candles, and four analysis-ready candles. The final cursor equaled end_exclusive_ms. The two pages were ordered and consecutive, with no overlap, gap, duplicate, cutoff violation or provenance mismatch.

### All returned candles and consistency

All rows are BTCUSDT 5m, with separate provenance by environment. OHLC is open/high/low/close; volume pairs are base/quote.

| Environment | Open/close Unix ms | Open/close UTC | OHLC | Total volumes | Trades | Taker-buy volumes |
|---|---|---|---|---|---:|---|
| PRODUCTION_PUBLIC | 1796299200000/1796299499999 | 2026-12-03T12:00:00.000Z / 2026-12-03T12:04:59.999Z | 52511.68000000 / 52583.29000000 / 52365.05000000 / 52506.45000000 | 483.51940000 / 25377624.51756360 | 63909 | 259.21247000 / 13604968.70998030 |
| PRODUCTION_PUBLIC | 1796299500000/1796299799999 | 2026-12-03T12:05:00.000Z / 2026-12-03T12:09:59.999Z | 52506.45000000 / 52506.45000000 / 51671.60000000 / 51737.48000000 | 1791.71403000 / 93369188.17235880 | 102143 | 663.37065000 / 34565918.22376270 |
| PRODUCTION_PUBLIC | 1796299800000/1796300099999 | 2026-12-03T12:10:00.000Z / 2026-12-03T12:14:59.999Z | 51738.78000000 / 51990.93000000 / 51101.00000000 / 51331.26000000 | 2628.68118000 / 135449997.72460330 | 160696 | 1143.92143000 / 58944878.27522880 |
| PRODUCTION_PUBLIC | 1796300100000/1796300399999 | 2026-12-03T12:15:00.000Z / 2026-12-03T12:19:59.999Z | 51330.96000000 / 52587.14000000 / 50989.80000000 / 52313.53000000 | 2606.16384000 / 134941998.40684850 | 135521 | 1185.50357000 / 61538691.60595840 |
| DEMO_PUBLIC | 1796299200000/1796299499999 | 2026-12-03T12:00:00.000Z / 2026-12-03T12:04:59.999Z | 52506.67000000 / 52580.22000000 / 52365.98000000 / 52504.01000000 | 484.13082000 / 25410031.38766080 | 12865 | 259.59994000 / 13625566.88595790 |
| DEMO_PUBLIC | 1796299500000/1796299799999 | 2026-12-03T12:05:00.000Z / 2026-12-03T12:09:59.999Z | 52506.45000000 / 52506.45000000 / 51675.26000000 / 51675.26000000 | 1792.70844000 / 93447282.96355730 | 30748 | 663.93060000 / 34615422.34880780 |
| DEMO_PUBLIC | 1796299800000/1796300099999 | 2026-12-03T12:10:00.000Z / 2026-12-03T12:14:59.999Z | 51675.26000000 / 51990.92000000 / 51121.37000000 / 51323.74000000 | 2630.12724000 / 135554964.48373100 | 53033 | 1144.96601000 / 59028634.38647020 |
| DEMO_PUBLIC | 1796300100000/1796300399999 | 2026-12-03T12:15:00.000Z / 2026-12-03T12:19:59.999Z | 51330.96000000 / 52585.78000000 / 51000.00000000 / 52324.30000000 | 2607.18850000 / 134987384.45106700 | 39703 | 1186.10160000 / 61572300.79026820 |

| Environment | Comparable with 02.05D.3B | Matching OHLCV, trade count and taker volumes | Changed | Previous unavailable | Differing fields |
|---|---:|---:|---:|---:|---|
| PRODUCTION_PUBLIC | 4 | 4 | 0 | 0 | None |
| DEMO_PUBLIC | 4 | 4 | 0 | 0 | None |

Comparison used Step 02.05D.3B T1/T2 records at identical opens within the same environment. Matching observations do not establish long-term immutability.

### Offline locks and verification scope

Before live, seven rejected preflight cases per environment produced zero transport operations, including default/synthetic locks, absent authorization, invalid contract ID/origin, wrong window and insufficient budget. The authorized dry runs mapped exactly two pages each. After live, a transport guard prohibited any further network access. A new default service returned CONTRACT_UNVERIFIED and the same evidence-backed service without authorization returned RUNTIME_AUTHORIZATION_REQUIRED, each with zero transport attempts in both environments. Authorization was scoped to the call, with no claim of a globally single-use token. Configuration was unchanged and the post-live check-config confirmed execution LOCKED and risk approval PENDING.

**EMPIRICALLY_VERIFIED** for BTCUSDT 5m and the exact four-candle window above on each of the two approved origins: authorized end-to-end service acquisition, observed HTTP responses, exact query mapping, cursor progression and cross-page continuity, cutoff checks and HISTORY_READY with two pages of two. Default-lock behavior was confirmed **offline**. The cutoff establishes temporal eligibility under the recorded reference. Historical point-in-time availability, independent finalization, long-term availability and consistency, continuous reliability, larger runtime pages, H4/H1/M15 runtime pagination, account access and order execution remain **UNVERIFIED**. No persistent runtime activation.

## Step 02.05E.1 — multi-timeframe dataset policy

MultiTimeframeCoordinator binds one explicitly selected public environment and one MarketDataService. With the real service, both use the same injected monotonic callable and CandleQualityPolicy. Its fixed sequential order is BTCUSDT 4h, 1h, 15m, 5m with 200 requested candles per interval by default. Maximums are four service invocations, eight API operation attempts and 800 requested candles. Default coordination duration is at most 30000 ms. Invalid input, uncertain accounting, API failure, provenance error or quality rejection stops further acquisition. The coordinator performs no retry, refresh, fallback, extra time request or historical pagination.

At the final coordination decision, reference and snapshot ages are checked against the existing quality policy. Every original reference must belong to its snapshot, and its request and acquisition must fit the observed monotonic invocation window. Project each valid serverTime sample to the same decision instant: lower = serverTime + elapsed since time-request completion, upper = serverTime + elapsed since time-request start. This reuses the short-window assumption that the sample was taken during the request and that monotonic and server elapsed rates are comparable. If the greatest lower bound exceeds the smallest upper bound, the references are inconsistent and the dataset is blocked. The Common Analysis Cutoff is the minimum projected lower bound. Local wall time and midpoint estimates are not used to establish the cutoff.

Only candles selected by the original quality engine can be considered. Each must have met grace at its original acquisition-start lower bound, and its close plus 1 ms plus grace must be at or before the common cutoff to be included. For each interval, the final selected series must remain continuous and meet the configured minimum. Its last open must equal the latest eligible open computed from the common UTC cutoff. A candle already due even at the greatest valid lower bound cannot be missing from the aligned result. That additional freshness check blocks an uncertain boundary crossing. No previously excluded forming candle can be restored. At a 12:17 UTC cutoff and 5000 ms grace, the required latest opens are 08:00, 11:00, 12:00 and 12:10 UTC respectively.

Only MULTI_TIMEFRAME_READY exposes a complete dataset. Blocked results retain per-timeframe MarketDataResult diagnostics, fixed-order coordinator issues, skipped reasons, timing and any available alignment evidence, with an empty analysis dataset. Expected and latest selected opens are reported per interval, and analysis selection counts are empty on failure. Unexpected service exceptions stop acquisition with an explicit error type and unknown attempt count. Policy thresholds are project defaults. Multi-timeframe live readiness, long-term freshness and finalization remain UNVERIFIED.

## Step 02.05E.2 live multi-timeframe verification — 2026-12-04

**LIVE_MULTI_TIMEFRAME_PASS.** Production Public ran first, then Demo Public. One coordinator per environment used the unchanged default policies and one shared monotonic clock with its service. Both runs exited 0, completed BTCUSDT 4h, 1h, 15m, 5m in order and returned all four datasets. No skipped timeframes, quality issues, retries, redirects, fallback, additional diagnostics or API errors. Exactly sixteen client attempts and sixteen HTTP responses were confirmed. No persistent authorization or config changes.

### Coordinator and request evidence

| Environment | Origin | Start UTC | Completion UTC | Start/end/duration monotonic ms | Services/attempts/confirmed HTTP | Common cutoff ms (UTC) | Primary reason |
|---|---|---|---|---|---|---|---|
| PRODUCTION_PUBLIC | https://data-api.binance.vision | 2026-12-04T05:31:10.498444+00:00 | 2026-12-04T05:31:13.534917+00:00 | 14262609/14265640/3031 | 4/8/8 | 1796362273548 (2026-12-04T05:31:13.548Z) | MULTI_TIMEFRAME_READY |
| DEMO_PUBLIC | https://demo-api.binance.com | 2026-12-04T05:31:24.932276+00:00 | 2026-12-04T05:31:28.056230+00:00 | 14277046/14280156/3110 | 4/8/8 | 1796362288069 (2026-12-04T05:31:28.069Z) | MULTI_TIMEFRAME_READY |

| Environment | Interval | Request | HTTP status | Start UTC | Completion UTC | RTT ms |
|---|---|---|---|---|---|---:|
| PRODUCTION_PUBLIC | 4h | GET `/api/v3/time` | 200 observed | 2026-12-04T05:31:10.499444+00:00 | 2026-12-04T05:31:10.868395+00:00 | 359 |
| PRODUCTION_PUBLIC | 4h | GET `/api/v3/klines?symbol=BTCUSDT&interval=4h&limit=200` | 200 observed | 2026-12-04T05:31:10.869395+00:00 | 2026-12-04T05:31:11.295702+00:00 | 422 |
| PRODUCTION_PUBLIC | 1h | GET `/api/v3/time` | 200 observed | 2026-12-04T05:31:11.302730+00:00 | 2026-12-04T05:31:11.645539+00:00 | 344 |
| PRODUCTION_PUBLIC | 1h | GET `/api/v3/klines?symbol=BTCUSDT&interval=1h&limit=200` | 200 observed | 2026-12-04T05:31:11.645539+00:00 | 2026-12-04T05:31:12.038259+00:00 | 390 |
| PRODUCTION_PUBLIC | 15m | GET `/api/v3/time` | 200 observed | 2026-12-04T05:31:12.043258+00:00 | 2026-12-04T05:31:12.394428+00:00 | 344 |
| PRODUCTION_PUBLIC | 15m | GET `/api/v3/klines?symbol=BTCUSDT&interval=15m&limit=200` | 200 observed | 2026-12-04T05:31:12.394428+00:00 | 2026-12-04T05:31:12.793387+00:00 | 406 |
| PRODUCTION_PUBLIC | 5m | GET `/api/v3/time` | 200 observed | 2026-12-04T05:31:12.799385+00:00 | 2026-12-04T05:31:13.129111+00:00 | 328 |
| PRODUCTION_PUBLIC | 5m | GET `/api/v3/klines?symbol=BTCUSDT&interval=5m&limit=200` | 200 observed | 2026-12-04T05:31:13.129111+00:00 | 2026-12-04T05:31:13.530881+00:00 | 406 |
| DEMO_PUBLIC | 4h | GET `/api/v3/time` | 200 observed | 2026-12-04T05:31:24.932276+00:00 | 2026-12-04T05:31:25.377141+00:00 | 438 |
| DEMO_PUBLIC | 4h | GET `/api/v3/klines?symbol=BTCUSDT&interval=4h&limit=200` | 200 observed | 2026-12-04T05:31:25.377141+00:00 | 2026-12-04T05:31:25.796023+00:00 | 422 |
| DEMO_PUBLIC | 1h | GET `/api/v3/time` | 200 observed | 2026-12-04T05:31:25.799024+00:00 | 2026-12-04T05:31:26.127345+00:00 | 328 |
| DEMO_PUBLIC | 1h | GET `/api/v3/klines?symbol=BTCUSDT&interval=1h&limit=200` | 200 observed | 2026-12-04T05:31:26.127345+00:00 | 2026-12-04T05:31:26.543312+00:00 | 422 |
| DEMO_PUBLIC | 15m | GET `/api/v3/time` | 200 observed | 2026-12-04T05:31:26.547310+00:00 | 2026-12-04T05:31:26.866524+00:00 | 312 |
| DEMO_PUBLIC | 15m | GET `/api/v3/klines?symbol=BTCUSDT&interval=15m&limit=200` | 200 observed | 2026-12-04T05:31:26.866524+00:00 | 2026-12-04T05:31:27.275260+00:00 | 407 |
| DEMO_PUBLIC | 5m | GET `/api/v3/time` | 200 observed | 2026-12-04T05:31:27.279246+00:00 | 2026-12-04T05:31:27.616553+00:00 | 328 |
| DEMO_PUBLIC | 5m | GET `/api/v3/klines?symbol=BTCUSDT&interval=5m&limit=200` | 200 observed | 2026-12-04T05:31:27.616553+00:00 | 2026-12-04T05:31:28.052232+00:00 | 438 |

Every operation was attempted once and completed. HTTP statuses were read at the transport boundary. Successful reply headers, body size and Retry-After are NOT_OBSERVABLE in this run.

### Time-reference consistency

Each reference and snapshot had the same source environment and its exact object association. Monotonic ordering passed for all eight timeframes. Time request columns are monotonic start/end and RTT; snapshot columns are acquisition start/end and original quality-evaluation time. Final reference age and snapshot age use the final decision clock.

| Environment | Interval | Raw serverTime ms | Time request start/end/RTT ms | Snapshot start/end/original evaluation ms | Decision monotonic ms | Projected lower/upper ms | Reference age/snapshot age ms | Wall jump |
|---|---|---:|---|---|---:|---|---|---|
| PRODUCTION_PUBLIC | 4h | 1796362270894 | 14262609/14262984/375 | 14262984/14263406/14263406 | 14265640 | 1796362273550/1796362273925 | 2656/2234 | false |
| PRODUCTION_PUBLIC | 1h | 1796362271661 | 14263406/14263750/344 | 14263750/14264156/14264156 | 14265640 | 1796362273551/1796362273895 | 1890/1484 | false |
| PRODUCTION_PUBLIC | 15m | 1796362272408 | 14264156/14264500/344 | 14264500/14264906/14264906 | 14265640 | 1796362273548/1796362273892 | 1140/734 | false |
| PRODUCTION_PUBLIC | 5m | 1796362273154 | 14264906/14265234/328 | 14265234/14265640/14265640 | 14265640 | 1796362273560/1796362273888 | 406/0 | false |
| DEMO_PUBLIC | 4h | 1796362285397 | 14277046/14277484/438 | 14277484/14277906/14277906 | 14280156 | 1796362288069/1796362288507 | 2672/2250 | false |
| DEMO_PUBLIC | 1h | 1796362286153 | 14277906/14278234/328 | 14278234/14278656/14278656 | 14280156 | 1796362288075/1796362288403 | 1922/1500 | false |
| DEMO_PUBLIC | 15m | 1796362286892 | 14278656/14278968/312 | 14278968/14279390/14279390 | 14280156 | 1796362288080/1796362288392 | 1188/766 | false |
| DEMO_PUBLIC | 5m | 1796362287632 | 14279390/14279718/328 | 14279718/14280156/14280156 | 14280156 | 1796362288070/1796362288398 | 438/0 | false |

| Environment | Minimum lower = common cutoff | Highest lower = intersection start | Lowest upper = intersection end | Intersection width ms |
|---|---:|---:|---:|---:|
| PRODUCTION_PUBLIC | 1796362273548 | 1796362273560 | 1796362273888 | 328 |
| DEMO_PUBLIC | 1796362288069 | 1796362288080 | 1796362288392 | 312 |

Both projected intersections were nonempty. The observed cutoff equaled the minimum projected lower bound. The highest lower bound produced the same latest-due open for each interval as the common cutoff in these observations. Projection assumes the remote sample was taken within its request and monotonic elapsed time is comparable to server elapsed time over the short window. This is not a synchronization guarantee.

### Acquisition, freshness and dataset integrity

The raw/eligible/original selected/uncertain counts are pre-alignment. All expected opens are UTC Unix ms. The last column gives timing order/freshness/continuity/snapshot integrity. Snapshot integrity checked that selected objects came from the original service selections, retained unchanged values and provenance, and satisfied both the original snapshot and common cutoff thresholds.

| Environment | Interval | Acquired/quality | Raw/eligible/original/uncertain | Aligned/additionally excluded | Expected common/expected highest/latest actual open ms | Missing/duplicate/order | Timing/freshness/continuity/integrity |
|---|---|---|---|---|---|---|---|
| PRODUCTION_PUBLIC | 4h | true/DATA_READY | 200/199/199/1 | 199/0 | 1796342400000/1796342400000/1796342400000 | 0/0/0 | true/true/true/true |
| PRODUCTION_PUBLIC | 1h | true/DATA_READY | 200/199/199/1 | 199/0 | 1796356800000/1796356800000/1796356800000 | 0/0/0 | true/true/true/true |
| PRODUCTION_PUBLIC | 15m | true/DATA_READY | 200/199/199/1 | 199/0 | 1796361300000/1796361300000/1796361300000 | 0/0/0 | true/true/true/true |
| PRODUCTION_PUBLIC | 5m | true/DATA_READY | 200/199/199/1 | 199/0 | 1796361900000/1796361900000/1796361900000 | 0/0/0 | true/true/true/true |
| DEMO_PUBLIC | 4h | true/DATA_READY | 200/199/199/1 | 199/0 | 1796342400000/1796342400000/1796342400000 | 0/0/0 | true/true/true/true |
| DEMO_PUBLIC | 1h | true/DATA_READY | 200/199/199/1 | 199/0 | 1796356800000/1796356800000/1796356800000 | 0/0/0 | true/true/true/true |
| DEMO_PUBLIC | 15m | true/DATA_READY | 200/199/199/1 | 199/0 | 1796361300000/1796361300000/1796361300000 | 0/0/0 | true/true/true/true |
| DEMO_PUBLIC | 5m | true/DATA_READY | 200/199/199/1 | 199/0 | 1796361900000/1796361900000/1796361900000 | 0/0/0 | true/true/true/true |

Each interval had 200 raw candles, 199 eligible and selected, and one forming or timing-uncertain exclusion. Alignment did not remove any additional candle or restore a previously excluded candle. There were no protective rejections to observe live. Production and Demo timing is recorded separately; their market values were not merged or compared as simultaneous samples.

### Verification scope and MVP status

**EMPIRICALLY_VERIFIED** for these two BTCUSDT acquisitions only: live four-timeframe acquisition, same-environment timing and reference intersection, common-cutoff calculation, final freshness and continuity, and MULTI_TIMEFRAME_READY under current project policy. **DOCUMENTED** covers the policy and projection assumptions. Live blocked/boundary-rejection behavior remains **UNVERIFIED** and has separate offline coverage, as do the runtime locks. Continuous 24/7 readiness, long-term clock reliability, independent exchange finalization, WebSocket synchronization, trading performance, strategy effectiveness, authentication and order execution remain **UNVERIFIED**.

Post-live check-config exited 0. A guarded offline negative check verified zero transport attempts with default and synthetic historical contracts on both clients. Historical runtime default LOCKED; order execution LOCKED; risk approval PENDING. Step 02.05 is complete for the current MVP scope. Phase 02 remains open.

## Step 02.06A — Binance Spot Demo authentication

Official documentation reviewed 2026-12-04. This contract is **DOCUMENTED**. Demo credential issuance, authentication, permissions, balances and commissions remain **UNVERIFIED**.

| Method | Official status | Project scope |
| --- | --- | --- |
| HMAC-SHA256 | Shared secret and hex signature. Binance still documents signing and marks HMAC keys deprecated. | Offline compatibility signer with two published test vectors. Future availability is uncertain. |
| Ed25519 | Binance recommends this asymmetric method. Register the public key and sign with the private key. | Preferred long-term. Review a maintained implementation such as `cryptography`, version and Windows/Python 3.12 compatibility in 02.06B before dependency approval. |
| RSA | Supported asymmetric alternative with 2048- and 4096-bit keys and larger signatures. | Method identifier only. |

Binance documents creating a Demo key through API Key Management after logging in and entering Demo Trading. The user's Demo UI key types and permissions still need confirmation. The local credential container enforces the Demo origin label and preserves the supplied secret. Issuer and permission verification require separate evidence. [Demo Mode](https://github.com/binance/binance-spot-api-docs/blob/master/demo-mode/general-info.md) · [API Key Types](https://github.com/binance/binance-spot-api-docs/blob/master/faqs/api_key_types.md)

The future independent private client is scoped to `https://demo-api.binance.com`. The documented Demo REST base includes the `/api` prefix. Using the origin with the full initial read-only path `GET /api/v3/account` gives one prefix. The endpoint is signed `USER_DATA` and requires the API key in `X-MBX-APIKEY`, appropriate account-read permissions, a fresh timestamp and a signature. Production, the anonymous production data origin, Spot Testnet and caller-supplied destinations are prohibited for private requests. A future transport must enforce TLS verification, bounded timeouts and a fixed host and endpoint allowlist, and stop on failures without automatic retries, redirects or environment fallback. The public client remains anonymous. [REST request security](https://github.com/binance/binance-spot-api-docs/blob/master/rest-api.md#request-security) · [Account information](https://github.com/binance/binance-spot-api-docs/blob/master/rest-api.md#account-information-user_data)

The compatibility signer preserves caller order and appends `recvWindow` followed by `timestamp`. It UTF-8 percent-encodes parameter values, signs those exact encoded query bytes, then appends the lowercase hexadecimal signature. The result carries that query for transmission as-is in a future client. Parameter names are local ASCII identifiers and duplicates and reserved timing, signature and key names are rejected. Values are strings or integers, with decimal values supplied as exact text. There is no implicit clock or network access. [HMAC signing examples](https://github.com/binance/binance-spot-api-docs/blob/master/rest-api.md#hmac-keys)

The project requires explicitly supplied positive integer Unix milliseconds and integer `recvWindow` from 1 through 5000 ms, default 5000. Binance supports millisecond or microsecond timestamps and documents a 60000 ms window maximum with up to three decimal places. Future signing must use fresh same-environment time evidence, account for uncertainty and stop on timing rejection. Previous samples cannot be reused as current time. [Timing security](https://github.com/binance/binance-spot-api-docs/blob/master/rest-api.md#timing-security)

| Failure | Classification |
| --- | --- |
| Invalid local credentials or origin | `INVALID_CREDENTIALS` or `INVALID_ENVIRONMENT` |
| Unsupported signer | `UNSUPPORTED_METHOD` |
| Invalid local parameters, timestamp or window | `INVALID_PARAMETERS`, `INVALID_TIMESTAMP` or `INVALID_RECV_WINDOW` |
| Binance rejects signature or timestamp | `-1022 INVALID_SIGNATURE` or `-1021 INVALID_TIMESTAMP` |
| Binance rejects key format or access | `-2014 BAD_API_KEY_FMT` or `-2015 REJECTED_MBX_KEY` for key, IP or permissions |
| HTTP 429 or HTTP 418 | Future rate-limit or IP-ban handling. Stop and preserve safe `Retry-After` metadata when present. |
| Connection, timeout or TLS failure | Future transport failures. Preserve safe reason and stop without fallback. |

Remote error classifications above are documentation for the future client. [Binance error codes](https://github.com/binance/binance-spot-api-docs/blob/master/errors.md) · [REST HTTP return codes](https://github.com/binance/binance-spot-api-docs/blob/master/rest-api.md#http-return-codes)

Keep credentials, authenticated headers, signed queries and signatures out of diagnostics. Ordinary object representations redact sensitive fields and local errors emit reason codes only. Generic field serialization and traceback local dumps can still expose values. Redaction provides no secure memory erasure. Step 02.06B should confirm the available Demo key type and agree on local-only credential storage and configuration before adding any loader.

## Step 02.06B — Demo authentication method and credential preflight

**PENDING_UI_EVIDENCE.** Propose `HMAC_SHA256` for the MVP, pending explicit method and implementation approval. User-reported Demo UI evidence confirms HMAC issuance. Binance's general Spot documentation deprecates HMAC and recommends Ed25519, which remains a future migration option. The existing HMAC signer uses the standard library and passes both published signing vectors offline. This proposal requires no package or signer changes. Authentication failure must stop the operation with the configured method.

The following observations come from the user's non-sensitive description of Demo API Management. They describe the displayed credential and do not establish the permissions of a future replacement.

| Observation | Status |
| --- | --- |
| HMAC key creation and API Key / Secret Key issuance | Confirmed |
| Reading permission | Enabled |
| Spot/Margin/Stock trading permission | Enabled |
| Futures trading permission | Enabled |
| Permission editability and ability to provision a dedicated read-only key | Unverified |
| Ed25519 key creation | Unverified |
| IP restriction availability | Unverified |

Treat the displayed credential as potentially exposed because its QR code was visible. The operator should revoke it promptly. Do not decode, extract, store or reuse it. Before any separately authorized signed check, require a newly generated Demo credential with Reading enabled and both reported trading permissions and all other write permissions disabled. If a replacement cannot be provisioned with those permissions, stop before credential loading or live verification. Ask for permission-state observations only. Spot remains the sole project scope.

### Archived Ed25519 compatibility assessment for future migration

The existing venv has CPython 3.12.10 AMD64, Windows 10 build 19045 and pip 25.0.1. Installed package metadata shows cryptography, cffi and pycparser absent. PyCA lists Python 3.9+ and publishes a wheel for Windows x64. Local pip recognizes the published `cp311-abi3-win_amd64` tag. The upstream Windows test matrix lists Windows Server 2025. Actual import and Ed25519 operation on this Windows 10 installation still need an approved smoke test.

Propose `cryptography==51.0.1` for Ed25519, with expected runtime dependencies cffi and, through cffi on CPython 3.12, pycparser. Confirm the complete resolution and wheel tags before installation. The Windows wheel bundles its native crypto backend, so review PyCA and bundled OpenSSL advisories before approving the pin and on updates.

After method and dependency approval, use the existing venv's pip against official PyPI to download `cryptography==51.0.1` with `--only-binary=:all:` and all runtime dependencies into a temporary wheelhouse. Review resolved versions, provenance and SHA-256 against PyPI. Install offline from the verified wheelhouse with `--no-index --find-links <wheelhouse> --only-binary=:all: --require-hashes -r <reviewed-requirements>`, with every resolved package pinned and hashed. Stop if a compatible wheel is unavailable. Run `python -m pip check`, verify package version and run synthetic encrypted-PEM load and Ed25519 sign/verify tests on Windows, followed by the HMAC, public-client and full offline suites. This step performed metadata and wheel-tag checks only.

### Future Ed25519 signer design

Extend `RequestSigner` with an `Ed25519Signer` using PyCA's `Ed25519PrivateKey`. Load a passphrase-encrypted PKCS#8 PEM with `load_pem_private_key` and require the Ed25519 key type. Derive the corresponding public key with `public_key()` and export PEM SubjectPublicKeyInfo for operator registration if accepted by Demo. Reuse the existing deterministic parameter encoding and timing validation. For the account GET, sign the exact ASCII bytes of the UTF-8 percent-encoded query before adding `signature`. Encode the raw signature using standard Base64, preserve its case and percent-encode the signature value once, including any +, / and =. Append it and transmit the full query as serialized, with an empty body and without re-encoding the payload. Verify the primitive with RFC 8032 section 7.1, verify request signatures with the synthetic public key and test ASCII, Unicode, reserved characters, tampering and redaction. Use Binance examples to verify serialization.

### Proposed MVP HMAC credential loader

Use a separate private-operation credential loader. Accept `BINANCE_DEMO_AUTH_METHOD=HMAC_SHA256`, `BINANCE_DEMO_API_KEY` and `BINANCE_DEMO_API_SECRET` from a single explicit local credential source. Reject duplicate, missing, blank, conflicting or unsupported credential fields, including an Ed25519 private-key path. Avoid implicit environment merges and dotenv discovery. If approved, use a local ignored `.env` with restricted NTFS access for the operator, outside synced storage. Git checks on path names confirmed `.env` is untracked and that `.env` and matching local variants are ignored. Parse only the supported fields without executing file contents. Load only after explicit authorization, operator confirmation of the replacement key's read-only permissions and validation of the fixed Demo destination. Return the existing redacted `DemoCredentials` container. Public data, module import and check-config stay credential-free.

Exclude keys, passphrases, private-key paths, authenticated headers, signatures, signed URLs and sensitive account responses from repr, errors, debug logging, traceback locals and diagnostics exports. Use synthetic fixtures only in the repo. For routine rotation, provision a replacement dedicated read-only Demo key, verify it under separate authorization, switch atomically, revoke the old key and retire local copies. For suspected exposure, revoke immediately and never reuse the exposed material.

### Future read-only request

The first separately authorized private check is `GET /api/v3/account` on exact HTTPS origin `https://demo-api.binance.com`. Require signed `USER_DATA` with `X-MBX-APIKEY`, dedicated Demo account-read access, trading and other write permissions disabled, and an IP allowlist if offered and usable with known egress. Account capability flags in the response do not establish API-key permissions. Use a fresh same-environment Unix millisecond timestamp with skew and uncertainty checks, integer `recvWindow` from 1 to 5000 ms with default 5000, and the exact signed query. Require normal TLS certificate verification, bounded timeouts, no redirects or origin fallback, and no automatic retry or method change after authentication failure. Order endpoints are excluded. Credential origin, authentication, permissions, balances and commission rates remain unverified.

Reuse `HmacSha256Signer` and send its existing `query_string` unchanged with an empty body. Expose a dedicated account-read operation with fixed method, origin and path. Reject unauthorized invocations before loading credentials or sending requests. Use synthetic credentials and fake transport to verify gating, exact serialization, TLS and redirect policy, sanitized failures and zero retries after an auth rejection. Keep live verification behind separate authorization.

Suggested implementation scopes, pending approval. First add `src/trading_bot/providers/binance_demo_credentials.py`, `tests/test_binance_demo_credentials.py` and placeholder documentation in `.env.example`. Then add a dedicated Demo account client and synthetic transport tests in a separate step. Reuse the existing signer and dependency set.

### Primary references reviewed 2026-12-04

- [Binance Demo Mode](https://github.com/binance/binance-spot-api-docs/blob/master/demo-mode/general-info.md)
- [Binance Spot API Key Types](https://github.com/binance/binance-spot-api-docs/blob/master/faqs/api_key_types.md)
- [Binance Spot REST security, signing and account endpoint](https://github.com/binance/binance-spot-api-docs/blob/master/rest-api.md)
- [PyCA installation and platforms](https://cryptography.io/en/stable/installation/) · [Ed25519 API](https://cryptography.io/en/stable/hazmat/primitives/asymmetric/ed25519/)
- [cryptography on PyPI](https://pypi.org/project/cryptography/) · [51.0.1 release and files](https://pypi.org/project/cryptography/51.0.1/#files) · [PyCA changelog](https://cryptography.io/en/stable/changelog/) · [Security advisories](https://github.com/pyca/cryptography/security/advisories)
- [cffi on PyPI](https://pypi.org/project/cffi/) · [RFC 8032 section 7.1](https://www.rfc-editor.org/rfc/rfc8032#section-7.1)

## Step 02.06C — Explicit local HMAC credential loader

The user approved `HMAC_SHA256` for the MVP and authorized offline loader implementation with synthetic inputs. Ed25519 remains a future migration option. The UI evidence and the read-only permission gate in Step 02.06B still apply to live verification.

Call `load_demo_credentials(mapping)` with a caller-supplied mapping or `load_demo_credentials_from_file(path)` with an explicit absolute `pathlib.Path` to a regular local file. Direct Windows UNC and device paths are rejected. The caller is responsible for choosing a trusted local file location. Each call uses one source. There is no process-environment reader, source merge, fallback or directory discovery. Import, CLI and public market-data paths do not invoke the loader. The explicit call is application-level separation and provides no security boundary against malicious local code.

Exactly three case-sensitive names are accepted. `BINANCE_DEMO_AUTH_METHOD` must be exactly `HMAC_SHA256`. `BINANCE_DEMO_API_KEY` and `BINANCE_DEMO_API_SECRET` must be nonblank strings and pass existing `DemoCredentials` validation, which rejects control characters and surrogates. Credential values are preserved without trimming or length assumptions. Extra names, including an Ed25519 key path or an origin setting, are rejected. The optional origin argument must equal `https://demo-api.binance.com` exactly and is validated before reading the source. Successful local validation gives no evidence of Binance issuance, authorization or authentication.

The file format uses UTF-8 without a BOM, LF or CRLF, blank lines, full-line comments starting with `#` after optional whitespace, and exact `NAME=value` assignments with no whitespace around the name. The first equals sign separates the name from the literal value. Values retain leading and trailing whitespace, inline hash marks, equals signs and substitution-like text. Quoted values, export syntax, duplicate assignments, unknown names, lone carriage returns and malformed lines are rejected. No interpolation, unescaping, command substitution or shell execution occurs. Reads are bounded to 16 KiB plus one byte to detect overflow.

Errors expose only a `CredentialLoadReason` code. The loader emits no logs. Successful calls return the existing redacted `DemoCredentials` object. Keep secrets and credential source objects out of serialization, tracebacks with locals and diagnostic exports. Python provides no guaranteed erasure of these strings or file buffers. Git metadata confirmed that `.env` is ignored and untracked. Git ignore provides no encryption. Use restricted NTFS access and a local, non-synced location for any later approved credential file.

The credential displayed with a visible QR remains excluded. The operator must manually rotate it and establish that a new Demo key has Reading enabled and all trading and other write permissions disabled before any separately authorized live authentication.

## Step 02.07A-S — Credential hygiene and live gate

`.env.example` is a placeholder-only Binance template with the HMAC method selector and empty key and secret fields. Telegram uses a separate configuration source. The example is not a credential source for authentication. Validate the template without printing its contents. Use only Git path metadata for credential-history checks and suppress raw diffs for potentially sensitive paths. Metadata cannot rule out credential exposure in history.

The operator must revoke all previously exposed or potentially exposed credentials, including those displayed with a visible QR or in tool output. Create a fresh credential manually in Binance Spot Demo. Confirm Reading is enabled and confirm whether all trading and write permissions can be disabled. Client-side GET restrictions provide no evidence of API-key permission settings.

Step 02.07B stays locked until offline remediation is complete, the operator confirms revocation and a fresh Demo credential, API-key permission requirements are met or a separate security exception is explicitly reviewed and approved, and the exact live request scope is separately authorized. Credential loading for a private operation occurs only within the approved application flow.

## Step 02.07B — Observed Demo account response

On 2026-12-04, the operator confirmed revocation of potentially exposed credentials, a fresh Spot Demo key, Reading enabled and all trade/write permissions disabled. The operator separately approved one Demo account invocation and reporting asset presence only. That permission evidence is operator-reported.

The existing HMAC flow made one anonymous time GET and one signed account GET against `https://demo-api.binance.com`. Both returned HTTP 200. The signed request was accepted and timing checks passed. Account parsing reached balance validation and returned `invalid_account_balance`, with no typed snapshot. A specific balance schema edge case was not identified from the safe evidence. Account flags, asset count, BTC/USDT presence, balance amounts and effective fees were not verified. No Binance error code was reported. No raw response, identifiers, credential material, signed query or balance amounts were persisted.

A separate offline correction may introduce finer safe balance-validation reason codes and test the supported asset and value representations using synthetic fixtures. Any later live recheck requires a new explicit scope approval.

## Step 02.07B-R2 — Observed balance diagnostic

On 2026-12-04, the operator reconfirmed the credential and read-only permissions were unchanged, with no new exposure, and separately authorized one Demo account-client invocation. One credential load, one anonymous time GET and one HMAC-signed account GET were observed. Both GETs returned HTTP 200. Local timestamp validation passed, with server-time RTT 375 ms, sample age 0 ms at signing and 219 ms at the final send gate. The signed GET took 265 ms from the send gate through body receipt.

The client accepted the JSON for account parsing and reached balance-row validation. It returned top-level `invalid_account_balance` with field `asset` and rule `invalid_asset_format`. This identifies the local asset-identifier check for the R2 response only. The diagnostic cannot distinguish an empty identifier from a nonempty identifier outside the local alphabet, and does not establish the format allowed by Binance or the cause of the original rejection. No AccountSnapshot was created. Account metadata, BTC and USDT presence and balances remain unverified. No response body or rejected value was retained.

The next proposed step is a separately scoped offline review of contract evidence and synthetic asset-format fixtures. Retain fail-closed validation unless the evidence supports a specific acceptance change. Any later live verification requires new explicit authorization.

## Step 02.07B-R3 — Asset identifier contract

Reviewed 2026-12-04. Binance's Spot REST documentation says some endpoints can return asset or symbol names containing non-ASCII UTF-8 characters even for ASCII-only requests. The 2025-12-15 changelog recommends UTF-8 compatibility, and User Data Streams separately document non-ASCII names for owned or traded assets. These sources establish UTF-8 compatibility but do not enumerate every acceptable identifier or explain the R2 rejection. [Spot REST documentation](https://developers.binance.com/en/docs/products/spot/rest-api) · [Spot REST repository](https://github.com/binance/binance-spot-api-docs/blob/master/rest-api.md#general-api-information) · [Changelog clarification](https://github.com/binance/binance-spot-api-docs/blob/master/CHANGELOG.md#2025-12-15) · [User Data Streams](https://github.com/binance/binance-spot-api-docs/blob/master/user-data-stream.md#general-information)

The account parser previously used `re.compile(r"[A-Z0-9]+")` with fullmatch. A synthetic non-ASCII fixture reproduced the rejection offline. The account parser now treats asset names as opaque, exact strings. It accepts nonblank UTF-8 identifiers with punctuation, case distinctions, combining marks and ordinary spaces without modifying their contents. It rejects empty or whitespace-only identifiers, surrogate code points, Unicode control and format characters, and line/paragraph separators. Blocking format characters is a local defense against invisible direction or layout controls and can exclude identifiers that use joiners. There is no separate identifier-length limit. Duplicate detection and BTC/USDT lookup use exact string equality. The parser still rejects the whole snapshot on invalid assets, malformed amounts or duplicate identifiers.

## Step 02.07B-R4 — Observed Demo account validation

On 2026-12-04, after user reconfirmation of credential security and separate scope approval, the unchanged R3 client loaded the credential once and made one anonymous time GET and one HMAC-signed account GET on Binance Spot Demo. Both returned HTTP 200. Timestamp validation passed with time RTT 360 ms and sample ages of 0 ms at signing and 234 ms at the final send gate. The account GET took 266 ms from that gate through body receipt. There were two attempts and two confirmed responses, with no retry or fallback.

JSON, account parsing and balance validation passed. The typed SPOT snapshot held 889 validated balance records by exact asset identity and included non-ASCII asset identifiers. BTC and USDT were both present by exact lookup and both balance rows validated. Account flags canTrade, canWithdraw and canDeposit were true. These are account-level fields. API-key permission evidence remains operator-reported. No identifiers, balances or payloads were retained.

R4 verifies the observed account response with the R3 compatibility change present. The rejected R2 asset remains unidentified. Other response shapes, effective commission, order execution, fills and continuous connectivity remain unverified.

## Step 02.08B.2 — Observed Demo BTCUSDT commission response

On 2026-12-04, after renewed operator security confirmation and separate approval, one invocation loaded the Demo credential once and sent one anonymous GET /api/v3/time and one HMAC-signed GET /api/v3/account/commission for BTCUSDT at https://demo-api.binance.com. Both returned HTTP 200. The observed signed request included explicit recvWindow=5000 and was accepted. No retry, fallback or other API operation occurred.

JSON and commission schema validation passed. The returned symbol matched BTCUSDT. All four fields in each standard, special and tax group were present and passed Decimal validation. Standard maker and taker were nonzero, standard buyer and seller explicitly zero, and all special and tax fields explicitly zero. All four discount fields validated. The account and symbol eligibility flags were both true. No exact rates or raw payloads were retained.

In-memory BUY/SELL × MAKER/TAKER calculations passed using synthetic 0.001 BTC and 100 USDT quantities. The engine used the correct received asset, combined the side and liquidity rate once per component and returned undiscounted Decimal estimates. Discount remained UNRESOLVED without an assumed available asset balance or conversion rate. The live observation validates retrieval and calculation integration for this response. The runtime schedule retains RETRIEVAL_UNVERIFIED and COMMISSION_UNVERIFIED. Effective order-specific and future rates, fill fees, fee asset, discount funding, fee rounding and long-term freshness remain unverified. Execution readiness was false in all four cases.

## Step 02.09 — Accepted connectivity scope

| Path | Accepted contract | Recorded observation and boundary |
| --- | --- | --- |
| Public REST | Anonymous, isolated Production public at https://data-api.binance.vision and Demo at https://demo-api.binance.com, with no silent source fallback. BTCUSDT ExchangeInfo and UTC-aligned Decimal OHLCV for 4h, 1h, 15m and 5m. Quality checks use a same-environment server-time reference, snapshot timing, closure grace, continuity and freshness. | Both origins passed ping/time, ExchangeInfo, 200-row snapshots on all four intervals and an eight-snapshot data-quality run. Observed symbol/filter values are snapshot evidence. Live enforcement and current values require later verification. |
| Historical direct queries | Aligned half-open internal windows, inclusive open-time request mapping and bounded reads. | Both origins returned 200 rows on each of the four intervals. Direct boundary probes used limits 2 or 3, anchored at 2026-12-03 12:00 UTC for 5m and 00:00 UTC for 4h/1h/15m. Each origin also returned 1,000 contiguous 5m rows for 2026-11-29 00:00 through 2026-12-02 11:20 UTC exclusive. No 1,000-row H4, H1 or M15 observation. |
| Historical service | Default UNVERIFIED and LOCKED. Evidence-backed use requires exact environment, origin, contract ID, symbol, interval, window, same-environment cutoff and invocation-specific limits. Registry page caps are 200 for H4/H1/M15 and 1,000 for M5 per origin. Incomplete acquisition fails closed. | The live service evidence is exactly two pages of two 5m candles per origin for BTCUSDT in [2026-12-03 12:00, 12:20 UTC). The direct-query limit observations do not establish large service page behavior. Historical point-in-time availability remains unverified. |
| Multi-timeframe | One environment per invocation, original eligible candles only, common conservative cutoff, per-interval continuity and final freshness. | One live coordinator run per origin, each with four intervals and 199 selected candles per interval from 200 requested. All 16 anonymous requests were confirmed. Sample-time checks provide no long-term clock synchronization guarantee. |
| Private signing and credential loading | Demo-only HMAC-SHA256, exact UTF-8 query serialization, documented signing-vector fixtures, explicit deferred credential source, freshness validation, verified TLS, fixed origin and separate one-invocation account and commission scopes. No retries or fallback. | R4 and 02.08B.2 each used one credential load and one time GET plus one signed GET. Ed25519 remains future work. |
| Demo account | UTF-8 asset validation with exact identity, exact duplicate detection and BTC/USDT lookup, Decimal balances, whole-snapshot rejection and redacted diagnostics. | R4 returned HTTP 200 for both requests with time RTT 360 ms, yielding one SPOT snapshot with 889 validated entries. BTC, USDT and non-ASCII assets were present. The original R2 rejected value is unknown. Account flags provide no independent API-key permission evidence, and asset presence establishes no campaign capital. |
| Demo commission | Symbol-level schema, required Decimal rates and discount metadata, calculation-only engine, no fill fee substitution. Runtime RETRIEVAL_UNVERIFIED and COMMISSION_UNVERIFIED are retained. | 02.08B.2 returned HTTP 200 for time and commission, RTT 328 ms for time, and accepted explicit recvWindow=5000 for BTCUSDT. Standard maker/taker were nonzero, standard buyer/seller and all special/tax fields explicitly zero, both discount flags enabled. All four synthetic side/liquidity calculations passed with discount unresolved and execution_ready false. |

Operator evidence confirms revocation of potentially exposed keys, a dedicated replacement Spot Demo credential, Reading enabled, trading/write permissions disabled and no new exposure reported at the latest live gate. Those permissions are operator-confirmed. Default account and commission calls require explicit authorization. The offline gate verifies no scope is carried forward. Local .env is ignored and untracked. Path-only Git history evidence does not exclude prior exposure (**HISTORY_EXPOSURE_UNVERIFIED**).

## Step 03.05 — Causal market structure contract

`analyze_market_structure(validated_input, policy=SwingPolicy(left_bars=2, right_bars=2))` uses the existing IndicatorInput and its original Candle Quality result and policy. It verifies same-source closed BTCUSDT candles, supported intervals, cutoff, exact snapshot membership, positive finite OHLC and range bounds. Blocked, mixed, out-of-order, duplicate, gapped, forming or future inputs produce no events. Results retain environment, symbol, interval, cutoff, grace and validation provenance. The caller-supplied quality policy remains unauthenticated.

Both window parameters must be positive integers and the defaults are research settings. A pivot high must exceed every high in both windows, and a pivot low must be below every low in both windows. Equal neighboring prices disqualify that side. There is no plateau consolidation. A tail pivot with enough left candles that also beats every observed right candle is an unconfirmed candidate until its full right window exists. A candidate records its required confirmation index and observed right count, without a confirmed label or availability.

Confirmed SwingEvent fields include the pivot kind, Decimal price, pivot index and open/close timestamps, plus the confirmation index and open/close timestamps. Availability is modeled at confirmation close time + 1 ms + close grace. The approved cutoff is on the containing MarketStructureResult so confirmed event identity stays stable across later cutoffs. Events are ordered by confirmation index, with high before low as a deterministic presentation convention for a shared candle. When both sides qualify, retain both and set intrabar_order_unknown on both. Preserve consecutive same-side events.

Each side's first event is INITIAL. Compare later highs only with the preceding confirmed high to assign HH, LH or EH. Compare lows only with the preceding confirmed low to assign HL, LL or EL. Equality is exact Decimal equality. There is no tolerance or trend inference. Candidates do not contribute to counts, labels or structure readiness.

MarketStructureResult reports input validity, sufficient candles for a complete window, confirmed swings and classified structure availability separately. A valid market can have no swings even with a complete window. Strategy readiness is always false in this step. For historical consumption call `events_available_at(cutoff_ms)` with a cutoff at or below the validated result cutoff. This returns only confirmed events whose modeled availability is at or before that cutoff. Modeled eligibility gives no evidence of historical publication or ingestion time.

## Step 03.07A — Integrated multi-timeframe research snapshot

`analyze_multi_timeframe(validated_dataset, quality_policy=original_policy, policy=AnalysisPolicy())` consumes an existing ready BTCUSDT MultiTimeframeResult for one explicit public source and exactly 4h, 1h, 15m and 5m. The engine uses the IndicatorInput adapter to verify the four dataset, acquisition and alignment entries, exact original selected candle objects and the supplied common cutoff. It validates OHLC ranges and finite nonnegative base and quote volumes, recomputes final timing bounds and ages from recorded metadata, and verifies the shared conservative cutoff and latest required slots. The contract applies to already validated synthetic longer histories as well as the existing coordinator output. The analysis engine does not change the coordinator acquisition budget or select any excluded candles.

The frozen AnalysisPolicy defaults to EMA periods 20, 50 and 200, ATR/RSI/DMI/ADX 14, strict swing windows 2 and 2, zone lookback 100, ATR multiplier 0.5, at least two zone members, at most five zones per side and RVOL 20. ATR and zone ATR periods must match. Periods and nested policy values are validated. These parameters are research settings. Warm-up policy remains unset.

All dependent results are produced internally from the same IndicatorInput per interval. Price Zones consumes the internally generated structure and ATR through its existing compatibility checks. The snapshot retains the immutable IndicatorInput, including environment, symbol, interval, candle identities, cutoff, quality result and supplied quality policy. Mismatched external indicator results cannot be injected into this interface. There is no history fingerprint. The original quality policy remains caller-supplied and its identity at upstream validation remains unverified. Standalone IndicatorResult still lacks a direct history link, and the integrated result preserves that link through its per-timeframe source wrapper. Neither the stored timing evidence nor recomputation establishes historical exchange publication or ingestion time. A separately scoped remediation can persist the effective quality policy in the quality result at evaluation and propagate it through the coordinator and adapter.

The immutable MultiTimeframeAnalysisSnapshot carries dataset validity, aggregate status, diagnostics, source, symbol, common cutoff, research policy, required intervals and an ordered tuple of TimeframeAnalysisResult. Each timeframe carries the full OHLCV history and latest eligible closed candle, aligned EMA/ATR/RSI/DMI/DX/ADX/RVOL series, confirmed swings and availability, unconfirmed candidates and qualified zones with membership. The latest closed candle is distinct from a live ticker quote. Components expose fixed reasons, availability and applicable warm-up status. A missing latest point remains None and a valid zero remains numeric. Empty swing and zone sets retain their domain reasons. An invalid dataset yields no timeframe results. A calculation failure yields COMPONENT_FAILED with safe diagnostics. An unexpected component exception withholds all timeframe outputs and reports the failing interval and component. A valid snapshot can have PARTIAL_RESEARCH with uncovered history or valid empty outcomes, or RESEARCH_AVAILABLE when every reported component is available. Strategy and execution readiness always remain false.

## Step 03.07B — Offline history and warm-up research

`evaluate_history(IndicatorInput, ResearchWarmupPolicy())` preserves validated input and returns immutable per-component history requirements and count assessments. It reports invalid input, insufficient initialization history, below candidate, and research count met separately. The count-based result is not a numerical convergence assessment, does not change IndicatorPolicy, and never grants strategy or execution readiness. `ema_seed_influence(period, total_candles)` uses the existing deterministic 50-digit Decimal context. `plan_history(HistoricalCutoff, interval)` produces an offline plan using the existing same-environment contract registry. It neither performs acquisition nor creates authorization. A supplied same-source cutoff record is required, but the planner itself cannot authenticate the time evidence.

| Component | Minimum eligible candles | Candidate total | Post-seed recursive updates at candidate |
| --- | ---: | ---: | ---: |
| EMA 20 / 50 / 200 | 20 / 50 / 200 | 80 / 200 / 800 | 60 / 150 / 600 |
| TR / ATR 14 | 1 / 14 | 1 / 150 | — / 136 |
| RSI 14 | 15 | 150 | 135 |
| Raw +DM and −DM | 2 | 2 | — |
| DMI/DX 14 | 15 | 150 | 135 |
| ADX 14 | 28 | 150 | 122 |
| RVOL 20 | 21 | 21 | — |
| Swing 2/2 | 5 | 5 | — |
| Price Zones | 100 | 150 | See ATR |

RSI and DMI use transitions. ADX initializes after smoothing the first 14 DX values. RVOL uses 20 preceding slots and excludes the evaluated candle. Its ratio remains unavailable for a zero baseline. Swing needs left plus right plus one candle to evaluate a complete window; a valid window need not contain a qualifying pivot. Zone count minimum is the maximum of the pivot lookback, ATR seed count and full swing window. The candidate also provides left context before the first eligible pivot slot and uses 150 candles for the default ATR 14. Right context and confirmation must already exist at cutoff. A 2,400/150/100-candle zone fixture produced matching qualified resistance membership and price at 2,400 and 150 despite differing ATR values. With 100 candles, the left-edge pivot disappeared and no resistance qualified. These candidates are total eligible closed candles and remain research hypotheses.

### Synthetic numerical evidence

Reproduce with tests/test_history_requirements.py. Each comparison uses a suffix ending at the exact same eligible candle as its 2,400-candle reference. Shorter calculations initialize on their own first eligible candles. EMA references were independently checked with a 75-digit Decimal recurrence. Wilder comparisons use the accepted engine on both histories to isolate history-length sensitivity. The diagnostic tolerances are absolute 0.01 price units for EMA and ATR, 0.05 points for RSI/DI/DX/ADX, and exact equality for defined RVOL. These are experiment tolerances only. Each cell is absolute difference / relative difference as a fraction of the absolute reference / result. A dash indicates an undefined difference or relative denominator.

| Fixture | EMA20 (80) | EMA50 (200) | EMA200 (800) | ATR14 (150) | RSI14 (150) | +DI14 (150) | -DI14 (150) | DX14 (150) | ADX14 (150) | RVOL20 (21) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| constant | 0/0/PASS | 0/0/PASS | 0/0/PASS | 0/—/PASS | 0/0/PASS | 0/—/PASS | 0/—/PASS | 0/—/PASS | 0/—/PASS | 0/0/PASS |
| uptrend | 0/0/PASS | 0/0/PASS | 0/0/PASS | 0/0/PASS | 0/0/PASS | 0/0/PASS | 0/—/PASS | 0/0/PASS | 0/0/PASS | 0/0/PASS |
| downtrend | 0/0/PASS | 0/0/PASS | 0/0/PASS | 0/0/PASS | 0/—/PASS | 0/—/PASS | 0/0/PASS | 0/0/PASS | 0/0/PASS | 0/0/PASS |
| alternating | 3.083E-4/3.075E-7/PASS | 1.238E-4/1.235E-7/PASS | 3.098E-5/3.091E-8/PASS | 1.199E-5/1.998E-6/PASS | 8.369E-5/1.614E-6/PASS | 6.974E-5/1.614E-6/PASS | 6.974E-5/1.738E-6/PASS | 1.674E-4/4.519E-5/PASS | 1.049E-5/2.832E-6/PASS | 0/0/PASS |
| volatile | 9.990E-3/8.609E-6/PASS | 1.449E-2/1.250E-5/FAIL | 1.403E-3/1.212E-6/PASS | 3.357E-4/4.587E-6/PASS | 2.306E-4/5.287E-6/PASS | 1.551E-4/4.116E-6/PASS | 2.698E-4/5.447E-6/PASS | 4.693E-4/3.455E-5/PASS | 1.903E-3/1.731E-4/PASS | 0/0/PASS |
| gap | 4.295E-4/2.857E-7/PASS | 1.131E-1/7.528E-5/FAIL | 0/0/PASS | 8.617E-6/3.303E-6/PASS | 2.074E-4/3.801E-6/PASS | 1.749E-4/5.196E-6/PASS | 8.884E-5/3.171E-6/PASS | 4.148E-4/4.536E-5/PASS | 1.279E-3/1.794E-4/PASS | 0/0/PASS |
| extended_flat | 2.128E-8/6.651E-12/PASS | 8.545E-3/2.670E-6/PASS | 0/0/PASS | 7.594E-7/1.000E+0/PASS | 5.000E+1/5.000E-1/FAIL | 4.815E+1/1.000E+0/FAIL | 0/—/PASS | 1.000E+2/1.000E+0/FAIL | 1.000E+2/1.000E+0/FAIL | 0/0/PASS |
| reversal | 9.455E-4/2.945E-7/PASS | 0/0/PASS | 0/0/PASS | 0/0/PASS | 0/0/PASS | 0/0/PASS | 0/0/PASS | 0/0/PASS | 0/0/PASS | 0/0/PASS |
| zero_volume | 7.718E-4/6.982E-7/PASS | 2.982E-4/2.697E-7/PASS | 1.161E-5/1.050E-8/PASS | 1.654E-5/6.000E-6/PASS | 4.952E-4/9.339E-6/PASS | 2.178E-4/6.446E-6/PASS | 4.021E-4/1.343E-5/PASS | 9.903E-4/1.638E-4/PASS | 3.056E-3/2.647E-4/PASS | —/—/UNDEFINED_MATCH |

There were 83 passes, six tolerance failures and one matching undefined RVOL baseline. The extended-flat suffix has zero true range and zero directional movement, while the seeded longer history preserves decaying nonzero state. Its RSI, +DI, DX and ADX can therefore differ significantly even when ATR absolute error is small. The volatile and gap EMA50 fixtures exceeded the chosen absolute tolerance. EMA200 passed at 800 on these fixtures only. This does not establish empirical BTCUSDT convergence, prediction accuracy or strategy warm-up.

For EMA 200 the seed multiplier is (199/201)^k, where k is total candles minus 200. The observed gap experiment uses the same reference cutoff as above. Its equal values at 600 and longer reflect both seeds encountering the same flat regime before the discontinuity.

| Total candles | Recursive updates | Seed influence | Gap absolute error | Gap relative error |
| ---: | ---: | ---: | ---: | ---: |
| 200 | 0 | 1.000E+0 | 6.160E+1 | 4.273E-2 |
| 400 | 200 | 1.353E-1 | 3.073E+0 | 2.132E-3 |
| 600 | 400 | 1.832E-2 | 0 | 0 |
| 800 | 600 | 2.479E-3 | 0 | 0 |
| 1000 | 800 | 3.354E-4 | 0 | 0 |
| 2000 | 1800 | 1.523E-8 | 0 | 0 |

### Historical planning and future assembly

The end of each half-open UTC window is floor((same-source cutoff - close grace) / interval) times the interval. For the synthetic trusted cutoff 2026-12-07 08:00:05 UTC with 5-second grace, all windows end at 2026-12-07 08:00:00 UTC exclusive.

| Interval | UTC start inclusive | Span | Page cap | Kline attempts | Expected candles |
| --- | --- | --- | ---: | ---: | ---: |
| 4h | 2026-07-27 00:00 | 133 d 8 h | 200 | 4 | 800 |
| 1h | 2026-11-04 00:00 | 33 d 8 h | 200 | 4 | 800 |
| 15m | 2026-11-29 00:00 | 8 d 8 h | 200 | 4 | 800 |
| 5m | 2026-12-04 13:20 | 2 d 18 h 40 m | 1000 | 1 | 800 |

The registry applies these operational caps independently to Demo Public and Production Public, each with its own origin, contract ID and evidence. The planning total is 13 anonymous kline attempts per origin, plus one same-origin time observation if an explicitly authorized orchestration shares that cutoff, for 14 total. Use one exact authorization per interval for its registered contract, origin, BTCUSDT, exact window, page limit, 4/4/4/1 requests and 800 returned candles. An M5 invocation can be narrowed to a page size of 800. Future live approval would have to bind the exact computed windows and cutoff source, finite request and time budgets, and zero retry, fallback, private requests or order calls. This research does not activate historical runtime or assume that observing one page validates multi-page runtime for every interval.

Proposed assembly verifies identical origin, environment, symbol, timeframe and candle contract, and matches overlaps using the full stored candle contract at the same UTC open slot. Identical overlap is emitted once; conflicting overlaps report an explicit conflict and block publication. Check aligned contiguous slots, source identity, cutoff and close grace for every candle, with no gaps, duplicates, forming or future candles. Retain the provenance of each segment, original quality evidence, and the common cutoff. Historical retrieval does not prove historical publication or ingestion time. Upstream quality policy still relies on the caller, standalone IndicatorResult has no direct source link, and commission remains unverified for execution.

The existing 30-second freshness policy stays unchanged. Step 03.08E measured 423.546 and 267.083 seconds between snapshot expiry and the next scheduled acquisition start. Future contracts should separately define acquisition recency and transport health, per-timeframe latest eligible candle and grace, analysis cutoff and source consistency, and execution-specific freshness with independent risk and commission gates.

## Step 03.07C — Historical assembly and analysis handover

`assemble_history(historical: HistoricalSegment | AssembledHistory, recent: RecentSegment | None, target_cutoff: HistoricalCutoff, *, quality_policy, policy=HistoryAssemblyPolicy())` validates a ready evidence-backed HistoricalDataResult or a prior assembled result. The recent input, when supplied, must be an IndicatorInput preserving the original selected candle identities. The source must match the registered HTTPS origin, public environment, BTCUSDT, interval and contract. The typed Binance Spot Candle schema carries quote price in USDT per BTC and volume in BTC and USDT for this symbol. Check OHLC, total and taker volumes, trade count, aligned UTC slots, page/window accounting, original selection, both cutoffs and close grace. Bootstrap can omit the recent segment when the historical window reaches the target's latest eligible candle. Reject incomplete or blocked sources, missing evidence, unavailable candles, gaps, duplicates and ordering errors.

Compare every Candle field on shared UTC open slots using exact Decimal numeric equality. Keep the historical object on identical overlap and retain the evidence of both observations. Reject any mismatch with OVERLAP_CONFLICT, interval and offending open timestamp. Each immutable membership points to its observations. Historical observations carry the registered contract ID, original trusted cutoff, requested window and page evidence. Recent observations carry the original quality result, its snapshot timing and the caller-supplied quality policy. The result retains the target cutoff and policy. A successful rolling operation keeps the latest exact configured window (800 by default), accounts for dropped leading candles, and reports UNCHANGED for the same complete candle series or INSUFFICIENT_HISTORY for a shorter valid series. Failure returns no publishable members and leaves a prior output untouched.

`analyze_assembled_history(historical_by_interval, recent_dataset, *, quality_policy, assembly_policy, policy)` validates the genuine coordinator result before assembling the four frames at its shared conservative cutoff. It evaluates candle quality again for the assembled sequence against the recorded recent timing and original supplied policy. This is an eligibility evaluation, with original per-segment observations preserved separately in assembled_histories. It does not fabricate a coordinator result or claim that the expanded history was originally retrieved as part of the recent observation. A materially invalid frame blocks all four outputs. The accepted indicator formulas and research-only analysis are reused.

No authenticated quality-policy identity, standalone IndicatorResult lineage, or historical publication and ingestion proof is introduced. HistoricalResult does not attest its original close-grace configuration, so the selected grace is independently applied at both cutoffs. A registered origin and successful evidence-backed paginator output bind the accepted local source contract; typed records do not independently authenticate exchange history. No fingerprint was added.

Synthetic analysis initialized EMA 200 on candle 200 for all four 800-bar frames with POLICY_UNSET. With the same latest candle, the fixed 800-window versus 1,000-candle fixed start differed by about 0.00100632 in EMA 200 and 3.85006e-26 in ATR 14 on each fixture. The EMA difference matched the independent 3 × (199/201)^800 expectation. Rolling full-window recalculation can reseed recursive values, and there is no incremental state or exact continuous-state guarantee. The six 03.07B synthetic convergence exceptions remain open.

Future Demo public bootstrap requires two separate approvals. Stage A obtains at most one anonymous GET /api/v3/time for same-origin trusted cutoff evidence. Stage B uses that cutoff and existing close grace to calculate and approve exact UTC half-open windows and registered contract IDs per BTCUSDT interval. For 800 candles per interval the approved maxima would be 4/4/4/1 GET klines across H4/H1/M15/M5 with per-page caps 200/200/200/1000 and exactly 800 expected output candles per interval. The final page requirements may narrow those caps. Stage B must bind each scope separately to the recorded cutoff and enforce its budget. That 13-GET historical budget excludes acquiring a fresh recent coordinator dataset for integrated analysis. If no compatible recent observation exists, the current accepted coordinator requires separate approval of up to eight anonymous GETs before the analysis handoff. No credentials, private routes, orders, retries or fallback in either bootstrap stage. No live step is authorized here.

## MVP-03A — Persistent campaign and capital ledger

`ExecutionJournal.create_campaign(campaign_id, CampaignPolicy(...))` binds one synthetic BTCUSDT Spot Demo campaign to the existing SQLite journal. Reopening preserves the immutable policy, original execution grant, order and fill records, commitment rows, unique trade identity index, bounded recovery grants, and last durable lifecycle state. The legacy side-keyed table migrates in one SQLite transaction to a client-ID-keyed table without replacing order payloads or granting multi-order authority to legacy approvals. Do not adopt a legacy journal with prior execution activity as a new campaign. One campaign per database is enforced. Cross-database orchestration remains outside the offline gate.

`DemoExecutionSession.submit(side, amount, evidence, purpose=..., intent_id=...)` uses the existing validator, signer and injected transport. A `CampaignExecutionApproval` must match the journal campaign and capital policy. It bounds submission attempts independently for BUY and SELL, combined reconciliation reads, total API operations including time, and expiry. A committed BUY occupies its original allocation slot until fully reconciled with zero fills, or permanently if any fill is confirmed. Releasing a slot does not erase its intent ID or submission attempt. A later explicit, distinct intent can use that slot under the separate attempt limit. No automatic retry is introduced. Test orders use the same preflight checks and the test-operation budget, with no stored intent, reservations or filled-entry count. The accepted legacy approval remains limited to one BUY and one SELL.

The journal commits the intent and its quote or base commitment together before dispatch. For BUY, reserve quote amount times (1 + maximum quote fee rate) under the entry ceiling, aggregate exposure, reserve floor and available free balance. For SELL, round quantity to the existing market filters and reserve that quantity plus its maximum BTC fee against unreserved campaign-owned BTC and observed free BTC. An unresolved BUY blocks exits. Unknown status, missing fill totals or conflicting order/fill evidence blocks conflicting submissions. Known pending orders may coexist only while aggregate reservations fit. Final TP and risk exits require earlier sells to be reconciled. An open partial TP blocks opposing BUYs until it reconciles; if it reconciles with zero fills, it does not permanently stop DCA. The first confirmed partial TP fill blocks further BUYs permanently for that campaign. Final TP and risk-exit intents retain their full-exit lock.

`ExecutionJournal.campaign_report()` projects the ledger from durable order payloads and applies actual fee effects through the accepted commission engine. A trade ID is unique within the journal's fixed Demo/BTCUSDT scope. Exact repeated fills are idempotent, conflicting identities or values are rejected, and earlier cumulative observations cannot replace newer confirmed data. Updated order, fill identity index and lifecycle commit together. Confirmed cost or BTC consumption reduces the outstanding commitment, and only terminal order evidence plus reconciled fills releases any unused portion. Authorization expiry alone releases nothing.

Buy cost is gross quote spent plus USDT BUY fees, divided by BTC bought net of BTC BUY fees. Because buys precede exits, this weighted average applies to BTC disposed in each SELL, including BTC-denominated SELL fees. Net realized P&L is received quote less USDT SELL fees and disposed cost basis when the required valuation and reconciliation evidence is complete. Third-asset fees are preserved and withhold valued P&L. Track residual BTC, unused original capital, settled cash and locked proceeds separately. Sale proceeds do not contribute to same-campaign BUY budget, even after closure. Release is represented only upon fully reconciled closure with no residual or unresolved fees; the runtime does not transfer funds or create another campaign. States are PLANNED, ENTRY_PENDING, ACTIVE, PARTIAL_EXIT, EXIT_PENDING, CLOSED, PAUSED and RECONCILIATION_REQUIRED. Operator pause/resume is journal-local. Resume requires reconciled orders.

`DemoExecutionSession.recover(client_id)` accepts a distinct `OfflineRecoveryApproval` for existing campaign/order identities, with its own durable counter and monotonic expiry bounded by a persisted wall deadline. It is limited to GET order by client ID and GET myTrades by exchange order ID, each with the accepted time/signing guard, and cannot submit, test or cancel. Recovery does not reopen the original execution grant, buy/sell direction limits or reservations. The runtime still has no production or Demo native trade transport.

The opt-in `OFFLINE_RESEARCH_CAMPAIGN_POLICY` proposes fee-inclusive BUY ceilings of 10/10/12/14/16/18 USDT under a 100 USDT campaign, 80 USDT exposure ceiling and 20 USDT reserve. The first slot is for INITIAL_BUY and the remaining five are for DCA_BUY. Policy fields remain configurable, and journal migration assigns original slots without changing a stored policy or original intent. The report separates occupied `buy_entry_count`, `filled_buy_entries`, `buy_submission_attempts`, `sell_submission_attempts` and `occupied_buy_slots`. Partial TP continues to use filter-validated quantity and notional, with the candidate policy capping TP orders at five and leaving room for full risk exit. Choosing a 2–5-level TP ladder belongs to MVP-03C.
## MVP-03B — Market regime and adaptive DCA research

`classify_market_regime(snapshot, *, policy=StrategyPolicy())` and `evaluate_buy(snapshot, ledger, *, observed_ms, now_ms, risk_blocked, policy=StrategyPolicy(), campaign_policy=OFFLINE_RESEARCH_CAMPAIGN_POLICY)` are pure. Use one ready integrated BTCUSDT Demo public snapshot with aligned H4/H1/M15/M5 sources, matching cutoff and candle-quality policy, and original eligible closed candles. Indicator identity, interval, period, cutoff, sample count and latest point timestamps must agree. RVOL and zones must reference the same source object. Confirmed swings are checked against the existing structure engine on the selected history and must be available by cutoff. The integrated engine supplies numeric result lineage by construction. Standalone indicator series lack a fingerprint, so metadata alone cannot detect replacement with a different numeric history sharing the same metadata. Keep the trusted integrated snapshot intact across the handoff. Source policy metadata follows the upstream caller-supplied quality-policy contract.

The versioned `conservative-research-v1` defaults classify each H4/H1 independently. Define EMA gap as (EMA20 − EMA50) / closed price, DI spread as +DI − −DI, and relative volatility as ATR14 / closed price. All qualifying classifications require relative volatility ≤ 3%. Bullish requires latest available HH and HL, gap ≥ 0.0005, ADX14 ≥ 20, DI spread ≥ 3 and RSI14 ≥ 52. Bearish requires LH and LL, gap ≤ −0.0005, ADX14 ≥ 20, spread ≤ −3 and RSI14 ≤ 48. Sideways requires neither directional structure pair, absolute gap ≤ 0.0015, ADX14 ≤ 18, absolute spread ≤ 8 and RSI14 in [40, 60]. Other complete evidence is transition. Missing required evidence produces unknown. Only matching H4 and H1 classifications determine an aligned regime. Disagreement yields transition.

Entry evaluation requires cutoff ≤ observation ≤ evaluation time and cutoff age strictly less than both the selected data age limit (default 30 seconds) and the source policy maximum. Bullish and sideways qualify only with positive M15 ATR14 and ATR/close ≤ 3%, a qualified support zone whose members are confirmed swing lows, and both M15 and M5 closes within [zone minimum, zone maximum + 0.75 × M15 ATR14]. Select the highest qualifying zone maximum, then most recent confirmation availability, then higher minimum. M5 must close above its open, at or above EMA20, with +DI ≥ −DI, RSI14 in [45, 70], and base-volume RVOL20 ≥ 0.8. All prices and indicator conditions use eligible closed candles. EMA200 and strategy warm-up approval are unnecessary for this research evaluation.

For DCA, the M5 close must be at least 1 × M15 ATR14 below the most recent confirmed logical BUY's volume-weighted fill price in bullish conditions, or 1.5 × ATR in sideways conditions. The latest BUY is selected by the greatest confirmed trade ID in the fixed Demo BTCUSDT scope. Trade ID ordering is a local research assumption because the accepted fill record lacks an execution timestamp. An active campaign has invalidation evidence if aligned H4/H1 is bearish or M15 closes strictly below its latest confirmed swing low minus 0.5 × ATR14. Invalidation is a candidate result. Campaign state changes and exits require their own approved lifecycle and policy.

Evaluate the read-only projection from the one authoritative campaign journal. Verify commitments and aggregate capital against the accepted ledger, then select the first eligible slot using the stored campaign policy. Defaults are 100 USDT capital, 80 USDT exposure, 20 USDT reserve and 10/10/12/14/16/18 USDT fee-inclusive ceilings. Unresolved or inconsistent execution, risk restrictions, ineligible campaign state, insufficient budget, confirmed exit fills, and recorded final-TP or risk-exit intents block BUYs. Terminal zero-fill attempts require explicit review and a distinct authorized retry identity. Locked SELL proceeds remain excluded. Candidate identity hashes Demo public environment, BTCUSDT, campaign and logical slot into an existing intent-compatible identifier. The cutoff and policy version remain separate evidence; revisiting a slot at a fresh cutoff does not mint another identity.

`BuyDecision` exposes WAIT, BLOCKED, INITIAL_BUY, DCA_BUY or CAMPAIGN_INVALIDATED with reasons, cutoff, source, policy, campaign state and applicable zone, ATR, timing, spacing and invalidation evidence. It never reserves capital, supplies order quantity or grants execution readiness. The caller must revalidate current ledger, approved risk and execution-time price, fees and exchange filters before any future order. A closed-candle reference is a historical observation.
## MVP-03C — Partial take profit and Hybrid Stop Loss

`evaluate_exit(snapshot, campaign_projection, *, symbol, fees, observed_ms, now_ms, session, policy=ExitPolicy(), plan=None)` evaluates one research decision from the existing campaign journal and a validated Demo BTCUSDT analysis snapshot. `SymbolInfo` supplies research filters. `SellFeeEstimate` supplies separate BTC and quote fee-rate allowances. `SessionState` supplies campaign start, expiry, emergency and an explicit exit requirement. The evaluation has no external effects. An unresolved BUY or SELL or inconsistent journal returns RECONCILIATION_REQUIRED before considering an exit. The integrated session must check `blocks_new_buys` and arbitrate exits before calling the BUY engine. Any future dispatch still needs live risk authorization and fresh ledger, free balance, executable-price, fee and filter validation.

Let `C` be the ledger's weighted cost per net BTC acquired, already adjusted for confirmed BUY fees, and let `b` and `q` be estimated future BTC and quote SELL fee rates. Selling quantity `x` at price `p` estimates proceeds `x × p × (1-q)` and debits inventory by `x × (1+b)`. Its estimated P&L deducts `x × (1+b) × C` from estimated proceeds. Break-even is `C × (1+b) / (1-q)`. Total marked campaign P&L is confirmed net sale proceeds plus the mark of the remaining holdings net of estimated exit fees minus confirmed acquisition cost. This is equivalent to realized P&L plus the remaining net mark less remaining cost basis. This mark models liquidation before filter rounding and can exceed actually sellable proceeds. Third-asset valuation uncertainty withholds cost-based results and TP. Actual historical fees and realized P&L remain separate from estimates.

Under `conservative-exit-research-v1`, the default TP profit floor is break-even × 1.005. The first target must be at least one M15 ATR14 above the floor, and each subsequent target at least one M15 ATR14 above the previous target. Choose the lowest eligible lower edge of a verified resistance zone from M15/H1 at or above each minimum. Resolve same-price ties by interval string. With no eligible zone at that level, use the ATR threshold and leave resistance provenance empty. The latest M5 closed price must reach the level and still meet the net-profit floor. These are research observations. They do not guarantee execution price or fill economics.

Try three levels by default, configurable from two to five. Profiles are 50/50, 30/30/40, four equal shares or five equal shares. Allocate early levels from the original unreserved BTC and the last from the remaining quantity allowance after rounding and BTC fee headroom. Apply the existing combined MARKET_LOT_SIZE, LOT_SIZE and base precision rules and active market min/max notional at each research target and at trigger. If a profile is infeasible or exceeds the remaining TP or SELL order budget, try fewer levels, up to a single final exit. Report explicit residual inventory or no feasible exit quantity as appropriate. The plan may leave residual BTC when lot rounding or a quantity cap prevents disposal.

Retain the returned immutable `ExitPlan` with its cutoff, confirmed BUY trade IDs and policy. Before any SELL, a change in confirmed BUY fills invalidates the old plan. After a SELL has been submitted, continuation requires that original plan and exact order intent, purpose and quantity matches in the journal. Each fully reconciled allocation is consumed once. A pending order requires reconciliation. A terminal zero-fill or incomplete terminal allocation requires explicit operator review and a distinct authorized attempt. A reconciled last TP with residual BTC also requires review. Keeping the plan durably across restart, and the authorized procedure for plan recovery or review, are MVP-04A responsibilities. Intent IDs are scoped to the plan and level. Re-evaluating a retained plan at a new cutoff preserves those IDs. Locked SELL proceeds remain excluded from the same campaign BUY allocation.

Hybrid SL raises capital loss at estimated net campaign P&L ≤ −2 USDT, technical invalidation from the same BUY rule (aligned bearish H4/H1 or M15 close below latest confirmed M15 swing low minus 0.5 × ATR14), an optional M15 ATR14/close threshold (disabled by default, inclusive when enabled), campaign age ≥ 48 hours, or explicit emergency. It has no trailing high-watermark dependency. Market evidence must satisfy the existing strictly-under-30-second cutoff age and source quality limits. Emergency and duration conditions can be reported with stale data, but cannot produce a quantity at an unknown price. One stable RISK_EXIT intent is available per campaign under usable inventory and filters. After reconciliation, residual risk exits require review.

Priority is reconciliation, emergency/Hybrid SL, session-exit requirement, TP, then BUY evaluation. Session expiry or an explicit session-exit request preserves inventory and returns SESSION_EXIT_REQUIRED with any established risk evidence. The requirement grants no authority to sell, including when a stop is due. `execution_ready` is always false. Current risk thresholds, fill timestamp provenance, historical source lineage, 300-second market monitor cadence and lack of continuous execution-price monitoring remain subject to separate verification before any automated Demo trading.
## MVP-04A — Integrated synthetic trading session

`TradingSession(journal, *, wall_ms, monotonic_ms, execution_transport, server_time, market_transport, price_source, market_evidence_source, fees, approval=None, exit_policy=..., position_interval_ms=5000)` is a callable runner. It offers `start`, `tick`, `pause`, `resume`, `stop`, `recover` and `report`. The normal entry point requires a precreated initial research campaign and a matching synthetic CampaignExecutionApproval. No native transport, credential load, CLI live option or automatic polling is activated. The offline UAT runner is `tests/test_trading_session.py`.

One cooperative tick coordinates three loops. The typed public refresh uses Market Monitor's existing DemoPublicRefresh adapter and four-timeframe coordinator, preserving eight GET actions per acquisition and 300 seconds between starts. The Dashboard's existing monitor serves JSON rather than typed analysis and keeps its own UI scheduling untouched. The position source provides a typed Demo BTCUSDT bid, ask and observation time independently, every five seconds by default. Prices expire at age five seconds. Analysis keeps the existing 30-second maximum and source quality check. The reconciliation loop permits one pending observation per eligible tick, subject to durable execution request counters. UNKNOWN and restarted pending orders require an explicit order-bound recovery grant. Missed ticks do not catch up with a burst. Position evidence never becomes a candle or market-structure observation.

The controller first handles unresolved orders, then evaluates the existing exit strategy. It uses the fresh bid for marked capital risk, including when analysis has expired. Only fresh closed analysis contributes technical stop or TP evidence. A due stop or blocked exit prevents BUY. An explicit session exit request is sticky and uses the existing RISK_EXIT purpose under current exit permission and write grant. No writes continue after either deadline. Ask must remain in the entry zone and meet DCA spacing. A TP requires the fresh bid at or above its original level. Existing MarketEvidence, fee caps, precision, lot, notional, actual free balance, campaign commitments and request authorization are checked again before the existing adapter can dispatch. All slippage and future proceeds remain uncertain.

Price and the account/filter observation have independent timestamps. Dispatch is bound to the older timestamp and fails if either source is stale. A fresh bid can still produce a capital stop mark when the account/filter observation is unavailable, while order sizing and dispatch remain blocked.

The journal retains the original session identity, campaign, policies, write-grant identity, both deadlines, TP plan anchor, last intent and analysis cutoff/digest. Orders, reservations, actual fees, confirmed quantities and completed levels remain derived from existing journal rows. The plan is saved before a related SELL can be reserved. The journal file's advisory sidecar serializes cooperative operations across controllers and is released by the OS on process exit. A restarted controller requires explicit resume and the original unexpired grant. Restart does not reset cadence, campaign, order counters or authorization. A submitted or interrupted intent remains reserved until valid reconciliation. The stored digest links decision metadata to the in-memory immutable candle snapshot during the run. It is not exchange attestation or a full restart replay archive.

The research session targets 60 minutes. The accepted execution adapter independently caps all present write grants at 20 minutes. MVP-04A leaves that cap intact. Pause blocks new entries, preserving separately permitted exits and reads. Stop blocks automatic actions while leaving explicit read-only recovery available. Expired or stopped inventory stays in the ledger; there is no post-deadline SELL, cancellation or automatic liquidation. A terminal unfilled or partly filled TP still requires review. An out-of-order largest BUY trade ID relative to the journal's serialized fill sequence blocks DCA. Actual Binance fill chronology remains unverified.

`report()` labels observations SYNTHETIC and exposes safe reasons, lifecycle and campaign states, latest decisions, source cutoff, TP allocations and completion, reservations, inventory, attempts, fills, actual fees, realized P&L and a separate fresh unrealized estimate where valid. At five-second position cadence and 300-second strategy cadence the 60-minute design ceiling is 720 independent observations and 12 coordinator runs (96 public market requests). MVP-04B must validate synthetic counts and fail-closed behavior. Any future per-endpoint live price, market, account/filter/fee, private submission and reconciliation budgets require independent approval. The executable bid/ask source, depth/slippage checks, timestamps, time synchronization, rate weights and monitoring gap must be verified before proposing that approval.
## MVP-05A.2 — Single-use order-test authorization

\`python -B -m trading_bot.demo_preflight --live --approval-id <id>\` requires an explicitly recorded, exact-scope receipt in the workspace's ignored \`data/demo-preflight-approvals\` directory. It binds the approval ID, plan digest, issue time and expiry, with a maximum lifetime of five minutes. The CLI claims the ID with an exclusive marker before loading the credential or sending any request. The marker is retained even if the process fails, the credential cannot be loaded, or a response is rejected. An absent, edited, expired or spent receipt cannot start the invocation. The receipt is local evidence of operator approval, within the trust boundary of the local workspace.

The only credential source is the workspace's ignored \`.env.demo-trade\` UTF-8 file with literal \`BINANCE_DEMO_AUTH_METHOD=HMAC_SHA256\`, \`BINANCE_DEMO_API_KEY=\` and \`BINANCE_DEMO_API_SECRET=\` assignments. A separate dedicated Demo key needs Reading and Spot TRADE. Operator confirmation covers disabling withdrawal, transfer, Futures and Margin wherever applicable. The application does not print or record credential values. There is no fallback to the read-only account credential or other dotenv files.

The existing 15-request, 123-weight plan allows exactly one MARKET BUY order-test at quoteOrderQty=9 USDT and at most 10 USDT including fees. It allows no order submissions, cancellations, retries or fallback. Evidence reporting exposes only validated stages, attempt and confirmed HTTP response counts per endpoint, credential-load attempts, order-test attempts, and numeric allowlisted rate-limit headers when present. Exchange headers can reflect cumulative use by other requests, whereas planned weight is derived from attempted routes. An order-test result conveys no fill, position, P&L or campaign-slot change.
## MVP-05A.2-R1 — Sequential REST book consistency

The Binance Spot REST contract documents bookTicker as a Memory read containing symbol and best bid/ask price and quantity. It carries no exchange event timestamp or update ID. Depth is a separate Memory read containing bid/ask levels and lastUpdateId, with no documented wall timestamp. Assign depth to BTCUSDT and Demo by the authorized request route and reject any contradictory explicit symbol. There is no documented key for joining these responses as the same book state. Review date 2026-12-07. [bookTicker](https://github.com/binance/binance-spot-api-docs/blob/master/rest-api.md#symbol-order-book-ticker), [depth](https://github.com/binance/binance-spot-api-docs/blob/master/rest-api.md#order-book)

Each source must have positive finite prices and quantities and an internal bid strictly below ask. Depth requires 1–100 levels per side, descending unique bids, ascending unique asks and a nonnegative integer lastUpdateId. Execution price and side liquidity come entirely from depth. Check BUY against asks and SELL against bids. The bookTicker contributes a separate price corroboration. Quantity changes do not supply liquidity and are retained only as public diagnostics.

Record per-request local monotonic start/completion, ages from request start, idle gap and the widest possible observation separation (depth completion minus ticker start). The existing 2,000 ms market observation window and 5,000 ms preflight freshness cap remain in force. Check both observations again before dispatch. The configurable research guard defaults to a maximum separation of 1,000 ms and a maximum absolute price difference of 10 bps per side, normalized to the corresponding depth price. Equality at either limit is allowed. Configurations can tighten both limits. Public diagnostics include each top price/quantity, depth-minus-ticker deltas, depth update ID and selected execution source. These timings are local observations, not exchange event timestamps.

The report distinguishes INVALID_BOOK_TICKER, CROSSED_BOOK_TICKER, INVALID_BOOK_DEPTH, CROSSED_BOOK_DEPTH, INVALID_DEPTH_ORDERING, INVALID_BOOK_EVIDENCE, STALE_BOOK_OBSERVATION, BOOK_OBSERVATION_GAP, BOOK_PRICE_DIVERGENCE and INSUFFICIENT_DEPTH. Reference-price, filter, capital, fee, one-use grant and 15-request/123-weight constraints remain in force.
## MVP-05B — Bounded native Demo technical round-trip

The runner uses the accepted Demo HTTPS transport, signer, preflight and R1 book checks, and existing order/session journal. It is separate from automated/synthetic strategy grants. A distinct one-use receipt under ignored data/demo-round-trip-approvals binds the supplied approval ID and exact round-trip plan digest. Maximum lifetime is 300,000 ms from activation. The receipt is claimed before an exclusively created journal and at most one credential load from the existing local .env.demo-trade. An existing journal cannot start a new invocation. General order execution remains locked.

The fixed BUY is BTCUSDT MARKET quoteOrderQty=9, capped at 10 USDT including fee. Before submitting, compute a conservative acquisition and exit projection using the coherent ask and bid depth, both lot roundings, BUY base fee reserve, SELL base fee reserve, and applicable observed restrictions. After a fully reconciled BUY, repeat the accepted evidence collection for SELL. Cap SELL quantity by the minimum of free BTC and unreserved campaign-owned BTC, reserve the base fee, round down under lot filters, and check bid liquidity and all applicable filters. Persist each intent and reservation before its POST. The two client order IDs derive from the unique approval ID and side. Bind the actual SELL quantity from its journal reservation and myTrades orderId from the matching reconciled order observation. Neither binding changes the route or the request budget.

Each evidence stage uses 13 requests / 121 weight. GET exchangeInfo, executionRules, referencePrice and bookTicker each use symbol=BTCUSDT. GET depth uses symbol=BTCUSDT and limit=100. Signed GET account has no symbol, while account/commission, openOrders and myFilters use BTCUSDT. Each signed read uses its own GET time. Each execution stage uses 6 requests / 13 weight: time plus POST order (MARKET, FULL, fixed client ID and side-specific quoteOrderQty or quantity), time plus GET order by origClientOrderId, and time plus GET myTrades by exchange orderId, limit=1000. Final reads use time plus signed account and time plus symbol-scoped openOrders, totaling 4 / 28. All signed calls use recvWindow=5000. Whole-run ceiling is 42 / 296, at most two submissions, no order-test, cancellations, retry or fallback.

An ambiguous submission preserves its reservation and stops before another action. A partial or inconsistent result is reported after the allowed reconciliation and cannot advance the runner. Recovery is a separately approved existing-order, read-only flow. Final verification compares confirmed BTC/USDT and applicable third-asset ledger deltas against total balances and verifies neither round-trip order remains open. Report actual reconciled fees and exchange timestamps, realized P&L when valued, and any residual BTC. Flag residual below the observed lot size or unsellable at preflight; any other residual has no second SELL authorization. The actual execution acceptance gate requires both actual orders and fills to reconcile, verified final reads and no unresolved order. Offline mocks do not meet that gate.

Residual BTC that meets the observed lot floor is also reported as `RESIDUAL_BELOW_OBSERVED_SELL_NOTIONAL` if its entire quantity falls below the applicable MARKET minimum notional at the higher of the observed SELL execution and notional reference prices. This classification uses the existing SELL preflight snapshot and adds zero requests.

## MVP-05C.1 — Offline residual review and automated-session proposal

`classify_below_lot_residual` is an offline projection of an existing ledger. It requires a fully reconciled, consistent PARTIAL_EXIT campaign with known remaining cost basis, zero reservations, and fresh eligible Demo BTCUSDT MARKET symbol evidence. The entire confirmed residual must be smaller than the observed minimum executable lot. Price-dependent minimum-notional failure alone is insufficient for this classification. The result carries BTC, remaining cost basis and indicative bid notional. It grants zero execution or lifecycle authority.

Proposed lifecycle policy for separate approval: retain the older campaign as PARTIAL_EXIT and disable its write authority. An account-level admission gate must atomically prove that every predecessor is closed or has freshly verified below-lot residual, no unresolved orders and zero reservations, and that exactly one campaign can reserve active trading rights. Separate journals already prevent sharing campaign-owned BTC, but they do not implement the account-level admission gate. Keep old residuals and their cost basis in account exposure reporting and exclude them from every new campaign's sellable quantity. Block new admission for executable, stale, uncertain or unresolved predecessors. Keep the existing closure and locked-proceeds contracts.

### Candidate authorization

One persistent one-use Demo BTCUSDT invocation, bound to unique approval, session and campaign IDs, the exact strategy and risk policy versions, and an explicit start and entry deadline no more than 60 minutes apart. The proposed maximum is one authorized credential load, six actual BUY attempts across one initial buy and five DCA entries, and six actual SELL attempts across at most five TP intents and one risk-exit intent. Reject duplicate intents, stop on UNKNOWN and retain reservations. No restart may renew the grant or resend an ambiguous order. Recovery needs independent order-bound read-only authority for at most four attempts and weight 11 per named order (two time reads, GET order by origClientOrderId, GET myTrades by confirmed orderId and limit 1000).

Use conservative-research-v1, conservative-exit-research-v1 and research-six-entry-v1 as the research inputs, with a separate risk policy approval. Preserve 100 USDT capital, 80 USDT fee-inclusive exposure, 20 USDT reserve, and fee-inclusive ceilings 10/10/12/14/16/18. Preserve 2–5 TP levels where feasible, fee-adjusted break-even plus 0.5%, minimum 1 × M15 ATR14 TP spacing, no replenishment from sale proceeds, and no DCA after confirmed partial TP. Hybrid SL uses the research -2 USDT estimated campaign P&L trigger, existing technical invalidation and 48-hour timeout. The loss trigger cannot guarantee fill economics. Emergency stops block BUY and prioritize authorized, freshly validated exit. Stale data blocks affected decisions.

### Candidate request ceiling

This arithmetic uses the accepted coordinator and MVP-05B routes. It is a proposed envelope, pending verification against a wired controller. Twenty-four-hour or historical polling has no allocation.

| Work | Exact proposed cadence or bound | Attempts | Planned weight |
| --- | --- | ---: | ---: |
| Initial and scheduled analysis | 12 work units including startup, one per 300 seconds. Each unit has four GET time and four Demo BTCUSDT GET klines at limit 200 for H4/H1/M15/M5, at weights 1 and 2 respectively. | 96 | 144 |
| Independent price | Up to 720 GET ticker/bookTicker with symbol BTCUSDT, one per five seconds at weight 2. | 720 | 1440 |
| Per-order evidence | Up to 12 admitted preflights at 13/121 each. Use the existing exchangeInfo, executionRules, account, account/commission, openOrders, myFilters, referencePrice, bookTicker, depth limit 100 and four time requests. | 156 | 1452 |
| Submit and reconcile | Up to 12 order units at 6/13 each. Three time requests, POST order MARKET FULL, GET order by origClientOrderId, GET myTrades by confirmed orderId with limit 1000. | 72 | 156 |
| Final verification | Two time requests, signed account and signed BTCUSDT openOrders. | 4 | 28 |
| Total | 60-minute case | 1048 | 3220 |

Use the accepted Demo origin, BTCUSDT where applicable, and recvWindow 5000 on signed operations. Account has no symbol. Count attempts before dispatch, including failed requests. A preflight consumes its admitted slot even when the order is blocked. The aggregate route ceilings are 134 time, 48 klines, 732 bookTicker, 13 each account and openOrders, and 12 each exchangeInfo, executionRules, account/commission, myFilters, referencePrice, depth, POST order, GET order and myTrades. The optional SELL-only 15 minutes would permit up to three more analysis units and 180 more price reads, adding 204 attempts and 396 weight for 1252/3616. It leaves the order ceilings unchanged and requires separate approval.

Proposed rolling local caps: 300 planned weight per sliding 60 seconds and one submit in any sliding 10 seconds, subject to stricter verified venue and account limits. Reserve six SELL units and final verification (118 attempts, 832 weight) from routine traffic initially. Reserve a complete order unit before its first request and prioritize completing authorized reconciliation over new monitoring. Skip routine work when it would impair exit or reconciliation capacity. Venue headers are pacing evidence and do not establish exact per-session usage. Stop on rate-limit responses, unknown outcomes or insufficient authorized capacity. No retries, cancellations, fallback, historical pagination, order-test or Production requests.

At the entry deadline, block all BUY. Proposed disposition is to preserve, mark and report open inventory and require a separate explicit exit decision and authorization. If approved at startup, an optional SELL-only extension may manage existing TP and risk exits and stops at its fixed deadline. After the final deadline preserve inventory and reservations. No automatic liquidation or write renewal. Restart may report the durable journal. A separate order-bound recovery grant governs additional reads.

### Automated runtime integration

The automated application uses TradingSession and DemoExecutionSession. AutomatedDemoHTTPSTransport reuses the accepted HTTPS sender and signed-request verifier, with request categories and counters stored in the workspace admission SQLite database. It binds a checked order preflight to the exact purpose, quantity and evidence used for the one submission. The controller keeps the existing strategy priorities, checks its decision again before handover, and reconciles through the same journal and exchange-fill contract. Full BUY and SELL preflights share the R1 validator. Automated BUY derives quote amount from fee-inclusive allocation and available exposure, rounds down to quote precision, and requires the 20 USDT reserve in free quote balance. Automated SELL caps the requested amount by unreserved campaign BTC and free BTC after accounted predecessor residual, then applies fee allowance, depth and lot filters. The round-trip defaults remain fixed.

P0-A automated analysis uses the coordinator's validated closed-candle identities and exchange-time bounds. The publication instant for each timeframe is its latest selected open plus two intervals and the existing close grace. Use the earliest such instant. Advance from the verified exchange upper bound on a monotonic clock to expire the snapshot conservatively. Schedule a full refresh when the corresponding lower bound reaches publication. New acquisitions still require fresh exchange clock, snapshot timing and complete expected bars. A clock discontinuity invalidates analysis, and missing or invalid data leaves decisions blocked until an admitted acquisition succeeds. Entry, analysis-dependent exits, submit and evaluation telemetry use the same validity check. Fresh bid/ask and execution preflight remain independent. Historical standalone and synthetic callers retain their previous 30-second contract.

P0-FEE-B requires the automated INITIAL_BUY and DCA_BUY R1 preflight to validate a projected MARKET SELL before binding the BUY for dispatch. Use the actual candidate quote amount and its fee-inclusive ceiling, current signed account commission schedule, checked ask and bid depth, and existing applicable filters. Buy economics use rounded base and the associated swept ask cost. Undiscounted taker fees use received BTC for BUY and received USDT for the primary SELL estimate. For sizing, use the less favorable covered ask, deduct BUY base commission, reserve for possible SELL base commission, and apply both lot rules and precision. Confirm the rounded position can be sold with the current depth and conservative notional bounds. A DCA adds only reconciled and unreserved campaign BTC and its remaining cost basis. Predecessor BTC and unrelated exchange balances cannot enlarge projected inventory. The standalone round-trip retains its fixed quote amount and preflight output contract.

Projection telemetry distinguishes allocated cost and expected net P&L for executable BTC, indicative economic value with a residual bid mark, and immediate quote proceeds before ledger locks. The BTC SELL fee sensitivity consumes base with no simultaneous quote fee. Record executable break-even, research break-even plus 0.5%, and the price that would restore total acquisition cash. Report a target return only at an independently validated M15/H1 resistance and label it an execution-price scenario. A missing target or a negative diagnostic return does not add a strategy entry threshold in this step. An unexecutable projected exit pauses new entries without automatic retry and keeps position monitoring and authorized protective exits active. Actual protective SELL preflight, accounting and request ceilings are unchanged.

Startup may fetch immediately. Allow one acquisition per session-relative 300-second slot and preserve the persisted analysis route caps. If a publication materially precedes the next slot after bootstrap, leave the expired interval blocked and refresh at the next boundary. A delayed or failed batch consumes its slot and is not retried within that slot. Each full batch remains four time and four klines calls at weight 12, with maxima of 12 batches in 60 minutes and 15 with the authorized 15-minute extension.

The account scope is the dedicated Spot Demo account governed by one canonical workspace and its shared `data/demo-automated-admission.sqlite`. No key or secret is stored in the coordination database. An exclusive active slot spans independent processes and campaign journals in that workspace. It does not coordinate other workspaces, hosts, or external exchange clients. Session, campaign, and approval IDs remain consumed after release. Restart can inspect the durable state with `--status <campaign-id>`; it cannot renew the grant or resend a committed order. Unresolved or sellable retained inventory requires a separate decision and the active slot remains held. A final-verified flat campaign can release the slot.

An approved coexistence run adds a bounded admission probe of GET exchangeInfo and GET ticker/bookTicker, both with symbol=BTCUSDT, before strategy activity. It uses actual current lot rules to verify each reconciled predecessor; it does not modify predecessor journals. Read and mark the predecessor residual and cost basis separately. Probe allowance is 2 attempts and 22 planned weight, giving a combined ceiling of 1050/3242 or 1254/3638 with the optional exit window. The two requests and the lifecycle policy require explicit approval. Without that approval or valid evidence the run cannot admit a new campaign beside an open predecessor.

The implementation uses a proposed rolling local limit of 340 weight per 60 seconds, retaining 134 for a SELL lifecycle and 28 for final reads while admitting BUY and routine monitoring. The previous 300-weight proposal would leave 138 for regular work. A refresh, ordinary five-second monitoring and a BUY lifecycle can require 170 weight together. The 340-weight limit changes rolling headroom only. The one-submit-per-10-second guard and separate cumulative request ceilings still apply. Proposed rolling limits require approval and verification against stricter venue/account limits before any actual run.

The live entry point is `python -m trading_bot.demo_automated --live --approval-id <new-id>`. It requires a distinct JSON receipt under the ignored `data/demo-automated-approvals` vault. The named strategy, exit and risk policy versions, start, entry and final timestamps, account scope, and residual coexistence are bound to the consumed admission. Dry-run uses the same automated controller, signer, route validation, and persistent account gates with an isolated simulated HTTPS sender and synthetic fixture credentials. The controller reserves a short final-read window inside the final deadline and returns an explicit disposition for remaining inventory. No default post-deadline trading or automatic liquidation is enabled.

### Independent quote funding

Before binding an automated BUY preflight to the execution adapter, re-read governed predecessor projections from their retained journals via the existing ledger reader. The current campaign projection comes from the active execution journal. A missing or changed predecessor, inconsistent projection, unknown fee valuation, unresolved order, or positive reservation blocks the BUY. Use the same fresh exchange account observation already collected by order preflight. Exchange-locked balances are excluded by using the `free` field and are never subtracted again.

Independent free quote equals exchange free USDT less locked net SELL proceeds in both predecessor and current ledgers. At first BUY it must cover the full 100 USDT. Later it must cover the unspent allocation (100 USDT less confirmed fee-inclusive BUY spend) and the 20 USDT reserve plus the candidate fee-inclusive BUY ceiling. The candidate must also fit remaining exposure (80 USDT less confirmed spend) and the available ledger budget. Proceeds remain locked according to the ledger closure contract. The active admission transaction records the verified allocation, latest confirmed spend, protected proceeds and observation time. Reopening the registry preserves the record and the one-active-account exclusion.

### FUNCTIONAL_UAT fixed fund

The isolated receipt binds one fund, one approval and session, separate campaign A and B IDs, the exact external predecessor IDs, and a UTC epoch start. The same admission registry owns the account across both slots and persists 100 USDT capital, two 10 USDT fee-inclusive ceilings, 20 USDT reserve, 60 USDT unallocated and settled slot A spend. The first complete BUY preflight establishes the independently available 100 USDT before submission using its existing signed account observation. Slot B verifies fresh independent free USDT of at least 100 minus settled A spend. It deducts all protected proceeds, including all slot A SELL proceeds even when its campaign ledger is flat. The allocation is a local spending limit and does not move exchange balances.

Each slot uses the existing TradingSession, execution adapter, projection, ledger and journal. A fresh bid/ask goes through the same R1 BUY or SELL preflight and reconciliation. The UAT mode skips strategy candle acquisition, DCA and partial TP. After one filled, reconciled BUY, it observes the position again and permits one predefined SELL or existing risk exit. Both orders must be FILLED and reconciled, with no inconsistency, unknown fees or reservations, before a verified final account and open-orders check can advance the sequence. Slot B re-verifies slot A and the exact external predecessor ledgers. Any positive residual must pass fresh below-lot classification. Below-notional-only residual evidence does not advance this scope. Neither campaign's residual BTC or cost basis is transferred. One credential-load claim applies to the full fund. Restart is fail-closed against duplicate orders and does not automatically resume a partially used grant.

Slot A starts at T0 and slot B starts at T0 plus 900 seconds. Per slot, BUY preflight and submit finish before offset 300 seconds, SELL preflight and submit before offset 780 seconds, and reconciliation and final reads before offset 900 seconds. Each slot caps price at 180 requests / weight 360, each side's preflight at 13 / 121, submit plus timestamp at 2 / 2, reconciliation at 4 / 11, final at 4 / 28, and coexistence at 2 / 22. The full scoped cap is 448 requests / weight 1,356, with zero klines. Existing cross-slot rolling caps of 340 weight per 60 seconds and one submit per 10 seconds apply. The dispatcher preserves exit and final reserves. UAT receipts use a distinct named file and CLI mode. Normal strategy funding and order ceilings remain independent.

The live receipt binds `predecessor_campaign_ids` to the exact admitted predecessor set. A coexistence receipt requires a nonempty list of those campaign IDs. Missing or unexpected predecessor journals block activation before the credential load. The live runner re-reads that set before each BUY and blocks if any admitted ledger changed. This adds no HTTP requests. Existing unissued approval, session and campaign IDs and strategy or risk policy identifiers remain valid.
