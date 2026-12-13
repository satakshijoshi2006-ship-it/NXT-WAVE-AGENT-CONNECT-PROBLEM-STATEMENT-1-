
import json
import os
from pathlib import Path
from typing import Any

import requests
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from hardware import (
    get_cpu_info,
    get_memory_info,
    get_storage_info,
    get_gpu_info,
    get_motherboard_memory_info,
    get_all_hardware,
)

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"

OLLAMA_URL = os.getenv(
    "OLLAMA_URL",
    "http://localhost:11434"
).rstrip("/")

OLLAMA_MODEL = os.getenv(
    "OLLAMA_MODEL",
    "llama3.2:1b"
)

app = FastAPI(
    title="Hardware Q&A Assistant",
    version="1.0.0"
)

app.mount(
    "/static",
    StaticFiles(directory=STATIC_DIR),
    name="static"
)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    history: list[dict[str, Any]] = Field(default_factory=list)


TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "get_memory_info",
            "description": "Inspect installed RAM and operating-system memory usage.",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": []
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "get_cpu_info",
            "description": "Inspect processor model, cores, threads and architecture.",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": []
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "get_storage_info",
            "description": "Inspect storage devices and identify NVMe/SATA/other transport when available.",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": []
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "get_gpu_info",
            "description": "Inspect graphics devices using PCI information.",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": []
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "get_motherboard_memory_info",
            "description": "Inspect motherboard and DIMM slot information.",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": []
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "get_all_hardware",
            "description": "Inspect CPU, memory, storage, GPU and motherboard memory details.",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": []
            }
        }
    }
]


TOOL_FUNCTIONS = {
    "get_memory_info": get_memory_info,
    "get_cpu_info": get_cpu_info,
    "get_storage_info": get_storage_info,
    "get_gpu_info": get_gpu_info,
    "get_motherboard_memory_info": get_motherboard_memory_info,
    "get_all_hardware": get_all_hardware
}


SYSTEM_PROMPT = """
You are a careful Linux hardware assistant.

You MUST call the relevant hardware inspection tool before answering
questions about this machine.

Never guess hardware specifications.
Use only facts returned by the inspection tools.

If a field is missing, permission denied, or unavailable,
clearly explain that to the user.

Do not claim that a device is upgradeable unless the collected data supports it.

For RAM upgrade questions, distinguish:
- Installed RAM
- Detected memory slots
- Empty slots
- Maximum motherboard memory capacity

If maximum capacity is unavailable, explain that it cannot be confirmed.

Explain technical terms in plain language.
Keep answers useful and concise.

Only call the provided tools.
Never request or execute arbitrary shell commands.

For follow-up questions, use conversation context,
but re-inspect hardware when needed.
"""


def run_tool(name: str) -> dict[str, Any]:
    function = TOOL_FUNCTIONS.get(name)

    if function is None:
        return {"error": "Tool is not allow-listed."}

    try:
        result = function()

        if isinstance(result, dict):
            return result

        return {"result": result}

    except Exception as exc:
        return {
            "error": f"Inspection failed: {type(exc).__name__}: {exc}"
        }


@app.get("/")
def home():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/health")
def health():
    try:
        response = requests.get(
            f"{OLLAMA_URL}/api/tags",
            timeout=5
        )

        response.raise_for_status()

        return {
            "status": "ok",
            "ollama_connected": True,
            "model": OLLAMA_MODEL,
            "detail": "Ollama connected"
        }

    except requests.RequestException as exc:
        return {
            "status": "ok",
            "ollama_connected": False,
            "model": OLLAMA_MODEL,
            "detail": str(exc)
        }


@app.get("/api/system/summary")
def system_summary():
    try:
        return get_all_hardware()

    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Hardware inspection failed: {exc}"
        )


@app.post("/api/chat")
def chat(request: ChatRequest):
    user_text = request.message.strip()

    if not user_text:
        raise HTTPException(
            status_code=400,
            detail="Please enter a question."
        )

    messages = [
        {
            "role": "system",
            "content": SYSTEM_PROMPT
        }
    ]

    for item in request.history[-10:]:
        role = item.get("role")
        content = item.get("content", "")

        if role in ("user", "assistant") and isinstance(content, str):
            messages.append({
                "role": role,
                "content": content[:2000]
            })

    messages.append({
        "role": "user",
        "content": user_text
    })

    try:
        for _ in range(5):
            response = requests.post(
                f"{OLLAMA_URL}/api/chat",
                json={
                    "model": OLLAMA_MODEL,
                    "messages": messages,
                    "tools": TOOLS,
                    "stream": False,
                    "options": {
                        "temperature": 0.1
                    }
                },
                timeout=120
            )

            response.raise_for_status()

            try:
                data = response.json()
            except ValueError:
                raise HTTPException(
                    status_code=502,
                    detail="Ollama returned an invalid JSON response."
                )

            assistant_message = data.get("message")

            if not isinstance(assistant_message, dict):
                raise HTTPException(
                    status_code=502,
                    detail="Ollama returned an invalid assistant message."
                )

            tool_calls = assistant_message.get("tool_calls") or []

            if not tool_calls:
                answer = assistant_message.get("content", "")

                if not isinstance(answer, str):
                    answer = ""

                answer = answer.strip()

                if not answer:
                    answer = (
                        "I couldn't produce an answer from the "
                        "available hardware information. Please try again."
                    )

                return {
                    "answer": answer,
                    "model": OLLAMA_MODEL
                }

            messages.append(assistant_message)

            for call in tool_calls:
                function_data = call.get("function", {})
                tool_name = function_data.get("name", "")

                result = run_tool(tool_name)

                messages.append({
                    "role": "tool",
                    "tool_name": tool_name,
                    "content": json.dumps(result, default=str)
                })

        return {
            "answer": (
                "I gathered the available hardware information, "
                "but the model requested too many inspection steps. "
                "Please ask a more specific question."
            ),
            "model": OLLAMA_MODEL
        }

    except requests.ConnectionError:
        raise HTTPException(
            status_code=503,
            detail="Ollama is not reachable. Check the Ollama service."
        )

    except requests.Timeout:
        raise HTTPException(
            status_code=504,
            detail="The AI model took too long to respond. Please try again."
        )

    except requests.HTTPError as exc:
        detail = (
            exc.response.text[:1000]
            if exc.response is not None
            else str(exc)
        )

        raise HTTPException(
            status_code=502,
            detail=f"Ollama returned an HTTP error: {detail}"
        )

    except requests.RequestException as exc:
        raise HTTPException(
            status_code=502,
            detail=f"Could not communicate with Ollama: {exc}"
        )
