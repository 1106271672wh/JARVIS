"""JARVIS 工具定义与实现

每个工具包含：
1. JSON Schema 描述（供 LLM 理解工具的用途和参数）
2. Python 实现函数（真正执行操作的代码）

v3 — 双模式架构：
- 编程模式 (code_output)：返回可复制的代码脚本或 JSON
- 写作模式 (document_analysis)：读取分析 Word/PDF/Excel 文档
- 文档读取工具：read_pdf / read_docx / read_excel
"""

import csv
import html
import io
import json
import math
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

import httpx


# ============================================================
# 结构化输出 Schema 注册表（双模式）
# ============================================================

OUTPUT_SCHEMAS: dict[str, dict] = {
    "code_output": {
        "name": "code_output",
        "description": "编程模式：返回可复制的代码脚本、配置文件或 JSON 数据",
        "parameters": {
            "type": "object",
            "properties": {
                "title": {
                    "type": "string",
                    "description": "代码标题/用途描述",
                },
                "language": {
                    "type": "string",
                    "description": "编程语言或格式，如 python、javascript、json、yaml、sql、bash、html、css、typescript、java、go、rust、dockerfile 等",
                    "enum": [
                        "python", "javascript", "typescript", "json", "yaml", "sql",
                        "bash", "html", "css", "java", "go", "rust", "c", "cpp",
                        "dockerfile", "shell", "powershell", "xml", "markdown",
                        "ini", "toml", "env", "graphql", "protobuf",
                    ],
                },
                "code": {
                    "type": "string",
                    "description": "完整的代码内容，可直接复制运行",
                },
                "explanation": {
                    "type": "string",
                    "description": "代码的功能说明、使用方法和注意事项",
                },
                "dependencies": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "运行所需的依赖包或环境要求，如 ['flask', 'requests']",
                },
            },
            "required": ["title", "language", "code", "explanation"],
        },
    },
    "document_analysis": {
        "name": "document_analysis",
        "description": "写作模式：对文档内容进行结构化分析，支持 PDF/Word/Excel 等格式",
        "parameters": {
            "type": "object",
            "properties": {
                "document_title": {
                    "type": "string",
                    "description": "文档标题或文件名",
                },
                "document_type": {
                    "type": "string",
                    "enum": ["pdf", "word", "excel", "txt", "markdown", "other"],
                    "description": "文档类型",
                },
                "summary": {
                    "type": "string",
                    "description": "文档核心内容摘要（200字以内）",
                },
                "structure": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "section": {"type": "string", "description": "章节/部分名称"},
                            "content_summary": {"type": "string", "description": "该部分内容概要"},
                            "page_or_range": {"type": "string", "description": "所在页码或单元格范围"},
                        },
                        "required": ["section", "content_summary"],
                    },
                    "description": "文档结构概览",
                },
                "key_data": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "item": {"type": "string", "description": "关键数据/结论名称"},
                            "value": {"type": "string", "description": "具体数值或内容"},
                            "note": {"type": "string", "description": "备注说明"},
                        },
                        "required": ["item", "value"],
                    },
                    "description": "文档中的关键数据和结论",
                },
                "action_items": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "action": {"type": "string", "description": "待办事项"},
                            "priority": {"type": "string", "enum": ["high", "medium", "low"], "description": "优先级"},
                            "assignee": {"type": "string", "description": "负责人（如有提及）"},
                        },
                        "required": ["action", "priority"],
                    },
                    "description": "从文档中提取的行动项/待办事项",
                },
                "writing_evaluation": {
                    "type": "object",
                    "properties": {
                        "tone": {"type": "string", "description": "行文风格，如正式、轻松、学术、商务等"},
                        "target_audience": {"type": "string", "description": "目标读者"},
                        "quality_score": {"type": "integer", "description": "写作质量评分 1-10"},
                        "suggestions": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "写作改进建议",
                        },
                    },
                    "description": "写作风格评估（仅适用于文本文档）",
                },
            },
            "required": ["document_title", "document_type", "summary", "structure", "key_data"],
        },
    },
}


# ============================================================
# 工具 Schema（OpenAI Function Calling 格式）
# ============================================================

_structured_output_properties = {
    "schema_name": {
        "type": "string",
        "enum": list(OUTPUT_SCHEMAS.keys()),
        "description": "选择要使用的结构化输出 Schema：code_output（编程模式）或 document_analysis（写作模式）",
    },
    "data": {
        "type": "object",
        "description": "按所选 Schema 填充的结构化数据",
        "additionalProperties": True,
    },
}

TOOL_DEFINITIONS = [
    # ---------- 基础工具 ----------
    {
        "type": "function",
        "function": {
            "name": "get_current_time",
            "description": "获取当前日期和时间",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "calculate",
            "description": "计算数学表达式。支持四则运算、幂运算及 math 模块函数（如 sqrt、sin、cos、log、pi 等）",
            "parameters": {
                "type": "object",
                "properties": {
                    "expression": {
                        "type": "string",
                        "description": "数学表达式，例如 '2 + 3 * 4'、'sqrt(16)'、'sin(pi/2)'",
                    },
                },
                "required": ["expression"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "web_search",
            "description": "使用搜索引擎搜索互联网信息，返回相关结果摘要",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "搜索关键词",
                    },
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_weather",
            "description": "获取指定城市的当前天气或天气预报。必须提供明确城市；如果用户只说今天/明天天气但没说城市，不要调用此工具，应先询问城市。",
            "parameters": {
                "type": "object",
                "properties": {
                    "city": {
                        "type": "string",
                        "description": "城市名称，如 '北京'、'Shanghai'、'New York'",
                    },
                    "date": {
                        "type": "string",
                        "enum": ["current", "today", "tomorrow"],
                        "description": "查询时间：current=当前天气，today=今天预报，tomorrow=明天预报；默认 current",
                    },
                },
                "required": ["city"],
            },
        },
    },
    # ---------- 文件与代码工具 ----------
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "读取本地文本文件的内容（支持代码文件、配置文件、Markdown 等）",
            "parameters": {
                "type": "object",
                "properties": {
                    "file_path": {
                        "type": "string",
                        "description": "文件的绝对路径或相对路径",
                    },
                },
                "required": ["file_path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_python",
            "description": "执行 Python 代码并返回输出结果。适用于数据处理、计算、绘图等场景",
            "parameters": {
                "type": "object",
                "properties": {
                    "code": {
                        "type": "string",
                        "description": "要执行的 Python 代码",
                    },
                },
                "required": ["code"],
            },
        },
    },
    # ---------- 文档读取工具 ----------
    {
        "type": "function",
        "function": {
            "name": "read_pdf",
            "description": "读取 PDF 文件的文本内容，支持多页提取",
            "parameters": {
                "type": "object",
                "properties": {
                    "file_path": {
                        "type": "string",
                        "description": "PDF 文件的绝对路径",
                    },
                    "max_pages": {
                        "type": "integer",
                        "description": "最多读取的页数，默认50页",
                    },
                },
                "required": ["file_path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_docx",
            "description": "读取 Word (.docx) 文件的文本内容，包括段落、表格",
            "parameters": {
                "type": "object",
                "properties": {
                    "file_path": {
                        "type": "string",
                        "description": "Word 文件的绝对路径",
                    },
                },
                "required": ["file_path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_excel",
            "description": "读取 Excel (.xlsx/.xls) 文件的内容，以结构化方式返回",
            "parameters": {
                "type": "object",
                "properties": {
                    "file_path": {
                        "type": "string",
                        "description": "Excel 文件的绝对路径",
                    },
                    "sheet_name": {
                        "type": "string",
                        "description": "工作表名称，不填则读取第一个表",
                    },
                    "max_rows": {
                        "type": "integer",
                        "description": "最多读取的行数，默认100行",
                    },
                },
                "required": ["file_path"],
            },
        },
    },
    # ---------- 结构化输出工具（拆分为两个独立工具，参数扁平化） ----------
    {
        "type": "function",
        "function": {
            "name": "code_output",
            "description": "编程模式：输出可复制的代码脚本或 JSON 数据。当用户要求写代码、生成脚本、输出配置时必须调用此工具。",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {
                        "type": "string",
                        "description": "代码标题/用途描述",
                    },
                    "language": {
                        "type": "string",
                        "description": "编程语言，如 python、javascript、json、yaml、sql、bash、html、css、typescript",
                    },
                    "code": {
                        "type": "string",
                        "description": "完整的代码内容，可直接复制运行，不能有省略号",
                    },
                    "explanation": {
                        "type": "string",
                        "description": "代码的功能说明和使用方法",
                    },
                    "dependencies": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "运行所需的依赖包，如 ['flask', 'requests']",
                    },
                },
                "required": ["title", "language", "code", "explanation"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "document_analysis",
            "description": "写作模式：对文档内容进行结构化分析。当用户要求分析文档（PDF/Word/Excel）时必须调用此工具。先用 read_pdf/read_docx/read_excel 读取，再调用此工具输出分析。",
            "parameters": {
                "type": "object",
                "properties": {
                    "document_title": {
                        "type": "string",
                        "description": "文档标题或文件名",
                    },
                    "document_type": {
                        "type": "string",
                        "enum": ["pdf", "word", "excel", "txt", "markdown", "other"],
                        "description": "文档类型",
                    },
                    "summary": {
                        "type": "string",
                        "description": "文档核心内容摘要",
                    },
                    "structure": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "section": {"type": "string", "description": "章节名称"},
                                "content_summary": {"type": "string", "description": "内容概要"},
                                "page_or_range": {"type": "string", "description": "页码或范围"},
                            },
                            "required": ["section", "content_summary"],
                        },
                        "description": "文档结构概览",
                    },
                    "key_data": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "item": {"type": "string", "description": "数据/结论名称"},
                                "value": {"type": "string", "description": "具体数值或内容"},
                                "note": {"type": "string", "description": "备注"},
                            },
                            "required": ["item", "value"],
                        },
                        "description": "关键数据和结论",
                    },
                    "action_items": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "action": {"type": "string", "description": "待办事项"},
                                "priority": {"type": "string", "enum": ["high", "medium", "low"], "description": "优先级"},
                                "assignee": {"type": "string", "description": "负责人"},
                            },
                            "required": ["action", "priority"],
                        },
                        "description": "从文档中提取的行动项",
                    },
                },
                "required": ["document_title", "document_type", "summary", "structure", "key_data"],
            },
        },
    },
]


