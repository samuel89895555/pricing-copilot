"""
FastAPI 后端。

启动:  uvicorn app.main:app --reload
然后打开 http://127.0.0.1:8000
"""

from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import agent, db, i18n
from .auth import USERS, get_user

WEB_DIR = Path(__file__).resolve().parent.parent / "web"

app = FastAPI(title="Pricing Copilot (prototype)")

# 允许 Chrome 插件的侧边栏调用本地后端。
# 只放行 chrome-extension:// 来源, 不是对整个互联网开放。
app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r"chrome-extension://.*",
    allow_methods=["POST", "GET"],
    allow_headers=["Content-Type"],
)


class Ask(BaseModel):
    question: str = Field(min_length=1, max_length=1000)
    user_id: str = Field(default="analyst_de", max_length=50)
    lang: str = Field(default="zh", max_length=8)


@app.on_event("startup")
def _startup():
    db.build_db()


@app.get("/api/users")
def list_users():
    return [
        {
            "user_id": u.user_id,
            "display_name": u.display_name,
            "role": u.role,
            "countries": list(u.countries),
            "can_see_cost": u.can_see_cost,
        }
        for u in USERS.values()
    ]


@app.get("/api/meta")
def meta():
    return {
        "months": db.available_months(),
        "categories": db.categories(),
        "backend": agent.backend_name(),
        "languages": i18n.languages(),
        "examples": {c: i18n.examples(c) for c in i18n.lang_codes()},
    }


@app.post("/api/chat")
def chat(req: Ask):
    user = get_user(req.user_id)
    return agent.answer(user, req.question, req.lang)


@app.get("/")
def index():
    return FileResponse(WEB_DIR / "index.html")


app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")
