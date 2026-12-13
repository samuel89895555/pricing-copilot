"""
FastAPI 后端。

启动:  uvicorn app.main:app --reload
然后打开 http://127.0.0.1:8000
"""

from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import agent, db
from .auth import USERS, get_user

WEB_DIR = Path(__file__).resolve().parent.parent / "web"

app = FastAPI(title="Pricing Copilot (prototype)")


class Ask(BaseModel):
    question: str = Field(min_length=1, max_length=1000)
    user_id: str = Field(default="analyst_de", max_length=50)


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
        "examples": [
            "为什么 11 月德国摄像头类的毛利下降了？",
            "这个月有哪些价格异常？",
            "12% 的额外折扣需要谁批准？",
            "KP-10007 的价格和毛利是多少？",
            "成本涨了之后多久必须调价？",
        ],
    }


@app.post("/api/chat")
def chat(req: Ask):
    user = get_user(req.user_id)
    return agent.answer(user, req.question)


@app.get("/")
def index():
    return FileResponse(WEB_DIR / "index.html")


app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")
