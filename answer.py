"""Usage: python answer.py "your question"   or   --eval   or   --eval-extra   or   --eval-open"""
import csv
import json
import os
import re
import sys
import time
from pydantic import BaseModel
from auth import format_user_profile, get_allowed_ids
from search import search

# Current low-latency Gemini 3 model with Free Tier support (per ai.google.dev docs).
MODEL = "gemini-3.5-flash-lite"
TOP_K = 5
# Retrieve more sections for broad, overview, comparison, or multi-part questions.
BROAD_TOP_K = 12
BROAD_QUESTION_PATTERN = re.compile(
    r"\b("
    r"overview|summarize|summary|explain|describe|outline|"
    r"tell me about|walk me through|everything about|"
    r"all (?:the )?(?:policies|rules|leave|grades|types)|"
    r"compare|comparison|difference between|versus|vs\.?|"
    r"types of|kinds of|grade structure"
    r")\b",
    re.IGNORECASE,
)
YES_NO_PATTERN = re.compile(
    r"^\s*(can|could|may|must|should|do|does|did|is|are|was|were|will|would|has|have)\b",
    re.IGNORECASE,
)
_SECTION_ID_GROUP = (
    r"(?:(?:see|per|ref|sources?:?)\s+)?"
    r"[a-z][a-z0-9_]*#\d+"
    r"(?:\s*(?:,|;|/|and)\s*[a-z][a-z0-9_]*#\d+)*"
)
_WRAPPED_SECTION_ID_PATTERN = re.compile(
    rf"\(\s*{_SECTION_ID_GROUP}\s*\)|\[\s*{_SECTION_ID_GROUP}\s*\]",
    re.IGNORECASE,
)
_BARE_SECTION_ID_PATTERN = re.compile(r"\b[a-z][a-z0-9_]*#\d+\b", re.IGNORECASE)
# Pause between eval questions to stay within free-tier rate limits
# (each question makes 1 embedding call + 1 generation call).
DELAY_SECONDS = 6
# Retry settings for transient Gemini API errors.
RETRYABLE_STATUS_CODES = {429, 503}
MAX_RETRIES = 3
RETRY_BASE_SECONDS = 2

NOT_FOUND_MESSAGE = "This information was not found in the HR policies. Please contact HR."

SYSTEM_INSTRUCTION = (
    "You are an HR policy assistant for Nimbus Tech Pvt. Ltd.\n"
    "Answer the user's question using only the rules written in the provided policy sections.\n"
    "Rules:\n"
    "- Employees use everyday words that may not appear in the policy. Before setting "
    "found=false, check whether the activity or situation asked about is a kind of "
    "something a section regulates. If it is, set found=true and state that rule.\n"
    "- You may apply a policy's broader term or general rule to a specific everyday case "
    "that clearly falls under it (for example, paraphrases or specific instances of a "
    'general category stated with words like "any" or "all").\n'
    "- Never invent rules, numbers, exceptions, or conditions that are not written in the "
    "sections. Do not use outside knowledge about company policies.\n"
    "- If the question mentions a detail (such as a specific time or circumstance) that the "
    "written rule does not treat separately, state what the general written rule requires "
    "without guessing unstated exceptions.\n"
    "- If the question asks about multiple items or parts and only some are covered "
    "in the provided sections, set found=true, cite only the sections supporting the "
    "covered part(s), answer those clearly, and explicitly state which part(s) were not "
    "found in the policies and suggest contacting HR for those missing part(s). Never "
    "guess or invent missing parts.\n"
    "- Follow the response style instruction in the prompt: concise for simple questions, "
    "detailed and structured for broad or open-ended questions.\n"
    "- If the provided sections cover the question, set found=true and put the exact "
    "section IDs (for example: leave_policy#2) that support your answer in cited_ids.\n"
    "- Never include internal section IDs (such as leave_policy#2) inside the answer "
    "text. Keep section IDs ONLY in cited_ids.\n"
    "- If no provided section covers any part of the question, set found=false, "
    "set cited_ids=[], and set answer to: "
    f"'{NOT_FOUND_MESSAGE}'"
)


def is_broad_question(question):
    """Detect broad, overview, comparison, or multi-part questions."""
    if not question:
        return False
    if question.count("?") >= 2:
        return True
    if BROAD_QUESTION_PATTERN.search(question):
        return True
    # Treat single specific yes/no questions as simple (concise answer).
    if YES_NO_PATTERN.match(question):
        return False
    # Treat long multi-clause questions joining separate topics as broad.
    if len(question.split()) >= 14 and " and " in question.lower():
        return True
    return False