# ============================================================
# 工具实现
# ============================================================


def get_current_time(**kwargs) -> str:
    """获取当前日期和时间"""
    now = datetime.now()
    weekdays = ["一", "二", "三", "四", "五", "六", "日"]
    return now.strftime("%Y年%m月%d日 %H:%M:%S") + f" 星期{weekdays[now.weekday()]}"


def calculate(expression: str, **kwargs) -> str:
    """安全计算数学表达式"""
    allowed_names = {k: v for k, v in math.__dict__.items() if not k.startswith("_")}
    allowed_names["abs"] = abs
    allowed_names["round"] = round
    allowed_names["min"] = min
    allowed_names["max"] = max
    try:
        result = eval(expression, {"__builtins__": {}}, allowed_names)
        return str(result)
    except Exception as e:
        return f"计算错误: {e}"


def _query_variants(query: str) -> list[str]:
    """为通用搜索生成少量高价值改写，减少中文口语查询搜不到的问题。"""
    cleaned = " ".join(query.strip().split())
    variants = []

    stock_aliases = {
        "英伟达": ("NVIDIA", "NVDA"),
        "英伟達": ("NVIDIA", "NVDA"),
        "苹果": ("Apple", "AAPL"),
        "微软": ("Microsoft", "MSFT"),
        "特斯拉": ("Tesla", "TSLA"),
        "谷歌": ("Alphabet Google", "GOOGL"),
        "亚马逊": ("Amazon", "AMZN"),
        "亚马逊": ("Amazon", "AMZN"),
        "脸书": ("Meta", "META"),
        "Meta": ("Meta", "META"),
    }
    stock_words = ("股票", "股价", "股市", "行情", "美股", "市值", "涨跌", "价格")
    if any(word in cleaned for word in stock_words):
        for cn_name, (en_name, ticker) in stock_aliases.items():
            if cn_name in cleaned:
                variants.extend([
                    f"{ticker} stock price",
                    f"{en_name} stock price NASDAQ",
                    f"{ticker} quote Yahoo Finance",
                    cleaned,
                ])
                break

    if re.search(r"\b[A-Z]{1,5}\b", cleaned):
        variants.append(f"{cleaned} stock price quote")
    variants.append(cleaned)

    deduped = []
    seen = set()
    for item in variants:
        if item and item not in seen:
            seen.add(item)
            deduped.append(item)
    return deduped[:5]


def _normalize_search_result(item: dict[str, Any]) -> dict[str, str]:
    return {
        "title": str(item.get("title") or "").strip(),
        "body": str(item.get("body") or item.get("snippet") or "").strip(),
        "href": str(item.get("href") or item.get("url") or "").strip(),
    }


