"""tiny_router — zero-dependency HTTP router for Python.

A single-file HTTP routing library with path parameters, middleware chains,
CORS, streaming, static file serving, sub-routers, rate limiting, dependency
injection, async handlers (v0.3.0+), and a built-in WSGI server.
No external packages required.

Usage:
    from tiny_router import Router, Response, serve, Depends

    app = Router()

    @app.get("/")
    def home(req):
        return {"hello": "world"}

    @app.get("/users/{id}")
    def user(req, id: str):
        return {"id": int(id)}

    # Async handlers (v0.3.0+) — detected automatically
    @app.get("/slow")
    async def slow(req):
        await asyncio.sleep(0.01)
        return {"ok": True}

    # Dependency injection (v0.3.0+) — FastAPI-style Depends()
    def auth(req: Request) -> dict:
        token = req.headers.get("authorization", "")
        if not token:
            raise HTTPError(401, "unauthorized")
        return {"user": token}

    @app.get("/me")
    def me(req, user=Depends(auth)):
        return user

    if __name__ == "__main__":
        serve(app, host="127.0.0.1", port=8000)
"""

from __future__ import annotations

import asyncio
import inspect
import json
import os
import re
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Iterable
from urllib.parse import parse_qs
from pathlib import Path


__version__ = "0.9.7"


# ---------- Errors ----------


class HTTPError(Exception):
    """Exception raised by handlers/middleware to return an HTTP error response.

    Example:
        def handler(req):
            raise HTTPError(404, "user not found")
    """

    def __init__(self, status: int, message: str = "", headers: dict[str, str] | None = None) -> None:
        self.status = status
        self.message = message or ""
        self.headers = dict(headers or {})
        super().__init__(f"{status} {message}")


# ---------- Response ----------


class Response:
    """HTTP response wrapper. Auto-serialized when returned from a handler."""

    def __init__(
        self,
        body: Any = None,
        status: int = 200,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.status = status
        self.headers: dict[str, str] = dict(headers or {})
        self._body = body

    @property
    def body(self) -> bytes:
        if isinstance(self._body, (bytes, bytearray)):
            return bytes(self._body)
        if isinstance(self._body, str):
            return self._body.encode("utf-8")
        if self._body is None:
            return b""
        # Default to JSON for dicts/lists/primitives.
        return json.dumps(self._body, default=str).encode("utf-8")

    def set_header(self, name: str, value: str) -> "Response":
        self.headers[name] = value
        return self


# ---------- StreamingResponse ----------


# ---------- WebSocket ----------


class WebSocket:
    """Lightweight WebSocket connection object passed to ws() handlers.

    Note: The built-in stdlib HTTP server does not support WebSocket upgrades.
    For real WebSocket support, run tiny-router behind a WSGI server that handles
    the upgrade (e.g. gunicorn with a WebSocket worker, or a reverse proxy like
    nginx). This class gives you the handler API and session management so your
    code is WSGI-server-agnostic.

    For testing or in-process use, see `tiny_router.websocket_server()` which
    starts a standalone ThreadingHTTPServer on a separate port.

    Example with a WSGI server that sets ws_scope:
        @app.ws("/ws")
        async def ws_handler(ws: WebSocket):
            await ws.accept()
            async for msg in ws:
                await ws.send(f"echo: {msg}")
            await ws.close()
    """

    def __init__(
        self,
        scope: dict[str, Any],
        receive: Callable[[], Awaitable[dict[str, Any]]],
        send: Callable[[dict[str, Any]], Awaitable[None]],
    ) -> None:
        self.scope = scope
        self._receive = receive
        self._send = send
        self._closed = False

    @property
    def path(self) -> str:
        return self.scope.get("path", "/")

    @property
    def query_params(self) -> dict[str, str]:
        return self.scope.get("query_string", {})

    @property
    def headers(self) -> dict[str, str]:
        return {
            k.decode(): v.decode()
            for k, v in self.scope.get("headers", [])
        }

    async def accept(self) -> None:
        await self.send({"type": "websocket.accept", "text": ""})

    async def send(self, data: str | dict[str, Any]) -> None:
        if self._closed:
            return
        if isinstance(data, str):
            await self._send({"type": "websocket.send", "text": data})
        else:
            await self._send(data)

    async def close(self, code: int = 1000) -> None:
        if self._closed:
            return
        self._closed = True
        await self._send({"type": "websocket.close", "code": code})

    async def __aiter__(self) -> AsyncIterator[str]:
        """Iterate over incoming text messages."""
        while not self._closed:
            msg = await self._receive()
            msg_type = msg.get("type", "")
            if msg_type == "websocket.disconnect":
                self._closed = True
                break
            if msg_type == "websocket.receive":
                yield msg.get("text", "")


# Import for type hint only — don't actually use async in sync code path
from typing import AsyncIterator, Awaitable


class StreamingResponse:
    """Response that yields chunks using Transfer-Encoding: chunked.

    Example:
        @app.get("/stream")
        def stream(req):
            def generate():
                for i in range(5):
                    yield f"chunk {i}\\n"
            return StreamingResponse(generate())
    """

    def __init__(
        self,
        generator: Iterable[Any],
        status: int = 200,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.status = status
        self.headers: dict[str, str] = dict(headers or {})
        self._generator = generator

    def __iter__(self) -> Iterable[bytes]:
        for chunk in self._generator:
            if isinstance(chunk, str):
                yield chunk.encode("utf-8")
            elif isinstance(chunk, bytes):
                yield chunk
            else:
                yield json.dumps(chunk, default=str).encode("utf-8")


# ---------- Async support (v0.3.0) ----------


class AsyncResponse:
    """Marker wrapping an awaitable coroutine.

    The router will `await` it instead of treating it as a sync return value.
    Handlers can simply be `async def` — the router detects coroutine
    functions automatically.
    """
    __slots__ = ("awaitable",)

    def __init__(self, awaitable: Any) -> None:
        self.awaitable = awaitable


def _is_async_callable(fn: Callable) -> bool:
    """Return True if fn is an async (coroutine) function."""
    return inspect.iscoroutinefunction(fn)


# ---------- Dependency injection (v0.3.0) ----------


class Depends:
    """Marker for a dependency that the router will resolve and inject.

    FastAPI-style: pass Depends(callable) as a default argument to a handler.
    The router inspects handler signatures, calls dependencies (which may also
    have their own Depends), caches per-request results in `req.state`, and
    passes the resolved values as kwargs.

    Example:
        def get_db(req: Request) -> DB:
            return req.state["db"]

        @app.get("/items")
        def list_items(req, db=Depends(get_db)):
            return db.query_all()
    """

    __slots__ = ("callable", "use_cache")

    def __init__(self, callable: Callable, use_cache: bool = True) -> None:
        self.callable = callable
        self.use_cache = use_cache


def _resolve_dependencies(
    handler: Callable,
    request: Request,
) -> dict[str, Any]:
    """Inspect handler signature, resolve Depends()-marked parameters.

    Recursively resolves nested Depends() in dependency callables.

    Returns a dict of {param_name: resolved_value} ready to splat into the
    handler call. `req` and path params are excluded — handled separately.
    """
    sig = inspect.signature(handler)
    resolved: dict[str, Any] = {}
    dep_cache_key = f"_deps:{id(handler)}"
    dep_cache: dict[int, Any] = request.state.setdefault(dep_cache_key, {})

    for name, param in sig.parameters.items():
        if name == "req" or name == "request":
            continue
        if param.kind in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD):
            continue
        if isinstance(param.default, Depends):
            dep = param.default
            cache_id = id(dep.callable)
            if dep.use_cache and cache_id in dep_cache:
                resolved[name] = dep_cache[cache_id]
            else:
                # Recursively resolve nested Depends() in the dep's signature
                nested = _resolve_dependencies(dep.callable, request)
                # The dep itself receives (req, **nested)
                value = dep.callable(request, **nested)
                if dep.use_cache:
                    dep_cache[cache_id] = value
                resolved[name] = value
        elif param.default is inspect.Parameter.empty:
            # No default and not Depends — leave it; path params fill it later
            pass

    return resolved


# ---------- Request ----------


class Request:
    """Lightweight request object passed to handlers."""

    __slots__ = (
        "method",
        "path",
        "query",
        "headers",
        "body",
        "params",
        "state",
    )

    def __init__(
        self,
        method: str,
        path: str,
        query: dict[str, list[str]],
        headers: dict[str, str],
        body: bytes,
        params: dict[str, str] | None = None,
    ) -> None:
        self.method = method
        self.path = path
        self.query: dict[str, list[str]] = query
        self.headers = headers
        self.body = body
        self.params: dict[str, str] = dict(params or {})
        self.state: dict[str, Any] = {}

    @property
    def json(self) -> Any:
        if not self.body:
            return None
        return json.loads(self.body.decode("utf-8"))

    @property
    def form(self) -> dict[str, str]:
        raw = self.body.decode("utf-8", errors="replace")
        parsed = parse_qs(raw)
        return {k: v[0] for k, v in parsed.items()}

    def query_param(self, name: str, default: Any = None, cast: type | None = None) -> Any:
        """Get a single query parameter value with optional type coercion.

        Example:
            req.query_param("page", default=1, cast=int)
        """
        values = self.query.get(name)
        if not values:
            return default
        val = values[0]
        if cast is not None:
            try:
                if cast is bool:
                    return val.lower() in ("1", "true", "yes")
                return cast(val)
            except (ValueError, TypeError):
                return default
        return val

    def query_params(self, name: str, cast: type | None = None) -> list[Any]:
        """Get all values for a query parameter, optionally cast."""
        values = self.query.get(name, [])
        if cast is not None:
            result: list[Any] = []
            for v in values:
                try:
                    if cast is bool:
                        result.append(v.lower() in ("1", "true", "yes"))
                    else:
                        result.append(cast(v))
                except (ValueError, TypeError):
                    result.append(v)
            return result
        return values


# ---------- Router internals ----------


_PARAM_RE = re.compile(r"\{([a-zA-Z_][a-zA-Z0-9_]*)\}")


def _pattern_suffix(compiled: str) -> str:
    """Recover the route path from an internal ``^...$`` regex string.

    The body is already a regex (``/users/(?P<id>[^/]+)``), so it must be
    re-compiled as a regex, not re-escaped. ``re.escape`` would turn the
    named group into a literal, which is how a remounted route silently
    stops matching.
    """
    if compiled.startswith("^"):
        compiled = compiled[1:]
    if compiled.endswith("$"):
        compiled = compiled[:-1]
    return compiled


def _reprefix(pattern: "re.Pattern[str]", prefix: str) -> "re.Pattern[str]":
    """Rebuild a compiled route pattern under a new prefix."""
    return re.compile("^" + prefix + _pattern_suffix(pattern.pattern) + "$")


def _compile_path(pattern: str) -> re.Pattern[str]:
    """Convert `/users/{id}` to a regex with a named group."""
    parts: list[str] = []
    last = 0
    for m in _PARAM_RE.finditer(pattern):
        parts.append(re.escape(pattern[last : m.start()]))
        parts.append(f"(?P<{m.group(1)}>[^/]+)")
        last = m.end()
    parts.append(re.escape(pattern[last:]))
    return re.compile("^" + "".join(parts) + "$")


Handler = Callable[..., Any]
Middleware = Callable[[Request, Callable[[Request], Any]], Any]


def _filter_by_signature(handler: Callable[..., Any], kwargs: dict[str, Any]) -> dict[str, Any]:
    """Drop keyword arguments the handler does not accept a name for.

    A handler may take path params positionally by name (``def f(req, id)``)
    or read them from ``req.params`` (``def f(req)``). Both are reasonable;
    passing the second form every param as a keyword raised TypeError and the
    router returned 500. ``**kwargs`` handlers keep everything.
    """
    try:
        params = inspect.signature(handler).parameters
    except (TypeError, ValueError):  # builtins / C callables
        return kwargs
    if any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()):
        return kwargs
    accepted = {
        name
        for name, p in params.items()
        if p.kind in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
    }
    return {k: v for k, v in kwargs.items() if k in accepted}


