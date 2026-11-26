"""PrinterOk (3D HUB AI OS engine) — FastAPI entry point. Run: python -m uvicorn app.main:app --reload"""
from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import config, db, seed
from .api import admin, router, supplier, tg_router


@asynccontextmanager
async def lifespan(_app: FastAPI):
    db.init_db()
    seed.seed()
    yield


app = FastAPI(title="PrinterOk API", version="1.0.0", lifespan=lifespan, docs_url="/api/docs", openapi_url="/api/openapi.json")


@app.middleware("http")
async def guards(request: Request, call_next):
    # CSRF: state-changing API calls must come from our SPA (custom header can't be sent cross-site without CORS).
    path = request.url.path
    if (path.startswith("/api/") and request.method not in ("GET", "HEAD", "OPTIONS")
            and not path.startswith("/api/v1/telegram/") and request.headers.get("x-hub-client") != "1"):
        return JSONResponse({"detail": "missing X-Hub-Client header"}, status_code=403)
    resp = await call_next(request)
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    if not path.startswith("/api/docs"):
        resp.headers.setdefault("Content-Security-Policy",
                                "default-src 'self'; img-src 'self' https: data:; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
                                "font-src 'self' https://fonts.gstatic.com; script-src 'self'; connect-src 'self'; frame-ancestors 'none'")
    if path.startswith("/api/"):
        resp.headers.setdefault("Cache-Control", "no-store")
    return resp


app.include_router(router)
app.include_router(admin)
app.include_router(supplier)
app.include_router(tg_router)

app.mount("/static", StaticFiles(directory=config.WEB_DIR), name="static")
if config.PRODUCT_PHOTOS_DIR.exists():
    app.mount("/media/products", StaticFiles(directory=config.PRODUCT_PHOTOS_DIR), name="product_photos")
(config.MEDIA_DIR / "uploads").mkdir(parents=True, exist_ok=True)
app.mount("/media/uploads", StaticFiles(directory=config.MEDIA_DIR / "uploads"), name="media_uploads")


@app.get("/{full_path:path}", include_in_schema=False)
def spa(full_path: str):
    if full_path.startswith(("api/", "static/", "media/")):
        return JSONResponse({"detail": "Not Found"}, status_code=404)
    return FileResponse(config.WEB_DIR / "index.html", headers={"Cache-Control": "no-cache"})
