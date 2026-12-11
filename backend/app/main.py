import logging
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from dotenv import load_dotenv
from pathlib import Path

from app.core.logging_config import configure_logging
from app.core.out_of_pages import OutOfPagesError, out_of_pages_handler




env_path = Path(__file__).resolve().parent.parent / ".env"
load_dotenv(dotenv_path=env_path)




configure_logging()

logger = logging.getLogger(__name__)
logger.info("Starting OnlineDocTranslator API")





def _log_libreoffice_status():
    import shutil
    for binname in ("soffice", "libreoffice"):
        path = shutil.which(binname)
        if path:
            logger.info(
                "✅ LibreOffice available for DOCX→PDF: %s -> %s",
                binname,
                path,
            )
            return
    logger.warning(
        "⚠️  LibreOffice NOT on PATH — PDF export will fall back to "
        "ReportLab (PDF will visually drift from DOCX). Add "
        "`libreoffice` + `libreoffice-writer` to the apt-get install "
        "line in backend/Dockerfile (or nixpacks.toml aptPkgs if "
        "using Nixpacks)."
    )


_log_libreoffice_status()






def _ensure_schema_columns():
    try:
        from sqlalchemy import text
        from app.database import engine

        STATEMENTS = [


            (
                "ALTER TABLE translation_projects "
                "ADD COLUMN IF NOT EXISTS certification_template_id UUID "
                "REFERENCES certifications(id) ON DELETE SET NULL"
            ),


            (
                "ALTER TABLE teams "
                "ADD COLUMN IF NOT EXISTS stamp_s3_key VARCHAR"
            ),
            (
                "ALTER TABLE teams "
                "ADD COLUMN IF NOT EXISTS stamp_alignment VARCHAR "
                "DEFAULT 'right' NOT NULL"
            ),
            (
                "ALTER TABLE teams "
                "ADD COLUMN IF NOT EXISTS address VARCHAR"
            ),


            (
                "ALTER TABLE translation_projects "
                "ADD COLUMN IF NOT EXISTS authored_docx_s3_key VARCHAR"
            ),
            (
                "ALTER TABLE translation_projects "
                "ADD COLUMN IF NOT EXISTS edited_html TEXT"
            ),
        ]
        with engine.begin() as conn:
            for stmt in STATEMENTS:
                try:
                    conn.execute(text(stmt))
                except Exception as e:
                    logger.warning(
                        "Schema guard statement skipped: %s (%s)",
                        stmt[:80],
                        e,
                    )
        logger.info("Schema drift guard OK")
    except Exception as e:
        logger.warning("Schema drift guard failed (continuing): %s", e)


_ensure_schema_columns()





def sentry_scrub(event, hint):
    """Drops request bodies, cookies and auth headers from a Sentry event."""
    request = event.get("request")
    if isinstance(request, dict):
        request.pop("data", None)
        request.pop("cookies", None)
        headers = request.get("headers")
        if isinstance(headers, dict):
            for name in list(headers):
                if name.lower() in ("authorization", "cookie", "x-api-key"):
                    headers[name] = "[Filtered]"
    event.pop("user", None)
    return event


try:
    from app.config import settings as _bootstrap_settings

    if getattr(_bootstrap_settings, "SENTRY_DSN", None):
        import sentry_sdk
        from sentry_sdk.integrations.fastapi import FastApiIntegration

        sentry_sdk.init(
            dsn=_bootstrap_settings.SENTRY_DSN,
            traces_sample_rate=_bootstrap_settings.SENTRY_TRACES_SAMPLE_RATE,
            environment=_bootstrap_settings.environment,
            integrations=[FastApiIntegration()],
            # Documents, translations and emails must not leave in error reports.
            send_default_pii=False,
            include_local_variables=False,
            max_request_body_size="never",
            before_send=sentry_scrub,
        )
        logger.info(
            "Sentry initialised (env=%s)", _bootstrap_settings.environment
        )
except Exception as _e:

    logger.warning("Sentry init skipped: %s", _e)




app = FastAPI(title="OnlineDocTranslator API")

from app.services import ai_usage as _ai_usage

_ai_usage.install_hooks()
app.middleware("http")(_ai_usage.attribution_middleware)




from app.config import settings as _settings

if _settings.environment.lower() == "production" and "localhost" in _settings.FRONTEND_URL:
    logger.error("FRONTEND_URL is %s in production: emailed and client links will point at localhost", _settings.FRONTEND_URL)

app.add_middleware(
    CORSMiddleware,
    allow_origins=_settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Document-Version", "Content-Disposition", "X-Total-Count"],
)





# The editor embeds the source preview, so the app's own origin (FRONTEND_URL) must be allowed to frame it.
_PREVIEW_FRAME_ANCESTORS = "frame-ancestors " + " ".join(
    o for o in dict.fromkeys(["'self'", _settings.frontend_origin, *_settings.cors_origins, "http://localhost:3000"]) if o
)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")








    path = request.url.path
    is_preview = "/preview/source" in path
    if is_preview:
        response.headers["Content-Security-Policy"] = _PREVIEW_FRAME_ANCESTORS
    else:
        response.headers.setdefault("X-Frame-Options", "DENY")

    response.headers.setdefault(
        "Referrer-Policy", "strict-origin-when-cross-origin"
    )
    response.headers.setdefault(
        "Permissions-Policy", "geolocation=(), microphone=(), camera=()"
    )
    if _settings.environment.lower() == "production":
        response.headers.setdefault(
            "Strict-Transport-Security",
            "max-age=63072000; includeSubDomains",
        )
    return response