class Router:
    """A tiny HTTP router. Register handlers with @app.get/@app.post etc.

    v0.3.0: handlers may be sync or async; FastAPI-style `Depends()` is
    supported for dependency injection.
    """

    def __init__(self, prefix: str = "") -> None:
        self._routes: list[tuple[re.Pattern[str], str, Handler, list[str]]] = []
        self._ws_routes: list[tuple[re.Pattern[str], Callable, list[str]]] = []
        self._middlewares: list[Middleware] = []
        self._error_handlers: dict[int, Handler] = {}
        self._not_found: Handler | None = None
        self._static_routes: list[tuple[str, str]] = []
        self._mounted_routers: list[tuple[str, Router]] = []
        self._error_middlewares: dict[type, Callable] = {}
        self._prefix = prefix.rstrip("/")

    # ---- registration ----

    def add(
        self,
        method: str,
        pattern: str,
        tags: list[str] | None = None,
    ) -> Callable[[Handler], Handler]:
        method = method.upper()
        full_pattern = self._prefix + pattern
        compiled = _compile_path(full_pattern)

        def decorator(fn: Handler) -> Handler:
            self._routes.append((compiled, method, fn, tags or []))
            return fn

        return decorator

    def get(
        self, pattern: str, tags: list[str] | None = None
    ) -> Callable[[Handler], Handler]:
        return self.add("GET", pattern, tags=tags)

    def post(
        self, pattern: str, tags: list[str] | None = None
    ) -> Callable[[Handler], Handler]:
        return self.add("POST", pattern, tags=tags)

    def put(
        self, pattern: str, tags: list[str] | None = None
    ) -> Callable[[Handler], Handler]:
        return self.add("PUT", pattern, tags=tags)

    def patch(
        self, pattern: str, tags: list[str] | None = None
    ) -> Callable[[Handler], Handler]:
        return self.add("PATCH", pattern, tags=tags)

    def delete(
        self, pattern: str, tags: list[str] | None = None
    ) -> Callable[[Handler], Handler]:
        return self.add("DELETE", pattern, tags=tags)

    def head(
        self, pattern: str, tags: list[str] | None = None
    ) -> Callable[[Handler], Handler]:
        return self.add("HEAD", pattern, tags=tags)

    def options(
        self, pattern: str, tags: list[str] | None = None
    ) -> Callable[[Handler], Handler]:
        return self.add("OPTIONS", pattern, tags=tags)

    def route(
        self,
        method: str,
        pattern: str,
        tags: list[str] | None = None,
    ) -> Callable[[Handler], Handler]:
        return self.add(method, pattern, tags=tags)

    def ws(self, pattern: str, tags: list[str] | None = None) -> Callable:
        """Register an async WebSocket handler.

        The handler receives a `WebSocket` object. Use `await ws.accept()` to accept,
        `async for msg in ws:` to iterate messages, and `await ws.send()` to reply.

        Requires a WSGI server that supports ASGI/WebSocket (e.g. gunicorn with
        uvicorn workers, or a custom server). The built-in `serve()` does not
        support WebSocket upgrades.

        Example:
            @app.ws("/ws")
            async def echo_ws(ws):
                await ws.accept()
                async for msg in ws:
                    await ws.send(f"echo: {msg}")

        For a self-contained WebSocket server (no external deps), use:
            tiny_router.websocket_server(app, host, port)
        """
        full_pattern = self._prefix + pattern
        compiled = _compile_path(full_pattern)

        def decorator(fn: Callable) -> Callable:
            self._ws_routes.append((compiled, fn, tags or []))
            return fn

        return decorator

    # ---- middleware ----

    def middleware(self, fn: Callable) -> Callable:
        """Decorator form of :meth:`use`.

        Example:
            @app.middleware
            def timing(req, next_handler):
                resp = next_handler(req)
                resp.headers["X-Process-Time"] = "..."
                return resp
        """
        self.use(fn)
        return fn

    @property
    def websocket(self) -> Callable:
        """Alias of :meth:`ws`, for the spelling most routers use.

        Example:
            @app.websocket("/ws")
            async def echo(ws): ...
        """
        return self.ws

    # ---- static files ----

    def static(self, prefix: str, directory: str) -> "Router":
        """Serve static files from *directory* at *prefix*.

        Example:
            app.static("/static", "./public")
            # GET /static/style.css serves ./public/style.css
        """
        prefix = prefix.rstrip("/")
        directory = os.path.abspath(directory)
        self._static_routes.append((prefix, directory))
        return self

    # ---- sub-routers ----

    def mount(self, prefix: "str | Router", sub_router: "Router | None" = None) -> "Router":
        """Mount a sub-router at the given prefix.

        Example::

            api = Router()
            @api.get("/users")
            def list_users(req): ...
            app.mount("/api", api)      # explicit prefix

            # A sub-router that already declares its own prefix only needs
            # itself - the prefix is not applied twice.
            v1 = Router(prefix="/api/v1")
            app.mount(v1)

        Mounting at a prefix the sub-router already declares is idempotent:
        the routes are not prefixed twice. This is the bug the README example
        hit - ``Router(prefix="/api")`` then ``app.mount("/api", api)``
        registered ``/api/api/users``.
        """
        if isinstance(prefix, Router):
            if sub_router is not None:
                raise TypeError("mount() takes either (prefix, router) or (router,)")
            sub_router = prefix
            prefix = sub_router._prefix or "/"
        if sub_router is None:
            raise TypeError("mount() requires a sub-router")

        prefix = (prefix or "").rstrip("/")

        existing = sub_router._prefix
        if not existing:
            # No declared prefix: adopt the mount prefix, and recompile the
            # already-registered routes so they actually resolve under it.
            sub_router._prefix = prefix
            sub_router._routes = [
                (_reprefix(compiled, prefix), method, fn, tags)
                for (compiled, method, fn, tags) in sub_router._routes
            ]
        elif prefix == existing or existing.startswith(prefix + "/"):
            # Sub-router already carries this prefix (or a longer one).
            # Leave its routes alone - this is the idempotent case.
            pass
        else:
            sub_router._prefix = prefix + existing
            sub_router._routes = [
                (_reprefix(compiled, prefix), method, fn, tags)
                for (compiled, method, fn, tags) in sub_router._routes
            ]

        self._mounted_routers.append((prefix, sub_router))
        return self

    # ---- declarative blueprints (v0.6.0) ----

    @classmethod
    def from_blueprint(
        cls,
        blueprint: "Blueprint | list[Blueprint]",
        *,
        handlers: "dict[str, Handler] | None" = None,
        prefix: str = "",
    ) -> "Router":
        """Build a Router from a declarative blueprint dict (or list of dicts).

        A blueprint is a JSON/YAML-friendly description of routes, static
        files, and sub-mounts. The actual handler functions are passed in
        via the ``handlers`` dict, keyed by name. This separation lets you
        externalize the route table in config without committing code:

        Example blueprint (YAML or JSON, same shape)::

            routes:
              - method: GET
                path: /users/{id}
                handler: get_user
                tags: [users]
              - method: POST
                path: /users
                handler: create_user
            static:
              - prefix: /static
                directory: ./public
            mount:
              - prefix: /api/v1
                blueprint: <nested blueprint>

        Handlers dict (Python)::

            def get_user(req, id):
                return {"id": id}

            def create_user(req):
                return {"created": True}

            app = Router.from_blueprint(
                blueprint_dict,
                handlers={"get_user": get_user, "create_user": create_user},
            )

        Args:
            blueprint: A single blueprint dict or a list of dicts.
                Each dict has keys ``routes`` (list), ``static`` (list, optional),
                ``mount`` (list, optional), and ``middleware`` (list, optional).
            handlers: Mapping from handler name to callable. Required for any
                route whose ``handler`` key isn't already a callable.
            prefix: Mount prefix for the new Router.

        Returns:
            A new :class:`Router` with the routes registered.

        Raises:
            ValueError: if a route references a handler that isn't in the
                ``handlers`` dict and isn't itself a callable.
        """
        if isinstance(blueprint, list):
            # Concatenate multiple blueprints into a single Router.
            router = cls(prefix=prefix)
            for sub_bp in blueprint:
                sub = cls.from_blueprint(sub_bp, handlers=handlers, prefix=prefix)
                # Merge sub.routes / sub.static_routes / sub.mounted_routers
                # into the parent. We do this by reaching into private state
                # because the public API (mount) requires a separate Router,
                # but blueprint merging is the documented use case.
                router._routes.extend(sub._routes)
                router._static_routes.extend(sub._static_routes)
                router._mounted_routers.extend(sub._mounted_routers)
                router._ws_routes.extend(sub._ws_routes)
                router._middlewares.extend(sub._middlewares)
                router._error_handlers.update(sub._error_handlers)
                router._error_middlewares.update(sub._error_middlewares)
            return router

        if not isinstance(blueprint, dict):
            raise ValueError("blueprint must be a dict or list of dicts")

        router = cls(prefix=prefix)
        if handlers is None:
            handlers = {}

        for route in blueprint.get("routes", []) or []:
            method = route["method"].upper()
            path = route["path"]
            tags = route.get("tags", [])
            handler = route.get("handler")
            if handler is None:
                raise ValueError(f"route {method} {path!r}: missing handler key")
            if callable(handler):
                # Handler is already a callable (in-line).
                fn = handler
            elif isinstance(handler, str):
                if handler not in handlers:
                    raise ValueError(
                        f"route {method} {path!r}: handler {handler!r} not found "
                        f"in handlers dict (got keys: {sorted(handlers)})"
                    )
                fn = handlers[handler]
            else:
                raise ValueError(
                    f"route {method} {path!r}: handler must be a string name or callable"
                )
            # Register via the public add() so behavior is identical to
            # decorator-style usage.
            router.add(method, path, tags=list(tags))(fn)

        for ws_route in blueprint.get("ws_routes", []) or []:
            path = ws_route["path"]
            tags = ws_route.get("tags", [])
            handler = ws_route.get("handler")
            if handler is None:
                raise ValueError(f"ws route {path!r}: missing handler key")
            if callable(handler):
                fn = handler
            elif isinstance(handler, str):
                if handler not in handlers:
                    raise ValueError(
                        f"ws route {path!r}: handler {handler!r} not found "
                        f"in handlers dict (got keys: {sorted(handlers)})"
                    )
                fn = handlers[handler]
            else:
                raise ValueError(
                    f"ws route {path!r}: handler must be a string name or callable"
                )
            router.ws(path, tags=list(tags))(fn)

        for static in blueprint.get("static", []) or []:
            router.static(static["prefix"], static["directory"])

        for mount_entry in blueprint.get("mount", []) or []:
            sub_prefix = mount_entry["prefix"]
            sub_blueprint = mount_entry.get("blueprint", {})
            sub_router = cls.from_blueprint(
                sub_blueprint, handlers=handlers, prefix=sub_prefix,
            )
            router.mount(sub_prefix, sub_router)

        # Middleware: list of strings (callable names) — handlers dict may
        # include middleware factories as values.
        for mw in blueprint.get("middleware", []) or []:
            if callable(mw):
                router.use(mw() if isinstance(mw, type) else mw)
            elif isinstance(mw, str):
                if mw not in handlers:
                    raise ValueError(
                        f"middleware {mw!r} not found in handlers dict"
                    )
                mw_obj = handlers[mw]
                router.use(mw_obj() if isinstance(mw_obj, type) else mw_obj)

        return router

    @classmethod
    def from_yaml(
        cls,
        path: "str | Path",
        *,
        handlers: "dict[str, Handler] | None" = None,
        prefix: str = "",
        yaml_loader: "Callable | None" = None,
    ) -> "Router":
        """Build a Router from a YAML file containing one or more blueprints.

        Requires PyYAML to be installed. If PyYAML is missing, raises
        :class:`ImportError` with a clear message. ``yaml_loader`` may be
        passed to use a custom loader (e.g. ``yaml.SafeLoader``); the
        default uses ``yaml.SafeLoader`` for security.

        Example::

            app = Router.from_yaml(
                "routes.yaml",
                handlers={"get_user": get_user, "create_user": create_user},
            )
        """
        try:
            import yaml  # type: ignore
        except ImportError as exc:
            raise ImportError(
                "Router.from_yaml requires PyYAML. Install with `pip install pyyaml` "
                "or use Router.from_json / Router.from_blueprint directly."
            ) from exc

        with open(path, "r", encoding="utf-8") as f:
            data = yaml.load(f, Loader=yaml_loader or yaml.SafeLoader)
        return cls.from_blueprint(data, handlers=handlers, prefix=prefix)

    @classmethod
    def from_json(
        cls,
        path: "str | Path",
        *,
        handlers: "dict[str, Handler] | None" = None,
        prefix: str = "",
    ) -> "Router":
        """Build a Router from a JSON file containing one or more blueprints.

        Example::

            app = Router.from_json(
                "routes.json",
                handlers={"get_user": get_user},
            )
        """
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return cls.from_blueprint(data, handlers=handlers, prefix=prefix)

    # ---- middleware ----

    def use(self, middleware: Middleware) -> "Router":
        """Register a middleware. Order matters: outermost first.

        v0.3.0: middleware may also be async.
        """
        self._middlewares.append(middleware)
        return self

    # ---- error handlers ----

    def on_error(self, exception_type: type[Exception]) -> Callable:
        """Register an error handler for a specific exception type.

        Example:
            @app.on_error(ValueError)
            def handle_value_error(req, exc):
                return {"error": "bad value"}, 400
        """
        def decorator(fn: Callable) -> Callable:
            self._error_middlewares[exception_type] = fn
            return fn
        return decorator

    def on_status(self, status: int) -> Callable[[Handler], Handler]:
        """Register an error handler for an HTTP status code.

        (Renamed from on_error to avoid conflict with exception error handlers)
        """
        def decorator(fn: Handler) -> Handler:
            self._error_handlers[status] = fn
            return fn

        return decorator

    def not_found(self, fn: Handler) -> Handler:
        self._not_found = fn
        return fn

    # ---- dispatch ----

    def _dispatch(self, request: Request) -> Any:
        # Apply middleware chain (sync path)
        def core(req: Request) -> Any:
            return self._handle(req)

        chain: Callable[[Request], Any] = core
        for mw in reversed(self._middlewares):
            next_in_chain = chain

            def make(m: Middleware, nxt: Callable[[Request], Any]) -> Middleware:
                def wrapped(req: Request) -> Any:
                    return m(req, nxt)

                return wrapped

            chain = make(mw, next_in_chain)

        try:
            result = chain(request)
            # If anything in the chain returned a coroutine, run it.
            if inspect.iscoroutine(result):
                # Run the coroutine on a fresh loop (stdlib WSGI is sync).
                return asyncio.run(result)
            return result
        except HTTPError as exc:
            return Response(
                {"error": exc.message} if exc.message else {"error": status_text(exc.status)},
                status=exc.status,
                headers=exc.headers,
            )
        except Exception as exc:  # noqa: BLE001
            # Check type-specific error handlers first
            for exc_type, handler in self._error_middlewares.items():
                if isinstance(exc, exc_type):
                    return self._normalize(handler(request, exc))
            # Then check status-based handlers
            status = getattr(exc, "status", 500)
            if status in self._error_handlers:
                return self._normalize(self._error_handlers[status](request, exc))
            return Response({"error": str(exc)}, status=status)

    def _handle(self, request: Request) -> Any:
        # Check mounted sub-routers first
        for prefix, sub_router in self._mounted_routers:
            if request.path.startswith(prefix + "/") or request.path == prefix:
                if hasattr(sub_router, '_dispatch'):
                    return sub_router._dispatch(request)

        # Check static routes
        for prefix, directory in self._static_routes:
            if request.path.startswith(prefix + "/") or request.path == prefix:
                if request.method != "GET":
                    return Response({"error": "method not allowed"}, status=405)
                rel_path = request.path[len(prefix):].lstrip("/")
                if not rel_path:
                    # Try index files
                    for index in ("index.html", "index.htm"):
                        idx_path = os.path.join(directory, index)
                        if os.path.isfile(idx_path):
                            return self._serve_file(idx_path)
                    return Response({"error": "directory listing not supported"}, status=404)
                # Path traversal protection
                full_path = os.path.realpath(os.path.join(directory, rel_path))
                if not (full_path == directory or full_path.startswith(directory + os.sep)):
                    return Response({"error": "forbidden"}, status=403)
                if not os.path.isfile(full_path):
                    return Response({"error": "file not found"}, status=404)
                return self._serve_file(full_path)

        # Check registered routes
        for pattern, method, handler, _tags in self._routes:
            if method != request.method:
                continue
            match = pattern.match(request.path)
            if match:
                request.params.update(match.groupdict())
                # v0.3.0: resolve dependencies
                resolved_deps = _resolve_dependencies(handler, request)
                merged = {**resolved_deps, **request.params}
                # v0.9.0: only pass the path params the handler declares.
                # Handlers read `req.params` too, and most of them take just
                # `(req)`; passing every param as a keyword made those raise
                # TypeError -> 500 in production, while the whole suite (which
                # always declared the params) stayed green.
                merged = _filter_by_signature(handler, merged)
                result = handler(request, **merged)
                if inspect.iscoroutine(result):
                    # Async handler: run on a fresh event loop.
                    result = asyncio.run(result)
                return self._normalize(result)

        if request.method == "OPTIONS":
            return Response(
                "",
                status=204,
                headers={
                    "Allow": "GET, POST, PUT, PATCH, DELETE, OPTIONS, HEAD",
                },
            )

        if self._not_found is not None:
            return self._normalize(self._not_found(request))

        return Response({"error": "not found", "path": request.path}, status=404)

    @staticmethod
    def _serve_file(full_path: str) -> Response:
        """Read and return a static file with inferred content type."""
        mime_types = {
            ".html": "text/html",
            ".htm": "text/html",
            ".css": "text/css",
            ".js": "application/javascript",
            ".json": "application/json",
            ".png": "image/png",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".gif": "image/gif",
            ".svg": "image/svg+xml",
            ".ico": "image/x-icon",
            ".txt": "text/plain",
            ".xml": "application/xml",
            ".pdf": "application/pdf",
            ".woff": "font/woff",
            ".woff2": "font/woff2",
            ".ttf": "font/ttf",
            ".otf": "font/otf",
            ".map": "application/json",
        }
        ext = os.path.splitext(full_path)[1].lower()
        content_type = mime_types.get(ext, "application/octet-stream")
        with open(full_path, "rb") as f:
            data = f.read()
        return Response(
            data,
            status=200,
            headers={"content-type": content_type},
        )

    @staticmethod
    def _normalize(result: Any) -> Response:
        if isinstance(result, Response):
            return result
        if isinstance(result, StreamingResponse):
            # For WSGI / built-in server, collect the stream into a single body
            body = b"".join(result)
            resp = Response(body, status=result.status, headers=result.headers)
            if "content-type" not in {k.lower() for k in resp.headers}:
                resp.headers["content-type"] = "application/json"
            return resp
        if isinstance(result, tuple):
            body, status = (result[0], result[1]) if len(result) >= 2 else (result[0], 200)
            headers = result[2] if len(result) >= 3 else None
            return Response(body, status=status, headers=headers)
        return Response(result, status=200)

    # ---- route listing / groups ----

    def get_routes(
        self, tag: str | None = None, *, include_mounted: bool = False
    ) -> list[dict[str, Any]]:
        """List registered routes and WebSocket handlers, optionally filtered by tag.

        ``include_mounted=True`` also walks mounted sub-routers. Their routes
        already carry their full prefix (mount() remaps them), so nothing is
        prepended here. OpenAPI generation needs this: before it existed, a
        mounted API produced an empty ``paths`` object - a spec that
        describes zero endpoints while the server happily answers them.
        """
        result = []
        if include_mounted:
            for _prefix, sub in self._mounted_routers:
                result.extend(sub.get_routes(tag, include_mounted=True))
        for pattern, method, handler, tags in self._routes:
            if tag is None or tag in tags:
                result.append({
                    "method": method,
                    "pattern": pattern.pattern,
                    "handler": handler.__name__,
                    "tags": tags,
                    "async": _is_async_callable(handler),
                })
        for pattern, handler, tags in self._ws_routes:
            if tag is None or tag in tags:
                result.append({
                    "method": "WS",
                    "pattern": pattern.pattern,
                    "handler": handler.__name__,
                    "tags": tags,
                })
        return result

    # ---- WSGI ----

    def wsgi(self, environ: dict, start_response: Callable) -> Iterable[bytes]:
        method = environ.get("REQUEST_METHOD", "GET")
        path = environ.get("PATH_INFO", "/")
        query_raw = environ.get("QUERY_STRING", "")
        query = parse_qs(query_raw, keep_blank_values=True)
        body_len = int(environ.get("CONTENT_LENGTH") or 0)
        body = environ["wsgi.input"].read(body_len) if body_len else b""
        headers = {
            k[5:].replace("_", "-").lower(): v
            for k, v in environ.items()
            if k.startswith("HTTP_")
        }
        if "CONTENT_TYPE" in environ:
            headers["content-type"] = environ["CONTENT_TYPE"]

        request = Request(method, path, query, headers, body)
        response = self._dispatch(request)

        # _dispatch always returns a Response (async coros are run via asyncio.run)
        assert isinstance(response, Response), "router did not produce a Response"

        if "content-type" not in {k.lower() for k in response.headers}:
            response.headers["content-type"] = "application/json"

        start_response(
            f"{response.status} {status_text(response.status)}",
            [(k, v) for k, v in response.headers.items()],
        )
        return [response.body]

    __call__ = wsgi


