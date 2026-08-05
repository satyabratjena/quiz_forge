"""QuizForge — 10 fresh MCQs from a textbook, never the same question twice."""

import os
from contextlib import asynccontextmanager

from dotenv import load_dotenv
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

load_dotenv()

from app import config, db  # noqa: E402  (config reads env, so import after load_dotenv)
from app.api.routes import router as api_router  # noqa: E402
from app.web.routes import router as web_router  # noqa: E402


@asynccontextmanager
async def lifespan(app: FastAPI):
    await db.init_pool()
    if os.getenv("QUIZFORGE_APPLY_SCHEMA") == "1":
        await db.apply_schema()
    yield
    await db.close_pool()


app = FastAPI(
    title="QuizForge",
    description=(
        "A RAG quiz platform for CBSE Class 9 and 10. Every session is 10 "
        "multiple-choice questions generated from a textbook, and a student "
        "never sees the same question twice."
    ),
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(SessionMiddleware, secret_key=config.SECRET_KEY, same_site="lax")

# Empty by default — the built-in frontend is same-origin. Set ALLOWED_ORIGINS
# when running a separate JS app against this API.
if config.ALLOWED_ORIGINS:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=config.ALLOWED_ORIGINS,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

app.mount(
    "/static", StaticFiles(directory=str(config.BASE_DIR / "static")), name="static"
)

app.include_router(api_router)
app.include_router(web_router)


@app.exception_handler(401)
async def unauthorised(request: Request, exc):
    """API callers get JSON; someone typing a URL gets sent to the start page."""
    if request.url.path.startswith("/api/"):
        return JSONResponse({"detail": getattr(exc, "detail", "Unauthorised")}, 401)
    return RedirectResponse("/", status_code=303)


@app.get("/healthz", include_in_schema=False)
async def healthz():
    return {"status": "ok"}
