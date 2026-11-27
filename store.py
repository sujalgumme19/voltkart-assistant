"""Import evidence, manage uploaded sources, and persist a local chat."""

import csv
import hashlib
import io
import json
import re
import sqlite3
import time
from contextlib import closing, contextmanager
from datetime import date, datetime, timezone
from pathlib import Path

from docx import Document
from pypdf import PdfReader


DATABASE = Path(__file__).resolve().parent / "runtime" / "voltkart.sqlite3"


@contextmanager
def connect():
    DATABASE.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(DATABASE)) as connection, connection:
        connection.row_factory = sqlite3.Row
        yield connection


def initialize():
    with connect() as db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS sources (
                id TEXT PRIMARY KEY,
                filename TEXT,
                kind TEXT,
                metadata TEXT
            );
            CREATE TABLE IF NOT EXISTS excerpts (
                source_id TEXT,
                location TEXT,
                document_date TEXT,
                content TEXT
            );
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY,
                role TEXT,
                timestamp TEXT,
                body TEXT
            );
        """)
        db.execute("BEGIN IMMEDIATE")
        db.execute("""
            CREATE TABLE IF NOT EXISTS chats (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL
            )
        """)
        db.execute("""
            INSERT INTO chats (title)
            SELECT 'Chat 1'
            WHERE NOT EXISTS (SELECT 1 FROM chats)
        """)

        columns = {
            row["name"] for row in db.execute("PRAGMA table_info(messages)")
        }
        if "chat_id" not in columns:
            db.execute("""
                ALTER TABLE messages
                ADD COLUMN chat_id INTEGER NOT NULL DEFAULT 1
            """)

        db.execute("""
            CREATE INDEX IF NOT EXISTS idx_messages_chat_id
            ON messages (chat_id, id)
        """)


def identifier(value):
    return re.sub(r"[^a-z0-9]+", "_", value.lower()).strip("_")


def quote(name):
    return '"' + name.replace('"', '""') + '"'


def import_csv(db, filename, data, token):
    reader = csv.reader(io.StringIO(data.decode("utf-8-sig"), newline=""))
    headers = [identifier(name) for name in next(reader, [])]

    if not headers or "" in headers or len(set(headers)) != len(headers):
        raise ValueError(
            "CSV column names must be unique and nonempty after normalization."
        )

    rows = []
    for row in reader:
        if not row:
            continue
        if len(row) != len(headers):
            raise ValueError(f"Column count mismatch on row {reader.line_num}.")
        rows.append([cell.strip() or None for cell in row])

    base = identifier(Path(filename).stem) or "upload"
    table = f"data_{base}"
    if db.execute(
        "SELECT 1 FROM sources WHERE kind = 'csv' AND metadata = ?",
        (table,),
    ).fetchone():
        table = f"{table}_{token}"

    fields = []
    columns = zip(*rows) if rows else [()] * len(headers)

    for name, cells in zip(headers, columns):
        values = [cell for cell in cells if cell is not None]
        kind = "TEXT"

        if values and all(
            re.fullmatch(r"-?(0|[1-9][0-9]{0,17})", cell) for cell in values
        ):
            kind = "INTEGER"
        elif values and all(
            re.fullmatch(r"-?(0|[1-9][0-9]*)(\.[0-9]+)?", cell)
            for cell in values
        ):
            kind = "REAL"

        fields.append(f"{quote(name)} {kind}")

    db.execute(f"CREATE TABLE {quote(table)} ({', '.join(fields)})")

    placeholders = ", ".join("?" for _ in headers)
    db.executemany(f"INSERT INTO {quote(table)} VALUES ({placeholders})", rows)

    return table


def document_date(filename, content):
    match = re.search(r"(?:Document|Effective) Date:\s*([^\n]+)", content, re.I)
    candidates = [match.group(1).strip()] if match else []
    candidates.extend(re.findall(r"\d{4}-\d{2}-\d{2}", filename))

    for value in candidates:
        try:
            return date.fromisoformat(value).isoformat()
        except ValueError:
            try:
                return datetime.strptime(value, "%d %B %Y").date().isoformat()
            except ValueError:
                continue

    return "Unknown"


def parse_document(filename, suffix, data):
    if suffix == "pdf":
        reader = PdfReader(io.BytesIO(data))
        parts = [
            (f"Page {index}", page.extract_text() or "")
            for index, page in enumerate(reader.pages, 1)
        ]
    else:
        if suffix == "docx":
            doc = Document(io.BytesIO(data))
            lines = [
                (
                    paragraph.text.strip(),
                    bool(paragraph.style and paragraph.style.name.startswith("Heading")),
                )
                for paragraph in doc.paragraphs
            ]

            for index, table in enumerate(doc.tables, 1):
                lines.append((f"Table {index}", True))
                lines.extend(
                    (" | ".join(cell.text for cell in row.cells), False)
                    for row in table.rows
                )
        else:
            raw_lines = data.decode("utf-8-sig").splitlines()
            lines = []

            for index, line in enumerate(raw_lines):
                heading = bool(re.match(r"^\d+\.\s|^#{1,6}\s", line))
                underlined = (
                    index + 1 < len(raw_lines)
                    and bool(re.fullmatch(r"-{3,}", raw_lines[index + 1].strip()))
                )
                lines.append((line.strip(), heading or underlined))

        parts = []
        section = "Opening text"
        buffer = []

        for line, heading in lines:
            if heading and line:
                if buffer:
                    parts.append((section, "\n".join(buffer)))
                section = line
                buffer = []
            elif line and not re.fullmatch(r"[-=]+", line):
                buffer.append(line)

        if buffer:
            parts.append((section, "\n".join(buffer)))

    version = document_date(filename, "\n".join(body for _, body in parts))
    excerpts = []

    for location, body in parts:
        body = body.strip()

        for start in range(0, len(body), 2600):
            label = location
            if len(body) > 2800:
                label = f"{location}, excerpt {start // 2600 + 1}"

            excerpts.append((label, version, body[start : start + 2800]))

            if start + 2800 >= len(body):
                break

    if not excerpts:
        raise ValueError("No text was extracted. Scanned PDFs require OCR before upload.")

    return excerpts


def ingest(filename, data):
    filename = Path(filename.replace("\\\\", "/")).name
    suffix = Path(filename).suffix.lower().lstrip(".")

    if suffix not in {"csv", "pdf", "docx", "txt", "md"}:
        raise ValueError("Upload CSV, PDF, DOCX, TXT, or Markdown.")

    token = hashlib.sha256(filename.encode() + b"\0" + data).hexdigest()

    with connect() as db:
        db.execute("BEGIN IMMEDIATE")

        if db.execute("SELECT 1 FROM sources WHERE id = ?", (token,)).fetchone():
            return filename

        metadata = import_csv(db, filename, data, token) if suffix == "csv" else ""

        db.execute(
            "INSERT INTO sources (id, filename, kind, metadata) VALUES (?, ?, ?, ?)",
            (token, filename, suffix, metadata),
        )

        if suffix != "csv":
            parts = parse_document(filename, suffix, data)
            db.executemany(
                """
                INSERT INTO excerpts (source_id, location, document_date, content)
                VALUES (?, ?, ?, ?)
                """,
                [(token, *part) for part in parts],
            )

    return filename


def catalog():
    with connect() as db:
        schemas = {}

        for row in db.execute("SELECT filename, metadata FROM sources WHERE kind = 'csv'"):
            table = row["metadata"]
            columns = db.execute(f"PRAGMA table_info({quote(table)})").fetchall()
            schemas[table] = {
                "filename": row["filename"],
                "columns": {column["name"]: column["type"] for column in columns},
            }

        docs = [
            dict(row)
            for row in db.execute("""
                SELECT e.rowid AS id, s.filename, e.location, e.document_date, e.content
                FROM excerpts e
                JOIN sources s ON s.id = e.source_id
                ORDER BY e.document_date = 'Unknown', e.document_date DESC, e.rowid
            """)
        ]

    return schemas, docs


def files():
    with connect() as db:
        return [
            dict(row)
            for row in db.execute(
                "SELECT id, filename, kind FROM sources ORDER BY rowid"
            )
        ]


def remove_source(source_id):
    """Remove the uploaded copy and its indexed content from SQLite."""
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")

        source = db.execute(
            "SELECT kind, metadata FROM sources WHERE id = ?",
            (source_id,),
        ).fetchone()

        if source is None:
            return False

        if source["kind"] == "csv":
            table = quote(source["metadata"])
            db.execute(f"DROP TABLE IF EXISTS {table}")
        else:
            db.execute(
                "DELETE FROM excerpts WHERE source_id = ?",
                (source_id,),
            )

        db.execute("DELETE FROM sources WHERE id = ?", (source_id,))

    return True


def execute_query(sql, schemas):
    """Execute a bounded SELECT against uploaded tables and log actual reads."""
    if not re.match(r"^\s*(SELECT|WITH)\b", sql, re.I):
        raise ValueError("Expected a SELECT query.")

    used = set()
    allowed = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_RECURSIVE}
    functions = set(
        (
            "sum avg count min max round abs coalesce ifnull nullif typeof "
            "date datetime strftime cast lower upper trim length substr replace "
            "row_number rank dense_rank total unicode instr printf glob like "
            "group_concat lead lag julianday iif concat"
        ).split()
    )

    def authorize(action, first, second, database, context):
        if action == sqlite3.SQLITE_READ and database == "main" and first in schemas:
            used.add(first)
            return sqlite3.SQLITE_OK
        if action in allowed:
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_FUNCTION and second and second.lower() in functions:
            return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY

    with connect() as db:
        deadline = time.monotonic() + 3
        db.set_authorizer(authorize)
        db.set_progress_handler(lambda: int(time.monotonic() >= deadline), 1000)

        try:
            cursor = db.execute(sql)
            columns = [column[0] for column in cursor.description]
            rows = [list(row) for row in cursor.fetchmany(201)]

            if not used:
                raise ValueError("The query did not read uploaded data.")
            if len(rows) > 200:
                raise ValueError(
                    "Aggregate or filter the query to at most 200 result rows."
                )

            return {"columns": columns, "rows": rows}, sorted(used)
        finally:
            db.set_progress_handler(None, 0)
            db.set_authorizer(None)


def list_chats():
    with connect() as db:
        return [
            dict(row)
            for row in db.execute("SELECT id, title FROM chats ORDER BY id")
        ]


def create_chat():
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")

        row = db.execute("""
            SELECT COALESCE(MAX(CAST(SUBSTR(title, 6) AS INTEGER)), 0) AS last_number
            FROM chats
        """).fetchone()

        title = f"Chat {row['last_number'] + 1}"
        cursor = db.execute("INSERT INTO chats (title) VALUES (?)", (title,))
        return {"id": cursor.lastrowid, "title": title}


def delete_chat(chat_id):
    """Delete one conversation and return the ID of a chat to open next."""
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        chat = db.execute(
            "SELECT id FROM chats WHERE id = ?", (chat_id,)
        ).fetchone()
        if chat is None:
            return None

        db.execute("DELETE FROM messages WHERE chat_id = ?", (chat_id,))
        db.execute("DELETE FROM chats WHERE id = ?", (chat_id,))

        remaining = db.execute(
            "SELECT id FROM chats ORDER BY id LIMIT 1"
        ).fetchone()
        if remaining is not None:
            return remaining["id"]

        # If no chats remain, create a new one
        cursor = db.execute(
            "INSERT INTO chats (title) VALUES (?)",
            ("Chat 1",),
        )
        return cursor.lastrowid


def history(chat_id=1):
    with connect() as db:
        rows = db.execute(
            """
            SELECT role, timestamp, body
            FROM messages
            WHERE chat_id = ?
            ORDER BY id
            """,
            (chat_id,),
        )
        return [
            {
                "role": row["role"],
                "timestamp": row["timestamp"],
                **json.loads(row["body"]),
            }
            for row in rows
        ]


def save_turn(question, asked_at, answer, web_search=False, chat_id=1):
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    user_message = json.dumps({"text": question, "web_search": web_search})

    with connect() as db:
        db.executemany(
            """
            INSERT INTO messages (chat_id, role, timestamp, body)
            VALUES (?, ?, ?, ?)
            """,
            [
                (chat_id, "user", asked_at, user_message),
                (chat_id, "assistant", now, json.dumps(answer)),
            ],
        )

    return history(chat_id)