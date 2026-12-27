# tiny-router — Zero-Dependency HTTP Router
[![CI](https://github.com/hussain-alsaibai/tiny-router/actions/workflows/ci.yml/badge.svg)](https://github.com/hussain-alsaibai/tiny-router/actions/workflows/ci.yml)

> **Like FastAPI/Flask, but in one file. Zero dependencies.**

[![Python 3.8+](https://img.shields.io/badge/python-3.8+-blue.svg)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Zero Dependencies](https://img.shields.io/badge/dependencies-zero-brightgreen.svg)](tiny_router.py)
[![Part of the tiny-* ecosystem](https://img.shields.io/badge/tiny--*-ecosystem-purple.svg)](#ecosystem)
[![Build](https://img.shields.io/badge/build-passing-brightgreen.svg)](.github/workflows/ci.yml)
[![CI](https://github.com/hussain-alsaibai/tiny-router/actions/workflows/ci.yml/badge.svg)](https://github.com/hussain-alsaibai/tiny-router/actions/workflows/ci.yml)
[![Benchmark](https://img.shields.io/badge/benchmark-76K%20req%2Fs-blueviolet)](benchmark.py)
[![Version](https://img.shields.io/badge/version-0.9.7-blue.svg)](tiny_router.py)

`tiny-router` is a single-file HTTP router with path parameters, middleware chains, CORS, streaming, static file serving, sub-routers, rate limiting, JSON helpers, and a built-in stdlib server. Pure Python standard library — no Flask, no FastAPI, no Starlette, no uvicorn.

## ✨ Features

- **🚏 HTTP routing** — `GET`/`POST`/`PUT`/`PATCH`/`DELETE`/`HEAD`/`OPTIONS`
- **🎯 Path parameters** — `/users/{id}` with auto-bound args
- **🧱 Middleware chains** — composable, order-aware
- **🌐 CORS middleware** — built-in `cors()` factory for preflight + headers
- **📦 StreamingResponse** — yield chunks with chunked transfer encoding
- **📁 Static file serving** — `app.static("/static", "./public")`
- **🔌 Sub-router mounting** — `app.mount("/api", api_router)`
- **🛡️ Error handlers** — `@app.on_error(ValueError)` for specific exceptions
- **🚦 Rate limiter** — token-bucket `rate_limiter()` middleware
- **🔍 Query param parsing** — type coercion with `req.query_param("page", cast=int)`
- **🏷️ Route grouping** — tags for API organization
- **📦 JSON helpers** — `req.json` parses; dicts auto-serialize
- **🔌 WSGI compliant** — drop it into any WSGI host
- **🚀 Stdlib HTTP server** — `serve()` for instant local dev
- **⚡ Async handlers** *(v0.3.0)* — write `async def` handlers; the router awaits them
- **🧬 `Depends()` injection** *(v0.3.0)* — FastAPI-style dependency injection with per-request caching
- **🚨 `HTTPError` exception** *(v0.3.0)* — raise typed errors from handlers/deps
- **🔌 WebSocket handlers** — `@app.ws("/ws")` for real-time bidirectional communication
- **🔐 JWT auth** *(v0.4.0)* — stdlib HS256 verifier + `jwt_auth()` middleware (no PyJWT)
- **🆔 Request-ID middleware** *(v0.4.0)* — `request_id()` for distributed trace correlation
- **📜 OpenAPI 3.1 export** *(v0.4.0)* — `openapi_spec(router)` turns routes into a spec dict
- **📡 Built-in /openapi.json endpoint** *(v0.5.0)* — one-call `openapi_endpoint(router)` serves the spec as JSON
- **🔁 JWT refresh pair + exchange** *(v0.5.0)* — stdlib-only HS256 with `typ=refresh` enforcement
- **📡 Server-Sent Events sidecar** *(v0.7.0)* — `tiny_router_sse.py` adds `SSEEvent`, `sse_response`, and a streaming-aware OpenAPI overlay
- **🪶 Tiny** — ~36 KB single file, zero deps

## 🚀 Quick Start

```python
from tiny_router import Router, Response, serve

app = Router()

@app.get("/")
def home(req):
    return {"hello": "world"}

@app.get("/users/{id}")
def user(req, id):
    return {"id": int(id), "name": f"User {id}"}

@app.post("/items")
def create(req):
    data = req.json
    return {"created": True, **data}, 201

if __name__ == "__main__":
    serve(app, host="127.0.0.1", port=8000)
```

## 🔌 WebSocket Handlers

```python
from tiny_router import Router, WebSocket, serve
import asyncio

app = Router()

@app.ws("/ws")
async def echo(ws: WebSocket):
    await ws.accept()
    async for msg in ws:
        await ws.send(f"echo: {msg}")

if __name__ == "__main__":
    serve(app, host="127.0.0.1", port=8000)
```

> **Note:** The built-in `serve()` uses stdlib `http.server` which does not support WebSocket upgrades. For production WebSocket use, deploy behind a WSGI server (gunicorn with uvicorn workers, or nginx reverse proxy). The `WebSocket` class and `@app.ws()` decorator are API-compatible with ASGI deployment.

## 📦 Installation

```bash
# From GitHub (recommended -- not yet on PyPI)
pip install https://github.com/hussain-alsaibai/tiny-router/releases/download/v0.9.7/tiny_router-0.9.7-py3-none-any.whl
# or, from source (needs git + a build step):
# pip install git+https://github.com/hussain-alsaibai/tiny-router.git
```

Or just copy `tiny_router.py` into your project — it's a single file with zero
dependencies.

<!-- NOTE: the name `tiny-router` on PyPI belongs to a different project
(nekonoshiri/tiny-router). This project is not published to PyPI under that
name, and installing `pip install tiny-router` would fetch that package
instead. The GitHub URL above is the correct install for this project. -->

## ⚡ Async Handlers (v0.3.0)

Use `async def` for handlers that do I/O — the router detects coroutine functions and awaits them automatically.

```python
import asyncio
from tiny_router import Router

app = Router()

@app.get("/slow")
async def slow(req):
    await asyncio.sleep(0.01)  # e.g. async DB call, async HTTP fetch
    return {"ok": True}
```

Async and sync handlers can coexist in the same app. Async middleware is also supported (just `async def` the middleware and `await nxt(req)`).

## 🧬 Dependency Injection (v0.3.0)

FastAPI-style `Depends()` for clean, testable handler signatures. Dependencies can themselves depend on other dependencies.

```python
from tiny_router import Router, Request, Depends, HTTPError

app = Router()

def get_db(req: Request) -> dict:
    # Resolve from req.state (set by upstream middleware) or your DI container
    return req.state.setdefault("db", {"connected": True})

def require_user(req: Request) -> dict:
    token = req.headers.get("authorization", "")
    if not token:
        raise HTTPError(401, "missing token")
    return {"user": token[7:], "scopes": ["read", "write"]}

@app.get("/me")
def me(req, user=Depends(require_user)):
    return user

@app.get("/items")
def list_items(req, db=Depends(get_db), user=Depends(require_user)):
    return {"items": [], "by": user["user"], "db": db}
```

Per-request caching: within a single request, a dependency is resolved at most once even if multiple handlers reference it. Cross-request caching is opt-in via `Depends(fn, use_cache=False)` per call site.

## 🚨 HTTPError (v0.3.0)

Raise typed errors from handlers, dependencies, or middleware:

```python
from tiny_router import HTTPError

@app.get("/items/{id}")
def get_item(req, id):
    if id == "0":
        raise HTTPError(404, "item not found")
    if id == "blocked":
        raise HTTPError(403, "forbidden", headers={"Retry-After": "3600"})
    return {"id": id}
```

## 🧱 Middleware

```python
@app.use
def auth(req, nxt):
    if not req.headers.get("authorization"):
        return Response({"error": "missing token"}, status=401)
    return nxt(req)
```

Middleware are composable. The first registered is outermost:

```python
app.use(mw_a)  # outermost
app.use(mw_b)  # inner
```

### CORS Middleware

```python
from tiny_router import Router, cors

app = Router()
app.use(cors(allow_origins=["*"]))  # allow all origins

# Or restrict:
app.use(cors(
    allow_origins=["https://example.com"],
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
    allow_credentials=True,
    max_age=3600,
))
```

The built-in `cors()` factory handles preflight `OPTIONS` requests automatically.

`allow_credentials=True` must be paired with an explicit `allow_origins` list —
a `"*"` origin cannot carry credentials (Fetch spec §3.2.5), and reflecting the
caller's origin would grant credentialed access to every site. The combination
raises `ValueError` at construction time rather than shipping a wildcard grant.

### Rate Limiter Middleware

```python
from tiny_router import Router, rate_limiter

app = Router()
app.use(rate_limiter(max_requests=60, window_seconds=60))
```

A simple token-bucket implementation. Set a custom key function for per-user limits:

```python
def client_ip(req):
    return req.headers.get("x-forwarded-for", req.headers.get("host", "unknown"))

app.use(rate_limiter(max_requests=100, window_seconds=60, key_func=client_ip))
```

## 📦 StreamingResponse

```python
from tiny_router import Router, StreamingResponse

app = Router()

@app.get("/stream")
def stream_numbers(req):
    def generate():
        for i in range(10):
            yield f"chunk {i}\n"
    return StreamingResponse(generate(), headers={"content-type": "text/plain"})

@app.get("/events")
def stream_events(req):
    def generate():
        import time
        for i in range(5):
            yield f"data: event {i}\n\n"
            time.sleep(0.5)
    return StreamingResponse(generate(), headers={"content-type": "text/event-stream"})
```

> **Note:** StreamingResponse provides chunked transfer encoding when used with a WSGI server that supports generator return values (like gunicorn). The built-in `serve()` collects the stream into a single body for compatibility.

## 📁 Static File Serving

```python
from tiny_router import Router, serve

app = Router()
app.static("/static", "./public")
app.static("/media", "./media")

@app.get("/")
def home(req):
    return {"message": "visit /static/style.css for the stylesheet"}

if __name__ == "__main__":
    serve(app)
```

Supports automatic content-type detection for common file types (HTML, CSS, JS, images, fonts, etc.) and path traversal protection.

## 🔌 Sub-Routers / Mounting

```python
from tiny_router import Router, serve

app = Router()
api = Router(prefix="/api")
v2 = Router(prefix="/v2")

# Mount sub-routers
app.mount("/api", api)

# Sub-router with version prefix
v1 = Router(prefix="/api/v1")
app.mount("/api/v1", v1)

@api.get("/users")
def list_users(req):
    return {"users": ["alice", "bob"]}

@api.get("/items")
def list_items(req):
    return {"items": ["widget", "gadget"]}

@v1.get("/users")
def v1_users(req):
    return {"users": [], "version": "v1"}

@v2.get("/users")
def v2_users(req):
    return {"users": [], "version": "v2"}

# Also works with tags/groups:
admin = Router()
admin_tags = ["admin"]

@admin.get("/stats")
def stats(req):
    return {"visits": 1337}

app.mount("/admin", admin)
```

## 🛡️ Error Handling

### Exception Error Handlers

Catch specific exception types with `@app.on_error()`:

```python
from tiny_router import Router, Response

app = Router()

@app.on_error(ValueError)
def handle_bad_input(req, exc):
    return {"error": "invalid input", "detail": str(exc)}, 400

@app.on_error(PermissionError)
def handle_forbidden(req, exc):
    return {"error": "forbidden"}, 403

@app.on_error(Exception)
def handle_generic(req, exc):
    return {"error": "internal error"}, 500

@app.get("/divide/{a}/{b}")
def divide(req, a, b):
    result = int(a) / int(b)
    return {"result": result}
```

### Status Code Error Handlers

```python
@app.on_status(404)
def not_found(req, exc):
    return Response({"error": "missing", "path": req.path}, status=404)

@app.not_found
def custom_404(req):
    return Response({"custom": "this page does not exist"}, status=404)
```

## 🔍 Query Parameter Parsing

```python
from tiny_router import Router

app = Router()

@app.get("/search")
def search(req):
    page = req.query_param("page", default=1, cast=int)
    limit = req.query_param("limit", default=10, cast=int)
    q = req.query_param("q", default="")
    active = req.query_param("active", default=False, cast=bool)
    # Get all values for multi-value params
    tags = req.query_params("tag")
    return {
        "query": q,
        "page": page,
        "limit": limit,
        "active": active,
        "tags": tags,
    }
```

## 🏷️ Route Groups / Tags

```python
from tiny_router import Router

app = Router()

@app.get("/health", tags=["monitoring"])
def health(req):
    return {"status": "ok"}

@app.get("/metrics", tags=["monitoring"])
def metrics(req):
    return {"requests": 42}

@app.get("/users", tags=["users"])
def list_users(req):
    return {"users": []}

# List routes by tag
monitoring_routes = app.get_routes(tag="monitoring")
print(monitoring_routes)
# [
#   {"method": "GET", "pattern": "^/health$", "handler": "health", "tags": ["monitoring"]},
#   {"method": "GET", "pattern": "^/metrics$", "handler": "metrics", "tags": ["monitoring"]},
# ]
```

## 🔌 WSGI

`tiny-router` exposes a full WSGI interface, so you can run it under `gunicorn`, `waitress`, or any WSGI server:

```bash
gunicorn -w 4 'example:app'
```

## 📊 Benchmark

```bash
python benchmark.py
```

Typical results on modern hardware:
- **76,000+ req/s** for simple GET routes
- Minimal memory overhead (~2 MB process)
- Sub-50 ms startup time

## Agent Workflow Fit

`tiny-router` is useful when an autonomous agent needs a tiny local control plane without pulling in an ASGI stack:

- **Webhook receivers** — accept GitHub, Stripe, Telegram, or internal callback events in a single-file service
- **Tool adapters** — expose a small REST surface around scripts, queues, caches, or model workers
- **Bounty repro harnesses** — stand up a minimal HTTP app that demonstrates an issue without framework noise
- **Cron dashboards** — serve status endpoints for scheduled jobs, health checks, and local automation

## 🛠️ API Reference

### `Router`

| Method | Purpose |
|---|---|
| `app.get(path, tags=[])` / `post` / `put` / `patch` / `delete` / `head` / `options` | Register a route |
| `app.route(method, path, tags=[])` | Register for any method |
| `app.use(middleware)` | Add a middleware |
| `app.on_error(exception_type)` | Register error handler for exception type |
| `app.on_status(status)` | Register error handler for status code |
| `app.not_found(fn)` | Custom 404 handler |
| `app.static(prefix, directory)` | Serve static files |
| `app.mount(prefix, sub_router)` | Mount a sub-router |
| `app.get_routes(tag=None)` | List routes, optionally filtered by tag |
| `app.wsgi(environ, start_response)` | WSGI entry point |

### `Request`

| Attribute / Method | Type | Description |
|---|---|---|
| `method` | `str` | HTTP method |
| `path` | `str` | URL path |
| `query` | `dict[str, list[str]]` | Parsed query string |
| `headers` | `dict[str, str]` | Request headers |
| `body` | `bytes` | Raw body |
| `params` | `dict[str, str]` | Path parameters |
| `state` | `dict[str, Any]` | Per-request scratch space |
| `json` | `Any` | Parsed JSON body |
| `form` | `dict[str, str]` | Parsed form body |
| `query_param(name, default, cast)` | `Any` | Single query param with type coercion |
| `query_params(name, cast)` | `list[Any]` | All values for a query param |

### `Response(body, status=200, headers=None)`

Wraps the return value. Strings, bytes, dicts, lists, and primitives are auto-serialized to JSON when needed.

### `StreamingResponse(generator, status=200, headers=None)`

Yields chunks from a generator. Strings, bytes, and dicts are auto-serialized.

### Middleware Factories

| Factory | Purpose |
|---|---|
| `cors(allow_origins, ...)` | CORS headers and preflight |
| `rate_limiter(max_requests, window_seconds, key_func)` | Token-bucket rate limiter |
| `jwt_auth(secret, *, audience=None, issuer=None, leeway=0, ...)` | HS256 bearer-token middleware |
| `request_id(*, header='x-request-id', generator=None, ...)` | Per-request correlation ID |
| `openapi_endpoint(router, *, path='/openapi.json', methods=('GET',))` | Register `/openapi.json` route |
| `jwt_refresh_pair(access, refresh, *, secret, access_ttl_seconds=900, refresh_ttl_seconds=2_592_000)` | Mint paired access + refresh JWTs |
| `jwt_refresh_exchange(refresh_token, *, secret, audience=None, issuer=None, leeway=0)` | Verify refresh, mint fresh access |

## 📊 Comparison

| Feature | **tiny-router** | Flask | FastAPI |
|---|---|---|---|
| Dependencies | **0** | ~10 | ~25 |
| File count | **1** | 1000s | 1000s |
| Async | ❌ | partial | ✅ |
| Type-driven schema | ❌ | ❌ | ✅ |
| Path params | ✅ | ✅ | ✅ |
| Middleware | ✅ | ✅ | ✅ |
| CORS built-in | ✅ | ❌ (extension) | ❌ (extension) |
| Streaming | ✅ | ✅ | ✅ |
| Static files | ✅ | ✅ | ❌ |
| Sub-routers | ✅ | ✅ (blueprints) | ✅ (routers) |
| Rate limiter built-in | ✅ | ❌ (extension) | ❌ (extension) |
| Built-in server | ✅ | ✅ | needs uvicorn |
| Startup time | <50 ms | ~150 ms | ~400 ms |

**Use `tiny-router` when** you want the smallest possible HTTP layer — embedded services, edge functions, single-file CLIs that need a REST surface, or anywhere installing Flask would dwarf the rest of your stack.

## 🧪 Testing

```bash
python test_tiny_router.py -v
python examples/test_agent_callback_receiver.py -v
```

## 🛠️ Recipes

- **`examples/agent_callback_receiver.py`** — a hardened async-agent
  webhook receiver. Shared-token auth, optional HMAC signature check,
  payload schema validation, TTL-based delivery dedupe, sliding-window
  rate limits per source, structured JSON logs with `x-request-id`
  correlation, and `/health`, `/ready`, and `/status` endpoints.


## SSE sidecar (v0.7.0)

Server-Sent Events support and a streaming-aware OpenAPI export live in the opt-in sidecar module `tiny_router_sse.py`. The core package stays at zero dependencies; importing the sidecar only pulls in `tiny_router` (already a dependency).

```python
from tiny_router import Router, openapi_spec
from tiny_router_sse import (
    SSEEvent, sse_response, install_streaming_decorator,
    openapi_spec_streaming_overlay,
)

app = Router()
install_streaming_decorator(app)  # adds streaming=True kwarg to @app.get etc.

@app.get("/events", streaming=True)
def events(req):
    def gen():
        for i in range(10):
            yield SSEEvent(data={"i": i}, event="tick", id=str(i))
    return sse_response(gen())

spec = openapi_spec(app, title="My API")
spec = openapi_spec_streaming_overlay(spec, app)
# spec["paths"]["/events"]["get"]["responses"]["200"]["content"]
# now contains a "text/event-stream" content type
```

The sidecar provides structured SSE events with full spec compliance (multiline data escaping, CRLF/CR/LF line splitting, JSON encoding of dicts/lists, comment/event/id/retry/data field ordering) and a decorator overlay that adds a `streaming: bool = False` keyword to `Router.get/post/put/patch/delete/head/options`. The OpenAPI overlay adds a `text/event-stream` content type to marked routes while preserving any existing JSON content types.

See `tiny_router_sse.py` for the full API and `test_v070_sse.py` for 29 tests covering it.
## Path and header redaction sidecars (v0.9.2+)

Path and header redaction live in opt-in sidecars, so the core router keeps its
zero-dependency budget. `tiny_router_redact_headers.py` scrubs credentials out
of `req.headers`; `tiny_router_redact_path.py` scrubs them out of `req.path`
(URL segments carry credentials more often than people expect — signed links,
reset tokens, presigned object-storage URLs).

```python
from tiny_router_redact_headers import (
    redact_headers_middleware, redactor_with_stats,
)
from tiny_router_redact_path import redact_path_middleware

middleware, stats = redactor_with_stats()
app.add(middleware)                              # built once, at startup
app.add(redact_path_middleware())                # before any access log
app.add(metrics_middleware(stats))
```

**Both raise if they cannot redact.** When `tiny_secret_mask` is not installed,
both constructors raise `RedactionUnavailable` rather than installing a
middleware that copies `Authorization` — or `/reset/<token>` — through
untouched. A redaction layer that fails quietly is worse than none: the
operator believes the request was scrubbed, the logs say `redactions: 0`, and
the credential is in the log.

> v0.9.2 fixed the path sidecar, which was still doing exactly that: with
> `tiny_secret_mask` absent it returned a working middleware that forwarded
> `req.path` verbatim. Its tests passed only because the developer machine had
> the dependency installed. The header sidecar had already been corrected in
> v0.7.4; the path sidecar was missed in the same pass.

If you genuinely want no redaction, say so at the call site:

```python
from tiny_router_redact_headers import redact_headers_middleware_passthrough
from tiny_router_redact_path import redact_path_middleware_passthrough

app.add(redact_headers_middleware_passthrough())   # explicit, greppable, reviewed
app.add(redact_path_middleware_passthrough())      # ditto
```

Each passthrough middleware still increments `paths_seen` / `headers_seen`, so
a `/metrics` panel shows the traffic even when redaction is off — an
intentional no-op is visible, an accidental one is not.

### Ordering

The middleware is order-sensitive in both directions:

- register it **after** any middleware that injects headers (a JWT middleware
  adding `X-User-Id`) so injected headers are redacted too;
- register it **before** any middleware that persists headers (logging, audit,
  trace export) so nothing is written before it is scrubbed.

## Ecosystem

Part of the **tiny-*** zero-dependency toolkit for Python agent infrastructure:

- [**tiny-router**](https://github.com/hussain-alsaibai/tiny-router) — HTTP router, 76K req/s
- [**tiny-log**](https://github.com/hussain-alsaibai/tiny-log) — structured logging
- [**tiny-validator**](https://github.com/hussain-alsaibai/tiny-validator) — input validation, 247K val/s
- [**tiny-config**](https://github.com/hussain-alsaibai/tiny-config) — layered config loader
- [**tiny-cli**](https://github.com/hussain-alsaibai/tiny-cli) — CLI builder with colors
- [**fast-cache**](https://github.com/hussain-alsaibai/fast-cache) — LRU + TTL + SWR cache
- [**tiny-rate**](https://github.com/hussain-alsaibai/tiny-rate) — rate limiter (token / fixed / sliding)
- [**tiny-retry**](https://github.com/hussain-alsaibai/tiny-retry) — retry + backoff + circuit breaker
- [**tiny-pool**](https://github.com/hussain-alsaibai/tiny-pool) — ThreadPool + AsyncPool
- [**tiny-agent**](https://github.com/hussain-alsaibai/tiny-agent) — zero-dep agent framework
- [**tiny-mcp**](https://github.com/hussain-alsaibai/tiny-mcp)
- [**tiny-mcp-skel**](https://github.com/hussain-alsaibai/tiny-mcp-skel) - stdlib-only MCP server skeleton (combines tiny-router blueprints + tiny-validator McpServer schema, ships today) — Model Context Protocol
- [**tiny-embed**](https://github.com/hussain-alsaibai/tiny-embed) — embeddings + vector search
- [**tiny-compose**](https://github.com/hussain-alsaibai/tiny-compose) — Stack any decorators in any order, declaratively
- [**tiny-trace**](https://github.com/hussain-alsaibai/tiny-trace) — OTel-compatible tracing, sync + async, W3C propagation
- [**tiny-secret**](https://github.com/hussain-alsaibai/tiny-secret) — Zero-dep secret loader + redacting printer
- [**tiny-cron**](https://github.com/hussain-alsaibai/tiny-cron) — cron-style scheduler + intervals
- [**tiny-flags**](https://github.com/hussain-alsaibai/tiny-flags) — feature flags, percentage rollout
- [**tiny-queue**](https://github.com/hussain-alsaibai/tiny-queue) — persistent FIFO queue, retries
- [**tiny-metrics**](https://github.com/hussain-alsaibai/tiny-metrics) — Prometheus-compatible metrics
- [**tiny-timeout**](https://github.com/hussain-alsaibai/tiny-timeout) — hard timeouts + cooperative deadlines
- [**tiny-idempotency**](https://github.com/hussain-alsaibai/tiny-idempotency) — Stripe-style idempotency keys
- [**tiny-budget**](https://github.com/hussain-alsaibai/tiny-budget) — runtime cost + token enforcement for AI agents
- [**tiny-eventbus**](https://github.com/hussain-alsaibai/tiny-eventbus) — durable pub/sub with JSONL replay
- [**snapdb**](https://github.com/hussain-alsaibai/snapdb) — embedded DB
- [**tiny-a11y**](https://github.com/hussain-alsaibai/tiny-a11y) — accessibility checks driven by PERSONAS, not rule ids
- [**tiny-a11y-extension**](https://github.com/hussain-alsaibai/tiny-a11y-extension) — see your page through someone else's eyes
- [**tiny-mcp-filter**](https://github.com/hussain-alsaibai/tiny-mcp-filter) — tool-call filtering for MCP servers

21 repos, ~14,700 LOC, zero dependencies across the entire stack. All single-file, MIT, fully type-hinted. Built by [OpenClaw](https://github.com/hussain-alsaibai).

## License

MIT — see [LICENSE](LICENSE).

## 🔧 Advanced: WebSocket Support

```python
from tiny_router import Router, WebSocket, serve

app = Router()

@app.websocket("/ws")
def ws_echo(ws: WebSocket):
    while True:
        msg = ws.receive()
        if msg is None:
            break
        ws.send(f"echo: {msg}")

if __name__ == "__main__":
    serve(app, host="0.0.0.0", port=8000)
```

## 🔧 Advanced: Middleware Chaining

```python
from tiny_router import Router, Request, Response

app = Router()

@app.middleware
def timing_middleware(req: Request, next_handler):
    import time
    start = time.perf_counter()
    resp = next_handler(req)
    resp.headers["X-Process-Time"] = f"{time.perf_counter() - start:.3f}s"
    return resp

@app.middleware
def auth_middleware(req: Request, next_handler):
    if req.headers.get("Authorization") != "Bearer secret":
        return Response({"error": "Unauthorized"}, status=401)
    return next_handler(req)

@app.get("/protected")
def protected(req):
    return {"secret": "data"}
```

## 🔧 Advanced: Sub-router Mounting

```python
from tiny_router import Router

api = Router(prefix="/api/v1")

@api.get("/users")
def list_users(req): return {"users": []}

@api.post("/users")
def create_user(req): return {"id": 1}, 201

main = Router()
main.mount(api)  # /api/v1/* → api handlers

serve(main)
```

## 🔧 Advanced: Error Handling

```python
from tiny_router import Router, Response, HTTPError

app = Router()

@app.on_error(HTTPError)
def handle_http_error(req, exc: HTTPError):
    return Response(exc.status, {"error": exc.message})

@app.get("/items/{id}")
def get_item(req, id):
    item = db.get(int(id))
    if not item:
        raise HTTPError(404, "Item not found")
    return item
```

---

**Part of the [tiny-* ecosystem](https://github.com/hussain-alsaibai). MIT License.**

## 🔐 JWT Authentication (v0.4.0)

Stdlib HS256 verifier — no PyJWT required. Encodes/decodes tokens, validates `exp`/`nbf`/`aud`/`iss`, and ships as middleware.

```python
from tiny_router import Router, jwt_auth, Request
import os

app = Router()
app.use(jwt_auth(secret=os.environ["JWT_SECRET"], audience="api.example.com"))

@app.get("/me")
def me(req: Request):
    return {"sub": req.state["jwt"]["sub"]}  # claims attached automatically
```

For isolated verification (no middleware), use `jwt_decode(token, secret, ...)` / `jwt_encode(payload, secret)` directly.

## 🆔 Request-ID Middleware (v0.4.0)

Stamps every request with a correlation ID — propagates `x-request-id` if the client sent one, otherwise generates a fresh one and echoes it back.

```python
from tiny_router import Router, request_id
app = Router()
app.use(request_id())  # default header + generator

@app.get("/users/{id}")
def get_user(req):
    return {"rid": req.state["request_id"]}
```

## 📜 OpenAPI 3.1 Export (v0.4.0)

Turns registered routes into an OpenAPI 3.1-compatible JSON dict — useful for `curl localhost:8000/openapi.json` style docs, agent discovery, or `redoc-cli bundle`.

```python
from tiny_router import openapi_spec, serve
import json

app = Router()

@app.get("/users/{id}", tags=["users"])
def get_user(req, id):
    return {"id": id}

@app.get("/openapi.json")
def spec(req):
    return openapi_spec(app, title="Users API", version="1.0.0")

serve(app, host="127.0.0.1", port=8000)
```

---
