"""Streamlit chat interface for the Nimbus Tech HR Policy Assistant.

Run with:
    streamlit run app.py
"""
import os
from pydantic import BaseModel
from admin import (
    DEFAULT_LOG_DIR,
    delete_policy_pdf,
    ensure_index_ready,
    list_access_rules,
    list_pending_sections,
    list_policies,
    log_feedback,
    log_unanswered,
    read_feedback,
    read_unanswered,
    reindex_policies,
    save_policy_pdf,
    update_access_rule,
)
from answer import (
    MODEL,
    ServiceUnavailableError,
    answer_question,
    call_with_retry,
)
from auth import (
    DEFAULT_USERS_PATH,
    authenticate,
    format_user_profile,
    normalize_user_record,
)
from employee_db import apply_salary_change, list_salary_audit
from router import route_and_answer
from seed_employees import DEFAULT_DB_PATH, ensure_db_ready

DEFAULT_HOSTED_MAX_QUESTIONS = 10
REDACTED_FEEDBACK_TEXT = "[redacted: employee data]"

SUGGESTED_QUESTIONS = [
    "How many casual leaves do full-time employees get in a year?",
    "Can I do freelance work on weekends?",
    "How many days a week can I work from home?",
    "What is the health insurance coverage amount?",
]

MISSING_KEY_MESSAGE = (
    "GEMINI_API_KEY is not set. Add it to `.env`, set it in your terminal "
    '(PowerShell: `$env:GEMINI_API_KEY="your-key"`), or configure Streamlit secrets.'
)

# Keep only the most recent few messages when rewriting follow-ups.
MAX_HISTORY_MESSAGES = 6

REWRITE_INSTRUCTION = (
    "Decide whether the user's latest question depends on the conversation history "
    "to be understood for searching HR policy documents.\n"
    "Rules:\n"
    "- Set needs_rewrite=true ONLY when the latest question cannot be understood on "
    'its own — for example, unresolved pronouns ("it", "that", "they", "this"), '
    'or short follow-up fragments missing the topic ("What about interns?", '
    '"Can I carry it forward?", "And for senior grades?").\n'
    "- Set needs_rewrite=false when the latest question already makes complete sense "
    "on its own (even if it relates to the same general policy area), and set "
    "question to the latest question verbatim.\n"
    '- NEVER narrow a general term (such as "leave", "days", "employees", "approval", '
    'or "policy") to a more specific type or group mentioned in history (such as a '
    "specific leave type or employee group).\n"
    "- NEVER add extra filters, conditions, or employee groups from history unless "
    "the latest question explicitly refers back to them.\n"
    "- Do NOT answer the question."
)


class RewriteDecision(BaseModel):
    """Structured rewrite result so standalone questions stay verbatim."""
    needs_rewrite: bool
    question: str


def has_api_key():
    """Return True if GEMINI_API_KEY is set, without ever printing or exposing it."""
    return bool(os.getenv("GEMINI_API_KEY"))


def _safe_get_secret(secrets, key, default=None):
    """Safely read a Streamlit secret without failing when secrets.toml is absent."""
    if secrets is None:
        return default
    try:
        if key in secrets:
            return secrets[key]
        return default
    except (KeyError, FileNotFoundError):
        return default
    except Exception as exc:
        if exc.__class__.__name__ == "StreamlitSecretNotFoundError":
            return default
        raise


def _parse_bool(value):
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("true", "1", "yes")


def sync_gemini_key_from_secrets(secrets):
    """Load GEMINI_API_KEY from Streamlit secrets only if not already set in env."""
    if os.getenv("GEMINI_API_KEY"):
        return
    key = _safe_get_secret(secrets, "GEMINI_API_KEY")
    if isinstance(key, str) and key.strip():
        os.environ["GEMINI_API_KEY"] = key.strip()


def get_secrets_users(secrets):
    """Load demo users from Streamlit secrets as normalized plain dicts, or None."""
    raw_users = _safe_get_secret(secrets, "users")
    if not raw_users:
        return None
    return {
        username: normalize_user_record(dict(record), username=username)
        for username, record in raw_users.items()
    }


def get_hosted_demo_setting(secrets):
    """Return hosted demo mode flag (env overrides secrets; defaults to False)."""
    env_val = os.getenv("HOSTED_DEMO")
    if env_val is not None:
        return _parse_bool(env_val)
    secret_val = _safe_get_secret(secrets, "HOSTED_DEMO", False)
    active = _parse_bool(secret_val)
    if active:
        os.environ["HOSTED_DEMO"] = "true"
    return active


def get_max_questions_per_session(secrets, hosted_demo=False):
    """Return per-session question cap (default 10 in hosted demo, unlimited locally)."""
    raw = os.getenv("MAX_QUESTIONS_PER_SESSION")
    if raw is None:
        raw = _safe_get_secret(secrets, "MAX_QUESTIONS_PER_SESSION")
    if raw is None or str(raw).strip() == "":
        return DEFAULT_HOSTED_MAX_QUESTIONS if hosted_demo else None
    return int(raw)


def format_recent_history(messages, max_messages=MAX_HISTORY_MESSAGES):
    """Format recent user/assistant turns for rewriting, excluding error messages."""
    valid = [m for m in messages if m.get("role") in ("user", "assistant")]
    lines = []
    for msg in valid[-max_messages:]:
        label = "User" if msg["role"] == "user" else "Assistant"
        lines.append(f"{label}: {msg['content']}")
    return "\n".join(lines)


def _call_rewrite_model(prompt, client):
    from google.genai import types

    # Use structured output + ThinkingLevel.LOW so the model reliably tells
    # standalone questions apart from genuine follow-ups without narrowing them.
    response = client.models.generate_content(
        model=MODEL,
        contents=prompt,
        config=types.GenerateContentConfig(
            system_instruction=REWRITE_INSTRUCTION,
            response_mime_type="application/json",
            response_schema=RewriteDecision,
            thinking_config=types.ThinkingConfig(
                thinking_level=types.ThinkingLevel.LOW
            ),
        ),
    )
    return RewriteDecision.model_validate_json(response.text)


def rewrite_question(question, history, client=None):
    """Rewrite a follow-up into a standalone question; skip the call when history is empty."""
    history_text = format_recent_history(history)
    if not history_text:
        return question

    if client is None:
        from google import genai
        client = genai.Client()

    prompt = (
        f"Conversation history:\n{history_text}\n\n"
        f"Latest question: {question}"
    )
    decision = call_with_retry(_call_rewrite_model, prompt, client)
    if not decision.needs_rewrite or not decision.question.strip():
        return question
    return decision.question.strip()


def clear_pending_salary_change(session_state):
    """Expire any unconfirmed salary-change preview."""
    session_state.pop("pending_salary_change", None)


def confirm_salary_change(session_state, user, hosted_demo=None, db_path=DEFAULT_DB_PATH):
    """Consume and execute a pending salary change once via explicit button click."""
    pending = session_state.pop("pending_salary_change", None)
    if not pending:
        return {
            "role": "error",
            "content": "No pending salary change to confirm (it may have already been used or expired).",
        }
    try:
        applied = apply_salary_change(
            user, pending, hosted_demo=hosted_demo, db_path=db_path
        )
    except (PermissionError, ValueError, RuntimeError) as err:
        return {"role": "error", "content": str(err)}

    diff = applied["difference"]
    sign = "+" if diff >= 0 else "-"
    return {
        "role": "assistant",
        "content": (
            f"Salary updated for **{applied['name']}** ({applied['employee_id']}, {applied['department']}): "
            f"INR {applied['old_salary']:,} → **INR {applied['new_salary']:,}** / month "
            f"({sign}INR {abs(diff):,}). Recorded in the salary audit log."
        ),
        "citations": [],
        "sources": [],
        "found": True,
        "question": "",
        "contains_employee_data": True,
    }


def cancel_salary_change(session_state):
    """Cancel and expire any pending salary change without touching the database."""
    clear_pending_salary_change(session_state)
    return {
        "role": "assistant",
        "content": "Salary change cancelled. No changes were made.",
        "citations": [],
        "sources": [],
        "found": True,
        "question": "",
        "contains_employee_data": True,
    }


def reset_chat(session_state):
    """Clear conversation history, queued starter question, and pending salary change."""
    session_state["messages"] = []
    session_state.pop("pending_question", None)
    clear_pending_salary_change(session_state)


def set_logged_in_user(session_state, user):
    """Log in a user and clear chat history whenever the user changes."""
    current = session_state.get("user")
    if not current or current.get("username") != user.get("username"):
        reset_chat(session_state)
        session_state["page"] = "Chat"
    session_state["user"] = user


def logout_user(session_state):
    """Log out the current user and clear chat history."""
    session_state.pop("user", None)
    session_state["page"] = "Chat"
    reset_chat(session_state)


def safe_log_feedback(user, message, rating, log_dir=DEFAULT_LOG_DIR):
    """Log feedback while ensuring employee records and salaries are never written to disk."""
    if message.get("contains_employee_data"):
        return log_feedback(
            user=user,
            question=REDACTED_FEEDBACK_TEXT,
            answer=REDACTED_FEEDBACK_TEXT,
            citations=[],
            rating=rating,
            log_dir=log_dir,
        )
    return log_feedback(
        user=user,
        question=message.get("question", ""),
        answer=message["content"],
        citations=message.get("citations", []),
        rating=rating,
        log_dir=log_dir,
    )


def ask_assistant(
    question,
    history,
    client=None,
    user=None,
    log_dir=DEFAULT_LOG_DIR,
    max_questions=None,
    question_count=0,
    db_path=DEFAULT_DB_PATH,
    hosted_demo=None,
    session_state=None,
):
    """Handle one chat turn and return either an assistant message or an error message."""
    # Any new typed message expires an earlier unconfirmed salary-change preview.
    if session_state is not None:
        clear_pending_salary_change(session_state)

    if max_questions is not None and question_count >= max_questions:
        return {
            "role": "error",
            "content": (
                f"Session question limit reached ({max_questions}). "
                "Please refresh the page later to start a new session."
            ),
        }

    if not has_api_key():
        return {"role": "error", "content": MISSING_KEY_MESSAGE}

    try:
        if client is None:
            from google import genai
            client = genai.Client()

        standalone_question = rewrite_question(question, history, client=client)
        if user is None:
            result = answer_question(standalone_question, client=client)
        elif hosted_demo is None:
            result = route_and_answer(
                standalone_question,
                user=user,
                client=client,
                db_path=db_path,
            )
        else:
            result = route_and_answer(
                standalone_question,
                user=user,
                client=client,
                db_path=db_path,
                hosted_demo=hosted_demo,
            )
    except ServiceUnavailableError as err:
        return {"role": "error", "content": str(err)}

    contains_employee_data = bool(result.get("contains_employee_data"))
    if session_state is not None and result.get("pending_salary_change"):
        session_state["pending_salary_change"] = result["pending_salary_change"]

    # Log genuine unanswered policy questions (never API errors or employee/salary data).
    if not result["found"] and not contains_employee_data and log_dir is not None:
        log_unanswered(
            user=user,
            question=question,
            standalone_question=standalone_question,
            log_dir=log_dir,
        )

    message = {
        "role": "assistant",
        "content": result["answer"],
        "citations": result["citations"],
        "sources": result.get("sources", []),
        "found": result["found"],
        "question": question,
        "contains_employee_data": contains_employee_data,
    }
    if result.get("pending_salary_change"):
        message["pending_salary_change"] = result["pending_salary_change"]
    if standalone_question.strip().lower() != question.strip().lower():
        message["standalone_question"] = standalone_question
    return message


def _render_message(st, message, index=0, user=None):
    """Render a single chat message with citations, expanders, feedback, or error box."""
    if message["role"] == "user":
        with st.chat_message("user"):
            st.markdown(message["content"])
        return

    if message["role"] == "error":
        with st.chat_message("assistant"):
            st.error(message["content"])
        return

    with st.chat_message("assistant"):
        if message.get("standalone_question"):
            st.caption(f'Searched for: "{message["standalone_question"]}"')
        st.markdown(message["content"])

        sources = message.get("sources", [])
        if sources:
            st.markdown("**Sources:**")
            for source in sources:
                with st.expander(source["citation"]):
                    st.write(source["text"])
        elif message.get("citations"):
            st.markdown("**Sources:**")
            for citation in message["citations"]:
                st.markdown(f"- {citation}")

        rating = message.get("feedback")
        if rating:
            label = "helpful" if rating == "up" else "not helpful"
            st.caption(f"Feedback recorded ({label}).")
        else:
            col_up, col_down, _ = st.columns([1, 1, 10])
            if col_up.button("👍", key=f"fb_up_{index}", help="Helpful"):
                safe_log_feedback(user=user, message=message, rating="up")
                message["feedback"] = "up"
                st.rerun()
            if col_down.button("👎", key=f"fb_down_{index}", help="Not helpful"):
                safe_log_feedback(user=user, message=message, rating="down")
                message["feedback"] = "down"
                st.rerun()


def _render_login(st, secrets_users=None):
    """Render the demo login form without storing or showing any passwords."""
    st.subheader("Demo Login")
    if not os.path.exists(DEFAULT_USERS_PATH) and not secrets_users:
        st.warning(
            "Demo users file (`users.json`) was not found. "
            "Run `python setup_users.py` first to set hashed demo passwords."
        )
        return

    with st.form("login_form"):
        username = st.text_input("Username")
        password = st.text_input("Password", type="password")
        submitted = st.form_submit_button("Sign in", use_container_width=True)

    if submitted:
        user = authenticate(username.strip(), password, fallback_users=secrets_users)
        if user:
            set_logged_in_user(st.session_state, user)
            st.rerun()
        else:
            st.error("Invalid username or password.")

    with st.expander("Demo usernames"):
        st.markdown(
            "- `probation_emp` — Full-time Employee (`G3`, `probation`)\n"
            "- `g4_emp` — Confirmed G4 Employee (`G4`, `confirmed`)\n"
            "- `g6_emp` — Confirmed G6 Employee (`G6`, `confirmed`)\n"
            "- `intern` — Intern (`active`)\n"
            "- `hr_admin` — HR Admin (`G7`, `confirmed`, full access)"
        )


def _render_admin_page(st, current_user, hosted_demo=False):
    """Render HR-admin-only management console (also enforced in backend)."""
    if not current_user or current_user.get("role") != "hr_admin":
        st.error("HR admin access required.")
        return

    st.subheader("HR Admin Console")
    tab_policies, tab_rules, tab_logs, tab_audit = st.tabs(
        ["Policies & Re-index", "Access Rules", "Feedback & Unanswered", "Salary Audit"]
    )

    with tab_policies:
        if hosted_demo:
            st.info(
                "Hosted demo mode: policy upload, replace, delete, and re-index are disabled."
            )

        policies = list_policies(current_user)
        st.markdown("**Current policy PDFs**")
        if policies:
            for item in policies:
                col_name, col_size, col_del = st.columns([5, 2, 2])
                col_name.write(item["filename"])
                col_size.caption(f"{item['size_bytes'] / 1024:.1f} KB")
                if col_del.button(
                    "Delete", key=f"del_{item['filename']}", disabled=hosted_demo
                ):
                    st.session_state["confirm_delete"] = item["filename"]
        else:
            st.info("No policy PDFs found in `data/`.")

        pending_del = st.session_state.get("confirm_delete")
        if pending_del and not hosted_demo:
            st.warning(f"Confirm deleting `{pending_del}`? Remember to re-index afterwards.")
            c1, c2 = st.columns(2)
            if c1.button("Confirm delete", key="confirm_del_yes"):
                try:
                    delete_policy_pdf(current_user, pending_del, hosted_demo=hosted_demo)
                    st.session_state.pop("confirm_delete", None)
                    st.success(f"Deleted `{pending_del}`. Click Re-index to update the index.")
                    st.rerun()
                except Exception as exc:
                    st.error(str(exc))
            if c2.button("Cancel", key="confirm_del_no"):
                st.session_state.pop("confirm_delete", None)
                st.rerun()

        st.divider()
        st.markdown("**Upload or replace a policy PDF**")
        uploaded = st.file_uploader("Choose a PDF file", type=["pdf"], disabled=hosted_demo)
        replace_existing = st.checkbox(
            "Replace existing file if same name", disabled=hosted_demo
        )
        if st.button("Save PDF", disabled=hosted_demo or uploaded is None):
            try:
                save_policy_pdf(
                    current_user,
                    uploaded.name,
                    uploaded.getvalue(),
                    replace=replace_existing,
                    hosted_demo=hosted_demo,
                )
                st.success(f"Saved `{uploaded.name}`. Click Re-index to update the index.")
                st.rerun()
            except Exception as exc:
                st.error(str(exc))

        st.divider()
        st.markdown("**Re-index policies**")
        st.caption(
            "Validates embeddings and stages updates before modifying the live index. "
            "New or changed sections are hidden from employees until reviewed."
        )
        if st.button("Re-index policies", type="primary", disabled=hosted_demo):
            try:
                with st.spinner("Re-indexing policies..."):
                    summary = reindex_policies(current_user, hosted_demo=hosted_demo)
                st.success(f"Re-indexed {summary['section_count']} sections.")
                if summary["pending_ids"]:
                    st.warning(
                        f"{len(summary['pending_ids'])} section(s) are hidden pending review: "
                        + ", ".join(summary["pending_ids"])
                    )
            except Exception as exc:
                st.error(f"Re-indexing failed (old index was kept): {exc}")

    with tab_rules:
        rules = list_access_rules(current_user)
        pending_ids = list_pending_sections(current_user)
        if pending_ids:
            st.warning(
                "Hidden from employees until reviewed: " + ", ".join(pending_ids)
            )
        else:
            st.success("No sections pending review.")

        all_ids = sorted(rules.keys())
        if all_ids:
            default_idx = all_ids.index(pending_ids[0]) if pending_ids else 0
            selected_id = st.selectbox("Select section", all_ids, index=default_idx)
            current_rule = rules[selected_id]
            st.caption(f"Current rule: `{current_rule}`")

            mode = st.radio(
                "Who can see this section?",
                ["Everyone", "Custom (types / statuses / grades)", "HR Admin only"],
                horizontal=True,
                key=f"rule_mode_{selected_id}",
            )
            types_sel = statuses_sel = grades_sel = []
            if mode == "Custom (types / statuses / grades)":
                types_sel = st.multiselect(
                    "Employee types", ["full_time", "intern"],
                    default=current_rule.get("types", []),
                    key=f"types_{selected_id}",
                )
                statuses_sel = st.multiselect(
                    "Statuses", ["probation", "confirmed", "active"],
                    default=current_rule.get("statuses", []),
                    key=f"statuses_{selected_id}",
                )
                grades_sel = st.multiselect(
                    "Grades", ["G3", "G4", "G5", "G6", "G7"],
                    default=current_rule.get("grades", []),
                    key=f"grades_{selected_id}",
                )

            if st.button("Save access rule"):
                if mode == "Everyone":
                    new_rule = {"allow_all": True}
                elif mode == "HR Admin only":
                    new_rule = {"hr_only": True}
                else:
                    new_rule = {
                        "types": types_sel,
                        "statuses": statuses_sel,
                        "grades": grades_sel,
                    }
                try:
                    update_access_rule(current_user, selected_id, new_rule)
                    st.success(f"Updated rule for `{selected_id}`.")
                    st.rerun()
                except Exception as exc:
                    st.error(str(exc))

    with tab_logs:
        feedback_rows = read_feedback(current_user)
        unanswered_rows = read_unanswered(current_user)
        up_count = sum(1 for r in feedback_rows if r.get("rating") == "up")
        down_count = sum(1 for r in feedback_rows if r.get("rating") == "down")

        m1, m2, m3 = st.columns(3)
        m1.metric("Thumbs up", up_count)
        m2.metric("Thumbs down", down_count)
        m3.metric("Unanswered", len(unanswered_rows))

        st.markdown("**Feedback**")
        rating_filter = st.radio(
            "Filter feedback", ["All", "Thumbs down", "Thumbs up"], horizontal=True
        )
        filtered = feedback_rows
        if rating_filter == "Thumbs down":
            filtered = [r for r in feedback_rows if r.get("rating") == "down"]
        elif rating_filter == "Thumbs up":
            filtered = [r for r in feedback_rows if r.get("rating") == "up"]

        if filtered:
            for row in filtered:
                icon = "👍" if row.get("rating") == "up" else "👎"
                with st.expander(f"{icon} {row.get('question', '')} ({row.get('username', '')})"):
                    st.caption(f"{row.get('timestamp', '')} | {row.get('user_profile', '')}")
                    st.markdown(row.get("answer", ""))
                    if row.get("citations"):
                        st.caption("Citations: " + "; ".join(row["citations"]))
        else:
            st.info("No feedback recorded yet.")

        st.divider()
        st.markdown("**Unanswered questions**")
        if unanswered_rows:
            for row in unanswered_rows:
                st.markdown(
                    f"- **{row.get('question', '')}** "
                    f"(`{row.get('username', '')}`, {row.get('timestamp', '')})"
                )
        else:
            st.info("No unanswered questions logged yet.")

    with tab_audit:
        if hosted_demo:
            st.info("Hosted demo mode: salary changes are disabled.")
        audit_rows = list_salary_audit(current_user)
        if audit_rows:
            for row in audit_rows:
                diff = row["difference"]
                sign = "+" if diff >= 0 else "-"
                st.markdown(
                    f"- **{row['employee_name']}** (`{row['employee_id']}`): "
                    f"INR {row['old_salary']:,} → INR {row['new_salary']:,} "
                    f"({sign}INR {abs(diff):,}) — by `{row['changed_by']}` at `{row['changed_at']}`"
                )
        else:
            st.info("No confirmed salary changes recorded yet.")


def main():
    import streamlit as st

    st.set_page_config(page_title="HR Policy Assistant", page_icon="📘")
    st.title("HR Policy Assistant")
    st.caption("Nimbus Tech Pvt. Ltd. (fictional policies) — answers strictly from policy PDFs.")

    # Load optional Streamlit Cloud secrets without overriding local env or users.json.
    sync_gemini_key_from_secrets(st.secrets)
    hosted_demo = get_hosted_demo_setting(st.secrets)
    max_questions = get_max_questions_per_session(st.secrets, hosted_demo=hosted_demo)
    secrets_users = get_secrets_users(st.secrets)

    if "messages" not in st.session_state:
        st.session_state.messages = []
    if "question_count" not in st.session_state:
        st.session_state.question_count = 0

    current_user = st.session_state.get("user")
    if not current_user:
        _render_login(st, secrets_users=secrets_users)
        return

    # Ensure SQLite employee database exists on startup (e.g. fresh hosted deploy).
    @st.cache_resource(show_spinner="Initializing employee database...")
    def _init_employee_db():
        return ensure_db_ready()

    try:
        _init_employee_db()
    except Exception as exc:
        st.error(f"Could not initialize the employee database: {exc}")

    # Build ChromaDB index on startup only if missing/empty and an API key is configured.
    if has_api_key():
        @st.cache_resource(show_spinner="Building search index for first run...")
        def _init_index():
            return ensure_index_ready()

        try:
            _init_index()
        except Exception as exc:
            st.error(f"Could not initialize the search index: {exc}")

    with st.sidebar:
        st.subheader("Signed in as")
        st.markdown(f"**{current_user['display_name']}** (`{current_user['username']}`)")
        emp_id_label = f", id={current_user['employee_id']}" if current_user.get("employee_id") else ""
        st.caption(f"{format_user_profile(current_user)}{emp_id_label}, role={current_user['role']}")
        if max_questions is not None:
            st.caption(f"Questions used: {st.session_state.question_count} / {max_questions}")

        # Admin navigation shown only to hr_admin; backend also enforces role.
        if current_user.get("role") == "hr_admin":
            st.divider()
            current_page = st.session_state.get("page", "Chat")
            selected_page = st.radio(
                "View", ["Chat", "Admin"],
                index=0 if current_page == "Chat" else 1,
            )
            st.session_state["page"] = selected_page
        else:
            st.session_state["page"] = "Chat"

        st.divider()
        st.subheader("Controls")
        if st.button("Clear chat", use_container_width=True):
            reset_chat(st.session_state)
            st.rerun()
        if st.button("Logout / Switch user", use_container_width=True):
            logout_user(st.session_state)
            st.rerun()
        st.divider()
        st.caption(
            "Reads `GEMINI_API_KEY` from your environment, `.env`, or Streamlit secrets. "
            "Keys are never stored, displayed, or logged."
        )

    if st.session_state.get("page") == "Admin":
        _render_admin_page(st, current_user, hosted_demo=hosted_demo)
        return

    if not has_api_key():
        st.warning(MISSING_KEY_MESSAGE)

    # Render existing chat history.
    for index, msg in enumerate(st.session_state.messages):
        _render_message(st, msg, index=index, user=current_user)

    # Explicit confirmation controls for a pending HR-admin salary change.
    pending_salary = st.session_state.get("pending_salary_change")
    if pending_salary and current_user.get("role") == "hr_admin" and not hosted_demo:
        diff = pending_salary["difference"]
        sign = "+" if diff >= 0 else "-"
        with st.container(border=True):
            st.warning("Confirm salary change (nothing has been updated yet)")
            st.markdown(
                f"**{pending_salary['name']}** (`{pending_salary['employee_id']}`, {pending_salary['department']})\n\n"
                f"INR {pending_salary['current_salary']:,} → **INR {pending_salary['new_salary']:,}** / month "
                f"({sign}INR {abs(diff):,})"
            )
            col_ok, col_cancel = st.columns(2)
            if col_ok.button(
                "Confirm",
                key=f"confirm_salary_{pending_salary['confirmation_id']}",
                type="primary",
                use_container_width=True,
            ):
                outcome = confirm_salary_change(
                    st.session_state, current_user, hosted_demo=hosted_demo
                )
                st.session_state.messages.append(outcome)
                st.rerun()
            if col_cancel.button(
                "Cancel",
                key=f"cancel_salary_{pending_salary['confirmation_id']}",
                use_container_width=True,
            ):
                outcome = cancel_salary_change(st.session_state)
                st.session_state.messages.append(outcome)
                st.rerun()

    # Show suggested starter questions when the conversation is empty.
    if not st.session_state.messages:
        st.markdown("**Try asking:**")
        cols = st.columns(2)
        for index, question in enumerate(SUGGESTED_QUESTIONS):
            if cols[index % 2].button(question, key=f"suggested_{index}", use_container_width=True):
                st.session_state.pending_question = question
                st.rerun()

    pending = st.session_state.pop("pending_question", None)
    typed = st.chat_input("Ask an HR policy question...")
    prompt = pending or typed

    if prompt:
        prior_history = list(st.session_state.messages)
        with st.chat_message("user"):
            st.markdown(prompt)
        with st.spinner("Searching HR policies..."):
            reply = ask_assistant(
                prompt,
                prior_history,
                user=current_user,
                max_questions=max_questions,
                question_count=st.session_state.question_count,
                hosted_demo=hosted_demo,
                session_state=st.session_state,
            )

        st.session_state.messages.append({"role": "user", "content": prompt})
        st.session_state.messages.append(reply)
        if reply["role"] == "assistant":
            st.session_state.question_count += 1
        st.rerun()


if __name__ == "__main__":
    main()
