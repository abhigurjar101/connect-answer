# 21 — Python runtime rules

**Status: Decided** (2026-11-17).  
Stack: [02 §2](./02-tech-stack-python-postgres-react.md), [02 §8](./02-tech-stack-python-postgres-react.md). Hosts: [08 §1](./08-hosts-modules-and-runtime.md). Data access: [17](./17-tenant-fleet-data-access.md). Release gates: [22 §8](./22-release-and-change-management.md).

Python gives this platform OCR, document intelligence, and analytics for free. It charges for that with two failure modes that .NET did not have: **one blocking call stalls every concurrent request in the process**, and **CPU-bound work does not parallelize inside a process**. This document is the set of rules that keeps both out of production. Nothing is built yet.

---

## 1. The two rules everything else follows from

> **R1 — Nothing blocks the event loop.** On an async host, every call either awaits or completes in microseconds.
>
> **R2 — CPU-bound work does not run in an async host.** It runs in a process pool or on a non-async worker host.

A violation of R1 does not look like a bug in the offending request. It looks like every other request on that pod getting slower, which is the hardest class of problem to diagnose after the fact. That is why the enforcement in §3 is a build gate and not a code-review convention.

---

## 2. Async correctness rules

| # | Rule | Why |
|---|---|---|
| 1 | A function that performs I/O is `async def` and is awaited | Half-async call chains are where blocking calls hide |
| 2 | **Never** `asyncio.run()` or `loop.run_until_complete()` inside request or handler code | Creates a second loop; engines are loop-bound ([17 §1](./17-tenant-fleet-data-access.md)) |
| 3 | Fire-and-forget is forbidden. Every `asyncio.create_task` result is held in a set with a done-callback, or run under a `TaskGroup` / `anyio` task group | An un-referenced task can be garbage-collected mid-flight, and its exception is swallowed |
| 4 | Background work that must survive the request is an **outbox message or a job**, not a task on the request's loop | A pod restart loses a task; it does not lose an outbox row ([01 §9](./01-platform-architecture.md)) |
| 5 | Every `await` on an external resource carries a timeout (`asyncio.timeout(...)` or the client's own) | An await with no timeout is an unbounded resource leak |
| 6 | Cancellation is respected: `CancelledError` is never swallowed; `finally` blocks do cleanup only and do not await long operations | Client disconnects and shutdown both cancel ([22 §3](./22-release-and-change-management.md)) |
| 7 | Shared mutable state in a process is protected by `asyncio.Lock`, never `threading.Lock` | A `threading.Lock` held across an `await` deadlocks the loop |
| 8 | No module-level client, engine, or connection. Resources are created in the host's lifespan and stored on app state | Import-time I/O breaks forking, testing, and startup probes ([17 §1](./17-tenant-fleet-data-access.md)) |
| 9 | Unbounded concurrency is forbidden. Fan-out (`asyncio.gather` over a list) is bounded by a `Semaphore` sized for the dependency | Gathering over 500 tenants opens 500 connections |
| 10 | No `nest_asyncio`, ever | It papers over a loop-nesting bug and corrupts task state |
| 11 | Async generators used as HTTP response bodies close deterministically (`aclosing`) | A leaked generator holds a database transaction open, which stalls vacuum fleet-wide ([17 §7](./17-tenant-fleet-data-access.md)) |
| 12 | `asyncio` debug mode is **on in staging** with `slow_callback_duration = 0.1` | 100 ms of synchronous work in a callback is logged with a traceback — this is how R1 violations are found before customers find them |

---

## 3. The banned-in-async list

| Banned | Why | Use instead |
|---|---|---|
| `requests`, `urllib.request`, `urllib3` directly | Blocking sockets | `httpx.AsyncClient` through the shared safe transport ([19 §9.4](./19-data-protection-and-compliance.md)) |
| `httpx.Client` (sync) in async code | Blocking | `httpx.AsyncClient` |
| `time.sleep` | Blocks the loop | `await asyncio.sleep` |
| `psycopg2`, `pymysql`, `pyodbc`, `sqlite3`, SQLAlchemy sync `Session`/`Engine` | Blocking drivers | `asyncpg` via `AsyncEngine` / `AsyncSession` ([17 §3](./17-tenant-fleet-data-access.md)) |
| `redis` (sync), `pika`, `boto3` | Blocking | `redis.asyncio`, `aio-pika`, `aioboto3` |
| `open()` / `read()` / `write()` for anything beyond small config at startup | Blocking file I/O | `anyio.open_file`, or stream to/from object storage |
| `subprocess.run` / `check_output` | Blocking | `asyncio.create_subprocess_exec` with a timeout, or a job |
| `smtplib` | Blocking | `aiosmtplib` |
| `os.system`, `shutil.copyfileobj` on large files | Blocking | Async equivalents or offload |
| `pandas` / `polars` dataframe operations | CPU-bound (R2) | Process pool or `scheduler` (§4) |
| `fitz` (PyMuPDF), `PIL`, `rapidocr`, `onnxruntime` | CPU-bound | `intelligence` host (§7) |
| `openpyxl`, `xlsxwriter`, `reportlab`, `weasyprint` | CPU-bound | Export job (§4, §5) |
| `argon2` / `bcrypt` verification on the request loop | CPU-bound by design (~50–100 ms) | `anyio.to_thread.run_sync` — these libraries release the GIL in C, so a thread is correct here |
| `json.dumps` on multi-MB payloads | CPU-bound | Stream, or offload |
| `hashlib` over large files | CPU-bound | Chunked, in a thread, or in the worker |
| `socket`, `ssl` raw blocking calls | Blocking | Async transports |

### Enforcement

| Layer | Mechanism |
|---|---|
| **Ruff** | Enable `ASYNC` (flake8-async) rules repo-wide: `ASYNC100` (cancel scope without checkpoint), `ASYNC101` (blocking call in async), `ASYNC210`/`ASYNC211`/`ASYNC212` (blocking HTTP in async), `ASYNC220`–`ASYNC222` (blocking process calls), `ASYNC230`/`ASYNC240` (blocking open/`os.path`), `ASYNC251` (`time.sleep` in async). **No per-file ignores without a comment naming the reviewer** |
| **Ruff banned-api** | `flake8-tidy-imports.banned-api` entries for `requests`, `urllib3`, `psycopg2`, `boto3`, `pika`, `smtplib`, `nest_asyncio`, with messages pointing at this section |
| **import-linter** | Forbidden contracts: `hosts.api` and `modules.*.service` must not import `pandas`, `polars`, `fitz`, `PIL`, `rapidocr`, `onnxruntime`, `openpyxl`, `xlsxwriter`, `reportlab`. Those belong to `workers.intelligence` and the export job packages ([03 §3](./03-repository-structure.md)) |
| **Dependency boundary** | The heavy libraries are **not** declared as dependencies of the `api` host's uv workspace package. The cleanest enforcement is that the import would fail — and the `api` image is smaller for it |
| **Runtime** | `asyncio` debug mode + `slow_callback_duration` in staging (§2 rule 12); a `SlowCallbackAlert` log triggers alert triage |
| **Test** | A pytest asserts the banned list is present in `pyproject.toml` so the gate cannot be quietly deleted |

---

## 4. Mandatory offload of CPU-bound work

### Thresholds

| Measured CPU time of one operation | Where it runs |
|---|---|
| < 10 ms | Inline on the loop |
| 10–50 ms | Inline, but it must be measured and justified in review |
| **50 ms – 2 s** | `anyio.to_thread.run_sync` **only if** the library releases the GIL (`hashlib`, `argon2`, `cryptography`, compiled compression, `onnxruntime` inference); otherwise a process pool |
| **> 2 s, or any user-visible artifact** | A **job** ([01 §9](./01-platform-architecture.md)), returning `202` with a job id and a poll/notification path |
| Any OCR / ML inference | The `intelligence` host (§7), never in `api` |

### Workload placement

| Workload | Host | Mechanism | Returns |
|---|---|---|---|
| Report materialization (pandas/polars) | `scheduler` | Job → process pool for the dataframe stage | Object-storage key + notification |
| CSV export | `api` for small (≤ 10 k rows, streamed — §5); `scheduler` otherwise | Streaming or job | Stream or key |
| XLSX / PDF generation | `scheduler` | Job → process pool | Key |
| OCR, classification, barcode, extraction | `intelligence` | HTTP call from `continuous_worker` over mTLS ([19 §11](./19-data-protection-and-compliance.md)) | Metadata only |
| Embeddings | `intelligence` | Same | Vectors/metadata |
| Image thumbnailing | `continuous_worker` | Process pool | Key |
| Bulk import parsing | `continuous_worker` | Job, chunked | Progress rows |
| Password hashing / verification | `api` | `to_thread` (releases the GIL) | Inline |
| Archive (zip) of an export bundle | `scheduler` | Streamed to object storage | Key |

### Process pool rules

| Rule | Value |
|---|---|
| Creation | One `ProcessPoolExecutor` per host, created in the lifespan, `max_workers = max(1, cpu_limit - 1)` |
| Start method | `spawn` — `fork` plus a running event loop plus open sockets is undefined behaviour |
| What crosses the boundary | **Plain data only**: primitives, dataclasses, bytes, file paths, object-storage keys. **Never** a `Session`, `AsyncEngine`, connection, `TenantContext` object, or an open file handle ([17 §1](./17-tenant-fleet-data-access.md)) |
| Tenant context | Passed as a `tenant_key` string and re-established inside the worker if it needs one; a child process never inherits a database handle |
| Payload size | Pickling is a copy. Inputs/outputs over **1 MiB** go through object storage by key, not through the pool |
| Timeout | Every submission has a timeout; on expiry the future is cancelled and the worker process is recycled |
| Crash handling | `BrokenProcessPool` is caught, the pool is rebuilt, and the operation fails the job cleanly rather than taking the host down |
| Queue bound | Submissions are gated by a `Semaphore` equal to `max_workers × 2`; past that, callers get a `429`/retry rather than an unbounded queue |
| Memory | A child process that exceeds its memory budget is killed by the pool's `max_tasks_per_child` recycling (set to **50**) — the practical defence against library leaks |

---

## 5. Streaming exports with bounded memory

**Decided: no request or job may materialize an unbounded result set in memory.** The failure is not gradual — it is a pod OOM-killed mid-export, which takes every other in-flight request on that pod with it.

### Database side

```python
async with session.begin():
    result = await session.stream(
        select(DocumentItem)
        .where(DocumentItem.created_at >= start)
        .order_by(DocumentItem.id)
        .execution_options(yield_per=1_000)
    )
    async for row in result:
        ...
```

| Rule | Detail |
|---|---|
| Server-side cursor | `session.stream(...)` with `yield_per`, which sets `stream_results=True` on asyncpg |
| Transaction scope | The whole stream runs **inside one transaction**. A cursor cannot outlive it under PgBouncer transaction pooling ([17 §4.2](./17-tenant-fleet-data-access.md)) |
| Timeout conflict | A long stream collides with `statement_timeout = 15s` ([17 §3.2](./17-tenant-fleet-data-access.md)). Export jobs run on the **worker** role (120 s) and raise their own ceiling with `SET LOCAL statement_timeout = '600s'` inside the transaction |
| Alternative for very long exports | **Keyset pagination** in separate short transactions (`WHERE (created_at, id) > (:last_ts, :last_id) ORDER BY created_at, id LIMIT 5000`). Decided default for anything expected to exceed 10 minutes, because it does not hold a transaction open and therefore does not pin the vacuum horizon ([17 §7.3](./17-tenant-fleet-data-access.md)) |
| Banned | `.all()`, `.scalars().all()`, `fetchall()` on any query without a bounded `LIMIT`. An architecture test flags `.all()` on a query with no limit clause in module code |
| `OFFSET` pagination | Banned beyond page 100 — it rescans. Grids use keyset ([12](./12-ui-apps-packages-and-patterns.md)) |

### Response side

| Format | Approach | Memory ceiling |
|---|---|---|
| CSV | `StreamingResponse` over an async generator; `csv.writer` into a reused `io.StringIO`, truncated and flushed every **1 000** rows | ~2 MB |
| NDJSON | Same, one line per row | ~2 MB |
| XLSX | `xlsxwriter` with `{'constant_memory': True}`, written to a temp file, then streamed to object storage. Constant-memory mode requires writing rows **in order** and forbids re-visiting a cell | ~50 MB |
| PDF | Rendered page-by-page to a temp file and uploaded; never assembled in memory | ~100 MB |
| ZIP | `zipstream`-style incremental writing directly to the upload stream | ~10 MB |

| Rule | Detail |
|---|---|
| Per-worker budget | A single export must stay under **256 MiB** RSS growth. A job that cannot is split |
| Large results are jobs | Over **50 000 rows** or an estimated **50 MB**, the API returns `202` with a job id; the artifact lands in object storage with a signed URL ([13](./13-ui-contracts-auth-and-data.md)) |
| Backpressure | A client that stops reading must stop the producer: the generator checks for cancellation each chunk and closes the cursor |
| Compression | `gzip` on the stream, not on a buffered body |
| Row caps | Every export endpoint has a hard row cap enforced server-side, and the cap is visible in the response headers |

---

## 6. Process and worker sizing

### Why the usual formula does not apply

`workers = 2 × cores + 1` is advice for **synchronous** WSGI workers, where each worker handles one request at a time. With async workers each process handles hundreds of concurrent requests, so more processes buy little throughput — and on this platform each process carries its **own tenant engine cache**, so doubling processes doubles the connection budget ([17 §2.1](./17-tenant-fleet-data-access.md)).

> **Decided: process count on database-touching hosts is chosen by the connection budget, not by core count.**

### Sizing table

| Host | Server / runner | Processes per pod | CPU req/limit | Memory req/limit | Key flags |
|---|---|---|---|---|---|
| `api` | Gunicorn + `uvicorn_worker.UvicornWorker` (the `uvicorn-worker` package; `uvicorn.workers` is deprecated) | **2** | 1 / 2 | 768 Mi / 1.5 Gi | `--workers 2 --worker-class uvicorn_worker.UvicornWorker --graceful-timeout 30 --timeout 60 --worker-tmp-dir /dev/shm`, `--limit-concurrency 256` per process, `--timeout-keep-alive 5` |
| `bff` | Gunicorn + `uvicorn_worker.UvicornWorker` | 2 | 0.5 / 1 | 512 Mi / 1 Gi | Same; session work is light |
| `continuous_worker` | Single asyncio process (Taskiq) | **1** | 1 / 2 | 768 Mi / 1.5 Gi | Bounded prefetch (**32**), per-tenant concurrency cap, process pool for thumbnails |
| `scheduler` | Single asyncio process, leader-elected | **1** | 1 / 2 | 1 Gi / 2 Gi | Session-mode DB connection ([17 §2.5](./17-tenant-fleet-data-access.md)); process pool `max_workers = 1` |
| `workflow_worker` | Single asyncio process | **1** | 0.5 / 1 | 512 Mi / 1 Gi | Lease-bounded concurrency |
| `intelligence` | Uvicorn, 1 async process + process pool | **1** (+ pool) | 2 / 4 | 2 Gi / 4 Gi | §7 |
| Fleet migration runner | Single asyncio process, `Semaphore(8)` | 1 | 1 / 2 | 512 Mi / 1 Gi | Direct DSN, `NullPool` ([17 §2.5](./17-tenant-fleet-data-access.md)) |
| Portals (`nginx`) | n/a | n/a | 0.1 / 0.5 | 64 Mi / 128 Mi | Static |

### Rules

| Rule | Detail |
|---|---|
| **Scale out, not up** | Need more `api` capacity → more **replicas**, not more workers per pod. Replicas also spread across clusters and give real failure isolation |
| `--preload` **off** | Preloading creates sockets before the fork ([17 §1](./17-tenant-fleet-data-access.md)) |
| `--max-requests` | **Not set** on `api`. Recycling a worker discards its warm engine cache and forces cold starts for every resident tenant. Memory leaks are caught by an RSS alert and a deliberate restart, not by silent churn |
| `--worker-tmp-dir /dev/shm` | Gunicorn's heartbeat file on a slow disk causes spurious worker kills |
| `--graceful-timeout` | **30 s**, and `terminationGracePeriodSeconds: 60` so Kubernetes always gives more than the app asks for ([22 §3](./22-release-and-change-management.md)) |
| Thread pool | `anyio` default thread limiter raised to **40** per process for the `to_thread` offloads in §4; not higher — threads fighting for the GIL make things worse |
| Env | `PYTHONUNBUFFERED=1`, `PYTHONDONTWRITEBYTECODE=1`, `PYTHONHASHSEED` left random, `MALLOC_ARENA_MAX=2` (meaningfully reduces glibc RSS in multi-threaded Python) |
| HPA | Scale `api` on **concurrent requests** or p95 latency, not CPU — an async process at 40 % CPU can already be saturated on the database |
| Autoscaling limit | The HPA maximum is derived from the connection budget and is asserted by `tools/connection-budget` ([17 §2.1](./17-tenant-fleet-data-access.md)). A scale-out that exhausts the pooler is an outage dressed up as a scaling event |

---

## 7. The GIL and the intelligence worker

| Fact | Consequence |
|---|---|
| Pure-Python code holds the GIL | Pre- and post-processing around a model (image normalization in Python, box merging, text assembly) does **not** parallelize across threads |
| Native extensions release the GIL | `onnxruntime` inference, `numpy` array ops, `PyMuPDF` rasterization, `opencv` operate outside it, so threads **do** help for those phases |
| A typical OCR job is both | Measure the split before choosing a model. If > 30 % of wall-clock is pure Python, threads will disappoint |

### Decided shape

```text
intelligence pod
├── 1 Uvicorn async process          ← HTTP, queueing, storage I/O, metadata responses
└── ProcessPoolExecutor(max_workers = cpu_limit - 1, mp_context='spawn')
    └── each child: ORT session with intra_op_num_threads = 1
```

| Setting | Value | Why |
|---|---|---|
| `max_workers` | `cpu_limit - 1` | Leave a core for the async process and the runtime |
| `OMP_NUM_THREADS`, `MKL_NUM_THREADS`, `OPENBLAS_NUM_THREADS` | **1** | Unset, these default to the host's core count **per child**, so 4 children × 16 threads = 64 threads on 4 cores. Thread oversubscription is the single most common cause of an OCR worker being slower than a laptop |
| ORT `intra_op_num_threads` / `inter_op_num_threads` | 1 / 1 | Same reason; parallelism comes from processes |
| Invariant | `processes × threads_per_process ≤ cpu_limit` | Assert it at startup and log the resolved values |
| Model loading | Loaded **once per child** at pool start, not per request. Model load is seconds; recycle (`max_tasks_per_child`) is set high enough that reload cost is amortized, and low enough to bound leaks (**200**) |
| Queue depth | Bounded. Over the bound → `429` with `Retry-After`; the caller is a worker with an outbox row, so backpressure is free ([01 §9](./01-platform-architecture.md)) |
| Concurrency per request | **1**. A single OCR request does not fan out across the pool; fan-out is per page in the caller's job |
| Scaling | Horizontal pods, CPU-based HPA (**this** host genuinely is CPU-bound), with a separate node pool so OCR spikes never evict `api` pods |
| Memory | Each child holds a model: budget `(cpu_limit - 1) × model_rss + overhead`. For RapidOCR-class models budget ~400–700 MB per child |
| No database | The worker holds no engine and no tenant context beyond the storage key it was given ([17 §2.5](./17-tenant-fleet-data-access.md)) |
| Timeouts | Per-page and per-job timeouts; a hung child is killed and the pool rebuilt (§4) |

**Open:** free-threaded CPython (PEP 703; officially supported since 3.14 under PEP 779) as a way to use threads instead of processes. **Recommended default: not adopted.** The ecosystem this host depends on — `onnxruntime`, `PyMuPDF`, `opencv`, `numpy` — needs to be verified free-threaded-safe first, and the process-pool design works today. Reversal trigger: all of those publish free-threaded wheels and a measured benchmark shows a meaningful win over `spawn` + process pool.

---

## 8. Typing: mypy strictness and the ratchet

**Decided target: `strict` repo-wide.** Reached by a ratchet, not a big-bang edit, because a 40 000-line bulk annotation commit is unreviewable.

### Per-package schedule

| Package | Required level | When |
|---|---|---|
| `packages/domain` | **strict** | Day one. It is small and it is the vocabulary everything else uses |
| `modules/*/\*_contract` | **strict** | Day one. These are public contracts ([01 §4](./01-platform-architecture.md)) |
| `packages/repositories` | **strict** | Day one |
| `packages/security` | **strict** | Wave B ([06 §4](./06-improvements-and-launch-readiness.md)) |
| `packages/data` | `disallow_untyped_defs` + `warn_return_any` | Wave A; **strict** by Wave C |
| `packages/infrastructure` | `disallow_untyped_defs` | Wave C; strict by launch |
| `modules/*/\*_service` | `disallow_untyped_defs` | As each module lands; strict by launch |
| `hosts/*` | `disallow_untyped_defs` | As each host lands |
| `workers/intelligence` | `disallow_untyped_defs`, `ignore_missing_imports` for model libraries | Pragmatic — ML libraries ship poor stubs |
| `tests/*` | `check_untyped_defs` | Tests are checked, not strict |

### Settings and the ratchet

```toml
[tool.mypy]
python_version = "3.14"
strict = true
warn_unreachable = true
warn_unused_ignores = true          # a stale ignore is a lie about the code
no_implicit_reexport = true
disallow_any_generics = true
plugins = ["pydantic.mypy"]

[[tool.mypy.overrides]]             # the ratchet: relaxations are explicit and listed
module = ["nextgen.infrastructure.*"]
disallow_untyped_defs = true
strict = false
```

| Rule | Detail |
|---|---|
| Relaxations are **per package**, in `pyproject.toml`, visible in one place | A reader can see exactly how much debt remains |
| The override list may only **shrink** | A CI check compares the override list to the previous commit's and fails on a new or widened entry without an approved label |
| New packages start strict | Debt is never created, only repaid |
| `# type: ignore` requires an error code and a comment | `# type: ignore[attr-defined]  # upstream stub gap, see <link>` |
| Untyped third-party libraries | `ignore_missing_imports` **per module**, never globally |
| SQLAlchemy | 2.0 typed `Mapped[...]` annotations are mandatory on every mapping — the ORM is where untyped code hurts most |
| Pydantic | `pydantic.mypy` plugin on, with `init_typed = true` |
| Gate | `uv run mypy` is part of `tools/verify-backend`; a regression fails the build ([15 §9](./15-deploy-infra-and-local-dev.md)) |

---

## 9. Reviewer checklist for any new async module

A reviewer can apply this in a few minutes; it catches almost everything in this document.

1. Does every I/O function `async def` and get awaited — no sync wrapper hiding a blocking call?
2. Is anything from the §3 banned list imported in this package?
3. Does every outbound `await` have a timeout?
4. Is any `asyncio.create_task` result unheld, or is background work that should be an outbox row ([01 §9](./01-platform-architecture.md))?
5. Is any `gather`/fan-out unbounded by a `Semaphore`?
6. Does any query call `.all()` / `fetchall()` without a `LIMIT` or keyset bound (§5)?
7. Does any response build a full list in memory where it could stream (§5)?
8. Does any operation plausibly burn > 50 ms of CPU inline (§4)? Serialization, hashing, image work, dataframes?
9. Does anything pass a `Session`, engine, or connection across a process-pool or thread boundary (§4)?
10. Is any client, engine, or pool created at module import rather than in the lifespan (§2 rule 8)?
11. Is a `threading.Lock` or other sync primitive held across an `await` (§2 rule 7)?
12. Does the code read tenant or user from the HTTP context instead of `TenantContext` / `CurrentUser` ([01 §5](./01-platform-architecture.md))?
13. Are new public functions typed to the package's required mypy level (§8)?
14. Does any log, span, metric label, cache key, or message payload carry a value the classification rules forbid ([19 §1](./19-data-protection-and-compliance.md), [17 §8.2](./17-tenant-fleet-data-access.md))?
15. Do new tenant-scoped queries have a cross-tenant isolation test ([01 §5](./01-platform-architecture.md))?

---

## 10. Open items

| Item | Recommended default until decided |
|---|---|
| Free-threaded CPython | Not adopted (§7) |
| Taskiq vs a hand-rolled asyncio consumer for `continuous_worker` | Taskiq ([02 §2.4](./02-tech-stack-python-postgres-react.md)); the rules here are runner-neutral |
| `uvloop` | **Enabled** on Linux hosts (it is the Uvicorn default); keep the standard loop available behind a flag for debugging |
| Whether `api` ever generates a PDF inline | No. All document generation is a job (§4) |
| Per-host CPU/memory numbers in §6 | Starting points. Re-derive from load tests before launch ([06 §3](./06-improvements-and-launch-readiness.md)) |

---

## Neighbor

- Stack choices: [02](./02-tech-stack-python-postgres-react.md)
- Hosts and runtime paths: [08](./08-hosts-modules-and-runtime.md)
- Engines, pools, timeouts: [17](./17-tenant-fleet-data-access.md)
- Sizing against SLOs and probes: [20](./20-reliability-dr-and-slos.md)
- Release gates and supply chain: [22](./22-release-and-change-management.md)
