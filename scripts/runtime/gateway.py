#!/usr/bin/env python3
"""Select isolated ComfyUI backends from workflows; unload only on request."""

from __future__ import annotations

import argparse
import asyncio
from contextlib import asynccontextmanager
import fcntl
import ipaddress
import json
from pathlib import Path
from urllib.parse import urlsplit

from aiohttp import ClientError, ClientSession, ClientTimeout, WSMsgType, web

from scheduler import Scheduler

SCHEDULER_KEY = web.AppKey("scheduler", Scheduler)
SESSION_KEY = web.AppKey("session", ClientSession)
CONTROL_KEY = web.AppKey("control", asyncio.Lock)

HOP_HEADERS = {"authorization", "connection", "content-length", "host", "keep-alive", "origin", "proxy-authenticate",
               "proxy-authorization", "te", "trailer", "transfer-encoding", "upgrade"}


@asynccontextmanager
async def runtime_lock(request: web.Request):
    async with request.app[CONTROL_KEY]:
        directory = request.app[SCHEDULER_KEY].root / "locks"
        directory.mkdir(parents=True, exist_ok=True)
        with (directory / "manual-control.lock").open("a") as lock:
            while True:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    await asyncio.sleep(0.1)
            try:
                yield
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)


def is_loopback(host: str | None) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host or "").is_loopback
    except ValueError:
        return False


def reject_cross_origin(request: web.Request) -> None:
    """Keep other websites from queueing work through the user's browser.

    Origin is removed before relaying, so ComfyUI's own check cannot see it.
    Requests without browser headers (batch scripts, curl) stay allowed.
    """
    if request.method in ("GET", "HEAD", "OPTIONS") and "Upgrade" not in request.headers:
        return
    site = request.headers.get("Sec-Fetch-Site")
    if site == "cross-site":
        raise web.HTTPForbidden(text="Cross-site request refused")
    origin = request.headers.get("Origin")
    # A tunnel may rewrite Host, so trust the browser's own verdict when present.
    if origin and site is None:
        try:
            origin_netloc = urlsplit(origin).netloc.lower()
            host = urlsplit(f"//{request.host}").hostname
        except ValueError as exc:
            raise web.HTTPForbidden(text="Invalid Origin or Host") from exc
        if is_loopback(host) and origin_netloc != request.host.lower():
            raise web.HTTPForbidden(text="Cross-origin request refused")


def as_dict(value) -> dict:
    return value if isinstance(value, dict) else {}


def identify_prompt(prompt: dict, models: dict[str, dict]) -> str | None:
    if not isinstance(prompt, dict) or not isinstance(prompt.get("prompt"), dict):
        raise ValueError("Expected a prompt object")
    extra = as_dict(prompt.get("extra_data"))
    workflow = as_dict(as_dict(extra.get("extra_pnginfo")).get("workflow"))
    explicit = extra.get("qwen_model_id") or as_dict(workflow.get("extra")).get("qwen_model_id")
    if explicit is not None and not isinstance(explicit, str):
        raise ValueError("qwen_model_id must be a string")
    nodes = prompt.get("prompt", {})
    files, types = set(), set()
    serialized = json.dumps(nodes, ensure_ascii=False)
    for model_id, config in models.items():
        if config["runtime_type"] != "comfyui":
            continue
        signatures = config.get("signatures", {})
        if any(as_dict(node).get("class_type") in signatures.get("node_types", []) for node in nodes.values()):
            types.add(model_id)
        if any(name in serialized for name in signatures.get("model_files", [])):
            files.add(model_id)
    if files:
        if len(files) != 1:
            raise ValueError("Workflow references multiple isolated models")
        return next(iter(files))
    if explicit:
        if explicit not in models or models[explicit]["runtime_type"] != "comfyui":
            raise ValueError(f"Workflow model is not installed: {explicit}")
        return explicit
    return next(iter(types)) if len(types) == 1 else None


