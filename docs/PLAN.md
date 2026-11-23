> Plan aprobado por el usuario el 2026-11-23 (redactado en inglés durante la sesión de planeación). Es la fuente de verdad del diseño; `MEMORY.md` indica qué parte está implementada. Ver `docs/HANDOFF_REVIEW.md`.

# Plan: Coinbase → Cassandra → Spark pipeline (ITAM COM-22102 final project)

## Context

`coinbase_project/` is empty and not a git repo. The starter ZIP (sha256 `3422cf6a…dc9b`, 12 entries, 11.5 KB) contains:
- a WebSocket probe
- 5 unittest cases
- `websockets>=14,<17`
- a migration plan

There is no Cassandra or Spark code. The professor rejected Binance, so the full 5-stage project (`/mnt/c/Users/villa/Downloads/Proyecto Final.pdf`, read in full; no `(1)` copy exists) must be delivered on Coinbase Exchange. Grading: repo 40%, README 30%, presentation 30%.

**User decisions (2026-11-23):**
- Run our own project-local compose for Cassandra.
- Use Spark 3.5 with the official Spark Cassandra Connector (SCC).
- Long real capture: **at most ~6 h**.

### Confirmed baseline (evidence gathered in plan mode)

**Coinbase validity.** Live 120 s run on 2026-11-23 from 15:51 to 15:53 UTC, ticker and heartbeat channels, 5 products:
- 6,108 tickers, or **50.9 events/s**: BTC 39.2/s, ETH 5.1/s, SOL 3.3/s, XRP 2.8/s, DOGE 0.59/s.
- **Every ticker had exactly the 17 documented keys.**
- `trade_id` had 0 missing values, 0 duplicates and 0 gaps.
- Heartbeat arrives at 1/s per product. Its `sequence` is the product feed sequence, so it is not contiguous.
- Latency (receive time minus event time): p50 124 ms, p95 182 ms. These include the WSL clock offset.
- All 5 products, plus ADA, LINK, AVAX, LTC and USDT, are `online` with `trading_disabled=false`.
- Conclusion: both requirements (≥10 attributes, ≥1 event/s) are met with a wide margin.

**Course infra (`labs-setup`, read-only for us):**
- Cassandra 5.0.9: 3 nodes, `dc1`/`rack1`, GossipingPropertyFileSnitch, PasswordAuthenticator and CassandraAuthorizer, 1 GiB / 768 MB heap per node.
- Containers `cassandra-node-1..3` are stopped and hold student data (`blog_red`).
- Spark is 4.1.2 / Scala 2.13 on `hadoop-network`, with no Cassandra connector.
- Reusable pattern: the endpoint mapping in `labs-setup/cassandra/cassandra_lab.py:160-207` (`ClientEndPointFactory`).

**Libraries and host:**
- SCC has **no Spark 4.x release**. The latest is 3.5.1 (Spark 3.5, Cassandra ≤5.0), available as a single assembly JAR.
- `cassandra-driver==3.30.1`: its cp312 wheels bundle libev. Avoid 3.29.3.
- Host: Python 3.12.3, uv 0.12.5, native Docker 29.7 in WSL, 12 CPUs, 15 GiB RAM, 886 GB free disk.
- Host Java is **21**, which Spark 3.5 does not support, so Spark tests run inside the container.

**GitHub.** `nosql-cripto-itam/crypto-stream-pipeline` is private and holds only a Binance README (4 commits by tamaraschnaas).
- Fernando has **pull-only** access, so a push needs write access granted by Tamara or the org admin. Ask now.
- The README names the team (Tamara Terroba Schnaas, Fernando Villalobos Betancourt) and the professor (Marco Vasquez Bletran).

**Claude Code 2.1.330:**
- AGENTS.md is read natively **only if no CLAUDE.md exists**. CLAUDE.md must therefore contain `@AGENTS.md`.
- A root MEMORY.md or LESSONS.md is not loaded automatically.

### Starter audit (ranked)

1. **Stages 2–5 are absent** (blocker): no persistence, analytics, security or failure handling.
2. **The probe mixes four jobs** in one ~100-line function: transport, validation, metrics and journaling.
   - Exceptions are matched by class-name strings.
   - A subscription `error` is counted as "fatal".
