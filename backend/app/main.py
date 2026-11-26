import asyncio
import sys
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api.routes import router
from app.config import get_settings
from app.database import Base, engine
from app.security import _fernet
from app.services.monitoring import notification_loop, polling_loop, retention_loop
from app import models  # noqa: F401


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings = get_settings()
    _fernet()
    if settings.database_url.startswith("sqlite:////"):
        Path(settings.database_url.removeprefix("sqlite:////")).parent.mkdir(
            parents=True, exist_ok=True
        )
    Base.metadata.create_all(engine)
    stop = asyncio.Event()
    tasks = []
    if settings.app_environment != "test":
        tasks = [
            asyncio.create_task(polling_loop(stop), name="printer-polling"),
            asyncio.create_task(notification_loop(stop), name="discord-notifications"),
            asyncio.create_task(retention_loop(stop), name="history-retention"),
        ]
    yield
    stop.set()
    await asyncio.gather(*tasks, return_exceptions=True)


app = FastAPI(title="Printer Watcher", version="1.0.0", lifespan=lifespan)
app.include_router(router)


@app.exception_handler(RequestValidationError)
async def validation_error(_request: Request, exc: RequestValidationError):
    errors = exc.errors()
    message = "Request data is invalid"
    for error in errors:
        if "address" in error.get("loc", ()):
            message = "Use an IPv4 address in a configured printer network"
            break
        if (
            "name" in error.get("loc", ())
            and "empty" in error.get("msg", "").casefold()
        ):
            message = "Printer name cannot be empty"
            break
    details = [
        {
            "loc": list(error.get("loc", [])),
            "message": error.get("msg", "Invalid value"),
            "type": error.get("type", "validation_error"),
        }
        for error in errors
    ]
    return JSONResponse(
        status_code=422,
        content={
            "error": {
                "code": "VALIDATION_ERROR",
                "message": message,
                "details": details,
            }
        },
    )


@app.middleware("http")
async def response_security(request: Request, call_next):
    if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
        origin = request.headers.get("origin")
        if origin:
            expected = f"{request.url.scheme}://{request.headers.get('host', '')}"
            dev_origins = {
                item.strip().rstrip("/")
                for item in get_settings().trusted_origins.split(",")
            }
            dev_origin_allowed = (
                get_settings().app_environment in {"development", "test"}
                and origin.rstrip("/") in dev_origins
            )
            if origin.rstrip("/") != expected.rstrip("/") and not dev_origin_allowed:
                return JSONResponse(
                    status_code=403,
                    content={
                        "error": {
                            "code": "CROSS_ORIGIN_REQUEST",
                            "message": "Cross-origin changes are not allowed",
                        }
                    },
                )
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'"
    )
    return response


static_dir = (
    Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2])) / "static"
)


@app.get("/", include_in_schema=False)
def frontend_index():
    index = static_dir / "index.html"
    if index.exists():
        return FileResponse(index)
    return {"name": "Printer Watcher", "status": "frontend build is not installed"}


if static_dir.exists():
    app.mount("/assets", StaticFiles(directory=static_dir / "assets"), name="assets")