async def activate(request: web.Request, model_id: str) -> dict:
    scheduler: Scheduler = request.app[SCHEDULER_KEY]
    current = scheduler.active_model()
    if current and current != model_id:
        if (await asyncio.to_thread(scheduler.status, current))["state"] == "RUNNING":
            raise web.HTTPConflict(text=f"Queue is busy: {current}")
    try:
        return await scheduler.start(model_id)
    except ValueError as exc:
        raise web.HTTPBadRequest(text=str(exc)) from exc
    except (OSError, RuntimeError) as exc:
        raise web.HTTPServiceUnavailable(text=str(exc)) from exc


def headers_for_upstream(headers) -> dict[str, str]:
    return {k: v for k, v in headers.items() if k.lower() not in HOP_HEADERS}


async def selected_model(request: web.Request) -> str:
    scheduler: Scheduler = request.app[SCHEDULER_KEY]
    model_id = scheduler.active_model()
    # A backend that is busy loading weights may not answer HTTP for a while.
    # Relay to it anyway and let the request wait instead of failing.
    if model_id and await asyncio.to_thread(scheduler.accepting, model_id):
        return model_id
    # A backend is needed to display the editor even before a workflow is opened.
    # Starting it does not queue inference or load model weights.
    async with runtime_lock(request):
        model_id = scheduler.active_model() or next(
            (name for name, model in scheduler.models.items() if model["runtime_type"] == "comfyui"), None)
        if model_id is None:
            raise web.HTTPConflict(text="No installed ComfyUI model; run the model setup first")
        await activate(request, model_id)
    return model_id


async def relay_websocket(request: web.Request, port: int) -> web.WebSocketResponse:
    session: ClientSession = request.app[SESSION_KEY]
    protocols = tuple(p.strip() for p in request.headers.get("Sec-WebSocket-Protocol", "").split(",") if p.strip())
    headers = {k: v for k, v in headers_for_upstream(request.headers).items()
               if not k.lower().startswith("sec-websocket-")}
    try:
        backend = await session.ws_connect(
            f"http://127.0.0.1:{port}{request.rel_url}", headers=headers,
            protocols=protocols, max_msg_size=0,
        )
    except (ClientError, asyncio.TimeoutError) as exc:
        raise web.HTTPBadGateway(text="Backend WebSocket unavailable") from exc
    browser = web.WebSocketResponse(protocols=protocols, max_msg_size=0)
    await browser.prepare(request)

    async def forward(source, destination) -> None:
        async for message in source:
            if message.type == WSMsgType.TEXT:
                await destination.send_str(message.data)
            elif message.type == WSMsgType.BINARY:
                await destination.send_bytes(message.data)
            elif message.type in (WSMsgType.CLOSE, WSMsgType.ERROR):
                break

    tasks = {asyncio.create_task(forward(browser, backend)),
             asyncio.create_task(forward(backend, browser))}
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await backend.close()
        await browser.close()
    return browser


async def relay_http(request: web.Request, port: int) -> web.StreamResponse:
    session: ClientSession = request.app[SESSION_KEY]
    async def body():
        async for chunk in request.content.iter_chunked(1024 * 1024):
            yield chunk
    headers = headers_for_upstream(request.headers)
    data = body() if request.can_read_body else None
    if request.content_length is not None:
        headers['Content-Length'] = str(request.content_length)
    elif request.can_read_body and request.content_type in {'application/json', 'multipart/form-data'}:
        # An outer proxy may send chunked JSON or multipart uploads. VNCCS
        # requires Content-Length for both capture sync and SAM image imports.
        # Read within this app's size limit so aiohttp can set the actual length.
        data = await request.read()
    try:
        async with session.request(
            request.method, f"http://127.0.0.1:{port}{request.rel_url}",
            headers=headers,
            data=data,
            allow_redirects=False,
        ) as upstream:
            response = web.StreamResponse(status=upstream.status, reason=upstream.reason)
            for key, value in upstream.headers.items():
                if key.lower() not in HOP_HEADERS:
                    response.headers.add(key, value)
            await response.prepare(request)
            async for chunk in upstream.content.iter_chunked(1024 * 1024):
                await response.write(chunk)
            await response.write_eof()
            return response
    except (ClientError, asyncio.TimeoutError) as exc:
        raise web.HTTPBadGateway(text="Backend unavailable") from exc


