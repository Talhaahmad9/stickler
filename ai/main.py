from typing import Literal

from fastapi import FastAPI
from pydantic import BaseModel

# No docs pages and no schema: only the website's server talks to this app.
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


class Health(BaseModel):
    status: Literal["ok"]


@app.get("/health")
def health() -> Health:
    return Health(status="ok")
