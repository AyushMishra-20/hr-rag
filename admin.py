"""HR admin backend: validated PDF management, safe re-indexing, ACL updates, and logs.

Every admin action checks require_admin(user) so non-admins are blocked in the backend.
"""
from datetime import datetime, timezone
import glob
import hashlib
import io
import json
import os
import re
import tempfile
import uuid
import pdfplumber

from auth import BASE_DIR, DEFAULT_RULES_PATH, format_user_profile, load_access_rules
from ingest import read_sections

DEFAULT_DATA_DIR = os.path.join(BASE_DIR, "data")
DEFAULT_LOG_DIR = os.path.join(BASE_DIR, "logs")
DEFAULT_CHROMA_DIR = os.path.join(BASE_DIR, "chroma_db")

MAX_PDF_SIZE_BYTES = 10 * 1024 * 1024  # 10 MB
# Safe slug-like filenames only: no path separators, "..", spaces, or leading dots.
SAFE_PDF_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*\.pdf$")

FEEDBACK_FILENAME = "feedback.jsonl"
UNANSWERED_FILENAME = "unanswered.jsonl"
ALLOWED_RULE_KEYS = ("types", "statuses", "grades")


def require_admin(user):
    """Raise PermissionError unless the caller is an authenticated hr_admin."""
    if not user or user.get("role") != "hr_admin":
        raise PermissionError("HR admin access required.")


def is_hosted_demo():
    """Return True when HOSTED_DEMO mode is enabled via environment."""
    return os.getenv("HOSTED_DEMO", "").strip().lower() in ("true", "1", "yes")


def require_not_hosted_demo(hosted_demo=None):
    """Block policy mutations and re-indexing in hosted demo mode."""
    active = is_hosted_demo() if hosted_demo is None else bool(hosted_demo)
    if active:
        raise PermissionError(
            "Policy upload, replace, delete, and re-index are disabled in hosted demo mode."
        )


def _section_hash(text):
    return hashlib.sha256(text.strip().encode("utf-8")).hexdigest()