3. **Validation is weak:**
   - The 10-attribute check counts the protocol `type` key.
   - Naive timestamps are accepted.
   - There is no check that `product_id` is in the subscription.
   - Required and optional fields are not distinguished.
   - `trade_id` and `sequence` types are not checked.
   - `Decimal` is imported inside the hot loop.
4. **No heartbeat, gap tracking or per-product rates.** As a result, upstream gaps cannot be told apart from local loss.
5. **The draft schema's buckets are too large:**
   - `(product_id, day, hour)` buckets hold about 140k BTC rows per hour, plus raw JSON. That exceeds the usual partition guidance.
   - The latest-price query needs a fallback scan.
   - `timestamp` keeps only milliseconds, but Coinbase sends microseconds.
6. **Tooling:**
   - The dependency range is unpinned and there is no lock file.
   - Tests import `scripts.*` as an implicit namespace package, so they only pass from the repo root.
   - There is no lint.
7. **The docs make unverified claims**, for example about the meaning of `side` and `volume_30d`.

## Architecture

```
Coinbase WS (ticker+heartbeat) ─► collector ─► journal (hourly NDJSON, fsync ~1 s)   ← "received" source of truth
                                      │
                                      └─► bounded queue ─► async Cassandra writer (prepared, idempotent, LOCAL_QUORUM)
                                                         replay(journal) re-sends missing rows idempotently
Cassandra ×3 (RF=3, dc1, cb-cassandra-1..3) ─► Spark 3.5 standalone (master+2 workers, SCC 3.5.1 assembly)
   ─► Parquet lake: silver / quarantine / gold ─► ≥5 Spark SQL analyses ─► results/*.csv + docs/img/*.png
                         ▲ static: reference/assets.csv (sourced) + Coinbase /products snapshot (timestamped)
```

**Infrastructure:**
- Our own `compose.yaml`, project `coinbase-pipeline`. It never touches labs-setup.
- Cassandra containers `cb-cassandra-1..3` run an image built `FROM cassandra:5.0.9`. The Dockerfile uses `sed` to set `authenticator: PasswordAuthenticator` and `authorizer: CassandraAuthorizer`, then `grep` to assert both changes. The yaml is not mounted read-only, because the entrypoint edits it.
- `native_transport_port` is 19041/19042/19043 **inside** each container and published on the same port on 127.0.0.1.
- Healthcheck: `env JVM_OPTS= nodetool statusbinary`. It needs no credentials.
- Spark is `apache/spark:3.5.x-scala2.12-java17-python3-ubuntu` (Python 3.10), pinned to the exact tag verified during implementation.
  - It runs with `user: ${UID}:${GID}` so it can write to the bind-mounted `data/lake`.
  - The SCC `_2.12-3.5.1` assembly is fetched by `scripts/fetch_spark_jars.py` and verified against a pinned SHA-256. It is gitignored, and there is no runtime Maven resolution.
  - The Spark services sit behind a compose profile and start on demand.

### Key design choices

**Event identity.** The key is `(product_id, trade_id)`. `sequence` is informational only.

**Keyspace `crypto`.** Replication is NTS `{'dc1':3}`. `system_auth` also moves to NTS `dc1:3`, followed by one `nodetool repair --full system_auth`.

**Table `ticks_by_product_bucket`:**
- Primary key: `((product_id, bucket_start), event_time DESC, trade_id DESC)`.
- `bucket_start` is a 15-minute bucket. The real partition size is measured with `nodetool tablehistograms`, not assumed.
- Columns:
  - all 17 source fields, typed (prices and sizes as `decimal`)
  - `event_time_us bigint`
  - `received_at`
  - `raw_json` with the exact payload
  - `ingest_run_id`

**Table `collector_status(collector_id PK)`.** Live counters, updated every 5 s.

**Latest price.** `SELECT … WHERE product_id=? AND bucket_start=<current> LIMIT 1`, falling back to the previous bucket. That is at most 2 point reads. There is no denormalized "latest" table: rows with equal write timestamps would merge cell by cell and mix values from different trades.

