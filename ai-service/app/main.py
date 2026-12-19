import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.api.child_turn import router as child_turn_router
from app.api.health import router as health_router
from app.api.stt import router as stt_router
from app.api.teacher_analysis import router as teacher_analysis_router
from app.api.tts import router as tts_router
from app.stt import transcriber


@asynccontextmanager
async def lifespan(app: FastAPI):
    transcriber.load_model()
    yield


app = FastAPI(title="Virtual Student AI Service", version="0.0.1", lifespan=lifespan)


@app.middleware("http")
async def api_key_middleware(request: Request, call_next):
    """Require X-API-Key on all non-health endpoints when AI_SERVICE_API_KEY is set.

    Health endpoints (/internal/health*) are always open. If AI_SERVICE_API_KEY is
    not set (local dev), the check is skipped entirely.
    """
    api_key = os.environ.get("AI_SERVICE_API_KEY")
    if api_key and not request.url.path.startswith("/internal/health"):
        if request.headers.get("X-API-Key") != api_key:
            return JSONResponse(status_code=401, content={"detail": "Unauthorized"})
    return await call_next(request)


app.include_router(child_turn_router)
app.include_router(health_router)
app.include_router(stt_router)
app.include_router(tts_router)
app.include_router(teacher_analysis_router)
