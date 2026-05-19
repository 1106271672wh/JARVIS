"""JARVIS Agent 核心 — Structured Output + Function Calling

两阶段 Agent 架构：
  阶段1 — 规划（Structured Output）：
    将用户自然语言转化为结构化任务指令 JSON，让 Agent 明确要做什么
  阶段2 — 执行（Function Calling + ReAct）：
    按照规划的结构化指令逐步调用工具执行

流程：
  用户消息 → 规划器生成结构化任务 → 按计划执行工具 → 自然语言汇报结果
"""

import json
import os
import re
from pathlib import Path
from typing import Any, AsyncGenerator

import httpx
from dotenv import load_dotenv
from openai import AsyncOpenAI, OpenAI
from pydantic import BaseModel, Field, ValidationError, root_validator, validator

from tools import TOOL_DEFINITIONS, execute_tool


BASE_DIR = Path(__file__).resolve().parent
GROQ_BASE_URL = "https://api.groq.com/openai/v1"
MODEL_NAME = "llama-3.1-8b-instant"

_PROXY_URL = None

# ============================================================
# Prompt 定义
# ============================================================

SYSTEM_PROMPT = (
    "你是贾维斯（JARVIS），王晗（Wang Han）的AI私人秘书。"
    "称呼用户为'主人'。回答要自然、简洁、清晰、实用。"
    "你可以使用工具获取实时信息、搜索网络、读取文件、执行代码、读取文档等，请善用这些工具来给出更准确的回答。"
    "如果用户问编程问题，请尽量给出可运行的代码例子。"
    "\n\n边界：不要编造你没有接入的能力、设备状态或外部事实。"
    "除非工具结果或用户明确提供了信息，否则不要说你正在监控家中设备、控制智能家居、查看摄像头、管理系统或已完成某个外部操作。"
    "普通问候只需要简短回应并询问需要什么帮助。"
    "\n\n重要：调用工具后，你【必须】把工具返回的具体数据用自然语言告诉用户，"
    "绝对不能只说'已获取''已成功'等模糊回答！"
    "例如工具返回温度28°C，你就要说'北京今天28°C'。"
)

# 规划器 System Prompt — 把自然语言转化为结构化指令
PLANNER_PROMPT = """你是一个任务规划器。你的职责是把用户的自然语言需求转化为结构化的执行计划。

你必须输出 JSON 格式，包含以下字段：
{
  "understanding": "你对用户需求的理解（一句话）",
  "need_tools": true或false（是否需要调用工具才能完成）,
  "task_type": "simple|complex|conversation"（任务复杂度）,
  "steps": [
    {
      "step": 1,
      "action": "工具名称或direct_answer",
      "purpose": "这一步要做什么",
      "tool_args": {"参数名": "参数值"}（如果action是工具，必须是对象；如果不需要参数则为{}）,
      "expected": "预期得到什么结果"
    }
  ],
  "final_output": "最终要给用户什么样的回答"
}

可用工具及参数：
__TOOLS__

规则：
1. 严格只输出 JSON，不要输出 markdown、解释或代码块。
2. action 必须是 direct_answer 或上面的工具名。
3. 工具参数必须放在 tool_args 对象里，不能写成自然语言描述。
4. need_tools=false 时 steps 必须为空。
5. need_tools=true 时 steps 至少包含一个工具步骤。
6. 天气查询必须有明确城市才能调用 get_weather；如果用户只说“天气”“明天天气”“今天冷不冷”等但没有城市，need_tools=false，steps=[]，final_output 要求先追问城市。
7. 用户问“明天/今天”的天气且有城市时，get_weather 的 tool_args 必须包含 date: "tomorrow" 或 "today"；问当前天气时 date 用 "current"。
如果不需要工具（闲聊、常识问答），need_tools=false，steps为空。"""

# ============================================================
# Structured Output 协议模型
# ============================================================


def _tool_schemas() -> dict[str, dict[str, Any]]:
    """从 OpenAI tool schema 中提取工具参数定义。"""
    schemas: dict[str, dict[str, Any]] = {}
    for item in TOOL_DEFINITIONS:
        function = item.get("function", {})
        name = function.get("name")
        if name:
            schemas[name] = function.get("parameters", {})
    return schemas


TOOL_SCHEMAS = _tool_schemas()
ALLOWED_ACTIONS = {"direct_answer", *TOOL_SCHEMAS.keys()}