**Consistency:**
- Writes at `LOCAL_QUORUM`, which tolerates one node down.
- The latest-price read is measured at both `LOCAL_ONE` and `LOCAL_QUORUM`. QUORUM on both sides gives read-your-writes, since W+R=4>3.
- Spark reads at `LOCAL_QUORUM`, or runs `nodetool repair` first after the failure tests. This prevents silent misses once the hint window has expired.
- The CAP argument is made per operation:
  - During a partition, the minority side rejects quorum writes, so writes choose consistency.
  - The collector stays available because the journal plus replay absorbs those outages.

**Collector:**
- An asyncio websockets reader that never waits on the database. Coinbase disconnects slow consumers with `ErrSlowConsume`.
- **Journal-first:**
  - Every frame is appended to `data/journal/<run>/<hour>.ndjson`, with `received_at` and connection metadata stored separately from the raw payload.
  - It is then enqueued in a bounded `asyncio.Queue`.
- **Writer:**
  - Calls `execute_async` under a semaphore.
  - Callbacks hop back to the event loop with `loop.call_soon_threadsafe`.
  - Statements are prepared with `is_idempotent=True`.
  - There is a single retry layer with exponential backoff.
- **Queue overflow or Cassandra outage:** frames are marked pending. `cb replay` loads them later from the journal. Nothing is dropped silently.
- **Reconnects** use bounded exponential backoff with jitter.
- **SIGTERM** drains the queue and flushes the journal.
- **Counters:**
  - received / valid / rejected (with a reason tag)
  - enqueued / acked / retried / failed / pending
  - duplicates and out-of-order arrivals, from each product's last `trade_id`
  - upstream gaps and the number of missing trade IDs, from `trade_id` continuity cross-checked against heartbeat `last_trade_id`
  - reconnects and queue depth
- **Loss invariant (testable):** every valid ticker in the journal is in Cassandra after `cb replay`, as checked by `cb reconcile`.
  - On a hard crash, loss is limited to the unsynced journal tail (about 1 s), which `kill -9` tests measure.
  - Upstream and transport gaps are measured and reported separately; they are never claimed to be zero.
- It runs on the host (`uv run cb collect`) or as a compose service with `restart: unless-stopped`, which covers automatic crash recovery.
- `CB_CASSANDRA_NET=host|docker` selects the endpoint-mapping factory (host) or plain Docker DNS (docker).

**Security:**
- Role bootstrap in `cb setup-db`, idempotent:
  1. Wait until all nodes are Up/Normal.
  2. Change `system_auth` replication and run the repair.
  3. Create superuser `cb_admin`.
  4. Reconnect as `cb_admin` and drop the default `cassandra` role.
- Roles:
  - `cb_ingest`: MODIFY on `crypto`
  - `cb_analytics`: SELECT on `crypto`
  - `cb_monitor`: table-level SELECT on `collector_status` only, which shows a fine-grained grant
- Passwords live in a gitignored `.env`; `.env.example` documents them.
- **Negative tests** confirm that each of these fails:
  - INSERT or DROP as analytics
  - SELECT on ticks or DROP as monitor or ingest
  - anonymous login
  - The tests retry for about 2 s because of the permissions cache.
- Ports bind to 127.0.0.1. The lack of client TLS is documented as a limitation.

**Spark jobs (`spark_jobs/`, Python 3.10 syntax):**
- **bronze:** a full SCC scan of the table, filtered in Spark, since a bucket range cannot be pushed down. This is fine at this volume.
- **silver:**
  - Explicit decimal casts; `double` for the return math.
  - UTC microsecond timestamps.
  - Dedup on `(product_id, trade_id)` with the count reported. It will be 0 because the primary key is idempotent; dedup is shown with an injected-duplicate test.
  - Quality flags:
    - crossed quote
    - price outside `[low_24h, high_24h]`
    - non-positive values
    - event/receive skew, using the logged clock offset
  - Unusable rows go to quarantine with a reason. Nothing is "corrected" by inventing values.
- **enrich:** joins `reference/assets.csv` (name, category, consensus mechanism, launch year, source URL per row) and the `/products` snapshot.
- **gold:** per-minute bars.
  - Open and close are taken from trades. High and low are labelled **sampled**.
  - Columns: trade count, mean relative spread, top-of-book depth.
  - **Coverage ratio** = observed trades ÷ (this minute's last `trade_id` − the previous minute's last `trade_id`).
  - Σ`last_size` and VWAP are only published next to coverage.
  - Missing minutes stay null; they are not filled.