def _write_bytes_atomic(target_path, content):
    directory = os.path.dirname(target_path) or "."
    os.makedirs(directory, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=directory, suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(content)
        os.replace(tmp_path, target_path)
    except Exception:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        raise


def _write_json_atomic(target_path, data):
    payload = json.dumps(data, indent=2).encode("utf-8")
    _write_bytes_atomic(target_path, payload)


def _safe_policy_path(filename, data_dir):
    if not isinstance(filename, str) or os.path.basename(filename) != filename:
        raise ValueError("Invalid filename. Use letters, digits, '_' or '-' ending in .pdf.")
    if not SAFE_PDF_NAME.match(filename):
        raise ValueError("Invalid filename. Use letters, digits, '_' or '-' ending in .pdf.")

    real_dir = os.path.realpath(data_dir)
    real_target = os.path.realpath(os.path.join(real_dir, filename))
    if os.path.commonpath([real_dir, real_target]) != real_dir:
        raise ValueError("Invalid filename path.")
    return real_target


def validate_pdf_upload(filename, content):
    """Validate filename safety, size limits, PDF magic header, and readability."""
    if not isinstance(filename, str) or os.path.basename(filename) != filename:
        raise ValueError("Invalid filename. Use letters, digits, '_' or '-' ending in .pdf.")
    if not SAFE_PDF_NAME.match(filename):
        raise ValueError("Invalid filename. Use letters, digits, '_' or '-' ending in .pdf.")

    if not content:
        raise ValueError("Uploaded PDF file is empty.")
    if len(content) > MAX_PDF_SIZE_BYTES:
        raise ValueError(
            f"PDF exceeds maximum allowed size of {MAX_PDF_SIZE_BYTES // (1024 * 1024)} MB."
        )
    if not content.startswith(b"%PDF-"):
        raise ValueError("File is not a valid PDF (missing PDF header).")

    try:
        with pdfplumber.open(io.BytesIO(content)) as pdf:
            if len(pdf.pages) < 1:
                raise ValueError("PDF contains no pages.")
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("PDF could not be read or appears corrupted.") from exc


def list_policies(user, data_dir=DEFAULT_DATA_DIR):
    """List policy PDFs in data_dir (admin only)."""
    require_admin(user)
    if not os.path.isdir(data_dir):
        return []
    items = []
    for path in sorted(glob.glob(os.path.join(data_dir, "*.pdf"))):
        name = os.path.basename(path)
        items.append({
            "filename": name,
            "doc": os.path.splitext(name)[0],
            "size_bytes": os.path.getsize(path),
        })
    return items


def save_policy_pdf(
    user, filename, content, replace=False, data_dir=DEFAULT_DATA_DIR, hosted_demo=None
):
    """Validate and atomically save/replace a policy PDF (admin only)."""
    require_admin(user)
    require_not_hosted_demo(hosted_demo)
    validate_pdf_upload(filename, content)
    target_path = _safe_policy_path(filename, data_dir)
    if os.path.exists(target_path) and not replace:
        raise FileExistsError(
            f"'{filename}' already exists. Enable replace to overwrite it."
        )
    _write_bytes_atomic(target_path, content)
    return target_path


def delete_policy_pdf(user, filename, data_dir=DEFAULT_DATA_DIR, hosted_demo=None):
    """Delete a policy PDF safely inside data_dir (admin only)."""
    require_admin(user)
    require_not_hosted_demo(hosted_demo)
    target_path = _safe_policy_path(filename, data_dir)
    if not os.path.exists(target_path):
        raise FileNotFoundError(f"Policy '{filename}' was not found.")
    os.remove(target_path)
    return os.path.splitext(filename)[0]


def sync_access_rules_after_reindex(new_sections, previous_texts, rules_path=DEFAULT_RULES_PATH):
    """Lock any new or changed sections as pending_review until admin approves access."""
    existing_rules = load_access_rules(rules_path) if os.path.exists(rules_path) else {}
    updated_rules = {}
    new_ids = []
    changed_ids = []
    pending_ids = []

    for section_id, text in sorted(new_sections.items()):
        new_hash = _section_hash(text)
        prev_rule = existing_rules.get(section_id)

        if prev_rule is None:
            updated_rules[section_id] = {
                "pending_review": True,
                "content_hash": new_hash,
            }
            new_ids.append(section_id)
            pending_ids.append(section_id)
            continue

        old_hash = prev_rule.get("content_hash")
        if old_hash is not None:
            text_changed = old_hash != new_hash
        elif section_id in previous_texts:
            text_changed = previous_texts[section_id].strip() != text.strip()
        else:
            text_changed = True

        new_rule = dict(prev_rule)
        new_rule["content_hash"] = new_hash
        if text_changed:
            new_rule["pending_review"] = True
            changed_ids.append(section_id)
            pending_ids.append(section_id)
        elif new_rule.get("pending_review"):
            pending_ids.append(section_id)
        updated_rules[section_id] = new_rule

    removed_ids = sorted(set(existing_rules.keys()) - set(new_sections.keys()))
    _write_json_atomic(rules_path, updated_rules)
    return {
        "new_ids": new_ids,
        "changed_ids": changed_ids,
        "removed_ids": removed_ids,
        "pending_ids": pending_ids,
    }


def _default_embed_fn(texts, titles):
    from answer import call_with_retry
    from common import embed

    return call_with_retry(embed, texts, titles=titles)


def _build_index(
    data_dir=DEFAULT_DATA_DIR,
    db_client=None,
    collection_name=None,
    embed_fn=None,
    rules_path=DEFAULT_RULES_PATH,
):
    pdf_paths = sorted(glob.glob(os.path.join(data_dir, "*.pdf")))
    chunks = [section for path in pdf_paths for section in read_sections(path)]
    if not chunks:
        raise ValueError("No numbered sections found in policy PDFs. Old index was kept.")

    ids = [f"{c['doc']}#{c['section']}" for c in chunks]
    texts = [f"{c['heading']}. {c['text']}" for c in chunks]
    titles = [c["title"] for c in chunks]
    metadatas = [{k: c[k] for k in ("doc", "title", "section", "heading", "page")} for c in chunks]

    if embed_fn is None:
        embed_fn = _default_embed_fn
    # Compute all embeddings before touching ChromaDB so API failures leave old data intact.
    vectors = embed_fn(texts, titles=titles)
    if len(vectors) != len(chunks):
        raise RuntimeError("Embedding count did not match section count. Old index was kept.")

    if db_client is None:
        import chromadb
        db_client = chromadb.PersistentClient(path=DEFAULT_CHROMA_DIR)
    if collection_name is None:
        collection_name = "hr_gemini" if os.getenv("GEMINI_API_KEY") else "hr_offline"

    existing_names = {c.name for c in db_client.list_collections()}
    previous_texts = {}
    previous_ids = set()
    if collection_name in existing_names:
        current_col = db_client.get_collection(collection_name)
        snapshot = current_col.get(include=["documents"])
        previous_ids = set(snapshot["ids"])
        previous_texts = dict(zip(snapshot["ids"], snapshot["documents"]))

    # Stage all vectors into a temporary collection first to validate schema & dimensions.
    staging_name = f"{collection_name}_staging_{uuid.uuid4().hex[:8]}"
    staging_col = None
    try:
        staging_col = db_client.create_collection(
            staging_name, metadata={"hnsw:space": "cosine"}
        )
        staging_col.add(ids=ids, embeddings=vectors, documents=texts, metadatas=metadatas)
        if staging_col.count() != len(chunks):
            raise RuntimeError("Staged section count mismatch. Old index was kept.")

        target_col = db_client.get_or_create_collection(
            collection_name, metadata={"hnsw:space": "cosine"}
        )
        target_col.upsert(ids=ids, embeddings=vectors, documents=texts, metadatas=metadatas)
        stale_ids = sorted(previous_ids - set(ids))
        if stale_ids:
            target_col.delete(ids=stale_ids)
    finally:
        if staging_col is not None:
            try:
                db_client.delete_collection(staging_name)
            except Exception:
                pass

    new_sections = dict(zip(ids, texts))
    sync_info = sync_access_rules_after_reindex(
        new_sections, previous_texts, rules_path=rules_path
    )
    return {"section_count": len(chunks), **sync_info}


def reindex_policies(
    user,
    data_dir=DEFAULT_DATA_DIR,
    db_client=None,
    collection_name=None,
    embed_fn=None,
    rules_path=DEFAULT_RULES_PATH,
    hosted_demo=None,
):
    """Safely re-index all policy PDFs; keeps the old index intact on any failure."""
    require_admin(user)
    require_not_hosted_demo(hosted_demo)
    return _build_index(
        data_dir=data_dir,
        db_client=db_client,
        collection_name=collection_name,
        embed_fn=embed_fn,
        rules_path=rules_path,
    )


def ensure_index_ready(
    data_dir=DEFAULT_DATA_DIR,
    db_client=None,
    collection_name=None,
    embed_fn=None,
    rules_path=DEFAULT_RULES_PATH,
):
    """Build the search index on startup only if the target collection is missing or empty."""
    if db_client is None:
        import chromadb
        db_client = chromadb.PersistentClient(path=DEFAULT_CHROMA_DIR)
    if collection_name is None:
        collection_name = "hr_gemini" if os.getenv("GEMINI_API_KEY") else "hr_offline"

    existing_names = {c.name for c in db_client.list_collections()}
    if collection_name in existing_names:
        count = db_client.get_collection(collection_name).count()
        if count > 0:
            return {"built": False, "section_count": count}

    summary = _build_index(
        data_dir=data_dir,
        db_client=db_client,
        collection_name=collection_name,
        embed_fn=embed_fn,
        rules_path=rules_path,
    )
    return {"built": True, **summary}


def list_access_rules(user, rules_path=DEFAULT_RULES_PATH):
    """Return full access rules map (admin only)."""
    require_admin(user)
    return load_access_rules(rules_path)


def list_pending_sections(user, rules_path=DEFAULT_RULES_PATH):
    """Return section IDs awaiting admin access review (admin only)."""
    require_admin(user)
    rules = load_access_rules(rules_path)
    return sorted(
        section_id for section_id, rule in rules.items()
        if rule.get("pending_review")
    )


def update_access_rule(user, section_id, rule, rules_path=DEFAULT_RULES_PATH):
    """Set who may view a section and clear pending_review (admin only)."""
    require_admin(user)
    rules = load_access_rules(rules_path)
    if section_id not in rules:
        raise KeyError(f"Section '{section_id}' does not exist in access rules.")

    if rule.get("allow_all"):
        cleaned = {"allow_all": True}
    elif rule.get("hr_only"):
        cleaned = {"hr_only": True}
    else:
        cleaned = {}
        for key in ALLOWED_RULE_KEYS:
            values = rule.get(key)
            if values:
                cleaned[key] = list(values)
        if not cleaned:
            raise ValueError("Choose Everyone, HR Admin only, or at least one role/grade/status filter.")

    cleaned["pending_review"] = False
    if "content_hash" in rules[section_id]:
        cleaned["content_hash"] = rules[section_id]["content_hash"]

    rules[section_id] = cleaned
    _write_json_atomic(rules_path, rules)
    return cleaned


def _append_jsonl(path, record):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def _read_jsonl(path):
    if not os.path.exists(path):
        return []
    rows = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return list(reversed(rows))


def _user_fields(user):
    if not user:
        return {"username": "anonymous", "user_profile": "unknown"}
    return {
        "username": user.get("username", "unknown"),
        "user_profile": format_user_profile(user),
    }


def log_feedback(user, question, answer, citations, rating, log_dir=DEFAULT_LOG_DIR):
    """Append a thumbs up/down feedback entry to logs/feedback.jsonl."""
    if rating not in ("up", "down"):
        raise ValueError("rating must be 'up' or 'down'.")
    record = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        **_user_fields(user),
        "question": question,
        "answer": answer,
        "citations": list(citations or []),
        "rating": rating,
    }
    _append_jsonl(os.path.join(log_dir, FEEDBACK_FILENAME), record)
    return record


def log_unanswered(user, question, standalone_question=None, log_dir=DEFAULT_LOG_DIR):
    """Append an unanswered policy question (never API errors) to logs/unanswered.jsonl."""
    record = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        **_user_fields(user),
        "question": question,
        "standalone_question": standalone_question or question,
    }
    _append_jsonl(os.path.join(log_dir, UNANSWERED_FILENAME), record)
    return record


def read_feedback(user, log_dir=DEFAULT_LOG_DIR):
    """Read feedback entries newest-first (admin only)."""
    require_admin(user)
    return _read_jsonl(os.path.join(log_dir, FEEDBACK_FILENAME))


def read_unanswered(user, log_dir=DEFAULT_LOG_DIR):
    """Read unanswered question entries newest-first (admin only)."""
    require_admin(user)
    return _read_jsonl(os.path.join(log_dir, UNANSWERED_FILENAME))
