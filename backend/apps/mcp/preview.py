"""Bound only the in-process MCP tool response, after the record has been saved."""
import json
from contextvars import ContextVar
from dataclasses import dataclass

import httpx
import pandas as pd
from mcp.types import CallToolResult, JSONRPCResponse, TextContent

from common.utils.data_format import DataFormat

tool_request = ContextVar("mcp_tool_request", default=False)
# Leave room for the actual request ID and SSE framing.
MAX_BYTES = 1024 * 1024 - 4096


def tool_client(app):
    async def dispatch(scope, receive, send):
        token = tool_request.set(True)
        try:
            await app(scope, receive, send)
        finally:
            tool_request.reset(token)

    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=dispatch, raise_app_exceptions=False),
        base_url="http://apiserver", timeout=10.0,
    )


@dataclass
class Table:
    rows: list
    columns: list


def fits(text):
    content = TextContent(type="text", text=text)
    result = CallToolResult(content=[content])
    response = JSONRPCResponse(jsonrpc="2.0", id=0, result=result.model_dump(exclude_none=True))
    return len(response.model_dump_json(exclude_none=True).encode()) <= MAX_BYTES


def preview(chunks, stream, record_id, saved_rows):
    table = next((chunk for chunk in chunks if isinstance(chunk, Table)), None)
    if stream:
        count = len(table.rows) if table else 0

        def render(n, metadata):
            parts = []
            for chunk in chunks:
                if isinstance(chunk, Table):
                    if n:
                        frame = pd.DataFrame(chunk.rows[:n], columns=chunk.columns)
                        parts.append(DataFormat.safe_convert_to_string(frame).to_markdown(index=False) + "\n\n")
                    elif metadata:
                        parts.append("\n")
                    if metadata:
                        parts.append(json.dumps(metadata) + "\n\n")
                else:
                    parts.append(chunk)
            if metadata and not table:
                parts.append(json.dumps(metadata))
            return "".join(parts)
    else:
        payload = chunks[-1]
        data = payload.get("data", {})
        rows = data.get("data", [])
        count = len(rows)

        def render(n, metadata):
            if not metadata:
                return payload
            return {**payload, **metadata, "data": {**data, "data": rows[:n]}}

    def candidate(n, truncated=True):
        metadata = {"truncated": True, "returned_rows": n, "saved_rows": saved_rows,
                    "record_id": record_id} if truncated else {}
        value = render(n, metadata)
        text = value if stream else json.dumps(value, indent=2, ensure_ascii=False)
        return value if fits(text) else None

    # Avoid rendering a multi-megabyte table just to discard most of it.
    low = 0
    high = min(count, 1024)
    while high < count and candidate(high, False) is not None:
        low = high
        high = min(count, high * 2)
    full = candidate(count, False) if high == count else None
    if full is not None:
        return full
    best = candidate(0)
    if best is None:
        # Even the surrounding question, SQL or chart metadata exceeds the budget.
        summary = {"truncated": True, "returned_rows": 0, "saved_rows": saved_rows,
                   "record_id": record_id}
        if stream:
            return json.dumps(summary)
        return {"success": payload.get("success", False), **summary, "data": {"data": []}}
    if low:
        best = candidate(low)
        if best is None:
            high, low = low, 0
            best = candidate(0)
    while low + 1 < high:
        middle = (low + high) // 2
        value = candidate(middle)
        if value is None:
            high = middle
        else:
            low, best = middle, value
    return best
