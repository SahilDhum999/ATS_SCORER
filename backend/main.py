
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.core.config import (
    ALLOWED_ORIGINS,
    APP_DESCRIPTION,
    APP_TITLE,
    APP_VERSION,
    SPACY_MODEL_PRIMARY,
    SPACY_MODEL_SECONDARY,
)

from backend.api.routes import router

logger = logging.getLogger("ats_resume_scorer")


@asynccontextmanager
async def lifespan(app: FastAPI):

    logger.info("Starting ATS Resume Analyzer API...")

    # Load spaCy model
    import spacy

    logger.info(f"Loading spaCy model: {SPACY_MODEL_PRIMARY}")

    try:
        app.state.nlp = spacy.load(SPACY_MODEL_PRIMARY)
        logger.info(f"Loaded {SPACY_MODEL_PRIMARY}")

    except OSError:
        logger.warning(
            f"{SPACY_MODEL_PRIMARY} not found. "
            f"Using {SPACY_MODEL_SECONDARY}"
        )

        app.state.nlp = spacy.load(SPACY_MODEL_SECONDARY)

    # Sentence Transformer will be loaded only when needed
    app.state.embedder = None

    logger.info("API startup completed.")

    yield

    logger.info("Shutting down ATS Resume Analyzer API.")


app = FastAPI(
    title=APP_TITLE,
    description=APP_DESCRIPTION,
    version=APP_VERSION,
    lifespan=lifespan,
    docs_url="/docs",
    redoc_url="/redoc",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(router)


@app.get("/")
async def root():
    return {
        "name": "ATS Resume Analyzer API",
        "version": "2.0.0",
        "status": "running",
    }


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "backend.main:app",
        host="0.0.0.0",
        port=8000,
        reload=True,
    )