**Analytics** (at least 5; the final selection comes after the capture):
1. Realized volatility per asset, category and hour.
   - Built from 1-minute log returns.
   - Annualization uses √525,600 because crypto trades 24/7, and is marked illustrative given ≤6 h of data.
   - No time-of-day seasonality claims, since there is one sample per hour.
2. Return correlation matrix.
   - The minute grid is inner-joined with no forward-fill, at 1-minute and 5-minute horizons (the Epps effect).
   - Adds rolling correlation against BTC.
3. Abrupt moves: z-score against a window of `ROWS BETWEEN 60 PRECEDING AND 1 PRECEDING`, ranked.
4. Relative spread and top-of-book liquidity compared with volatility.
5. SMA/EMA crossover trend regimes.
6. *(optional)* Hourly coverage and data quality.
7. *(optional)* Aggressor imbalance.
   - Only if the meaning of `side` is settled empirically: a 5-minute `ticker`+`matches` capture joined on `trade_id`.

`volume_24h` is never summed.

**Traceability.** `cb trace --product BTC-USD --trade-id N` follows a real event from its journal line to the Cassandra row, then to silver, enriched, the minute bar and the hourly volatility, and ends with an interpretation. It generates `docs/TRACE.md`.

**Distribution evidence:**
- `nodetool status`, `ring`, `describecluster`
- per-node `tablestats`
- `token()` samples with `nodetool getendpoints` for several partitions
- `TRACING ON` p50/p99 for point queries

## Project layout (target)
```
AGENTS.md  CLAUDE.md(@AGENTS.md + Claude-only notes)  MEMORY.md  LESSONS.md  README.md (Spanish)
pyproject.toml  uv.lock  .python-version(3.12)  .env.example  .gitignore  compose.yaml
docker/cassandra/Dockerfile  docker/collector/Dockerfile  docker/spark/Dockerfile (pin + pytest only)
cql/schema.cql
src/coinbase_pipeline/{config,ticker,feed,journal,store,collector,probe,cli}.py
spark_jobs/{common,etl,analytics,trace}.py
reference/{assets.csv, coinbase_products_snapshot.json}
tests/{unit,contract,integration,spark}/  tests/fixtures/real_ticker_sample.ndjson (≈50 real events + provenance)
scripts/fetch_spark_jars.py   dashboard/app.py (Phase H, optional)
docs/{ARCHITECTURE,DATA_DICTIONARY,VERIFICATION,DECISIONS,TRACE}.md  docs/provenance/STARTER.md  docs/img/
evidence/  (small JSON/TXT from real runs)   data/ (journal, lake: gitignored)
```
- **Docs language:** comments, docstrings and docs are in Spanish; identifiers and external field names stay in English.
- **Deliberately not added:** a GitHub Actions workflow, because there is no remote we can push to. It is noted in DECISIONS.md as a follow-up.
- **No `.claude/skills/` and no MCP.** The only exception is one path-scoped rule for `spark_jobs/**` (Python 3.10 syntax, container-only imports), added if it proves needed.

## Execution sequence
1. **Baseline.**
   - Run `git init` on `main`.
   - Extract the ZIP into the scratchpad and check its inventory.
   - Copy the files verbatim to the repo root, commit them, and tag the commit `starter-baseline` (local tag).
   - Write `docs/provenance/STARTER.md` with the ZIP sha256, the file list and the extraction time.
   - Run the starter tests unchanged and record the real result.
2. **Project OS and tooling.**
   - uv project with ruff, pytest and a small hypothesis set.
   - Write AGENTS.md, CLAUDE.md, MEMORY.md and LESSONS.md.
   - Verify what actually loads with `/memory` and `/context`.
3. **Refactor the probe** into `ticker`, `feed` and `probe`.
   - Validation distinguishes required from optional fields.
   - Add heartbeat and gap tracking and per-product rates.
   - Unit, property and contract tests run against a real fixture.
   - A recorded 10-minute live probe saves its evidence.