def _dedupe_results(results: list[dict[str, str]]) -> list[dict[str, str]]:
    output = []
    seen = set()
    for item in results:
        href = item.get("href", "")
        title = item.get("title", "")
        key = href or title
        if not title or not key or key in seen:
            continue
        seen.add(key)
        output.append(item)
    return output


def _search_with_ddgs(query: str, max_results: int) -> list[dict[str, str]]:
    try:
        try:
            from ddgs import DDGS
        except ImportError:
            from duckduckgo_search import DDGS

        with DDGS() as ddgs:
            raw_results = list(ddgs.text(query, max_results=max_results))
        return [_normalize_search_result(item) for item in raw_results]
    except Exception:
        return []


def _search_with_bing_html(query: str, max_results: int) -> list[dict[str, str]]:
    """无 API Key 的 Bing HTML 兜底搜索。页面结构变化时可能失效。"""
    try:
        response = httpx.get(
            "https://www.bing.com/search",
            params={"q": query},
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/120.0 Safari/537.36"
                )
            },
            timeout=15,
            follow_redirects=True,
        )
        response.raise_for_status()
        chunks = re.findall(
            r'<li class="b_algo"[\s\S]*?</li>',
            response.text,
            flags=re.IGNORECASE,
        )
        results = []
        for chunk in chunks:
            link_match = re.search(
                r'<h2[^>]*>\s*<a[^>]+href="([^"]+)"[^>]*>([\s\S]*?)</a>',
                chunk,
                flags=re.IGNORECASE,
            )
            if not link_match:
                continue
            body_match = re.search(r"<p[^>]*>([\s\S]*?)</p>", chunk, flags=re.IGNORECASE)
            title = re.sub(r"<[^>]+>", "", link_match.group(2))
            body = re.sub(r"<[^>]+>", "", body_match.group(1)) if body_match else ""
            results.append({
                "title": html.unescape(title).strip(),
                "body": html.unescape(body).strip(),
                "href": html.unescape(link_match.group(1)).strip(),
            })
            if len(results) >= max_results:
                break
        return results
    except Exception:
        return []


def web_search(query: str, **kwargs) -> str:
    """通用联网搜索：DDGS 优先，Bing HTML 兜底，并做少量查询改写。"""
    if not query or not query.strip():
        return "搜索失败: query 不能为空。"

    all_results: list[dict[str, str]] = []
    tried_queries = _query_variants(query)

    for search_query in tried_queries:
        all_results.extend(_search_with_ddgs(search_query, max_results=5))
        all_results = _dedupe_results(all_results)
        if len(all_results) >= 5:
            break

        all_results.extend(_search_with_bing_html(search_query, max_results=5))
        all_results = _dedupe_results(all_results)
        if len(all_results) >= 5:
            break

    if not all_results:
        return (
            "未找到相关结果。"
            f"\n已尝试查询: {', '.join(tried_queries)}"
            "\n建议换一个更具体的关键词，或为实时行情/地图/数据库类问题接入专用工具。"
        )

    output = [f"搜索关键词: {', '.join(tried_queries)}"]
    for i, result in enumerate(all_results[:5], 1):
        body = result["body"] or "(无摘要)"
        output.append(f"{i}. {result['title']}\n   {body}\n   链接: {result['href']}")
    return "\n\n".join(output)


