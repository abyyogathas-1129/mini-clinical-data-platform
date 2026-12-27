"""The query API as a small web service. Interactive documentation is at /docs."""

from pathlib import Path
from typing import Literal

from fastapi import FastAPI

from .query import Answer, Question, Store


def create_app(store_path: Path) -> FastAPI:
    store = Store(store_path)
    app = FastAPI(title="Mini Clinical Data Platform", description="Counts of patients. Never records.")

    @app.post("/count", response_model=Answer)
    def count(question: Question) -> Answer:
        return store.ask(question)

    @app.get("/counts/{kind}")
    def counts(kind: Literal["diagnosis", "drug", "lab"]) -> list[dict]:
        return store.counts(kind)

    return app
