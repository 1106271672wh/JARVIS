# JARVIS Agent

JARVIS is a local AI Agent assistant built with FastAPI, Groq's OpenAI-compatible API, Structured Output task planning, and a Python Function Calling style tool registry.

## Features

- Two-stage Agent flow: task planning then execution
- Structured Output task plan with Pydantic validation
- Python tool registry with Function Calling-style schemas
- Tools for web search, weather, local file reading, Python execution, PDF/Word/Excel parsing
- FastAPI backend with streaming SSE responses
- Web UI that shows task planning, execution steps, tool results, and final answers

## Project Structure

```text
agent.py              # Agent orchestration, planning, validation, execution
tools.py              # Tool schemas and Python tool implementations
server.py             # FastAPI server and SSE endpoint
main.py               # CLI chat entry
static/               # Web UI
JARVIS.bat            # Windows startup script
requirements.txt      # Python dependencies
开发流程.txt          # Development roadmap
功能设计图.png        # Design diagram
```

## Quick Start

1. Create and activate a virtual environment.

```powershell
python -m venv .venv
.venv\Scripts\activate
```

2. Install dependencies.

```powershell
pip install -r requirements.txt
```

3. Create `.env` from `.env.example`.

```powershell
copy .env.example .env
```

Then fill in:

```text
GROQ_API_KEY=your_groq_api_key_here
```

4. Start the web app.

```powershell
uvicorn server:app --reload --host 127.0.0.1 --port 8000
```

Open:

```text
http://127.0.0.1:8000
```

## Agent Flow

```text
User message
  -> LLM planner generates JSON task plan
  -> Pydantic validates plan and tool arguments
  -> Python executor runs registered tools
  -> LLM summarizes tool results
  -> SSE streams plan, steps, and answer to the UI
```

## Notes

Do not commit `.env`, `.venv`, or generated cache files.