4. **Cassandra.**
   - compose file, auth image, schema, and `cb setup-db` bootstrap.
   - Smoke-test SCC `host:port` connectivity early.
   - Collect the distribution evidence.
   - Integration tests: round-trip, latest price, authorization.
5. **Collector.**
   - Journal, queue, writer, `replay`, `reconcile`, `collector_status`, shutdown.
   - Unit and integration tests, including `kill -9`.
   - **Start the ≤6 h real capture** as soon as this passes. Before starting:
     - Disable Windows sleep.
     - Log the clock offset.
     - Run it as the compose collector service.
6. **Failure and load tests**, on our containers only and after the capture window, or with any overlap documented. Each test and what it shows:

   | Test | Expected evidence |
   |---|---|
   | Forced WebSocket close | reconnect, gap measured |
   | Collector restart and `kill -9` | loss bounded by the journal tail |
   | Duplicate replay | row count unchanged |
   | One node stopped | ingestion continues at QUORUM, then repair |
   | Two nodes stopped | writes go pending, replay, reconcile matches |
   | Small-queue saturation | frames go pending, nothing dropped |
   | Journal replay load test into keyspace `crypto_load` at stepped rates | writes/s, p50/p99 |
   | Point-query latency | at `LOCAL_ONE` and `LOCAL_QUORUM` |

7. **Spark.**
   - Fetch and verify the JAR.
   - ETL bronze → silver/quarantine → gold.
   - Spark tests in the container.
   - Run on the real capture.
8. **Results and docs.**
   - Analytics, charts and trace.
   - README in Spanish: problem, the 8 Stage-1 topics rewritten for Coinbase, Mermaid architecture and data-flow diagrams, per-operation CAP, a reproduction guide, failure results, findings, limitations, and the requirements-to-evidence matrix.
   - VERIFICATION.md.
9. **Phase H (optional).** A small Streamlit dashboard reading `collector_status` (as `cb_monitor`), the latest prices and the gold Parquet. Only if steps 5–8 are solid.
   - Presentation support: an outline plus a scripted node-kill demo, offered but not built unless asked.
10. **Close-out.**
    - Independent review workflow over the diff.
    - Update MEMORY.md.
    - Final report in Spanish.

Milestone commits stay local: no remote, no push, and author identity comes from local git config without AI trailers.

## Verification (commands)
- `uv run ruff check . && uv run ruff format --check . && uv run pytest -m "not integration"`
- `docker compose up -d --wait cassandra-1 cassandra-2 cassandra-3 && uv run cb setup-db && uv run pytest -m integration`
- `uv run cb probe --seconds 600` writes `evidence/probe_<ts>.json`
- `uv run cb collect` (or `docker compose up -d collector`), then `uv run cb replay` and `uv run cb reconcile`, which must report `journal_valid == cassandra_rows`
- `docker compose --profile spark run --rm spark-tests`, then `spark-submit spark_jobs/etl.py`, `analytics.py` and `trace.py`
- `docs/VERIFICATION.md` keeps one row per requirement: command, conditions, expected result, observed result, evidence path, and status (passed / failed / blocked / unverified)

## Risks / rollback
- **Spark image tag or Python version differs:** verify and pin the tag at step 7. If needed, use a Scala 2.13 image with the `_2.13` assembly.
- **Memory:** Cassandra 3 GiB + Spark ≈3.5 GiB + collector stays under 8 GiB. Spark starts only on demand.
- **6 h data limit:** analytics are framed as intraday, and the window is stated everywhere.
- **WSL sleep or updates interrupt the capture:** uptime is measured from heartbeat gaps and reported.
- **Rollback:** every milestone is a local commit, and the starter is tagged. Our stack comes down with `docker compose down`. Our volumes are deleted only after confirmation. labs-setup is never modified.

## Acceptance criteria
- Starter tagged and audited.
- Instruction files load as intended.
- Lint and unit tests green.
- At least a 10-minute real probe recorded.
- 3-node RF=3 cluster with roles verified, including the negative tests.
- Sharding and replication evidence captured.
- A real capture of ≤6 h with `reconcile` passing.
- Failure and load tests recorded with real numbers.
- Spark ETL plus at least 5 analyses, reproducible from commands.
- A trace of one real event.
- README and the evidence matrix complete, with unverified items marked.
- Git state reported, with no push and no destructive actions.