def strip_section_ids(text):
    """Remove any internal section IDs (e.g. leave_policy#2) that leaked into prose."""
    if not text:
        return ""
    cleaned = _WRAPPED_SECTION_ID_PATTERN.sub("", text)
    cleaned = _BARE_SECTION_ID_PATTERN.sub("", cleaned)
    lines = []
    for line in cleaned.splitlines():
        line = re.sub(r"[ \t]{2,}", " ", line)
        line = re.sub(r"\(\s*\)|\[\s*\]", "", line)
        line = re.sub(r"[ \t]+([.,;:!?])", r"\1", line)
        lines.append(line.strip(" \t"))
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def choose_top_k(question, default_k=TOP_K, broad_k=BROAD_TOP_K):
    """Return a larger retrieval window for broad questions, default_k otherwise."""
    return broad_k if is_broad_question(question) else default_k


class PolicyAnswer(BaseModel):
    """Structured output returned by Gemini so citations can be verified in code."""
    found: bool
    answer: str
    cited_ids: list[str]


class ServiceUnavailableError(RuntimeError):
    """Raised when a Gemini API call fails; never treated as 'not found in policies'."""


def format_api_error(err):
    """Return a short, friendly message without tracebacks, raw JSON, or secrets."""
    if err.code == 429:
        return "Gemini API rate limit reached (429). Please wait a moment and try again."
    if err.code == 503:
        return "Gemini API is temporarily unavailable (503). Please try again shortly."
    return f"Gemini API error ({err.code}). Please check your API settings and try again."


def call_with_retry(fn, *args, max_retries=MAX_RETRIES, base_delay=RETRY_BASE_SECONDS, **kwargs):
    """Retry transient 429/503 Gemini API errors with increasing delays."""
    from google.genai import errors

    for attempt in range(max_retries + 1):
        try:
            return fn(*args, **kwargs)
        except errors.APIError as err:
            if err.code in RETRYABLE_STATUS_CODES and attempt < max_retries:
                wait = base_delay * (2 ** attempt)
                print(
                    f"Gemini API returned {err.code}. "
                    f"Retrying in {wait}s ({attempt + 1}/{max_retries})...",
                    file=sys.stderr,
                )
                time.sleep(wait)
            else:
                raise ServiceUnavailableError(format_api_error(err)) from err


def require_api_key():
    """Fail fast if GEMINI_API_KEY is missing, without ever printing its value."""
    if not os.getenv("GEMINI_API_KEY"):
        raise SystemExit(
            "GEMINI_API_KEY is not set. "
            'Add it to .env or set it in your shell (PowerShell: $env:GEMINI_API_KEY="your-key").'
        )


def format_context(hits):
    """Format retrieved sections with their exact IDs and metadata for the prompt."""
    blocks = []
    for hit in hits:
        blocks.append(
            f"[ID: {hit['id']} | Document: {hit['title']} | "
            f"Section: {hit['section']} | Page: {hit['page']}]\n{hit['text']}"
        )
    return "\n\n".join(blocks)


def format_citation(hit):
    """Format a retrieved section's metadata as a human-readable citation."""
    return f"{hit['title']}, section {hit['section']}, page {hit['page']}"


def build_sources(cited_ids, hits):
    """Map model-returned section IDs to verified section dicts from retrieved hits."""
    hits_by_id = {hit["id"]: hit for hit in hits}
    sources = []
    seen = set()
    for section_id in cited_ids:
        if section_id in hits_by_id and section_id not in seen:
            hit = hits_by_id[section_id]
            sources.append({
                "id": hit["id"],
                "title": hit["title"],
                "section": hit["section"],
                "page": hit["page"],
                "citation": format_citation(hit),
                "text": hit["text"].strip(),
            })
            seen.add(section_id)
    return sources


def build_citations(cited_ids, hits):
    """Map model-returned section IDs to verified citations from retrieved hits."""
    return [source["citation"] for source in build_sources(cited_ids, hits)]


def generate_answer(question, hits, client, user=None):
    """Ask Gemini to answer the question using only the formatted policy sections."""
    from google.genai import types

    profile_block = ""
    if user is not None:
        profile_block = (
            f"Asking employee profile: {format_user_profile(user)}.\n"
            "If a policy rule depends on employee type, grade, or status, "
            "answer specifically for this employee.\n\n"
        )

    if is_broad_question(question):
        style_block = (
            "Response style: Provide a detailed, well-structured answer using short "
            "bullet points or grouped headings covering all relevant retrieved sections. "
            "Include every supporting section ID in cited_ids.\n\n"
        )
    else:
        style_block = (
            "Response style: Keep the answer concise and direct (1-3 sentences), "
            "stating only the relevant conditions.\n\n"
        )

    prompt = (
        f"{profile_block}"
        f"{style_block}"
        f"Policy sections:\n\n{format_context(hits)}\n\n"
        f"Question: {question}"
    )
    # Per official Gemini 3 docs, keep temperature at default (omitted = 1.0)
    # and use thinking_level="low" so the model can lightly reason when matching
    # paraphrases or specific cases to broader policy rules.
    response = client.models.generate_content(
        model=MODEL,
        contents=prompt,
        config=types.GenerateContentConfig(
            system_instruction=SYSTEM_INSTRUCTION,
            response_mime_type="application/json",
            response_schema=PolicyAnswer,
            thinking_config=types.ThinkingConfig(
                thinking_level=types.ThinkingLevel.LOW
            ),
        ),
    )
    return PolicyAnswer.model_validate_json(response.text)


