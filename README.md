# Guarded SQL AI Agent

A conversational task-management agent built with Python, LangChain, LangGraph, Google Gemini, SQLAlchemy, SQLGlot, SQLite, and Streamlit. Users can read and manage task data with natural-language requests while application-level guardrails restrict generated SQL.

## Features

- Ask natural-language questions about task data.
- Create, read, update, and delete tasks through a Streamlit chat interface.
- Preserve conversation context during the current application session with LangGraph `MemorySaver`.
- Store demo data locally in SQLite through LangChain's `SQLDatabase` and SQLAlchemy.
- Parse SQL with SQLGlot before it reaches the database.
- Restrict access to configured tables, including references in joins, subqueries, CTEs, and `UNION` branches.
- Block schema-changing commands, multiple statements, SQL comments, system schemas, table-valued functions, and selected dangerous functions.
- Add or lower `LIMIT` clauses on `SELECT` queries.
- Stage `INSERT`, `UPDATE`, and `DELETE` statements until the user explicitly confirms them.
- Execute the exact staged statement after confirmation rather than asking the model to regenerate it.
- Filter internal tool output, model reasoning blocks, raw tuples, and echoed SQL from displayed responses.
- Retry a failed model request once.
- Verify guardrails and display behavior with 99 pytest cases that require no model API key.


## Architecture

```text
Streamlit UI (app.py)
        |
        v
LangChain/LangGraph agent (agent.py)
        |
        +--> Google Gemini
        |
        +--> LangChain SQLDatabaseToolkit
                  |
                  v
        Guarded query tool (tools.py)
                  |
                  v
        SQLGlot policy checks (guardrails.py)
                  |
                  v
        SQLDatabase / SQLAlchemy (db.py)
                  |
                  v
        Local SQLite database (apps/my_tasks.db)
```

For a read request, the agent generates a `SELECT`, the guarded tool validates and caps it, SQLite executes it, and Gemini formats the result.

For a write request, the guarded tool stores the exact SQL in `pending_write`. The database is changed only after the user enters an accepted confirmation or clicks **Confirm**.

## Project structure

```text
GenAI-Project/
├── apps/
│   └── sql_agent/
│       ├── tests/
│       │   ├── conftest.py
│       │   ├── test_display.py
│       │   ├── test_guardrails.py
│       │   └── test_guardrails_tables.py
│       ├── __init__.py
│       ├── agent.py       # Gemini model, SQL toolkit, prompt, and agent assembly
│       ├── app.py         # Streamlit entry point and confirmation workflow
│       ├── config.py      # Defaults and environment-variable overrides
│       ├── db.py          # Database connection and optional demo schema
│       ├── display.py     # Final-response filtering and formatting
│       ├── guardrails.py  # SQL parsing, allow-list, blocklist, and read caps
│       └── tools.py       # Guarded replacement for sql_db_query
├── src/
│   └── genai_project/
│       └── __init__.py    # Package entry point
├── .env.example           # Environment-variable template
├── .gitattributes
├── .gitignore
├── .python-version        # 3.12
├── pyproject.toml         # Project metadata and dependencies
├── requirements.txt
├── README.md
└── uv.lock                # Locked dependency versions
```

## Requirements

- Python 3.11 or later
- Git
- A Google Gemini API key

The default model is:

```text
google_genai:gemini-3.5-flash-lite
```

## Local setup

Clone the repository first:

```powershell
git clone https://github.com/sathwik-alluri/GenAI-Project.git
cd GenAI-Project
```

Run all commands from the repository root, the directory containing `requirements.txt`.

### Windows PowerShell

Create a virtual environment:

```powershell
py -3.11 -m venv .venv
```

If Python 3.11 is not installed, use an available compatible version:

```powershell
python -m venv .venv
```

Activate it:

```powershell
.\.venv\Scripts\Activate.ps1
```

Install dependencies:

```powershell
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

Create the root environment file:

```powershell
Copy-Item .env.example .env
notepad .env
```

Add at least:

```dotenv
GOOGLE_API_KEY=your_google_api_key
SQL_AGENT_MODEL=google_genai:gemini-3.5-flash-lite
```

Start the application:

```powershell
streamlit run apps\sql_agent\app.py --browser.gatherUsageStats=false
```

Open the URL printed by Streamlit, normally:

```text
http://localhost:8501
```

Stop the application with `Ctrl+C`.

### macOS or Linux

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
cp .env.example .env
streamlit run apps/sql_agent/app.py --browser.gatherUsageStats=false
```

## Database

The default configuration creates a local SQLite database at:

```text
apps/my_tasks.db
```

On startup, `db.py` executes `CREATE TABLE IF NOT EXISTS` for this demo table:

```text
tasks
├── id
├── title
├── description
├── status
├── created_at
└── updated_at
```

Valid status values are:

```text
pending
in_progress
completed
```

SQLite data remains after Streamlit restarts. Delete or replace the database only when you intentionally want to remove its records.

For an existing database, configure its SQLAlchemy URI and disable demo-schema creation:

```dotenv
SQL_AGENT_DB_URI=postgresql://user:password@localhost:5432/database
SQL_AGENT_INIT_DEMO=0
SQL_AGENT_TABLES=orders,customers
SQL_AGENT_COLUMNS=id,total,status,created_at
```

