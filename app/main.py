"""FastAPI app: the recruiter workbench and (from row 02 on) the simulators."""

from fastapi import FastAPI

from app.web import routes

app = FastAPI(title="Pragmati ATS prototype", version="0.1.0")
app.include_router(routes.router)