def get_weather(city: str, date: str = "current", **kwargs) -> str:
    """获取天气信息（通过 wttr.in）"""
    city = (city or "").strip()
    date = (date or "current").strip().lower()
    invalid_city_values = {
        "今天", "明天", "后天", "天气", "当前", "现在", "today", "tomorrow", "weather"
    }
    if not city or city in invalid_city_values:
        return "获取天气失败: 缺少城市。请提供要查询的城市，例如：沈阳明天天气。"

    try:
        response = httpx.get(
            f"https://wttr.in/{city}",
            params={"format": "j1"},
            timeout=10,
        )
        response.raise_for_status()
        data = response.json()

        if date in {"today", "tomorrow"}:
            day_index = 1 if date == "tomorrow" else 0
            weather_days = data.get("weather", [])
            if len(weather_days) <= day_index:
                return f"获取天气失败: 未获取到{city}{'明天' if date == 'tomorrow' else '今天'}的天气预报。"

            day = weather_days[day_index]
            hourly = day.get("hourly", [])
            noon = hourly[min(4, len(hourly) - 1)] if hourly else {}
            desc_items = noon.get("weatherDesc") or []
            weather_desc = desc_items[0].get("value", "未知") if desc_items else "未知"
            label = "明天" if date == "tomorrow" else "今天"
            return (
                f"城市: {city}\n"
                f"日期: {day.get('date', label)} ({label})\n"
                f"最高温度: {day.get('maxtempC', '未知')}°C\n"
                f"最低温度: {day.get('mintempC', '未知')}°C\n"
                f"中午天气: {weather_desc}\n"
                f"中午体感: {noon.get('FeelsLikeC', '未知')}°C\n"
                f"降水概率: {noon.get('chanceofrain', '未知')}%\n"
                f"湿度: {noon.get('humidity', '未知')}%\n"
                f"风速: {noon.get('windspeedKmph', '未知')} km/h"
            )

        current = data["current_condition"][0]
        return (
            f"城市: {city}\n"
            f"日期: 当前\n"
            f"温度: {current['temp_C']}°C (体感 {current['FeelsLikeC']}°C)\n"
            f"天气: {current['weatherDesc'][0]['value']}\n"
            f"湿度: {current['humidity']}%\n"
            f"风速: {current['windspeedKmph']} km/h\n"
            f"能见度: {current['visibility']} km"
        )
    except Exception as e:
        return f"获取天气失败: {e}"


def read_file(file_path: str, **kwargs) -> str:
    """读取文本文件内容"""
    try:
        path = Path(file_path).resolve()
        if not path.exists():
            return f"文件不存在: {file_path}"
        if not path.is_file():
            return f"路径不是文件: {file_path}"
        if path.stat().st_size > 1024 * 1024:
            return "文件过大，仅支持 1MB 以内的文件。"
        content = path.read_text(encoding="utf-8", errors="replace")
        lines = content.splitlines()
        if len(lines) > 200:
            content = "\n".join(lines[:200]) + f"\n\n... (仅显示前 200 行，共 {len(lines)} 行)"
        return content
    except Exception as e:
        return f"读取文件失败: {e}"


def run_python(code: str, **kwargs) -> str:
    """安全执行 Python 代码"""
    try:
        result = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            timeout=10,
        )
        output = result.stdout
        if result.stderr:
            output += f"\n[stderr]\n{result.stderr}"
        if result.returncode != 0:
            output += f"\n[exit code: {result.returncode}]"
        return output or "(无输出)"
    except subprocess.TimeoutExpired:
        return "执行超时（10秒限制）"
    except Exception as e:
        return f"执行失败: {e}"


# ---------- 文档读取工具 ----------


def read_pdf(file_path: str, max_pages: int = 50, **kwargs) -> str:
    """读取 PDF 文件的文本内容"""
    try:
        path = Path(file_path).resolve()
        if not path.exists():
            return f"文件不存在: {file_path}"
        if not path.suffix.lower() == ".pdf":
            return "仅支持 .pdf 格式文件。"

        try:
            import fitz  # PyMuPDF
        except ImportError:
            return "PDF 读取不可用：请安装 PyMuPDF (pip install PyMuPDF)"

        doc = fitz.open(str(path))
        total_pages = len(doc)
        pages_to_read = min(total_pages, max_pages)

        output_parts = []
        for page_num in range(pages_to_read):
            page = doc[page_num]
            text = page.get_text()
            if text.strip():
                output_parts.append(f"--- 第 {page_num + 1} 页 ---\n{text}")

        doc.close()

        if not output_parts:
            return "PDF 文件中未提取到文本内容（可能是扫描件或图片 PDF）。"

        result = "\n\n".join(output_parts)
        if total_pages > max_pages:
            result += f"\n\n... (仅读取前 {max_pages} 页，共 {total_pages} 页)"
        return result
    except Exception as e:
        return f"读取 PDF 失败: {e}"


