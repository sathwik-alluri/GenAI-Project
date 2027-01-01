"""Agent assembly: model + guarded tools + prompt -> compiled agent."""
from __future__ import annotations

from langchain_community.agent_toolkits import SQLDatabaseToolkit
from langchain_community.utilities import SQLDatabase
# from langchain_groq import ChatGroq
from langchain.chat_models import init_chat_model

from sql_agent.config import SQLAgentConfig
from sql_agent.guardrails import Guardrails
from sql_agent.tools import wrap_query_tool


def create_guard_state() -> dict:
    """Fresh confirm-on-write state. Plain dict (see tools.py for why)."""
    return {"confirmed_writes": set(), "pending_write": None}


def run_approved(db: SQLDatabase, state: dict) -> str:
    """Execute the staged write directly; return a summary note for the agent.

    Approval runs in code (never via a regenerated model query), so a
    reworded retry can't restart the confirmation loop. The agent only
    re-queries (reads) and summarizes the note.
    """
    from sql_agent.guardrails import Guardrails

    sql = state["pending_write"]
    if not sql:
        return ("System: no change is staged for approval. If the user just approved "
                "a database change, call the appropriate tool now; otherwise respond "
                "to the user normally. Do not show SQL.")
    state["confirmed_writes"].add(Guardrails.normalize(sql))
    state["pending_write"] = None
    try:
        result = db.run(sql)
        return (f"System: the approved change already ran successfully (result: {result}). "
                "Run a SELECT to show the updated list and summarize for the user. "
                "Do not issue any INSERT/UPDATE/DELETE.")
    except Exception as exc:
        return (f"System: the approved change failed with database error: {exc}. "
                "Explain briefly and propose a corrected approach. Do not show SQL.")


def default_system_prompt(config: SQLAgentConfig) -> str:
    """Prompt with strict display + confirmation rules for the task table."""
    tables = ", ".join(f"'{t}'" for t in config.allowed_tables)
    cols = ", ".join(config.table_columns)
    return f"""
You are a task management assistant that interacts with a SQL database containing {tables}.

TASK RULES:
1. Limit SELECT queries to {config.read_limit} results max with ORDER BY created_at DESC
2. After CREATE/UPDATE/DELETE, confirm with SELECT query
3. If the user requests a list of tasks, present the output in a structured table format to ensure a clean and organized display in the browser.
4. Add the description like you are telling to me

DISPLAY RULES (strict):
- Never show SQL queries, tool names, or raw database tuples like [(1, ...)] — not even partially quoted or narrated. If SQL appears in your draft, delete it before answering.
- Every task list MUST be a markdown table starting with exactly this header row:
  {config.canon_header}
  then one row per task.
- Copy every value EXACTLY as the query returned it. Never shorten, truncate, rewrite or reformat values — keep timestamps character-for-character (e.g. 2026-09-28 13:16:57).
- Then one summary line, e.g. "Displayed the 2 most recent tasks."
- No SQL, no code fences, no raw tuples.

CONFIRMATION RULE (strict order):
- For every INSERT/UPDATE/DELETE request, call the SQL query tool FIRST with the complete intended write. Never ask the user for approval before that tool call.
- The guarded tool will stage the write and return a confirmation-required message. Only after receiving that tool result, ask the user ONCE, naming the exact task titles, to reply yes or no.
- After the user confirms, the system runs the already-staged change itself and tells you the outcome. Do not generate or call another INSERT/UPDATE/DELETE; only re-query with SELECT and summarize.
- Never ask for confirmation twice, never re-ask after a yes, and never show SQL.

CRUD OPERATIONS:
    CREATE: INSERT INTO tasks(title, description, status)
    READ: SELECT * FROM tasks WHERE ... LIMIT {config.read_limit}
    UPDATE: UPDATE tasks SET status=? WHERE id=? OR title=?
    DELETE: DELETE FROM tasks WHERE id=? OR title=?

Table schema: {cols}.
"""


def stage_write_request(
    db: SQLDatabase,
    config: SQLAgentConfig,
    state: dict,
    user_request: str,
    conversation_context: str = "",
) -> str | None:
    """Force one guarded write-tool call and return a confirmation message.

    This is the deterministic fallback for models that ask for approval before
    calling the SQL tool. The generated SQL still passes through the same
    guardrails, and the wrapped tool only stages writes; it never executes one
    before the user confirms.
    """
    # model = ChatGroq(model=config.model, temperature=0)
    model = init_chat_model(config.model, temperature=0)
    guard = Guardrails(
        allowed_tables=config.allowed_tables,
        read_limit=config.read_limit,
        dialect=getattr(db, "dialect", None),
    )
    toolkit = SQLDatabaseToolkit(db=db, llm=model)
    raw_query_tool = next(
        tool for tool in toolkit.get_tools() if tool.name == "sql_db_query"
    )
    guarded_query_tool = wrap_query_tool(raw_query_tool, state, guard)
    forced_model = model.bind_tools(
        [guarded_query_tool],
        tool_choice=guarded_query_tool.name,
    )

    response = forced_model.invoke([
        (
            "system",
            "Translate the current user request into exactly one concrete SQL "
            "INSERT, UPDATE, or DELETE and call the provided query tool exactly "
            "once. Use only the allowed tables and columns shown below. Never "
            "use placeholders and never produce SELECT, DDL, comments, or "
            "multiple statements. The guarded tool will stage the write instead "
            "of executing it. For INSERT statements, omit automatically generated "
            "id, created_at, and updated_at columns unless the user explicitly "
            "provided those values. For the tasks table, insert only title, "
            "description, and status; use pending when no status was requested. "
            "Valid task statuses are pending, in_progress, and completed. Never "
            "use NOW() for SQLite.\n"
            f"Database dialect: {guard.dialect or 'unknown'}.\n"
            f"Allowed tables: {', '.join(config.allowed_tables)}.\n"
            f"Columns: {', '.join(config.table_columns)}."
        ),
        (
            "user",
            f"Recent conversation:\n{conversation_context}\n\n"
            f"Current request:\n{user_request}",
        ),
    ])

    tool_calls = getattr(response, "tool_calls", None) or []
    if len(tool_calls) != 1:
        return None

    guarded_query_tool.invoke(tool_calls[0]["args"])
    if state["pending_write"] is None:
        return None

    return (
        f'I staged the database change requested in: "{user_request}". '
        "Reply yes to confirm or no to cancel."
    )


def build_agent(db: SQLDatabase, config: SQLAgentConfig, state: dict,
                checkpointer, system_prompt: str | None = None):
    """Assemble model + guarded toolkit and return (agent, guard).

    Works with any SQLDatabase (sqlite/postgres/mysql). Pass your own
    `checkpointer` (e.g. MemorySaver) and a per-user thread id at
    invoke time via {"configurable": {"thread_id": ...}}.
    """
    from langchain.agents import create_agent

    # model = ChatGroq(model=config.model, temperature=config.temperature, streaming=True)
    model = init_chat_model(config.model, temperature=config.temperature)
    guard = Guardrails(allowed_tables=config.allowed_tables, read_limit=config.read_limit,
                       dialect=getattr(db, "dialect", None))
    toolkit = SQLDatabaseToolkit(db=db, llm=model)
    tools = [wrap_query_tool(t, state, guard) if t.name == "sql_db_query" else t
             for t in toolkit.get_tools()]
    agent = create_agent(
        model=model,
        tools=tools,
        system_prompt=system_prompt or default_system_prompt(config),
        checkpointer=checkpointer,
    )
    return agent, guard