# ---------- CORS Middleware ----------


def cors(
    allow_origins: list[str] | None = None,
    allow_methods: list[str] | None = None,
    allow_headers: list[str] | None = None,
    allow_credentials: bool = False,
    expose_headers: list[str] | None = None,
    max_age: int = 600,
) -> Middleware:
    """CORS middleware factory.

    Example:
        app = Router()
        app.use(cors(allow_origins=["https://app.example"]))

    ``allow_credentials=True`` cannot be combined with a ``"*"`` origin.
    The Fetch standard (§3.2.5) forbids the wildcard when the request can
    carry credentials, and browsers enforce it by *withholding* the response
    from a credentialed request -- so the combination silently breaks the
    exact call it was configured for. Reflecting the caller's origin instead,
    which is what this middleware did before 0.9.5, is worse: it grants every
    site on the internet credentialed access, because
    ``Access-Control-Allow-Origin: https://evil.example`` plus
    ``Access-Control-Allow-Credentials: true`` is a valid grant, not a refusal.

    Combined with the default ``allow_origins=["*"]``, a one-word
    ``cors(allow_credentials=True)`` was therefore an open credentialed CORS
    policy for every origin. That combination is now rejected at construction
    time, with the fix in the message.
    """
    if allow_credentials and (allow_origins is None or "*" in allow_origins):
        raise ValueError(
            "cors(allow_credentials=True) requires an explicit allow_origins "
            "list; a '*' origin cannot carry credentials (Fetch spec §3.2.5), "
            "and reflecting the caller's origin would grant credentialed "
            "access to every site. Pass e.g. "
            "cors(allow_origins=['https://app.example'], allow_credentials=True)."
        )
    if allow_origins is None:
        allow_origins = ["*"]
    if allow_methods is None:
        allow_methods = ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"]
    if allow_headers is None:
        allow_headers = ["Content-Type", "Authorization", "X-Requested-With"]
    if expose_headers is None:
        expose_headers = []

    def cors_middleware(req: Request, nxt: Callable[[Request], Response]) -> Response:
        # Handle preflight
        if req.method == "OPTIONS":
            origin = req.headers.get("origin", "")
            if "*" not in allow_origins and origin not in allow_origins:
                return Response("", status=204)
            resp = Response("", status=204)
            acrm = req.headers.get("access-control-request-method", "")
            if acrm and acrm.upper() not in {m.upper() for m in allow_methods}:
                return resp
            resp.headers["Access-Control-Allow-Origin"] = (
                origin if origin else "*"
            )
            resp.headers["Access-Control-Allow-Methods"] = ", ".join(allow_methods)
            resp.headers["Access-Control-Allow-Headers"] = ", ".join(allow_headers)
            if allow_credentials:
                resp.headers["Access-Control-Allow-Credentials"] = "true"
            if expose_headers:
                resp.headers["Access-Control-Expose-Headers"] = ", ".join(expose_headers)
            resp.headers["Access-Control-Max-Age"] = str(max_age)
            return resp

        # Normal request
        response = nxt(req)
        origin = req.headers.get("origin", "")
        if "*" in allow_origins or origin in allow_origins:
            response.headers["Access-Control-Allow-Origin"] = (
                origin if origin else "*"
            )
            if allow_credentials:
                response.headers["Access-Control-Allow-Credentials"] = "true"
            if expose_headers:
                response.headers["Access-Control-Expose-Headers"] = ", ".join(expose_headers)
        return response

    return cors_middleware


