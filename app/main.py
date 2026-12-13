"""
FastAPI 后端。

启动:  uvicorn app.main:app --reload
然后打开 http://127.0.0.1:8000
"""

import os
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import agent, db, i18n
from .auth import USERS, get_user

ROOT = Path(__file__).resolve().parent.parent
WEB_DIR = ROOT / "web"


def _load_dotenv() -> None:
    """
    启动时读项目根目录的 .env, 把里面的值放进环境变量。

    这样 key 不用写进 shell 历史 —— 直接 uvicorn app.main:app --reload 就行。
    已经存在的环境变量优先, 所以命令行临时覆盖仍然有效。
    .env 在 .gitignore 里, 不会被提交。
    """
    path = ROOT / ".env"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip().strip('"').strip("'")
        if key and value and key not in os.environ:
            os.environ[key] = value


_load_dotenv()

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
