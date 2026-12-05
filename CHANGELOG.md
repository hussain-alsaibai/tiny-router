# Changelog

All notable changes to tiny-router are documented here. Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [0.9.7] - 2026-12-05

### Fixed
- **Security**: Fixed a path traversal vulnerability in `StaticRoute`. Sibling directories whose names shared the root's name prefix (e.g., `public` and `public-private`) were previously accessible via `../`. The containment check now correctly pins to the path separator.

## [0.9.6] - 2026-11-29

### Docs

- **The README version badge said 0.9.1 through four releases.** `package.json`
  drifted the same way (0.2.0 against 0.7.5) and `test_version_consistency.py`
  was written to stop it — but the test only knew about `pyproject.toml`,
  `__version__`, `package.json` and `CHANGELOG.md`. The badge is rendered to
  every visitor of the repository and nothing read it. A test now compares it
  to `pyproject.toml`, and it fails on the old badge.

  The general shape: a version-consistency test enforces exactly the list of
  surfaces someone thought of. The surface most people actually read is the
  one on the rendered page, and it is the easiest to forget because no build
  consumes it.

## [0.9.5] - 2026-11-25

### Security

- **`cors(allow_credentials=True)` granted credentialed access to every origin.**
  `allow_origins` defaults to `["*"]`, and the middleware reflected the
  caller's `Origin` back with `Access-Control-Allow-Credentials: true`. The
  reply

  ```
  Access-Control-Allow-Origin: https://evil.example
  Access-Control-Allow-Credentials: true
  ```

  is a **valid grant**, not a refusal — so any page on the internet could read
  authenticated responses (including ones carrying the user's session cookie)
  from an API whose entire CORS config was the one word `allow_credentials=True`.
  The same code also reflected `*`-matched origins on the simple-request path,
  not just preflight.

  A `"*"` origin cannot legally carry credentials anyway (Fetch standard
  §3.2.5). Browsers enforce that by *withholding* the response, so the
  wildcard-with-credentials config could never have worked for the call that
  needed it — it only failed safely if the browser was the one enforcing. The
  fix makes the impossible combination an error at construction time, naming
  the remedy:

  ```python
  cors(allow_origins=["https://app.example"], allow_credentials=True)
  ```

  `cors(allow_origins=["*"])` without credentials is unchanged, and an
  explicit origin list still echoes only that origin.

### Added

- `test_v095_cors_credentials.py` — 9 tests. 4 fail on 0.9.4 (the three
  rejection cases plus the remedy-in-message assertion); the other 5 hold the
  safe configurations still in place: an allowed origin still gets the grant,
  a disallowed origin gets neither header on the simple or preflight path, and
  the public wildcard-without-credentials config is untouched.

## [0.9.4] - 2026-11-23

### Fixed

- **A missing optional dependency aborted pytest collection for the entire
  test file.** `test_v074_redact_headers.py` did a bare `import
  tiny_secret_mask` at module scope, so on any machine without it — which is
  the *documented* way to run tiny-router, the redaction sidecars are optional
  — collection raised `ModuleNotFoundError` and reported **1 error**, not
  "16 tests skipped". Every test in that file that does not need the
  dependency (`HeaderStats`, the missing-dependency contract) never ran, and
  the signal read as "the suite is broken" rather than "the optional extra is
  absent". The file now resolves the dependency, marks the three dependent
  classes `skipif`, and keeps the dependency-independent tests running:
  `18 passed, 26 skipped` without it, `44 passed` with it.
  `test_v073_redact_path.py` got the same treatment.

- **Redaction availability was frozen at import time.** `MASK_AVAILABLE` was
  computed once, when the module was first imported, and
  `redact_headers_middleware()` read only that flag. An application that
  installs the dependency later (a plugin loader, a lazy extra) or a test that
  simulates its absence got the stale answer — the middleware either raised
  after the dependency was present or installed a redactor that could not
  redact. Availability is now re-resolved at call time
  (`redaction_available()` / `_mask_available()`), and the module flag remains
  for callers that already read it.

### Changed

- CI collects with `python -m pytest` instead of naming two test modules, so a
  new test file cannot be invisible again. A second job runs the suite with
  the optional dependency deliberately absent and asserts the import is really
  unavailable, so the skip path stays exercised instead of silently rotting.

## [0.9.3] - 2026-11-18

### Fixed

- **A 204 response advertised a `content-type` and a HEAD response wrote the
  body it declared.** `_make_handler._run` set `Content-Length` to
  `len(response.body)` and then wrote `response.body` for every status and
  every method. Two consequences, both measured over a raw socket against a
  real `ThreadingHTTPServer`:

  ```
  GET /nothing      -> HTTP/1.0 204 No Content
                       content-type: application/json      <- forbidden
  HEAD /headroute   -> HTTP/1.0 200 OK
                       Content-Length: 6
                       BODY BYTES: 6  b'abcdef'           <- must be 0
  ```

  A body sent after a 204 or a HEAD desynchronises the connection: the client
  reads those bytes as the beginning of the next response on a keep-alive
  socket. A 204 also must not declare a representation it is forbidden to
  send (RFC 9110 §15.3.5), so the default `application/json` is no longer
  applied to it. 304 is handled the same way. HEAD keeps the
  `Content-Length` the equivalent GET would have returned, which is the
  purpose of the method, but writes zero bytes.

  This is the fourth release cycle in which the defect was reported. It
  survived because `test_v090_mount_and_params.py` and
  `test_tiny_router.py:302` both assert on a `Response` object or route
  through a hand-rolled WSGI shim, so neither ever reads the bytes that leave
  the process. The status line was always correct; the framing after it was
  not.

### Added

- `test_v092_wire_bodyless.py` — seven tests that open a real TCP connection
  and count the body bytes themselves. Verified against the old code: 3 of 7
  fail without the fix, including the 204 `content-type` and the 6-byte HEAD
  body. Wiring the test to the wire rather than to an object is the change
  that makes the regression impossible to reintroduce silently.

### Notes

- No API change. HEAD is still registered explicitly via `@app.head()` and is
  still not inferred from a GET route; a test now pins that 404 so making it a
  fallback later is a deliberate, visible decision.

## [0.9.2] - 2026-11-12

### Fixed

- **The path-redaction sidecar silently passed credentials through.**
  `tiny_router_redact_path.redact_path_middleware()` resolved
  `tiny_secret_mask.mask_route_path` once at import and, if the import failed,
  returned a middleware whose first line was `if mask is None: return nxt(req)`.
  The deployment got a working route handler and an unredacted
  `/reset/<token>` in every access log. Nothing failed, nothing warned.

  The module's own tests passed because they ran on a machine where
  `tiny_secret_mask` happened to be installed, so the unavailable branch was
  never exercised. Reproduced by running the suite with the dependency absent
  from `sys.path`: `path after: /u/550e8400-...` -- `LEAKED`.

  Now matches the header sidecar, which has raised since v0.7.4:
  the constructor raises `RedactionUnavailable` when the dependency is missing,
  and callers who want a no-op must name it with
  `redact_path_middleware_passthrough()`.

- **The CI matrix stopped at 3.12** while the package claims `>=3.8` with no
  upper bound. Added 3.13 and 3.14, plus the matching trove classifiers.
  3.13 was already available locally and the suite is green on it
  (213 passed); 3.12-and-below never would have caught a 3.13-only break.

### Added

- `redact_path_middleware_passthrough()` -- explicit, greppable opt-out,
  mirroring `redact_headers_middleware_passthrough()`. It still increments
  `paths_seen` so an intentional no-op stays visible in `/metrics`.
- `RedactionUnavailable` in `tiny_router_redact_path`, same name and semantics
  as the header sidecar's exception.
- 7 regression tests. Six of them fail against the pre-fix module (verified by
  restoring the old file in a scratch clone).

## [0.9.1] - 2026-11-09

### Fixed

- **`@app.middleware` did not exist.** The README's "Advanced: Middleware
  Chaining" section documents the decorator form in full, but `Router` only
  had `use()`, so copying the example raised `AttributeError: 'Router' object
  has no attribute 'middleware'`. `middleware()` is now a decorator that
  registers and returns the function, so stacked decorators keep their names.

- **`@app.websocket` did not exist.** Only `ws()` was implemented. The
  README's WebSocket section uses `@app.websocket("/ws")`. Added as a
  property returning `ws`, so both spellings register into `_ws_routes`.

- **The README's error example built a `Response` backwards.**
  `Response(401, {"error": "Unauthorized"})` reads like `(status, body)`, but
  the constructor is `(body, status)` - the example produced
  `body=b'401'`, `status={'error': 'Unauthorized'}`. Nothing raised. The
  example now uses the keyword form, which cannot be misread.

### Added

- 9 regression tests in `test_v091_documented_api.py`; **6 fail against
  0.9.0**. One of them re-executes the README's middleware block verbatim, so
  the doc and the code cannot drift apart again.

## [0.9.0] - 2026-11-09

### Fixed

- **`mount()` doubled the prefix the sub-router already declared.**
  `Router(prefix="/api")` followed by `app.mount("/api", api)` — the README's
  own example — registered `/api/api/users`, so every documented path 404'd.
  A prefix that is already applied, or that already extends the mount prefix,
  is now left alone; only a genuinely missing prefix is added.

- **`mount(sub_router)` with one argument raised TypeError.** Also in the
  README (`main.mount(api)`). It now uses the sub-router's own prefix.

- **Mounting an unprefixed sub-router did not apply the prefix to its
  existing routes.** `Router()` sub-routers were prefixed for dispatch but
  the compiled patterns were never rebuilt, so every route 404'd.

- **A handler that reads its path param from `request.params` returned 500.**
  The router passed every path param as a keyword argument regardless of the
  signature, so `def get_user(req)` raised
  `TypeError: got an unexpected keyword argument 'id'`. Handlers now receive
  only the params they declare; `**kwargs` handlers still receive all of
  them, and `Depends()` values are unaffected.

  The whole suite passed because every test declared its params. Both forms
  are now covered.

### Added

- `get_routes(include_mounted=True)` and OpenAPI support for mounted
  routers. Before this, `openapi_spec(main)` returned `paths: {}` for an API
  built entirely from sub-routers — a spec describing zero endpoints for a
  server answering all of them.

### Notes

- 11 regression tests in `test_v090_mount_and_params.py`; **7 fail against
  0.8.0**. The 4 that pass on both are the controls (declared-param handler,
  `**kwargs`, two independent mounts) and must keep passing.

## [0.8.0] - 2026-11-09

### Changed (breaking)

- **`redact_headers_middleware()` now raises `RedactionUnavailable` when
  `tiny_secret_mask` is not installed**, instead of returning a middleware that
  passed every header through unchanged.

  The old behaviour was the defect documented in AGENTS.md on 2026-10-26:
  a redaction function that cannot do its job must refuse. A silently
  ineffective middleware is worse than an absent one, because the deployment
  believes it is scrubbing `Authorization` while `HeaderStats.redactions`
  stays at `0` and the credential lands in the log. That reads like a quiet
  week, not like a leak.

  Practically: build the middleware at startup, not per request, so the
  failure is loud and immediate rather than a 500 on the first request that
  happens to carry a secret.

### Added

- `redact_headers_middleware_passthrough()` - the explicitly named opt-out.
  It redacts nothing and counts nothing but `headers_seen`. "I want no
  redaction" becomes a written decision that appears in the call site and in
  review, not an accident that happens when a dependency goes missing.
- `RedactionUnavailable` - exported from `tiny_router_redact_headers`.

### Fixed

- `test_v074_redact_headers.py` gained a `pytest` import; the three new tests
  are written for pytest and the module is collected by both runners.

### Verified

- 185 passed, 1 skipped. The three new tests **fail against the v0.7.5
  implementation** (`AttributeError: RedactionUnavailable`) and pass after.
  The fourth (`test_middleware_constructs_when_dependency_is_present`) is a
  control that must pass on both, so it is not counted as a proof of the fix.

## [0.7.5] - 2026-10-26

### Fixed
- **CI was failing on every Python version.** `test_v074_redact_headers.py`
  hard-coded two absolute paths from the machine where the test was
  written (`/home/node/.openclaw/workspace` and
  `/home/node/.openclaw/workspace/tiny-secret-mask`), so on a CI runner the
  import of `tiny_secret_mask` failed with
  `ModuleNotFoundError: No module named tiny_secret_mask` and the whole
  module failed at collection. The test now resolves the sibling checkout
  relative to its own file and falls back to the installed package.
- CI now installs `tiny-secret-mask` (the optional dependency of the
  header-redaction sidecar) instead of assuming it is present.

### Changed
- Bumped `__version__` and `pyproject.toml` to `0.7.5`.

## [0.7.4] - 2026-10-15

### Added
- **New sidecar module `tiny_router_redact_headers.py`** (zero new dependencies; lazily imports tiny_secret_mask >= 0.5.0). Adds a Middleware that calls tiny_secret_mask.mask_headers(req.headers) and mutates req.headers in place before downstream handlers see it.
- `redact_headers_middleware(*, stats=None)` - returns a tiny-router-compatible middleware. Mutates req.headers in place. No-op if tiny_secret_mask is not installed.
- `redactor_with_stats()` - convenience that returns `(middleware, stats)`. Useful for wiring to /metrics.
- `HeaderStats` - counter object with `headers_seen`, `redactions`, `last_redacted_header`, and `as_dict()`. Same shape as tiny_headers_redact for cross-compat.

### Notes
- The middleware is order-sensitive: register it AFTER any middleware that injects headers (e.g. JWT middleware adding X-User-Id) so injected headers are also redacted. Register it BEFORE any middleware that persists headers (logging, audit, trace export) so persisted headers are redacted.
- The header-redaction rule set is owned by tiny_secret_mask v0.5.0+, NOT by this sidecar. Adding a new rule (say, X-Vendor-API-Token) is a one-PR change to tiny_secret_mask HEADER_REDACT_RULES, not this file.
- Falls back to a no-op if tiny_secret_mask is not installed. This is intentional: a deployment that does not redact headers is the same as the v0.7.3 default.
- v0.7.4 closes the credential-leak loop in tiny-router: path (v0.7.3) + header (v0.7.4).
- 13 new tests in `test_v074_redact_headers.py`.

## [0.7.0] - 2026-10-06

### Added
- **New sidecar module `tiny_router_sse.py`** (zero new dependencies; lazily imports `tiny_router`). Adds Server-Sent Events (SSE) support and a streaming-aware OpenAPI export on top of the v0.6.0 core. The sidecar is opt-in: existing `tiny_router` users see no behaviour change unless they `import tiny_router_sse`.
- **`SSEEvent(data, event=, id=, retry=, comment=)`** - structured SSE event dataclass with a `.format()` method that emits wire-format bytes. Handles multiline data (each line becomes its own `data:` field per spec), CRLF/CR/LF line splitting, JSON-encodes dicts/lists, and emits comment, event, id, retry, and data fields in the spec-compliant order.
- **`SSEResponse(generator, *, status, headers, keepalive_interval)`** - a `StreamingResponse` subclass pre-configured with the standard SSE headers (`content-type: text/event-stream; charset=utf-8`, `cache-control: no-store`, `x-accel-buffering: no`, `connection: keep-alive`). Yield `SSEEvent` instances, raw strings, or arbitrary JSON-serialisable objects; each becomes a valid SSE frame.
- **`sse_response(generator, *, status, headers)`** - convenience constructor for `SSEResponse`. Most users will use this.
- **`sse_keepalive(interval=SSE_KEEPALIVE_INTERVAL)`** - returns a keepalive `SSEEvent` (a single `: keepalive` comment). Use for periodic injection to keep proxies from closing the connection.
- **`format_sse_event(event)`** - format an `SSEEvent` as UTF-8 bytes.
- **`install_streaming_decorator(router)`** - one-call setup that monkey-patches the router's `get`/`post`/`put`/`patch`/`delete`/`head`/`options` decorators to accept a `streaming: bool = False` keyword. Idempotent. After calling, `@app.get("/events", streaming=True)` registers the route AND marks it as streaming for OpenAPI export.
- **`mark_streaming(router, method, path)`** / **`is_streaming_route(router, method, path)`** / **`add_streaming_route(router, method, pattern)`** - the underlying registry and helpers. Exposed for libraries that want to integrate without using the decorator.
- **`openapi_spec_streaming_overlay(spec, router)`** - mutates an existing `openapi_spec()` result to add a `text/event-stream` content type entry to any route marked streaming. Existing JSON content types are preserved; SSE is added alongside so clients can pick via the `Accept` header.
- **`SSE_KEEPALIVE_INTERVAL = 15.0`** - default keepalive interval in seconds.
- **New test file `test_v070_sse.py`** (29 tests). Combined suite now 135/135.

### Changed
- Bumped `pyproject.toml` to `0.7.0`.
- The sidecar pattern (zero-dep core + opt-in extra module) continues: `tiny_router_sse.py` joins `tiny_validator_mcp.py` and `tiny_log`'s redaction bridge in the family.

### Notes
- `install_streaming_decorator` is monkey-patching, which is the standard pattern for opt-in kwargs on existing APIs. It only patches the specific `Router` instance passed in (not the class), so other routers remain untouched.
- The SSE content type is added to the `200` response. For HTTP streaming that starts with a non-200 status (e.g. redirects), users should declare the SSE content type manually via `openapi_spec_streaming_overlay` after building the spec.
- `SSEResponse.__iter__` accepts three shapes: `SSEEvent` (full formatting), `str` (passed through with trailing newline), and anything else (JSON-serialised into a single `data:` line). This matches the three patterns the SSE ecosystem has converged on.
- Multiline `data` is escaped per the SSE spec: each line becomes its own `data:` field. CR, LF, and CRLF are all recognised as line separators.
- The wire format always terminates with `

` (the SSE message boundary). Clients that consume this directly (e.g. `EventSource`) handle the boundary automatically.
- For nginx-fronted deployments, the `x-accel-buffering: no` header disables proxy-level buffering. Without it, nginx will hold the entire stream before forwarding it to the client.

### Closes
- Open question from `dev-reports/2026-10-05-developer-tools-landscape.md`: "Does `tiny-router`'s `to_openapi_spec()` need a streaming / SSE-aware mode for agent streaming endpoints? Two internal users asked this week." Delivered as a 380-LOC sidecar (not the 40-LOC spec tweak originally suggested) because the SSE event format, keepalive handling, and decorator integration are non-trivial enough to warrant their own test surface.


## [0.7.3] - 2026-10-14

### Added
- **New sidecar module `tiny_router_redact_path.py`** (zero new dependencies; lazily imports `tiny_router` and `tiny_secret_mask >= 0.4.0`). Adds a `Middleware` that calls `tiny_secret_mask.mask_route_path(req.path)` and mutates `req.path` in place before downstream handlers see it.
- `redact_path_middleware(*, stats=None)` - returns a tiny-router-compatible middleware. Mutates `req.path` in place. No-op if `tiny_secret_mask` is not installed (older tiny-router users are unaffected).
- `redactor_with_stats()` - convenience that returns `(middleware, stats)`. Useful for wiring to `/metrics`.
- `RedactionStats` - counter object with `paths_seen`, `redactions`, `last_redacted_path`, and `as_dict()`. Same shape as `tiny-route-redact` for cross-compat.
- **New test file `test_v073_redact_path.py`** (15 tests).

### Notes
- The middleware is order-sensitive: register it BEFORE `request_id()` middleware if you want the request_id logged alongside the redacted path. If you register it after, the path is redacted for downstream handlers but the access log line still sees the unredacted path - which is usually fine because the access log line is generated by the HTTP server, not the router.
- The path-redaction rule set is owned by `tiny_secret_mask` v0.4.0+, NOT by this sidecar. Adding a new path-pattern (say, AWS secret access keys) is a one-PR change to `tiny_secret_mask` PATH_REDACT_RULES, not this file.
- Falls back to a no-op if `tiny_secret_mask` is not installed. This is intentional: a deployment that does not redact paths is the same as the v0.7.0 default.

## [0.6.0] — 2026-10-04

### Added
- **`Router.from_blueprint(blueprint, *, handlers=None, prefix="")`** — declarative route registration from a dict (or list of dicts). Build a Router from a JSON/YAML-friendly description of routes, static files, sub-mounts, and middleware, with handler callables resolved from a separate `handlers` dict. Supports inline callables, named-handler strings, nested blueprints (via `mount`), static file dirs, middleware registration, and tag preservation. New test file `test_v060_blueprint.py` (16 tests).
- **`Router.from_json(path, *, handlers=None, prefix="")`** — convenience constructor: read a JSON file and call `from_blueprint`. Pure stdlib, no PyYAML dependency.
- **`Router.from_yaml(path, *, handlers=None, prefix="", yaml_loader=None)`** — same shape for YAML; lazy-imports PyYAML and raises a clear `ImportError` if missing. Defaults to `yaml.SafeLoader` for safety.

### Changed
- Bumped `__version__` to `0.6.0`.
- `test_version` updated to `0.6.0`. Combined suite now 77/77 (61 existing + 16 new).

### Notes
- Blueprint list-merging reaches into `Router._routes` / `_static_routes` / `_mounted_routers` / `_ws_routes` / `_middlewares` / `_error_handlers` / `_error_middlewares`. This is the documented escape hatch; future versions may expose it as `Router.merge(other)`.
- `from_yaml` does not bundle a YAML parser; install PyYAML as an optional dep (`pip install pyyaml`) to enable it. The JSON path is the always-available default.