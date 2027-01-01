"""SQL Task Agent — Streamlit frontend (thin UI layer, logic lives in modules)."""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dotenv import load_dotenv
load_dotenv()

from langgraph.checkpoint.memory import MemorySaver
import streamlit as st

from sql_agent import build_agent, create_guard_state, load_config
from sql_agent.agent import run_approved, stage_write_request
from sql_agent.db import get_db, init_demo_schema
from sql_agent.display import (
    NO_RE,
    YES_RE,
    chunk_text,
    finalize,
)

config = load_config()

if "memory" not in st.session_state:
    st.session_state.memory = MemorySaver()
    st.session_state.history = []

# Keep one plain dictionary for this browser session. The SQL tool receives
# this dictionary directly, so its worker thread never accesses Streamlit's
# session-state API. Persisting the object here prevents pending writes from
# being lost when Streamlit reruns this file after the user confirms.
if "guard_state" not in st.session_state:
    st.session_state.guard_state = create_guard_state()

GUARD_STATE = st.session_state.guard_state

db = get_db(config.db_uri)
if config.init_demo_schema:
    init_demo_schema(db)

agent, _guard = build_agent(db, config, GUARD_STATE, st.session_state.memory)

st.title(config.title)

WRITE_INTENT_RE = re.compile(
    r"\b(create|add|insert|update|edit|change|mark|complete|delete|remove)\b",
    re.IGNORECASE,
)
CONFIRM_REQUEST_RE = re.compile(
    r"\b(confirm|confirmation|reply\s+yes|yes\s+to\s+(?:confirm|proceed)|do\s+you\s+want\s+to)\b",
    re.IGNORECASE,
)


def _asked_before_staging(user_text: str, answer: str) -> bool:
    """Detect a model confirmation request made before a write was staged."""
    return (
        GUARD_STATE["pending_write"] is None
        and WRITE_INTENT_RE.search(user_text) is not None
        and CONFIRM_REQUEST_RE.search(answer) is not None
    )


def render_answer(
    user_text: str,
    thread_id: str,
    allow_write_staging: bool = True,
):
    """Run an agent turn and optionally enforce stage-before-confirm."""
    box = st.chat_message("ai")
    with box:
        space = st.empty()

        def invoke_turn(text: str) -> str:
            """Run one complete backend turn, retrying once on failure."""
            attempts = 0
            while True:
                try:
                    result = agent.invoke(
                        {"messages": [{"role": "user", "content": text}]},
                        {"configurable": {"thread_id": thread_id}},
                    )
                    messages = result.get("messages", [])
                    if not messages:
                        return ""

                    message = chunk_text(messages[-1])
                    final = finalize(message, config.canon_header)
                    if final:
                        space.markdown(final)
                    return final
                except Exception:
                    attempts += 1
                    if attempts > 1:
                        error = ("The model hit a transient error and couldn't answer. "
                                 "Please try again — no database change was made.")
                        space.markdown(error)
                        return error

        answer = invoke_turn(user_text)

        # Once a write is genuinely staged, show one deterministic confirmation
        # instead of trusting model-generated confirmation wording.
        if (
            allow_write_staging
            and GUARD_STATE["pending_write"] is not None
            and WRITE_INTENT_RE.search(user_text) is not None
        ):
            answer = (
                f'I staged the database change requested in: "{user_text}". '
                "Reply yes to confirm or no to cancel."
            )
            space.markdown(answer)

        # Some models ask for approval without first calling the guarded query
        # tool. Force exactly one guarded tool call so there is real staged SQL
        # before the user sees a confirmation request.
        if allow_write_staging and _asked_before_staging(user_text, answer):
            context = "\n".join(
                f"{item['role']}: {item['content']}"
                for item in st.session_state.history[-8:]
            )[-12000:]
            space.markdown("")
            try:
                confirmation = stage_write_request(
                    db,
                    config,
                    GUARD_STATE,
                    user_text,
                    conversation_context=context,
                )
            except Exception:
                confirmation = None

            if confirmation:
                answer = confirmation
            else:
                answer = ("I couldn't safely stage that database change, so nothing "
                          "was modified. Please restate the complete request.")
            space.markdown(answer)

        if not answer:
            answer = "I couldn't produce an answer. Please rephrase and try again."
            space.markdown(answer)
        return answer


def run_agent(user_text: str):
    """Send one visible user turn to the agent and record both sides."""
    st.chat_message("user").markdown(user_text)
    st.session_state.history.append({"role": "user", "content": user_text})
    answer = render_answer(user_text, config.thread_id)
    st.session_state.history.append({"role": "AI", "content": answer})


def execute_pending() -> str:
    """Run the staged write directly and return a summary note for the agent.

    Approval executes in code (never via a regenerated model query), so
    reworded SQL can't restart the confirmation loop. The agent only
    re-queries (reads) and summarizes.
    """
    return run_approved(db, GUARD_STATE)


def confirm_and_run(user_text: str):
    """Record the user's confirmation, execute the staged write, summarize."""
    st.chat_message("user").markdown(user_text)
    st.session_state.history.append({"role": "user", "content": user_text})
    system_note = execute_pending()
    answer = render_answer(
        system_note,
        config.thread_id,
        allow_write_staging=False,
    )
    st.session_state.history.append({"role": "AI", "content": answer})


for message in st.session_state.history:
    st.chat_message(message["role"]).markdown(message["content"])

if GUARD_STATE["pending_write"]:
    st.warning("A database change is waiting for your approval. Confirm to run it, or cancel.")
    confirm_col, cancel_col = st.columns(2)
    if confirm_col.button("Confirm"):
        confirm_and_run("Confirmed. Proceed with the approved change.")
        st.rerun()
    if cancel_col.button("Cancel"):
        GUARD_STATE["pending_write"] = None
        st.session_state.history.append({"role": "AI", "content": "Cancelled. No changes were made."})
        st.rerun()

query = st.chat_input(config.chat_placeholder)

if query:
    pending = GUARD_STATE["pending_write"]
    if pending and YES_RE.match(query):
        confirm_and_run(query)
        st.rerun()
    elif pending and NO_RE.match(query):
        GUARD_STATE["pending_write"] = None
        st.session_state.history.append({"role": "AI", "content": "Cancelled. No changes were made."})
        st.rerun()
    elif not pending and YES_RE.match(query):
        # Never treat a bare yes as authorization when no exact SQL is staged.
        st.chat_message("user").markdown(query)
        st.session_state.history.append({"role": "user", "content": query})
        answer = ("No database change is currently staged. Please repeat the "
                  "complete create, update, or delete request.")
        st.chat_message("AI").markdown(answer)
        st.session_state.history.append({"role": "AI", "content": answer})
    else:
        run_agent(query)