def read_docx(file_path: str, **kwargs) -> str:
    """读取 Word (.docx) 文件内容"""
    try:
        path = Path(file_path).resolve()
        if not path.exists():
            return f"文件不存在: {file_path}"
        if not path.suffix.lower() in (".docx", ".doc"):
            return "仅支持 .docx 格式文件（不支持旧版 .doc）。"

        try:
            from docx import Document
        except ImportError:
            return "Word 读取不可用：请安装 python-docx (pip install python-docx)"

        doc = Document(str(path))
        output_parts = []

        # 读取段落
        for i, para in enumerate(doc.paragraphs):
            if para.text.strip():
                # 检测标题样式
                style_name = para.style.name if para.style else ""
                if "Heading" in style_name or "标题" in style_name:
                    level = "".join(c for c in style_name if c.isdigit()) or "1"
                    output_parts.append(f"{'#' * int(level)} {para.text}")
                else:
                    output_parts.append(para.text)

        # 读取表格
        for t_idx, table in enumerate(doc.tables):
            output_parts.append(f"\n--- 表格 {t_idx + 1} ---")
            for row in table.rows:
                cells = [cell.text.strip() for cell in row.cells]
                output_parts.append(" | ".join(cells))

        result = "\n\n".join(output_parts)
        if not result.strip():
            return "Word 文档内容为空。"
        return result
    except Exception as e:
        return f"读取 Word 文件失败: {e}"


def read_excel(file_path: str, sheet_name: str = "", max_rows: int = 100, **kwargs) -> str:
    """读取 Excel 文件内容"""
    try:
        path = Path(file_path).resolve()
        if not path.exists():
            return f"文件不存在: {file_path}"
        if not path.suffix.lower() in (".xlsx", ".xls"):
            return "仅支持 .xlsx / .xls 格式文件。"

        try:
            from openpyxl import load_workbook
        except ImportError:
            return "Excel 读取不可用：请安装 openpyxl (pip install openpyxl)"

        wb = load_workbook(str(path), read_only=True, data_only=True)

        # 选择工作表
        if sheet_name and sheet_name in wb.sheetnames:
            ws = wb[sheet_name]
        else:
            ws = wb.active
            if sheet_name:
                available = ", ".join(wb.sheetnames)
                return f"工作表 '{sheet_name}' 不存在。可用: {available}"

        output_parts = [f"工作表: {ws.title}"]
        row_count = 0

        for row in ws.iter_rows(values_only=True):
            if row_count >= max_rows:
                output_parts.append(f"... (仅显示前 {max_rows} 行)")
                break
            # 将 None 转为空字符串
            cells = [str(cell) if cell is not None else "" for cell in row]
            if any(cells):  # 跳过全空行
                output_parts.append(" | ".join(cells))
                row_count += 1

        wb.close()

        # 添加元信息
        sheet_list = ", ".join(wb.sheetnames) if hasattr(wb, 'sheetnames') else ws.title
        return f"文件: {path.name}\n所有工作表: {sheet_list}\n\n" + "\n".join(output_parts)
    except Exception as e:
        return f"读取 Excel 文件失败: {e}"


# ---------- 结构化输出工具 ----------


def code_output(title: str, language: str, code: str, explanation: str, dependencies: list | None = None, **kwargs) -> str:
    """编程模式：将代码以结构化 JSON 返回"""
    output = {
        "schema": "code_output",
        "schema_description": "编程模式：返回可复制的代码脚本或 JSON 数据",
        "data": {
            "title": title,
            "language": language,
            "code": code,
            "explanation": explanation,
            "dependencies": dependencies or [],
        },
    }
    return json.dumps(output, ensure_ascii=False, indent=2)


def document_analysis(
    document_title: str,
    document_type: str,
    summary: str,
    structure: list | None = None,
    key_data: list | None = None,
    action_items: list | None = None,
    **kwargs,
) -> str:
    """写作模式：将文档分析结果以结构化 JSON 返回"""
    output = {
        "schema": "document_analysis",
        "schema_description": "写作模式：对文档内容进行结构化分析",
        "data": {
            "document_title": document_title,
            "document_type": document_type,
            "summary": summary,
            "structure": structure or [],
            "key_data": key_data or [],
            "action_items": action_items or [],
        },
    }
    return json.dumps(output, ensure_ascii=False, indent=2)


# ============================================================
# 工具注册表
# ============================================================

TOOL_REGISTRY: dict[str, Callable[..., str]] = {
    "get_current_time": get_current_time,
    "calculate": calculate,
    "web_search": web_search,
    "get_weather": get_weather,
    "read_file": read_file,
    "run_python": run_python,
    "read_pdf": read_pdf,
    "read_docx": read_docx,
    "read_excel": read_excel,
    "code_output": code_output,
    "document_analysis": document_analysis,
}


def execute_tool(name: str, arguments: dict) -> str:
    """执行指定工具并返回结果"""
    func = TOOL_REGISTRY.get(name)
    if not func:
        return f"未知工具: {name}"
    try:
        result = func(**arguments)
        return str(result)
    except Exception as e:
        return f"工具执行失败 [{name}]: {e}"