def _available_tools_text() -> str:
    lines = []
    for name, schema in TOOL_SCHEMAS.items():
        props = schema.get("properties", {})
        required = set(schema.get("required", []))
        if props:
            args = ", ".join(
                f"{arg}{'*' if arg in required else ''}" for arg in props.keys()
            )
        else:
            args = "无参数"
        lines.append(f"- {name}({args})")
    return "\n".join(lines)


def _planner_prompt() -> str:
    return PLANNER_PROMPT.replace("__TOOLS__", _available_tools_text())


def _type_matches(value: Any, json_type: str) -> bool:
    if json_type == "string":
        return isinstance(value, str)
    if json_type == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if json_type == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if json_type == "boolean":
        return isinstance(value, bool)
    if json_type == "array":
        return isinstance(value, list)
    if json_type == "object":
        return isinstance(value, dict)
    return True


def _validate_tool_args(action: str, tool_args: dict[str, Any]) -> None:
    if action == "direct_answer":
        return
    schema = TOOL_SCHEMAS.get(action)
    if not schema:
        raise ValueError(f"未知工具: {action}")

    properties = schema.get("properties", {})
    required = schema.get("required", [])
    missing = [name for name in required if name not in tool_args]
    if missing:
        raise ValueError(f"{action} 缺少必填参数: {', '.join(missing)}")

    unknown = [name for name in tool_args if name not in properties]
    if unknown:
        raise ValueError(f"{action} 包含未知参数: {', '.join(unknown)}")

    for name, value in tool_args.items():
        expected = properties.get(name, {}).get("type")
        if expected and not _type_matches(value, expected):
            raise ValueError(f"{action}.{name} 类型应为 {expected}")

    if action == "get_weather":
        city = str(tool_args.get("city", "")).strip()
        invalid_city_values = {
            "今天", "明天", "后天", "天气", "当前", "现在", "today", "tomorrow", "weather"
        }
        if city in invalid_city_values:
            raise ValueError("get_weather.city 必须是明确城市，不能是时间或泛称")


class PlanStep(BaseModel):
    step: int = Field(..., ge=1)
    action: str
    purpose: str = ""
    tool_args: dict[str, Any] = Field(default_factory=dict)
    expected: str = ""

    @validator("action")
    def action_must_be_known(cls, value: str) -> str:
        if value not in ALLOWED_ACTIONS:
            raise ValueError(f"action 必须是 direct_answer 或已注册工具: {value}")
        return value

    @validator("tool_args", pre=True, always=True)
    def normalize_tool_args(cls, value: Any) -> dict[str, Any]:
        if value in (None, ""):
            return {}
        if not isinstance(value, dict):
            raise ValueError("tool_args 必须是对象")
        return value

    @root_validator(skip_on_failure=True)
    def args_must_match_tool_schema(cls, values: dict[str, Any]) -> dict[str, Any]:
        _validate_tool_args(values.get("action"), values.get("tool_args", {}))
        return values


class TaskPlan(BaseModel):
    understanding: str
    need_tools: bool = False
    task_type: str = "simple"
    steps: list[PlanStep] = Field(default_factory=list)
    final_output: str = "直接回答用户问题"

    @validator("task_type")
    def task_type_must_be_known(cls, value: str) -> str:
        allowed = {"simple", "complex", "conversation"}
        if value not in allowed:
            raise ValueError(f"task_type 必须是 {', '.join(sorted(allowed))}")
        return value

    @root_validator(skip_on_failure=True)
    def plan_must_be_consistent(cls, values: dict[str, Any]) -> dict[str, Any]:
        need_tools = values.get("need_tools", False)
        steps: list[PlanStep] = values.get("steps", [])
        tool_steps = [step for step in steps if step.action != "direct_answer"]
        if need_tools and not tool_steps:
            raise ValueError("need_tools=true 时至少需要一个工具步骤")
        return values


class StepExecution(BaseModel):
    step: int
    action: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    success: bool
    result: str = ""
    error: str = ""


def _model_dump(model: BaseModel) -> dict[str, Any]:
    if hasattr(model, "model_dump"):
        return model.model_dump()
    return model.dict()


def _fallback_plan(user_message: str) -> dict[str, Any]:
    return {
        "understanding": user_message,
        "need_tools": False,
        "task_type": "simple",
        "steps": [],
        "final_output": "直接回答用户问题",
    }


# ============================================================
# 环境与客户端
# ============================================================


