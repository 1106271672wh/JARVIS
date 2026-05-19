import json
import os
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sse_starlette.sse import EventSourceResponse

# 启动时立即加载 .env，确保代理和 API Key 全局可用
load_dotenv(Path(__file__).resolve().parent / ".env")

# 设置系统代理（让所有 HTTP 请求都走代理）
proxy_url = os.getenv("PROXY_URL", "")
if proxy_url:
    os.environ["HTTPS_PROXY"] = proxy_url
    os.environ["HTTP_PROXY"] = proxy_url
    print(f"[启动] 代理已配置: {proxy_url}")

from agent import run_agent_stream, run_agent_structured


BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"

app = FastAPI(title="JARVIS Agent")
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


class ChatMessage(BaseModel):
    role: str
    content: str


class ChatRequest(BaseModel):
    message: str
    history: list[ChatMessage] = Field(default_factory=list)


@app.get("/")
def read_index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.post("/api/chat")
def chat(payload: ChatRequest) -> dict:
    """非流式接口"""
    message = payload.message.strip()
    if not message:
        raise HTTPException(status_code=400, detail="message 不能为空。")

    history = [
        item.model_dump() if hasattr(item, "model_dump") else item.dict()
        for item in payload.history
    ]

    try:
        result = run_agent_structured(message, history)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"调用 Agent 失败：{exc}") from exc

    return result


@app.post("/api/chat/stream")
async def chat_stream(payload: ChatRequest):
    """流式接口 — SSE 推送 token 和工具调用事件"""

    message = payload.message.strip()
    if not message:
        raise HTTPException(status_code=400, detail="message 不能为空。")

    history = [
        item.model_dump() if hasattr(item, "model_dump") else item.dict()
        for item in payload.history
    ]

    async def event_generator():
        try:
            async for event in run_agent_stream(message, history):
                yield {
                    "event": event["type"],
                    "data": json.dumps(event["data"], ensure_ascii=False),
                }
        except Exception as exc:
            yield {
                "event": "error",
                "data": json.dumps({"message": str(exc)}, ensure_ascii=False),
            }

    return EventSourceResponse(event_generator())