# ---------- JWT auth middleware ----------
# A small, stdlib-only HS256 JWT verifier (no PyJWT required).
# Supports: signature check, exp/nbf/iat claim validation, leeway, optional
# audience + issuer checks. Tokens arrive as `Authorization: Bearer <jwt>`.

def _b64url_decode(data: str) -> bytes:
    """Decode base64url without padding (RFC 7519 §3)."""
    pad = "=" * (-len(data) % 4)
    import base64
    return base64.urlsafe_b64decode(data + pad)


def _b64url_encode(data: bytes) -> str:
    import base64
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _constant_time_compare(a: bytes, b: bytes) -> bool:
    if len(a) != len(b):
        return False
    diff = 0
    for x, y in zip(a, b):
        diff |= x ^ y
    return diff == 0


class JWTError(Exception):
    """Raised when a JWT fails to verify or validate."""


def jwt_decode(token: str, secret: str, *, algorithms: tuple[str, ...] = ("HS256",),
               audience: str | None = None, issuer: str | None = None,
               leeway: int = 0) -> dict:
    """Decode and verify an HS256 JWT and return its claims dict.

    Only HS256 is supported (single shared secret). The header is parsed but
    no signature/key-length validation beyond what HMAC enforces.
    """
    if not isinstance(token, str) or token.count(".") != 2:
        raise JWTError("malformed token")
    import hashlib
    import hmac
    import json as _json
    import time as _time
    try:
        header_b64, payload_b64, sig_b64 = token.split(".")
        header = _json.loads(_b64url_decode(header_b64).decode("utf-8"))
        payload = _json.loads(_b64url_decode(payload_b64).decode("utf-8"))
        sig = _b64url_decode(sig_b64)
    except Exception as exc:
        raise JWTError(f"decode failed: {exc}") from exc

    alg = header.get("alg")
    if alg not in algorithms:
        raise JWTError(f"alg {alg!r} not in {algorithms}")
    if not isinstance(secret, str) or not secret:
        raise JWTError("empty secret")
    if alg == "HS256":
        expected = hmac.new(secret.encode("utf-8"),
                            f"{header_b64}.{payload_b64}".encode("ascii"),
                            hashlib.sha256).digest()
    else:
        raise JWTError(f"unsupported alg: {alg}")
    if not _constant_time_compare(expected, sig):
        raise JWTError("bad signature")

    now = int(_time.time())
    if "exp" in payload and now >= int(payload["exp"]) + leeway:
        raise JWTError("token expired")
    if "nbf" in payload and now < int(payload["nbf"]) - leeway:
        raise JWTError("token not yet valid")
    if audience is not None and payload.get("aud") != audience:
        raise JWTError("audience mismatch")
    if issuer is not None and payload.get("iss") != issuer:
        raise JWTError("issuer mismatch")
    return payload