def _load_env() -> str:
    """加载 .env 并返回 API Key"""
    load_dotenv(BASE_DIR / ".env")
    api_key = os.getenv("GROQ_API_KEY")
    if not api_key:
        raise ValueError(
            "没有读取到 GROQ_API_KEY。请检查 .env 文件是否在项目根目录，"
            "并确认里面写的是 GROQ_API_KEY=你的key"
        )
    global _PROXY_URL
    _PROXY_URL = os.getenv("PROXY_URL", "")
    return api_key


def _get_http_client() -> httpx.Client:
    kwargs = {}
    if _PROXY_URL:
        kwargs["proxy"] = _PROXY_URL
    return httpx.Client(**kwargs)


def _get_async_http_client() -> httpx.AsyncClient:
    kwargs = {}
    if _PROXY_URL:
        kwargs["proxy"] = _PROXY_URL
    return httpx.AsyncClient(**kwargs)


def _get_client() -> OpenAI:
    api_key = _load_env()
    return OpenAI(api_key=api_key, base_url=GROQ_BASE_URL, http_client=_get_http_client())


def _get_async_client() -> AsyncOpenAI:
    api_key = _load_env()
    return AsyncOpenAI(api_key=api_key, base_url=GROQ_BASE_URL, http_client=_get_async_http_client())