app.add_exception_handler(OutOfPagesError, out_of_pages_handler)


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    logger.exception("Unhandled application error")
    return JSONResponse(
        status_code=500,
        content={"detail": "Internal server error"},
    )







@app.get("/health")
def health_check():
    return {"status": "ok"}


@app.get("/health/ready")
def health_ready():
    from sqlalchemy import text
    from app.database import engine

    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as e:
        logger.warning("Readiness probe failed: %s", e)
        return JSONResponse(
            status_code=503,
            content={"status": "db_unavailable", "detail": str(e)},
        )
    return {"status": "ready"}





from app.routers import stripe
from app.routers import subscription
from app.routers import auth
from app.routers import project
from app.routers import document
from app.routers import document_media
from app.routers import settings as settings_router
from app.routers import billing
from app.routers import export
from app.routers import glossary
from app.routers import translation_memory
from app.routers import members
from app.routers import certifications
from app.routers import ws
from app.routers import learning as learning_router
from app.routers import usage as usage_router
from app.routers import batches as batches_router
from app.routers import review as review_router
from app.routers import saved_instructions as saved_instructions_router
from app.routers import delivery_links as delivery_links_router
from app.routers import stripe_connect as stripe_connect_router
from app.routers import notifications as notifications_router
from app.routers import media as media_router
from app.routers import support as support_router

app.include_router(settings_router.router)
app.include_router(stripe.router)
app.include_router(subscription.router)
app.include_router(auth.router)
app.include_router(document.router)
app.include_router(document_media.router)
app.include_router(project.router)
app.include_router(billing.router)
app.include_router(export.router)
app.include_router(glossary.router)
app.include_router(translation_memory.router)
app.include_router(members.router)
app.include_router(certifications.router)
app.include_router(ws.router)
app.include_router(learning_router.router)
app.include_router(usage_router.router)
app.include_router(batches_router.router)
app.include_router(review_router.router)
app.include_router(saved_instructions_router.router)
app.include_router(delivery_links_router.router)
app.include_router(delivery_links_router.public_router)
app.include_router(stripe_connect_router.router)
app.include_router(notifications_router.router)
app.include_router(media_router.router)
app.include_router(support_router.router)

logger.info("All routers registered successfully")







import asyncio
import os
import threading
from app.services.watchdog import recover_stalled_jobs
from app.services.learning import process_pending as process_pending_learning
from app.services.template_upload import purge_expired as purge_template_uploads
from app.services.delivery_links import purge_expired_files as purge_delivery_files
from app.services.notifications import purge_old_read as purge_old_notifications
from app.services.document_retention import run_if_due as purge_expired_documents
from app.services.onboarding_emails import run_if_due as send_onboarding_emails

WATCHDOG_INTERVAL_SECONDS = 60


async def _watchdog_loop():
    while True:
        try:
            # Off the event loop: a slow or unreachable database would stall every request.
            await asyncio.to_thread(recover_stalled_jobs)
        except Exception:
            logger.exception("Watchdog cycle errored")
        try:
            # Off the event loop: it can make a model call.
            await asyncio.to_thread(process_pending_learning)
        except Exception:
            logger.exception("Learning cycle errored")
        try:
            await asyncio.to_thread(purge_template_uploads)
        except Exception:
            logger.exception("Template upload cleanup errored")
        try:
            await asyncio.to_thread(purge_delivery_files)
        except Exception:
            logger.exception("Delivery link cleanup errored")
        try:
            await asyncio.to_thread(purge_old_notifications)
        except Exception:
            logger.exception("Notification cleanup errored")
        try:
            await asyncio.to_thread(purge_expired_documents)
        except Exception:
            logger.exception("Document retention errored")
        try:
            await asyncio.to_thread(send_onboarding_emails)
        except Exception:
            logger.exception("Onboarding emails errored")
        await asyncio.sleep(WATCHDOG_INTERVAL_SECONDS)


def _run_worker_in_thread():
    """Run the Postgres-backed translation worker in a daemon thread.

    On Railway (single service) we want one process that serves HTTP
    AND processes the translation queue. The worker uses a blocking
    `while True` poll loop with `time.sleep`, so we put it in its own
    thread to keep the asyncio event loop free.

    Disable by setting RUN_WORKER_INLINE=0 if you ever want to split
    web and worker into separate Railway services.
    """
    try:
        from app.workers.sqs_worker import start_worker
        logger.info("🛠️  Starting in-process translation worker thread")
        start_worker()
    except Exception:
        logger.exception("In-process worker crashed")


@app.on_event("startup")
async def _start_watchdog():




    asyncio.create_task(_watchdog_loop())
    logger.info(
        "Watchdog scheduled every %ss", WATCHDOG_INTERVAL_SECONDS
    )





    if os.getenv("RUN_WORKER_INLINE", "1") != "0":
        t = threading.Thread(
            target=_run_worker_in_thread,
            name="translation-worker",
            daemon=True,
        )
        t.start()
        logger.info("Translation worker thread started")
    else:
        logger.info(
            "RUN_WORKER_INLINE=0 — skipping in-process worker"
        )
