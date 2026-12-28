"""MCP result attachments are generated from the saved record on download."""
import hmac
import html
import json
import time
from contextvars import ContextVar
from urllib.parse import urlsplit

import httpx
import orjson
from mcp.types import CallToolResult, JSONRPCResponse, TextContent

from common.core.config import settings

tool_request = ContextVar("mcp_tool_request", default=False)
# Reserve space for the request identifier and SSE framing.
MAX_BYTES = 1024 * 1024 - 4096
LINK_SECONDS = 900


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


def signature(user_id, record_id, expires):
    message = f"sqlbot:mcp-download:v1:{user_id}:{record_id}:{expires}".encode()
    return hmac.digest(settings.SECRET_KEY.encode(), message, "sha256").hex()


def valid_link(user_id, record_id, expires, proof):
    return expires > time.time() and proof.isascii() and hmac.compare_digest(proof, signature(user_id, record_id, expires))


def download_url(user_id, record_id):
    expires = int(time.time()) + LINK_SECONDS
    proof = signature(user_id, record_id, expires)
    # Only use the configured public MCP address, never an incoming Host header.
    images = urlsplit(settings.SERVER_IMAGE_HOST)
    base = ""
    if images.scheme in ("http", "https") and images.netloc and "MCP_PORT" not in images.netloc:
        base = f"{images.scheme}://{images.netloc}{images.path.rstrip('/').removesuffix('/images')}"
    return f"{base}/mcp/results/{record_id}.md?expires={expires}&proof={proof}"


def fits(text):
    result = CallToolResult(content=[TextContent(type="text", text=text)])
    response = JSONRPCResponse(jsonrpc="2.0", id=0, result=result.model_dump(exclude_none=True))
    return len(response.model_dump_json(exclude_none=True).encode()) <= MAX_BYTES


def oversized_table(rows):
    # Pandas pipe tables include at least three delimiter/padding bytes per cell.
    # Stop once the raw text alone guarantees an oversized result.
    size = 0
    for row in rows:
        for cell in row:
            size += 3 + (len(cell.encode()) if isinstance(cell, str) else 0)
            if size > MAX_BYTES:
                return True
    return False


def tool_result(chunks, stream, user_id, record_id, saved_rows):
    # An omitted table is represented by None only inside the tool worker.
    if None not in chunks:
        value = "".join(chunks) if stream else chunks[-1]
        if not saved_rows:
            return value
        text = value if stream else json.dumps(value, indent=2, ensure_ascii=False)
        if fits(text):
            return value
    url = download_url(user_id, record_id)
    if stream:
        link = f"Record ID: {record_id}\n\n[Download Markdown ({saved_rows} saved rows)]({url})\n"
        if chunks[-1] and chunks[-1].startswith("![") and fits(link + chunks[-1]):
            return link + "\n" + chunks[-1]
        return link
    result = {"success": value.get("success", False), "record_id": record_id,
              "saved_rows": saved_rows, "download_url": url}
    for key in ("image_url", "chart", "sql", "message"):
        if key in value and fits(json.dumps({**result, key: value[key]}, indent=2, ensure_ascii=False)):
            result[key] = value[key]
    return result


def markdown_cell(value):
    if value is None:
        return ""
    if not isinstance(value, str):
        value = orjson.dumps(value).decode()
    return html.escape(value).replace("\\", "\\\\").replace("|", "\\|").replace(
        "\r\n", "<br>").replace("\r", "<br>").replace("\n", "<br>")


def markdown_rows(rows, fields):
    def line(values):
        return "| " + " | ".join(map(markdown_cell, values)) + " |\n"

    yield line(fields)
    yield line(["---"] * len(fields))
    batch = []
    for row in rows:
        batch.append(line(row.get(field) for field in fields))
        if len(batch) == 256:
            yield "".join(batch)
            batch.clear()
    if batch:
        yield "".join(batch)
