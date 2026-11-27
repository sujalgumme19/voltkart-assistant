# VoltKart Assistant

VoltKart is a local chat application for exploring retail data. It answers questions from uploaded CSVs and dated policy documents, shows the evidence behind its answers, and exports conversations to PDF. The optional web toggle adds Brave Search evidence.

## Setup

Install Git and Python 3.12. Create a Gemini API key for a project with access to a text generation model. A Brave Search API key is needed for the web search bonus.

Clone this repository, then open the repository folder in VS Code. Run the following in PowerShell from the folder containing `main.py` and `requirements.txt`:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Edit `.env`:

```dotenv
GEMINI_API_KEY=your_gemini_key
GEMINI_MODEL=gemini-3.5-flash-lite
BRAVE_SEARCH_API_KEY=
```

Use a Gemini model ID enabled for your API project. Enter a Brave key if you plan to enable web search. Keep real keys in `.env`, and keep the example keys blank.

```powershell
.\.venv\Scripts\python.exe -m uvicorn main:app --host 127.0.0.1 --port 8000
```

On macOS or Linux, use `python3 -m venv .venv`, substitute `.venv/bin/python` in the commands above, and use `cp .env.example .env`.

Open [http://127.0.0.1:8000](http://127.0.0.1:8000). Upload the supplied CSVs, documents, and `DATA_DICTIONARY.md` from the sample bundle. Ask a question such as “Which store had the highest revenue in 2025, and who manages it?” Expand the citation to inspect the SQL.

## Architecture

```mermaid
flowchart TD
    UI["Browser chat and upload UI"] --> API["FastAPI routes"]
    API --> DB["SQLite sources and chat history"]
    API --> PLAN["Gemini retrieval planner"]
    DB --> PLAN
    PLAN --> SQL["Read-only SQLite query"]
    PLAN --> DOCS["Dated document excerpts"]
    PLAN -->|"Enabled and relevant"| WEB["Brave Search"]
    SQL --> EVIDENCE["Retrieved evidence"]
    DOCS --> EVIDENCE
    WEB --> EVIDENCE
    EVIDENCE --> ANSWER["Gemini answer with citations"]
    SQL --> CHART["ReportLab chart"]
    ANSWER --> API
    CHART --> API
    DB --> PDF["ReportLab PDF export"]
```

The browser sends the question, active chat ID, and web search setting to FastAPI. Gemini plans the lookups. SQLite executes the table query, the document lookup returns dated excerpts, and Brave supplies public web results when enabled and relevant. Gemini writes from that evidence. For chart requests, ReportLab plots values directly from the SQLite result.

| File | Responsibility |
| --- | --- |
| `main.py` | API routes, chat selection, uploads, and PDF export |
| `store.py` | CSV import, document extraction, bounded read-only SQL, and persistence |
| `assistant.py` | Gemini planning and writing, document retrieval, Brave Search, and citation handling |
| `charts.py` | Bar, line, and pie chart rendering |
| `static/` | Chat interface, source management, citations, and chart display |

## Requirements implemented

| Requirement | How it works |
| --- | --- |
| Chat interface | The browser renders complete responses with Markdown, tables, code, and expandable citations. |
| Uploads | Import CSV, PDF, DOCX, TXT, and the Markdown data dictionary. Files appear in a shared source list, and users can add or remove sources later. |
| Questions across related tables | Gemini receives registered table names and schemas. SQLite executes the generated read-only joins and aggregations. |
| Dated documents | Excerpts carry document dates and page or section labels. The answer prompt prefers the latest version stating each fact and attributes older-only facts. |
| Citations | Table citations show source files and executed SQL. Document citations show the filename, document date, and page or section. Insufficient evidence can produce an explicit fallback. |
| Conversation memory | SQLite saves each chat’s messages. Follow-ups use the selected chat’s history, which survives a backend restart. |
| PDF export | The selected chat exports with ordered turns, timestamps, citations, SQL, web search state, web URLs, and charts when present. |

### Bonus features attempted

- **Web search.** The checkbox grants permission for that message. Brave returns source titles and URLs that can be cited alongside uploads.
- **Multiple chats.** Create, switch, resume, and delete conversations. Each chat has its own history and PDF. Uploaded sources are shared across chats.
- **Charts.** Bar and line charts include titles and axis labels. Pie charts include titles and legends. The chart data and SQL citation let users verify the plotted values.

## Evaluation

Use the exact questions from the assignment and export each conversation using **Download chat PDF**. Keep the exported files in `evaluation/`.

| File | Questions |
| --- | --- |
| `evaluation/chat1.pdf` | Q1–Q5, Q15–Q16, and Q19 after switching back from Chat 2 |
| `evaluation/chat2.pdf` | Q6–Q14, followed by Q20 after restarting the backend and reopening Chat 2 |
| `evaluation/chat3.pdf` | Q17–Q18 with the web search toggle settings specified in the brief |

## Known limitations and improvements

- SQL can execute successfully and still apply the wrong filter. One observed failure used `Laptop` where the CSV stored `Laptops`. The planner receives stored category values to reduce this error. With more time, I would validate filters against stored values and add regression checks for evaluation questions.
- Document retrieval uses keyword matching and a bounded context. I would add stronger retrieval and test version conflicts on larger bundles. Image-only PDFs require OCR before upload.
- Brave search excerpts can be incomplete, and retailer policies can vary by listing. I would improve source selection and verify policy details against the relevant page before generalizing.
- Gemini and Brave depend on network access and provider capacity. I would improve error reporting and add a replayable evaluation suite that checks retrieval, query results, and citation links independently.

The runtime database lives in `runtime/`. Keep it in place when testing persistence. Share the exported evaluation PDFs with reviewers and keep `.env`, `.venv/`, and `runtime/` out of Git.