def answer_question(question, k=None, client=None, user=None):
    """Retrieve matching policy sections and return a grounded answer with citations."""
    require_api_key()

    effective_k = choose_top_k(question) if k is None else k

    # None means unfiltered full access (used by evaluation and HR admin).
    allowed_ids = get_allowed_ids(user) if user is not None else None
    if allowed_ids is None:
        hits = call_with_retry(search, question, k=effective_k)
    else:
        hits = call_with_retry(search, question, k=effective_k, allowed_ids=allowed_ids)
        # Defense in depth: never let restricted sections reach Gemini or citations.
        allowed_set = set(allowed_ids)
        hits = [hit for hit in hits if hit["id"] in allowed_set]

    if not hits:
        return {"answer": NOT_FOUND_MESSAGE, "citations": [], "sources": [], "found": False}

    if client is None:
        from google import genai
        client = genai.Client()

    if user is None:
        parsed = call_with_retry(generate_answer, question, hits, client)
    else:
        parsed = call_with_retry(generate_answer, question, hits, client, user=user)
    sources = build_sources(parsed.cited_ids, hits)
    citations = [source["citation"] for source in sources]

    # Guarantee unanswerable or unsupported responses always direct to HR with no citation.
    if not parsed.found or not sources:
        return {"answer": NOT_FOUND_MESSAGE, "citations": [], "sources": [], "found": False}

    return {
        "answer": strip_section_ids(parsed.answer),
        "citations": citations,
        "sources": sources,
        "found": True,
    }


def evaluate(delay_seconds=DELAY_SECONDS, output_path="eval/results.csv",
             questions_path="eval/questions.json"):
    """Run all evaluation questions and save results to CSV, pausing between calls."""
    require_api_key()

    from google import genai
    client = genai.Client()

    with open(questions_path, encoding="utf-8") as f:
        questions = json.load(f)

    os.makedirs(os.path.dirname(output_path) or ".", exist_ok=True)
    fieldnames = [
        "id",
        "question",
        "answerable",
        "status",
        "expected_answer",
        "actual_answer",
        "citations",
    ]

    error_count = 0
    with open(output_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        f.flush()
        for index, q in enumerate(questions):
            print(f"[{index + 1}/{len(questions)}] {q['question']}")
            try:
                result = answer_question(q["question"], client=client)
                status = "ANSWERED" if result["found"] else "NOT_FOUND"
                actual_answer = result["answer"]
                citations = "; ".join(result["citations"])
            except ServiceUnavailableError as err:
                error_count += 1
                print(f"  ERROR: {err}", file=sys.stderr)
                status = "ERROR"
                actual_answer = f"ERROR: {err}"
                citations = ""

            writer.writerow({
                "id": q["id"],
                "question": q["question"],
                "answerable": q["answerable"],
                "status": status,
                "expected_answer": q["expected_answer"],
                "actual_answer": actual_answer,
                "citations": citations,
            })
            # Persist each row immediately so progress is saved if a later call fails.
            f.flush()
            if index < len(questions) - 1:
                time.sleep(delay_seconds)

    if error_count:
        label = "error" if error_count == 1 else "errors"
        print(f"Saved {len(questions)} results to {output_path} ({error_count} {label})")
    else:
        print(f"Saved {len(questions)} results to {output_path}")


def main():
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)

    if sys.argv[1] == "--eval":
        evaluate()
    elif sys.argv[1] == "--eval-extra":
        evaluate(
            questions_path="eval/extra_questions.json",
            output_path="eval/extra_results.csv",
        )
    elif sys.argv[1] == "--eval-open":
        evaluate(
            questions_path="eval/open_ended_questions.json",
            output_path="eval/open_ended_results.csv",
        )
    else:
        question = " ".join(sys.argv[1:])
        try:
            result = answer_question(question)
        except ServiceUnavailableError as err:
            print(err, file=sys.stderr)
            raise SystemExit(1)
        print(result["answer"])
        if result["citations"]:
            print("\nSources:")
            for citation in result["citations"]:
                print(f"- {citation}")


if __name__ == "__main__":
    main()
