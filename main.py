"""FastAPI routes and PDF export for VoltKart."""

import base64
import io
import logging
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from xml.sax.saxutils import escape

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer

from charts import chart_drawing

import assistant
import store


ROOT = Path(__file__).resolve().parent
CHAT_LOCK = Lock()
MAX_BYTES = 12 * 1024 * 1024
logger = logging.getLogger("uvicorn.error")


@asynccontextmanager
async def lifespan(app: FastAPI):
    store.initialize()
    yield


app = FastAPI(title="VoltKart Assistant", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")


class Question(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    web_search: bool = False
    chat_id: int = Field(default=1, ge=1)


def require_chat(chat_id: int):
    for chat in store.list_chats():
        if chat["id"] == chat_id:
            return chat
    raise HTTPException(status_code=404, detail="Chat not found.")


@app.get("/")
def index():
    return FileResponse(ROOT / "static" / "index.html")


@app.get("/api/state")
def state(chat_id: int | None = None):
    with CHAT_LOCK:
        chats = store.list_chats()
        if chat_id is None:
            chat_id = chats[0]["id"]
        if not any(chat["id"] == chat_id for chat in chats):
            raise HTTPException(status_code=404, detail="Chat not found.")

        return {
            "chat_id": chat_id,
            "files": store.files(),
            "chats": chats,
            "messages": store.history(chat_id),
        }


@app.post("/api/chats", status_code=201)
def new_chat():
    with CHAT_LOCK:
        return store.create_chat()


@app.delete("/api/chats/{chat_id}")
def remove_chat(chat_id: int):
    with CHAT_LOCK:
        next_chat_id = store.delete_chat(chat_id)
        if next_chat_id is None:
            raise HTTPException(status_code=404, detail="Chat not found.")
        return {"next_chat_id": next_chat_id}


@app.post("/api/upload")
def upload(files: list[UploadFile] = File(...)):
    added = []
    errors = []

    for file in files:
        name = file.filename or "Unnamed file"
        try:
            data = file.file.read(MAX_BYTES + 1)
            if len(data) > MAX_BYTES:
                raise ValueError("The file exceeds 12 MiB.")
            added.append(store.ingest(name, data))
        except ValueError as error:
            errors.append({"file": name, "error": str(error)})
        except Exception:
            logger.exception("Could not read uploaded file")
            errors.append({
                "file": name,
                "error": "Could not import this file. Check its format.",
            })

    return {"added": added, "errors": errors, "files": store.files()}


@app.delete("/api/sources/{source_id}")
def delete_source(source_id: str):
    with CHAT_LOCK:
        if not store.remove_source(source_id):
            raise HTTPException(404, "This file is no longer in the source list.")
        return {"files": store.files()}


@app.post("/api/chat")
def chat(question: Question):
    text = question.text.strip()
    if not text:
        raise HTTPException(422, "Enter a question.")

    asked_at = datetime.now(timezone.utc).isoformat(timespec="seconds")

    with CHAT_LOCK:
        require_chat(question.chat_id)
        messages = store.history(question.chat_id)

        logger.info(
            "VoltKart chat_id=%s web_search=%s history_messages=%s",
            question.chat_id,
            question.web_search,
            len(messages),
        )

        try:
            result = assistant.answer(text, messages, web_search=question.web_search)
        except assistant.ProviderError as error:
            raise HTTPException(503, str(error)) from error

        web_citations = sum(
            1 for source in result.get("sources", {}).values() if source.get("url")
        )
        logger.info("VoltKart web citations=%s", web_citations)

        return {
            "messages": store.save_turn(
                text,
                asked_at,
                result,
                web_search=question.web_search,
                chat_id=question.chat_id,
            )
        }


def make_pdf(messages):
    result = io.BytesIO()
    styles = getSampleStyleSheet()
    body = styles["BodyText"]
    body.splitLongWords = True
    story = [Paragraph("VoltKart chat transcript", styles["Title"])]

    if not messages:
        story.append(Paragraph("This chat is empty.", body))

    def paragraph(value):
        safe_text = escape(value.replace("₹", "INR ")).replace("\n", "<br/>")
        return Paragraph(safe_text, body)

    for item in messages:
        role = "You" if item["role"] == "user" else "VoltKart Assistant"
        timestamp = escape(item["timestamp"])
        story.append(Paragraph(f"{role} · {timestamp}", styles["Heading3"]))

        if item["role"] == "user":
            mode = "Not recorded"
            if "web_search" in item:
                mode = "On" if item["web_search"] else "Off"
            story.append(paragraph(f"Web search: {mode}"))

        chart = item.get("chart")
        if chart and chart.get("svg"):
            story.append(chart_drawing(chart))
            story.append(Spacer(1, 8))
        elif chart and chart.get("png_base64"):
            image = io.BytesIO(base64.b64decode(chart["png_base64"]))
            story.append(Image(image, width=440, height=264))
            story.append(Spacer(1, 8))

        if not item.get("blocks"):
            story.append(paragraph(item["text"]))
            continue

        for block in item["blocks"]:
            citations = ", ".join(block["sources"])
            story.append(paragraph(f"{block['text']}  [{citations}]"))

            for source_id in block["sources"]:
                source = item["sources"][source_id]
                story.append(paragraph(f"[{source_id}] {source['label']}"))
                if source.get("url"):
                    story.append(paragraph(source["url"]))
                if source.get("query"):
                    story.append(paragraph("SQL: " + source["query"]))

            story.append(Spacer(1, 5))

    SimpleDocTemplate(result, title="VoltKart chat transcript").build(story)
    result.seek(0)
    return result


@app.get("/api/export")
def export(chat_id: int = 1):
    with CHAT_LOCK:
        chat = require_chat(chat_id)
        messages = store.history(chat_id)

    number = chat["title"].removeprefix("Chat ").strip()
    filename = f"chat{number if number.isascii() and number.isdigit() else chat_id}.pdf"

    return StreamingResponse(
        make_pdf(messages),
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )