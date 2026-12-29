"""Streamlit chat interface for the Nimbus Tech HR Policy Assistant.

Run with:
    streamlit run app.py
"""
import os
from pydantic import BaseModel
from answer import (
    MODEL,
    ServiceUnavailableError,
    answer_question,
    call_with_retry,
)

SUGGESTED_QUESTIONS = [
    "How many casual leaves do full-time employees get in a year?",
    "Can I do freelance work on weekends?",
    "How many days a week can I work from home?",
    "What is the health insurance coverage amount?",
]

MISSING_KEY_MESSAGE = (
    "GEMINI_API_KEY is not set. Set it in your terminal before running Streamlit "
    '(PowerShell: `$env:GEMINI_API_KEY="your-key"`).'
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


def ask_assistant(question, history, client=None):
    """Handle one chat turn and return either an assistant message or an error message."""
    if not has_api_key():
        return {"role": "error", "content": MISSING_KEY_MESSAGE}

    try:
        if client is None:
            from google import genai
            client = genai.Client()

        standalone_question = rewrite_question(question, history, client=client)
        result = answer_question(standalone_question, client=client)
    except ServiceUnavailableError as err:
        return {"role": "error", "content": str(err)}

    message = {
        "role": "assistant",
        "content": result["answer"],
        "citations": result["citations"],
        "sources": result.get("sources", []),
        "found": result["found"],
    }
    if standalone_question.strip().lower() != question.strip().lower():
        message["standalone_question"] = standalone_question
    return message


def _render_message(st, message):
    """Render a single chat message with citations, section expanders, or error box."""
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


def main():
    import streamlit as st

    st.set_page_config(page_title="HR Policy Assistant", page_icon="📘")
    st.title("HR Policy Assistant")
    st.caption("Nimbus Tech Pvt. Ltd. (fictional policies) — answers strictly from policy PDFs.")

    if "messages" not in st.session_state:
        st.session_state.messages = []

    with st.sidebar:
        st.subheader("Controls")
        if st.button("Clear chat", use_container_width=True):
            st.session_state.messages = []
            st.session_state.pop("pending_question", None)
            st.rerun()
        st.divider()
        st.caption(
            "Reads `GEMINI_API_KEY` from your environment. "
            "Keys are never stored, displayed, or logged."
        )

    if not has_api_key():
        st.warning(MISSING_KEY_MESSAGE)

    # Render existing chat history.
    for msg in st.session_state.messages:
        _render_message(st, msg)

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
            reply = ask_assistant(prompt, prior_history)

        st.session_state.messages.append({"role": "user", "content": prompt})
        st.session_state.messages.append(reply)
        st.rerun()


if __name__ == "__main__":
    main()