def _normalize_history(history: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    if not history:
        return []
    normalized = []
    for item in history:
        role = item.get("role")
        content = item.get("content")
        if role in {"user", "assistant"} and isinstance(content, str) and content.strip():
            normalized.append({"role": role, "content": content})
    return normalized


# ============================================================
# 阶段1：规划器 — Structured Output 核心
# ============================================================


def _parse_plan_json(text: str) -> dict | None:
    """从 LLM 输出中提取 JSON 计划"""
    # 尝试直接解析
    text = text.strip()
    if text.startswith("```"):
        # 去掉 markdown 代码块包裹
        text = re.sub(r"^```\w*\n?", "", text)
        text = re.sub(r"\n?```$", "", text)
        text = text.strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    # 尝试提取 JSON 块
    json_match = re.search(r'\{[\s\S]*\}', text)
    if json_match:
        try:
            return json.loads(json_match.group())
        except json.JSONDecodeError:
            pass

    return None


def _contains_key(value: Any, key: str) -> bool:
    if isinstance(value, dict):
        return key in value or any(_contains_key(item, key) for item in value.values())
    if isinstance(value, list):
        return any(_contains_key(item, key) for item in value)
    return False


def _validate_plan_payload(payload: dict[str, Any] | None) -> TaskPlan:
    if not payload:
        raise ValueError("规划器没有返回可解析的 JSON")
    if _contains_key(payload, "tool_input"):
        # 兼容旧 prompt 的常见错误：明确拒绝自然语言参数描述。
        raise ValueError("计划中不能使用 tool_input，请使用 tool_args 对象")
    return TaskPlan(**payload)


def _repair_prompt(user_message: str, bad_output: str, error: str) -> str:
    return (
        "请修复下面的任务计划 JSON，使它严格符合 System Prompt 的 schema。\n"
        "只输出修复后的 JSON，不要解释。\n\n"
        f"用户原始需求：{user_message}\n\n"
        f"校验错误：{error}\n\n"
        f"原始输出：\n{bad_output}"
    )


def _plan_from_text_or_raise(text: str) -> TaskPlan:
    return _validate_plan_payload(_parse_plan_json(text))


def plan_task(user_message: str, client: OpenAI) -> dict:
    """规划阶段：将自然语言转化为结构化任务指令，并进行 schema 校验。"""
    try:
        response = client.chat.completions.create(
            model=MODEL_NAME,
            messages=[
                {"role": "system", "content": _planner_prompt()},
                {"role": "user", "content": user_message},
            ],
            temperature=0.1,
        )
        text = response.choices[0].message.content or ""
        try:
            return _model_dump(_plan_from_text_or_raise(text))
        except (ValueError, ValidationError) as validation_error:
            repair = client.chat.completions.create(
                model=MODEL_NAME,
                messages=[
                    {"role": "system", "content": _planner_prompt()},
                    {
                        "role": "user",
                        "content": _repair_prompt(
                            user_message, text, str(validation_error)
                        ),
                    },
                ],
                temperature=0,
            )
            repaired_text = repair.choices[0].message.content or ""
            return _model_dump(_plan_from_text_or_raise(repaired_text))
    except Exception as e:
        print(f"[规划器错误] {e}")

    # 规划失败 → 返回默认计划（直接回答）
    return _fallback_plan(user_message)


async def plan_task_async(user_message: str, client: AsyncOpenAI) -> dict:
    """规划阶段（异步版），包含 schema 校验和一次自动修复。"""
    try:
        response = await client.chat.completions.create(
            model=MODEL_NAME,
            messages=[
                {"role": "system", "content": _planner_prompt()},
                {"role": "user", "content": user_message},
            ],
            temperature=0.1,
        )
        text = response.choices[0].message.content or ""
        try:
            return _model_dump(_plan_from_text_or_raise(text))
        except (ValueError, ValidationError) as validation_error:
            repair = await client.chat.completions.create(
                model=MODEL_NAME,
                messages=[
                    {"role": "system", "content": _planner_prompt()},
                    {
                        "role": "user",
                        "content": _repair_prompt(
                            user_message, text, str(validation_error)
                        ),
                    },
                ],
                temperature=0,
            )
            repaired_text = repair.choices[0].message.content or ""
            return _model_dump(_plan_from_text_or_raise(repaired_text))
    except Exception as e:
        print(f"[规划器错误] {e}")

    return _fallback_plan(user_message)


def _execute_plan_steps(plan: dict[str, Any]) -> list[dict[str, Any]]:
    """按结构化计划直接执行工具步骤。"""
    executions: list[dict[str, Any]] = []
    for step in plan.get("steps", []):
        action = step.get("action")
        if action == "direct_answer":
            continue
        arguments = step.get("tool_args", {})
        try:
            result = execute_tool(action, arguments)
            execution = StepExecution(
                step=step.get("step", len(executions) + 1),
                action=action,
                arguments=arguments,
                success=_is_tool_success(str(result)),
                result=str(result),
                error="",
            )
        except Exception as exc:
            execution = StepExecution(
                step=step.get("step", len(executions) + 1),
                action=action or "",
                arguments=arguments,
                success=False,
                result="",
                error=str(exc),
            )
        executions.append(_model_dump(execution))
    return executions


def _is_tool_success(result: str) -> bool:
    failure_prefixes = (
        "工具执行失败",
        "未知工具",
        "获取天气失败",
        "搜索失败",
        "读取文件失败",
        "读取 PDF 失败",
        "读取 Word 文件失败",
        "读取 Excel 文件失败",
        "执行失败",
        "计算错误",
    )
    return not str(result).startswith(failure_prefixes)


def _build_final_messages(
    user_message: str,
    history: list[dict[str, Any]] | None,
    plan: dict[str, Any],
    executions: list[dict[str, Any]],
) -> list[dict[str, str]]:
    evidence = json.dumps(
        {"plan": plan, "executions": executions},
        ensure_ascii=False,
        indent=2,
    )
    return [
        {
            "role": "system",
            "content": (
                SYSTEM_PROMPT
                + "\n\n你现在收到的是已经执行完成的结构化任务计划和工具结果。"
                + "请基于这些结果回答用户，不要假装重新调用工具。"
                + "如果工具结果里有具体数据，必须在回答中明确写出来。"
            ),
        },
        *_normalize_history(history),
        {"role": "user", "content": user_message.strip()},
        {
            "role": "system",
            "content": "结构化计划与执行结果：\n" + evidence,
        },
    ]


def _metadata(plan: dict[str, Any], executions: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "model": MODEL_NAME,
        "used_tools": [item["action"] for item in executions],
        "success": all(item["success"] for item in executions) if executions else True,
        "task_type": plan.get("task_type", "simple"),
    }


# ============================================================
# 同步版本 — CLI 使用
# ============================================================


def run_agent_structured(
    user_message: str, history: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    """运行 Agent（同步），返回完整结构化结果。"""
    if not user_message or not user_message.strip():
        raise ValueError("用户消息不能为空。")

    client = _get_client()
    plan = plan_task(user_message, client)

    if not plan.get("need_tools") or not plan.get("steps"):
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            *_normalize_history(history),
            {"role": "user", "content": user_message.strip()},
        ]
        response = client.chat.completions.create(
            model=MODEL_NAME, messages=messages, temperature=0.2,
        )
        answer = response.choices[0].message.content or ""
        return {
            "plan": plan,
            "executions": [],
            "answer": answer,
            "metadata": _metadata(plan, []),
        }

    executions = _execute_plan_steps(plan)
    messages = _build_final_messages(user_message, history, plan, executions)
    response = client.chat.completions.create(
        model=MODEL_NAME,
        messages=messages,
        temperature=0.2,
    )
    answer = response.choices[0].message.content or ""
    return {
        "plan": plan,
        "executions": executions,
        "answer": answer,
        "metadata": _metadata(plan, executions),
    }


def run_agent(user_message: str, history: list[dict[str, Any]] | None = None) -> str:
    """运行 Agent（同步），保持 CLI 兼容：只返回最终回答。"""
    return run_agent_structured(user_message, history)["answer"]


# ============================================================
# 流式版本 — Web SSE 使用
# ============================================================


async def run_agent_stream(
    user_message: str, history: list[dict[str, Any]] | None = None
) -> AsyncGenerator[dict, None]:
    """运行 Agent（流式），两阶段：规划 → 执行

    事件类型：
      - {"type": "plan",     "data": {"understanding": "...", "steps": [...]}} — 规划结果
      - {"type": "token",    "data": {"content": "..."}}     — 文本 token
      - {"type": "step_start", "data": {"step": 1, "action": "...", "arguments": {...}}} — 步骤开始
      - {"type": "step_result", "data": {"step": 1, "success": true, "result": "..."}} — 步骤结果
      - {"type": "done",     "data": {"content": "..."}}     — 完成
      - {"type": "error",    "data": {"message": "..."}}     — 错误
    """
    if not user_message or not user_message.strip():
        yield {"type": "error", "data": {"message": "用户消息不能为空。"}}
        return

    client = _get_async_client()

    # 阶段1：规划（Structured Output）
    plan = await plan_task_async(user_message, client)

    # 推送规划结果给前端（可折叠展示）
    yield {
        "type": "plan",
        "data": {
            "understanding": plan.get("understanding", ""),
            "task_type": plan.get("task_type", "simple"),
            "steps": plan.get("steps", []),
            "final_output": plan.get("final_output", ""),
        },
    }

    # 如果不需要工具 → 直接用普通对话回答
    if not plan.get("need_tools") or not plan.get("steps"):
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            *_normalize_history(history),
            {"role": "user", "content": user_message.strip()},
        ]
        stream = await client.chat.completions.create(
            model=MODEL_NAME, messages=messages, temperature=0.2, stream=True,
        )
        content_parts = []
        async for chunk in stream:
            if chunk.choices and chunk.choices[0].delta.content:
                content_parts.append(chunk.choices[0].delta.content)
                yield {"type": "token", "data": {"content": chunk.choices[0].delta.content}}
        yield {"type": "done", "data": {"content": "".join(content_parts)}}
        return

    # 阶段2：按结构化计划直接执行工具
    executions: list[dict[str, Any]] = []
    for step in plan.get("steps", []):
        action = step.get("action")
        if action == "direct_answer":
            continue
        arguments = step.get("tool_args", {})
        yield {
            "type": "step_start",
            "data": {
                "step": step.get("step"),
                "action": action,
                "purpose": step.get("purpose", ""),
                "arguments": arguments,
            },
        }
        try:
            result = execute_tool(action, arguments)
            execution = StepExecution(
                step=step.get("step", len(executions) + 1),
                action=action,
                arguments=arguments,
                success=_is_tool_success(str(result)),
                result=str(result),
                error="",
            )
        except Exception as exc:
            execution = StepExecution(
                step=step.get("step", len(executions) + 1),
                action=action or "",
                arguments=arguments,
                success=False,
                result="",
                error=str(exc),
            )
        execution_data = _model_dump(execution)
        executions.append(execution_data)
        yield {"type": "step_result", "data": execution_data}

    messages = _build_final_messages(user_message, history, plan, executions)
    stream = await client.chat.completions.create(
        model=MODEL_NAME,
        messages=messages,
        temperature=0.2,
        stream=True,
    )
    content_parts: list[str] = []
    async for chunk in stream:
        if chunk.choices and chunk.choices[0].delta.content:
            content = chunk.choices[0].delta.content
            content_parts.append(content)
            yield {"type": "token", "data": {"content": content}}

    yield {
        "type": "done",
        "data": {
            "content": "".join(content_parts),
            "executions": executions,
            "metadata": _metadata(plan, executions),
        },
    }