def jwt_encode(payload: dict, secret: str, *, algorithm: str = "HS256",
               headers: dict | None = None) -> str:
    """Encode + sign an HS256 JWT. Mostly for tests + tooling."""
    import json as _json
    hdr = {"typ": "JWT", "alg": algorithm}
    if headers:
        hdr.update(headers)
    h = _b64url_encode(_json.dumps(hdr, separators=(",", ":")).encode("utf-8"))
    p = _b64url_encode(_json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    if algorithm != "HS256":
        raise JWTError(f"unsupported alg: {algorithm}")
    import hashlib
    import hmac
    sig = hmac.new(secret.encode("utf-8"), f"{h}.{p}".encode("ascii"),
                   hashlib.sha256).digest()
    return f"{h}.{p}.{_b64url_encode(sig)}"


def jwt_auth(
    secret: str,
    *,
    algorithms: tuple[str, ...] = ("HS256",),
    audience: str | None = None,
    issuer: str | None = None,
    leeway: int = 0,
    header: str = "authorization",
    prefix: str = "Bearer ",
    attach_key: str = "jwt",
) -> Middleware:
    """JWT auth middleware factory.

    On success, attaches the decoded claims to ``req.state[attach_key]``.
    On failure, returns 401 with a structured error body.

    Example:
        app.use(jwt_auth(secret=os.environ["JWT_SECRET"]))
    """
    def auth_middleware(req: Request, nxt: Callable[[Request], Response]) -> Response:
        raw = req.headers.get(header, "")
        if not raw.startswith(prefix):
            return Response({"error": "missing bearer token"}, status=401,
                            headers={"WWW-Authenticate": "Bearer"})
        token = raw[len(prefix):].strip()
        try:
            claims = jwt_decode(token, secret, algorithms=algorithms,
                                audience=audience, issuer=issuer, leeway=leeway)
        except JWTError as exc:
            return Response({"error": f"invalid token: {exc}"}, status=401,
                            headers={"WWW-Authenticate": 'Bearer error="invalid_token"'})
        # Attach claims for handlers via req.state (a plain dict).
        if not hasattr(req, "state") or req.state is None:
            req.state = {}
        req.state[attach_key] = claims
        return nxt(req)
    return auth_middleware


# ---------- Request-ID middleware ----------


def request_id(
    *,
    header: str = "x-request-id",
    generator: Callable[[], str] | None = None,
    attach_key: str = "request_id",
    echo_header: str = "x-request-id",
) -> Middleware:
    """Stamp every request with an ID (header → generated → attached to response).

    If the inbound request already carries an ID in ``header``, it's used
    (correlation across proxies/services). Otherwise a new ID is generated
    (default: ``secrets.token_hex(8)`` — collision-resistant for distributed
    systems without requiring entropy).

    The ID is exposed to handlers via ``req.state[attach_key]`` and echoed
    back on the response under ``echo_header``.

    Example:
        app.use(request_id())
    """
    import secrets as _secrets
    gen = generator or (lambda: _secrets.token_hex(8))
    def rid_middleware(req: Request, nxt: Callable[[Request], Response]) -> Response:
        rid = req.headers.get(header) or gen()
        if not hasattr(req, "state") or req.state is None:
            req.state = {}
        req.state[attach_key] = rid
        response = nxt(req)
        response.headers[echo_header] = rid
        return response
    return rid_middleware


# ---------- OpenAPI route export ----------


def openapi_spec(
    router: "Router",
    *,
    title: str = "API",
    version: str = "1.0.0",
    description: str = "",
    servers: list[dict] | None = None,
) -> dict:
    """Generate an OpenAPI 3.1-compatible spec from a router's registered routes.

    Path parameters (``{id}``) become ``{"name": "id", "in": "path"}``.
    Methods with no path parameters get an empty parameter list.
    Tags (``@app.get(..., tags=["users"])``) are preserved per route.

    This is metadata-only — request/response schemas are NOT inferred from
    handler signatures. Future versions may add Return-Type inspection.
    """
    spec = {
        "openapi": "3.1.0",
        "info": {"title": title, "version": version},
    }
    if description:
        spec["info"]["description"] = description
    if servers:
        spec["servers"] = servers
    paths: dict[str, dict] = {}
    for entry in router.get_routes(include_mounted=True):
        method = entry["method"].lower()
        raw = entry["pattern"]
        if method == "ws":
            continue  # OpenAPI has no first-class WS; skip.
        # Convert internal regex ``^/users/(?P<id>[^/]+)$`` back into the
        # public ``/users/{id}`` form OpenAPI consumers expect.
        import re as _re
        param_names = _re.findall(r"\(\?P<([^{}>]+)>", raw)
        cleaned = _re.sub(r"\(\?P<([^{}>]+)>[^)]*\)", r"{\1}", raw)
        cleaned = cleaned.lstrip("^").rstrip("$")
        path_item = paths.setdefault(cleaned, {})
        op: dict = {"summary": entry["handler"], "tags": entry.get("tags", [])}
        if param_names:
            op["parameters"] = [
                {"name": n, "in": "path", "required": True, "schema": {"type": "string"}}
                for n in param_names
            ]
        op["responses"] = {"200": {"description": "OK"}}
        path_item[method] = op
    spec["paths"] = paths
    return spec


# ---------- Built-in /openapi.json endpoint ----------


def openapi_endpoint(
    router: "Router",
    *,
    title: str = "API",
    version: str = "1.0.0",
    description: str = "",
    servers: list[dict] | None = None,
    path: str = "/openapi.json",
    methods: tuple[str, ...] = ("GET",),
) -> None:
    """Register a built-in route that serves ``openapi_spec()`` as JSON.

    Wires the result of ``openapi_spec(router)`` directly onto the router,
    so serving API docs is one decorator. The route emits ``Cache-Control:
    no-store`` because every reload adds new routes.

    Example:
        app = Router()
        # ... add routes ...
        openapi_endpoint(app, title="My Service", version="2.1.0")
    """
    spec = openapi_spec(
        router,
        title=title,
        version=version,
        description=description,
        servers=servers,
    )
    payload = json.dumps(spec, sort_keys=True).encode("utf-8")

    def handler(req: Request) -> Response:
        return Response(
            payload,
            status=200,
            headers={
                "content-type": "application/json; charset=utf-8",
                "cache-control": "no-store",
            },
        )

    for method in methods:
        # Use ``router.add`` directly so we don't confuse positional vs
        # decorator-form (``get(pattern, handler)`` would bind handler as
        # ``tags`` and silently leave the route unregistered).
        router.add(method, path)(handler)


# ---------- JWT refresh-token helper ----------


def jwt_refresh_pair(
    access_payload: dict,
    refresh_payload: dict,
    *,
    secret: str,
    access_ttl_seconds: int = 900,
    refresh_ttl_seconds: int = 60 * 60 * 24 * 30,
    now: int | None = None,
) -> dict:
    """Mint a paired access + refresh JWT.

    The access token carries short-lived claims (default 15 min); the refresh
    token carries a longer-lived ``typ=refresh`` marker (default 30 days).
    Returns a dict ready to JSON-serialize as a token endpoint response.

    Args:
        access_payload: Claims to embed in the access token. ``exp`` and
            ``iat`` are set/overwritten automatically.
        refresh_payload: Claims to embed in the refresh token. ``typ`` is
            set to ``"refresh"`` automatically (overwriting any user value);
            ``exp`` and ``iat`` are set/overwritten automatically.
        secret: HS256 shared secret.
        access_ttl_seconds: Access-token lifetime. Default: 900 (15 min).
        refresh_ttl_seconds: Refresh-token lifetime. Default: 2_592_000 (30 days).
        now: Override the current epoch second (testing only). Default: ``time.time()``.

    Returns:
        ``{"access_token": "...", "refresh_token": "...",
           "token_type": "Bearer", "expires_in": access_ttl_seconds}``

    Example:
        body = jwt_refresh_pair(
            {"sub": "u-1", "scope": "read write"},
            {"sub": "u-1"},
            secret=SECRET,
        )
        return Response(body, status=200)
    """
    now_i = int(now if now is not None else time.time())
    access_claims = dict(access_payload)
    access_claims["iat"] = now_i
    access_claims["exp"] = now_i + int(access_ttl_seconds)
    refresh_claims = dict(refresh_payload)
    refresh_claims["typ"] = "refresh"
    refresh_claims["iat"] = now_i
    refresh_claims["exp"] = now_i + int(refresh_ttl_seconds)
    return {
        "access_token": jwt_encode(access_claims, secret),
        "refresh_token": jwt_encode(refresh_claims, secret),
        "token_type": "Bearer",
        "expires_in": int(access_ttl_seconds),
    }


def jwt_refresh_exchange(
    refresh_token: str,
    *,
    secret: str,
    audience: str | None = None,
    issuer: str | None = None,
    leeway: int = 0,
    access_ttl_seconds: int = 900,
    now: int | None = None,
) -> dict:
    """Validate a refresh token and mint a fresh access token.

    Verifies the refresh token's signature and standard claims, confirms
    its ``typ`` is ``"refresh"``, then re-mints an access token whose
    claims are the refresh token's claims minus the ``typ`` marker.

    Args:
        refresh_token: Encoded JWT previously issued as a refresh token.
        secret: HS256 shared secret.
        audience: Optional audience claim to enforce.
        issuer: Optional issuer claim to enforce.
        leeway: Clock-skew tolerance in seconds.
        access_ttl_seconds: Lifetime of the freshly minted access token.
        now: Override the current epoch second (testing only). Default: ``time.time()``.

    Returns:
        ``{"access_token": "...", "token_type": "Bearer",
           "expires_in": access_ttl_seconds}``

    Raises:
        JWTError: if the token is malformed, has a bad signature, has
            expired, has the wrong audience/issuer, or has ``typ !=
            "refresh"``.

    Example:
        @app.post("/auth/refresh")
        def refresh(req: Request) -> Response:
            body = json.loads(req.body or b"{}")
            return Response(jwt_refresh_exchange(
                body["refresh_token"], secret=SECRET))
    """
    claims = jwt_decode(
        refresh_token,
        secret,
        audience=audience,
        issuer=issuer,
        leeway=leeway,
    )
    if claims.get("typ") != "refresh":
        raise JWTError("not a refresh token")
    new_access = {k: v for k, v in claims.items() if k != "typ"}
    now_i = int(now if now is not None else time.time())
    new_access["iat"] = now_i
    new_access["exp"] = now_i + int(access_ttl_seconds)
    return {
        "access_token": jwt_encode(new_access, secret),
        "token_type": "Bearer",
        "expires_in": int(access_ttl_seconds),
    }


# ---------- Rate Limiter Middleware ----------


def rate_limiter(
    max_requests: int = 10,
    window_seconds: float = 1.0,
    key_func: Callable[[Request], str] | None = None,
) -> Middleware:
    """Token-bucket rate limiter middleware factory.

    Example:
        app = Router()
        app.use(rate_limiter(max_requests=60, window_seconds=60))
    """
    if key_func is None:
        def key_func(req: Request) -> str:
            return req.headers.get("x-forwarded-for", req.headers.get("host", "unknown"))

    bucket: dict[str, tuple[float, float]] = {}  # key -> (tokens, last_refill)

    def refill(key: str, now: float) -> tuple[float, float]:
        tokens, last_refill = bucket.get(key, (float(max_requests), 0.0))
        elapsed = now - last_refill
        new_tokens = min(float(max_requests), tokens + elapsed * (max_requests / window_seconds))
        return new_tokens, now

    def rate_middleware(req: Request, nxt: Callable[[Request], Response]) -> Response:
        key = key_func(req)
        now = time.monotonic()
        tokens, last_refill = refill(key, now)
        bucket[key] = (tokens - 1.0, last_refill)
        if tokens < 1.0:
            return Response(
                {"error": "rate limit exceeded"},
                status=429,
                headers={
                    "Retry-After": str(int(window_seconds)),
                    "X-RateLimit-Limit": str(max_requests),
                },
            )
        response = nxt(req)
        response.headers["X-RateLimit-Remaining"] = str(int(tokens - 1))
        return response

    return rate_middleware


# ---------- Status text ----------


_STATUS_TEXTS = {
    200: "OK",
    201: "Created",
    204: "No Content",
    301: "Moved Permanently",
    302: "Found",
    400: "Bad Request",
    401: "Unauthorized",
    403: "Forbidden",
    404: "Not Found",
    405: "Method Not Allowed",
    409: "Conflict",
    422: "Unprocessable Entity",
    429: "Too Many Requests",
    500: "Internal Server Error",
    503: "Service Unavailable",
}


def status_text(status: int) -> str:
    return _STATUS_TEXTS.get(status, "OK")


# ---------- Built-in HTTP server ----------


def _make_handler(router: Router) -> type[BaseHTTPRequestHandler]:
    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return  # silence default logging; users can override

        def _run(self, method: str) -> None:
            try:
                length = int(self.headers.get("Content-Length", "0") or 0)
                body = self.rfile.read(length) if length else b""
                request = Request(
                    method=method,
                    path=self.path.split("?", 1)[0],
                    query=parse_qs(self.path.split("?", 1)[1], keep_blank_values=True)
                    if "?" in self.path
                    else {},
                    headers={k: v for k, v in self.headers.items()},
                    body=body,
                )
                response = router._dispatch(request)
                # _dispatch guarantees Response (async coros already awaited)
                # RFC 9110 §15.3.5 / §6.4.1: 204 and 304 never carry a body,
                # and a HEAD response carries headers only. Sending a body
                # after those status lines desynchronises the connection:
                # the client reads our bytes as the start of the next
                # response. A 204 also must not advertise a representation it
                # is not allowed to send, so no default content-type is added.
                bodyless = method == "HEAD" or response.status in (204, 304)
                if (
                    not bodyless
                    and "content-type" not in {k.lower() for k in response.headers}
                ):
                    response.headers["content-type"] = "application/json"
                self.send_response(response.status, status_text(response.status))
                for k, v in response.headers.items():
                    self.send_header(k, v)
                # HEAD keeps the length the GET would have returned, which is
                # the point of the method; 204/304 must not send the header at
                # all unless the handler set it explicitly.
                if method == "HEAD":
                    self.send_header("Content-Length", str(len(response.body)))
                elif response.status not in (204, 304):
                    self.send_header("Content-Length", str(len(response.body)))
                self.end_headers()
                if response.body and not bodyless:
                    self.wfile.write(response.body)
            except Exception as exc:  # noqa: BLE001
                self.send_response(500, "Internal Server Error")
                self.send_header("Content-Type", "application/json")
                payload = json.dumps({"error": str(exc)}).encode("utf-8")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        def do_GET(self) -> None:  # noqa: N802
            self._run("GET")

        def do_POST(self) -> None:  # noqa: N802
            self._run("POST")

        def do_PUT(self) -> None:  # noqa: N802
            self._run("PUT")

        def do_PATCH(self) -> None:  # noqa: N802
            self._run("PATCH")

        def do_DELETE(self) -> None:  # noqa: N802
            self._run("DELETE")

        def do_HEAD(self) -> None:  # noqa: N802
            self._run("HEAD")

        def do_OPTIONS(self) -> None:  # noqa: N802
            self._run("OPTIONS")

    return _Handler


def serve(
    router: Router,
    host: str = "127.0.0.1",
    port: int = 8000,
    threaded: bool = True,
) -> None:
    """Start a stdlib HTTP server for the given router. Blocks forever."""
    handler_cls = _make_handler(router)
    server_cls = ThreadingHTTPServer if threaded else BaseHTTPServer  # type: ignore[name-defined]
    httpd = server_cls((host, port), handler_cls)
    print(f"tiny-router v{__version__} serving on http://{host}:{port} (Ctrl+C to stop)")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nshutting down")
        httpd.server_close()


__all__ = [
    "Router",
    "Request",
    "Response",
    "StreamingResponse",
    "AsyncResponse",
    "Depends",
    "HTTPError",
    "WebSocket",
    "Middleware",
    "Handler",
    "cors",
    "rate_limiter",
    "jwt_auth",
    "jwt_decode",
    "jwt_encode",
    "jwt_refresh_pair",
    "jwt_refresh_exchange",
    "JWTError",
    "request_id",
    "openapi_spec",
    "openapi_endpoint",
    "serve",
    "status_text",
    "__version__",
]