async def handle(request: web.Request) -> web.StreamResponse:
    reject_cross_origin(request)
    scheduler: Scheduler = request.app[SCHEDULER_KEY]
    scheduler.load_registry()
    # ComfyUI's browser client prefixes API requests with /api. Match both
    # forms here, but retain the original URL when proxying to the backend.
    path = request.path[4:] if request.path.startswith("/api/") else request.path
    if path == "/runtime/healthz":
        return web.json_response({"registered": list(scheduler.models)})
    if path == "/runtime/frontend.js":
        return web.FileResponse(Path(__file__).with_name("frontend.js"),
                                headers={"Cache-Control": "no-store"})
    if path == "/runtime/select" and request.method == "POST":
        try:
            data = await request.json()
        except ValueError as exc:
            raise web.HTTPBadRequest(text="Expected JSON") from exc
        if not isinstance(data, dict) or not isinstance(data.get("model_id"), str):
            raise web.HTTPBadRequest(text="Expected a model_id string")
        async with runtime_lock(request):
            target = await activate(request, data.get("model_id"))
        return web.json_response({"model_id": target["model_id"], "port": target["port"]})
    if path == "/runtime/models":
        models = {name: model for name, model in scheduler.models.items()
                  if model["runtime_type"] == "comfyui"}
        states = await asyncio.gather(*(asyncio.to_thread(scheduler.status, name) for name in models))
        return web.json_response({name: {**state, "signatures": model.get("signatures", {})}
                                  for (name, model), state in zip(models.items(), states)})
    if path == "/runtime/current":
        return web.json_response({"model_id": scheduler.active_model()})
    if path == "/prompt" and request.method == "POST":
        body = await request.read()
        try:
            payload = json.loads(body)
            model_id = identify_prompt(payload, scheduler.models)
        except ValueError as exc:
            raise web.HTTPBadRequest(text=str(exc)) from exc
        if model_id is None:
            raise web.HTTPConflict(text="Cannot identify workflow model; set extra.qwen_model_id")
        async with runtime_lock(request):
            target = await activate(request, model_id)
            # Bounded, because the control lock is held until the job is queued.
            try:
                async with request.app[SESSION_KEY].post(
                    f"http://127.0.0.1:{target['port']}/prompt", data=body,
                    headers={"Content-Type": "application/json"},
                    timeout=ClientTimeout(total=300),
                ) as upstream:
                    return web.Response(body=await upstream.read(), status=upstream.status,
                                        content_type=upstream.content_type)
            except (ClientError, asyncio.TimeoutError) as exc:
                raise web.HTTPBadGateway(text="Backend unavailable") from exc
    model_id = await selected_model(request)
    target = scheduler.models[model_id]
    if path == "/extensions":
        try:
            async with request.app[SESSION_KEY].get(
                f"http://127.0.0.1:{target['port']}{request.rel_url}"
            ) as upstream:
                if upstream.status != 200:
                    raise web.HTTPBadGateway(text="Backend extension list unavailable")
                extensions = await upstream.json()
        except (ClientError, asyncio.TimeoutError) as exc:
            raise web.HTTPBadGateway(text="Backend unavailable") from exc
        return web.json_response([*extensions, "/runtime/frontend.js"],
                                 headers={"Cache-Control": "no-store"})
    if request.headers.get("Upgrade", "").lower() == "websocket":
        return await relay_websocket(request, target["port"])
    return await relay_http(request, target["port"])


async def app_context(app: web.Application):
    app[CONTROL_KEY] = asyncio.Lock()
    app[SESSION_KEY] = ClientSession(
        # Uploads, downloads and node routes may run for longer than five minutes.
        auto_decompress=False, timeout=ClientTimeout(total=None, sock_connect=30))
    yield
    await app[SESSION_KEY].close()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--port", type=int, default=8188)
    args = parser.parse_args()
    app = web.Application(client_max_size=100 * 1024 * 1024)
    app[SCHEDULER_KEY] = Scheduler(args.root)
    app.cleanup_ctx.append(app_context)
    app.router.add_route("*", "/{tail:.*}", handle)
    web.run_app(app, host="127.0.0.1", port=args.port)


if __name__ == "__main__":
    main()