Install the required database driver separately for PostgreSQL, MySQL, or another SQLAlchemy-supported database. The current project has been exercised with SQLite; other databases require integration testing for their dialect and schema.

## Configuration

All variables except `GOOGLE_API_KEY` are optional because `config.py` provides demo defaults.

| Variable | Default | Purpose |
| --- | --- | --- |
| `GOOGLE_API_KEY` | None | Required credential for the Gemini API |
| `SQL_AGENT_DB_URI` | Local `apps/my_tasks.db` | SQLAlchemy database URI |
| `SQL_AGENT_MODEL` | `google_genai:gemini-3.5-flash-lite` | LangChain provider and model identifier |
| `SQL_AGENT_TEMPERATURE` | `0.0` | Model randomness |
| `SQL_AGENT_TABLES` | `tasks` | Comma-separated table allow-list |
| `SQL_AGENT_COLUMNS` | `id,title,description,status,created_at` | Columns used in the prompt and display header |
| `SQL_AGENT_READ_LIMIT` | `10` | Maximum rows for a read query |
| `SQL_AGENT_INIT_DEMO` | `1` | Create the demo table when set to `1` |
| `SQL_AGENT_THREAD_ID` | `1` | LangGraph conversation identifier |
| `SQL_AGENT_TITLE` | `SQL Task Agent` | Streamlit page title |

Example demo configuration:

```dotenv
GOOGLE_API_KEY=your_google_api_key
SQL_AGENT_MODEL=google_genai:gemini-3.5-flash-lite
SQL_AGENT_INIT_DEMO=1
SQL_AGENT_TABLES=tasks
SQL_AGENT_COLUMNS=id,title,description,status,created_at
SQL_AGENT_READ_LIMIT=10
SQL_AGENT_THREAD_ID=1
SQL_AGENT_TEMPERATURE=0.0
SQL_AGENT_TITLE=SQL Task Agent
```

Never commit `.env` or expose a real API key in source code, screenshots, logs, or chat messages.

## Example prompts

Read tasks:

```text
Show me the latest tasks.
Show only pending tasks.
How many tasks are completed?
Find tasks containing Gemini in the title.
```

Create a task:

```text
Create a task titled Review proposal with description Review the final project proposal.
```

Update a task:

```text
Mark the Review proposal task as completed.
```

Delete a task:

```text
Delete the task titled Review proposal.
```

`INSERT`, `UPDATE`, and `DELETE` requests are staged first. Review the request and enter `yes`, `yep`, `confirm`, or use the **Confirm** button to execute it. Enter `no` or use **Cancel** to discard it.

## Guardrails

Before `sql_db_query` reaches the database, the wrapper applies these checks:

1. Parse exactly one SQL statement with SQLGlot.
2. Permit only `SELECT`, `INSERT`, `UPDATE`, and `DELETE` roots.
3. Reject comments and multi-statement input.
4. Reject schema-changing operations such as `CREATE`, `DROP`, `ALTER`, `TRUNCATE`, `ATTACH`, `DETACH`, and `PRAGMA`.
5. Reject `SELECT ... INTO`, system schemas, protected system tables, table-valued functions, and selected file, command, or delay functions.
6. Confirm that every referenced real table is allow-listed, including tables in joins, subqueries, CTEs, and set operations.
7. Append a read limit when absent and lower oversized trailing limits.
8. Stage writes for explicit human approval.

These checks do not replace least-privilege database accounts.

## Tests

Run the suite from the repository root:

```powershell
python -m pytest apps\sql_agent\tests -q
```

The current suite contains 99 test cases covering:

- Table allow-list bypass attempts
- Joins, subqueries, CTEs, and `UNION`
- System schemas and protected tables
- Dangerous and unparseable statements
- SQL comments and multi-statement queries
- Read-limit behavior
- Write staging and approved execution
- Worker-thread access
- Response filtering and table formatting
- Reasoning-block and commentary removal

The tests use local or in-memory databases and do not require a Gemini API key.

## Troubleshooting

### Missing Google API key

Confirm that the root `.env` file contains:

```dotenv
GOOGLE_API_KEY=your_google_api_key
```

Restart Streamlit after changing environment variables.

### Application entry point not found

Run the command from the repository root:

```powershell
streamlit run apps\sql_agent\app.py
```

### Database connection error

Check `SQL_AGENT_DB_URI`. For a non-SQLite database, install its SQLAlchemy driver and set:

```dotenv
SQL_AGENT_INIT_DEMO=0
```

### Unexpected query scope

Verify that these settings match the intended schema:

```dotenv
SQL_AGENT_TABLES=tasks
SQL_AGENT_COLUMNS=id,title,description,status,created_at
```

### Temporary model failure

The app retries one failed model call. If the second attempt also fails, check Gemini API availability, account limits, the configured model name, and network access.

## Limitations

- Conversation checkpoints are stored in memory and disappear when the Streamlit process stops.
- SQLite data is local to each computer.
- The default prompt is designed for the `tasks` table. Changing tables and columns may also require adapting the prompt and display behavior.


