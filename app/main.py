from contextlib import asynccontextmanager
import json
import logging
from pathlib import Path
import time
from collections import defaultdict, deque
from threading import Lock

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app.api import router
from app.mcp_server import mcp, mcp_app
from app.services import ServiceError

ROOT = Path(__file__).resolve().parents[1]
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("twiggy.access")


@asynccontextmanager
async def lifespan(_: FastAPI):
    async with mcp.session_manager.run():
        yield


app = FastAPI(title="Twiggy Genie", version="1.0.0", lifespan=lifespan)
app.include_router(router)
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")
templates = Jinja2Templates(directory=ROOT / "templates")
_rate_hits: dict[tuple[str, str], deque[float]] = defaultdict(deque)
_rate_lock = Lock()


@app.middleware("http")
async def limit_sensitive_routes(request: Request, call_next):
    path = request.url.path
    if request.method == "POST" and path in {"/api/auth/login", "/api/auth/signup", "/api/chat"}:
        client_ip = request.client.host if request.client else "unknown"
        key = (client_ip, path)
        now = time.monotonic()
        limit = 20 if path == "/api/chat" else 10
        with _rate_lock:
            hits = _rate_hits[key]
            while hits and now - hits[0] >= 60:
                hits.popleft()
            if len(hits) >= limit:
                return JSONResponse(status_code=429, content={"detail": "Too many requests. Please wait a minute and try again."}, headers={"Retry-After": "60"})
            hits.append(now)
    return await call_next(request)


@app.exception_handler(ServiceError)
async def service_error_handler(_: Request, exc: ServiceError):
    return JSONResponse(status_code=exc.status_code, content={"detail": {"code": exc.code, "message": exc.message}})


@app.exception_handler(RequestValidationError)
async def validation_error_handler(_: Request, exc: RequestValidationError):
    # Exclude submitted values so invalid passwords/tokens never echo into logs or responses.
    errors = [{"loc": list(error.get("loc", [])), "msg": error.get("msg", "Invalid input"), "type": error.get("type", "value_error")} for error in exc.errors()]
    return JSONResponse(status_code=422, content={"detail": errors})


@app.middleware("http")
async def structured_access_log(request: Request, call_next):
    started = time.perf_counter()
    response = await call_next(request)
    logger.info(json.dumps({
        "event": "http_request",
        "method": request.method,
        "path": request.url.path,
        "status_code": response.status_code,
        "duration_ms": round((time.perf_counter() - started) * 1000),
    }, separators=(",", ":")))
    return response


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/", response_class=HTMLResponse)
def home(request: Request):
    return templates.TemplateResponse(request, "index.html", {})


# Mount last: API and page routes above retain precedence, while the MCP SDK
# owns /mcp and its protected-resource metadata path.
app.mount("/", mcp_app)

