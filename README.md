# HR Policy Assistant (RAG)

Live: https://hr-rag-kfrslqsegvkhq8ge6aeytz.streamlit.app/

A retrieval-augmented generation (RAG) assistant for the fictional **Nimbus Tech Pvt. Ltd.** HR policies. Employees ask policy questions through a Streamlit chat interface or CLI and receive concise answers grounded strictly in retrieved policy sections, with verified document, section, and page citations.

All company names, policies, users, and logs in this project are fictional demo data.

## Problem Statement

Employees regularly need quick answers about leave, attendance, promotions, work-from-home rules, and code of conduct. Searching multiple PDFs manually is slow, while general-purpose chatbots can invent company rules, omit citations, or leak policies that do not apply to the asking employee's role, grade, or status.

This project solves that by:
- Filtering retrieved policy sections inside ChromaDB based on the signed-in user's access permissions before anything is sent to Gemini.
- Requiring structured, grounded responses citing only verified section IDs from retrieval.
- Refusing uncovered questions cleanly without citations and directing the user to HR.
- Providing an HR-admin-only backend and UI to manage PDFs, safely re-index, review access rules for new or changed sections, and review feedback and unanswered questions.

## Features

- **Section-level PDF ingestion** (`ingest.py`): splits numbered sections (`^(\d+)\. (.+)$`) from `data/*.pdf` using `pdfplumber` and stores them in ChromaDB (`hnsw:space: cosine`).
- **Gemini embeddings with offline fallback** (`common.py`): dynamically checks `os.getenv("GEMINI_API_KEY")` and resolves `chroma_db/` relative to `common.py`. Uses `gemini-embedding-2` when a key is set (`hr_gemini`), or `scikit-learn`'s `HashingVectorizer(n_features=4096, stop_words="english", alternate_sign=False)` offline (`hr_offline`).
- **Grounded answering with verified citations** (`answer.py`): uses `gemini-3.5-flash-lite` (`ThinkingLevel.LOW`, default temperature, structured Pydantic `PolicyAnswer` schema). Maps returned `cited_ids` strictly back to retrieved metadata (`Title, section N, page P`). Empty, invalid, or unanswerable outputs always return `"This information was not found in the HR policies. Please contact HR."` with no citation.
- **API resilience** (`answer.py`): retries HTTP `429` and `503` errors up to 3 times with exponential backoff (`2s`, `4s`, `8s`) on embedding, generation, follow-up rewriting, and re-indexing calls. API failures raise `ServiceUnavailableError` and are never reported as `"not found in the HR policies"`.
- **Streamlit chat UI** (`app.py`):
  - Chat history, 4 starter suggested questions, clear-chat button, and expandable cited section text under each answer.
  - Follow-up rewriting via a structured `RewriteDecision(needs_rewrite, question)` schema (`ThinkingLevel.LOW`) that skips the rewrite call on the first turn, excludes error turns from history, and preserves standalone questions verbatim.
  - Thumbs up / down feedback buttons under each answer (deduplicated per message) and automatic logging of unanswered policy refusals (never API errors).
  - Friendly `st.warning` for missing `GEMINI_API_KEY` and `st.error` for API failures.
- **Demo login & backend access control** (`auth.py`, `setup_users.py`, `access_rules.json`):
  - Salted PBKDF2-HMAC-SHA256 password hashes (`200,000` iterations, 16-byte random salt, constant-time `hmac.compare_digest`) stored in gitignored `users.json` locally—or loaded from `st.secrets["users"]` when `users.json` is absent. No plaintext passwords or hashes in code.
  - Fail-closed section-level ACL filtered directly inside ChromaDB (`ids=allowed_ids`) plus a defense-in-depth check in `answer.py` before calling Gemini.
  - Passes the asking user's `type`, `grade`, and `status` in the prompt so shared rules (such as WFH eligibility) are answered specifically for that user.
  - Clears chat history and resets the view to `Chat` on logout or user switch.
- **HR admin console** (`admin.py`, `app.py`):
  - Backend-enforced `require_admin(user)` guard on every admin function (raises `PermissionError` for non-`hr_admin` callers).
  - Upload, replace, and delete policy PDFs with strict validation (safe filename regex, `realpath` containment, non-empty, ≤ 10 MB, `%PDF-` magic header, `pdfplumber` readability, atomic writes).
  - Safe staging re-index keeping the old index and rules untouched on any failure.
  - SHA-256 `content_hash` tracking in `access_rules.json` locking **new or changed** sections as `pending_review: true` (hidden from employees) until approved by HR admin.
  - Admin-only viewer for 👍/👎 feedback and unanswered questions stored in gitignored `logs/`.
- **Streamlit Community Cloud readiness** (`app.py`, `admin.py`, `common.py`, `auth.py`, `make_secrets.py`):
  - Startup `ensure_index_ready()` (cached with `@st.cache_resource`) builds `hr_gemini` automatically if missing or empty when `GEMINI_API_KEY` is configured.
  - Reads `GEMINI_API_KEY`, `HOSTED_DEMO`, `MAX_QUESTIONS_PER_SESSION`, and fallback `users` from `st.secrets` without overriding local env vars or `users.json`.
  - Backend-enforced `HOSTED_DEMO` mode and configurable per-session question cap (`10` by default in hosted demo, unlimited locally).
- **Resilient evaluation runner** (`answer.py`): runs `eval/questions.json` (`--eval`) or `eval/extra_questions.json` (`--eval-extra`) with full access (`user=None`), pauses `6` seconds between questions, flushes each row immediately to CSV, records `status` (`ANSWERED` / `NOT_FOUND` / `ERROR`), and continues past errors.
- **Offline test suite** (`tests/`): 61 unit tests covering answering, retries, follow-up rewriting, authentication, real ephemeral ChromaDB ACL filtering, PDF validation, failed re-index preservation, pending-review locking, logs, secrets fallback, `tomllib` TOML validation, startup indexing, hosted demo guards, and session limits.

## Architecture

```mermaid
flowchart LR
    subgraph Ingestion ["Ingestion & Startup Indexing"]
        MP["make_policies.py"] --> PDFs["data/*.pdf (5 PDFs)"]
        PDFs --> ING["ingest.py / admin.py"]
        ING --> EMB["common.py (gemini-embedding-2 / offline fallback)"]
        EMB --> DB[("ChromaDB: chroma_db/")]
        ING --> ACL["access_rules.json (rules + SHA-256 hashes)"]
    end

    subgraph Config ["Local Env / Streamlit Secrets"]
        ENV["GEMINI_API_KEY / users.json"] --> AUTH
        SEC["st.secrets (make_secrets.py template)"] -.->|"cloud fallback"| AUTH
        SEC -.->|"HOSTED_DEMO / MAX_QUESTIONS"| APP
    end

    subgraph Runtime ["Chat & Backend Access Control"]
        U["User Browser"] --> APP["app.py (Streamlit)"]
        APP -->|"first run if missing"| INIT["admin.ensure_index_ready()"]
        INIT --> DB
        APP --> AUTH["auth.py (PBKDF2 hashes + ACL)"]
        APP --> RW["rewrite_question (RewriteDecision)"]
        RW --> ANS["answer.py (answer_question)"]
        ACL --> AUTH
        AUTH -->|"allowed_ids"| SRCH["search.py"]
        DB -->|"ids=allowed_ids"| SRCH
        SRCH -->|"filtered hits + user profile"| GEM["Gemini API (gemini-3.5-flash-lite)"]
        GEM -->|"PolicyAnswer JSON"| ANS
        ANS -->|"answer + verified citations/text"| APP
        APP -->|"thumbs up/down, unanswered"| LOGS["logs/*.jsonl (gitignored)"]
    end

    subgraph Eval ["Full-Access Evaluation"]
        EQ["eval/questions.json & extra_questions.json"] --> EVAL["answer.py --eval / --eval-extra (user=None)"]
        EVAL --> ANS
        EVAL --> CSV["eval/results.csv & extra_results.csv"]
    end
```

## Setup from a Fresh Clone (Windows PowerShell)

Run all commands from inside `hr-rag/`:

```powershell
cd "hr-rag"

# 1. Create the virtual environment
python -m venv .venv

# 2. Install requirements
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# 3. Set GEMINI_API_KEY (or copy .env.example to .env and fill in your key)
$env:GEMINI_API_KEY="your-gemini-api-key"

# 4. Ingest the policy PDFs in data/ into ChromaDB (uses hr_gemini when key is set)
.\.venv\Scripts\python.exe -m ingest

# 5. Set up hashed demo users in gitignored users.json (interactive password prompts)
.\.venv\Scripts\python.exe -m setup_users

# 6. Run the Streamlit app
.\.venv\Scripts\streamlit.exe run app.py
```

*(The 5 fictional policy PDFs in `data/` and `eval/questions.json` are already included in the repository; run `.\.venv\Scripts\python.exe -m make_policies` or `.\.venv\Scripts\python.exe -m eval.make_questions` only if you want to regenerate them.)*

### Other Commands

```powershell
# Run all 61 offline unit tests (no API key or live calls required)
.\.venv\Scripts\python.exe -m unittest discover -s tests -v

# Retrieval evaluation (full access)
.\.venv\Scripts\python.exe -m search --eval

# Ask a single question from the CLI (full access)
.\.venv\Scripts\python.exe -m answer "Can I take earned leave during probation?"

# Answer evaluation (20 questions -> eval/results.csv, full access)
.\.venv\Scripts\python.exe -m answer --eval

# Extra evaluation (4 questions -> eval/extra_results.csv, full access)
.\.venv\Scripts\python.exe -m answer --eval-extra
```

Without `GEMINI_API_KEY`, `ingest` and `search` use the offline `HashingVectorizer` fallback (`hr_offline`). `answer` and the Streamlit chat flow require `GEMINI_API_KEY` and fail cleanly without printing it.

## Access Control, Admin Re-index & Hosted Demo Mode

### Demo Users

Stored as salted PBKDF2-HMAC-SHA256 hashes in gitignored `users.json` (created by `setup_users.py`; schema template in `users.example.json`):

| Username | Display Name | `type` | `grade` | `status` | `role` |
|---|---|---|---|---|---|
| `probation_emp` | Full-time Employee (Probation) | `full_time` | `G3` | `probation` | `employee` |
| `g4_emp` | Confirmed G4 Employee | `full_time` | `G4` | `confirmed` | `employee` |
| `g6_emp` | Confirmed G6 Employee | `full_time` | `G6` | `confirmed` | `employee` |
| `intern` | Intern | `intern` | `null` | `active` | `employee` |
| `hr_admin` | HR Admin | `full_time` | `G7` | `confirmed` | `hr_admin` |

### Rules in `access_rules.json`

All 28 indexed sections are mapped declaratively and evaluated **fail-closed** (any section ID missing from `access_rules.json`, or marked `pending_review: true` or `hr_only: true`, is denied to non-HR users):

| Sections | Rule | Visible To |
|---|---|---|
| `leave_policy#1`, `attendance_policy#1`–`#5`, `wfh_policy#1`–`#5`, `code_of_conduct#1`–`#6` | `allow_all: true` | Everyone |
| `leave_policy#2`, `#5`, `promotion_policy#1`, `#2`, `#4`, `#6` | `types: ["full_time"]` | `probation_emp`, `g4_emp`, `g6_emp`, `hr_admin` |
| `leave_policy#3`, `promotion_policy#5` | `types: ["full_time"], statuses: ["confirmed"]` | `g4_emp`, `g6_emp`, `hr_admin` |
| `leave_policy#4` | `types: ["full_time"], statuses: ["probation"]` | `probation_emp`, `hr_admin` |
| `leave_policy#6` | `types: ["intern"]` | `intern`, `hr_admin` |
| `promotion_policy#3` | `types: ["full_time"], grades: ["G5", "G6", "G7"]` | `g6_emp`, `hr_admin` |

### How Filtering Works

1. `auth.get_allowed_ids(user)` returns `None` for full access (`hr_admin` or `user=None` during evaluation) or a sorted list of permitted section IDs.
2. `search.search(question, k=5, allowed_ids=...)` passes `ids=allowed_ids` and `n_results=min(k, len(allowed_ids))` directly into ChromaDB `query()`, so restricted sections are never returned. An empty `allowed_ids` list returns `[]` without calling the embedding API or ChromaDB.
3. `answer.answer_question()` applies a defense-in-depth drop of any hit outside `allowed_ids` before building the prompt or citations.
4. When a user is provided, `generate_answer()` includes `type`, `grade`, and `status` in the prompt so shared rules like `wfh_policy#1` are answered for that specific user.

### Admin Re-index & Pending-Review Lock

Every function in `admin.py` checks `require_admin(user)` and raises `PermissionError` for non-`hr_admin` callers:
- **PDF validation**: filenames must match `^[A-Za-z0-9][A-Za-z0-9_-]*\.pdf$` with `realpath` containment inside `data/`; uploads must be non-empty, ≤ 10 MB, start with `%PDF-`, and open with at least 1 page in `pdfplumber`. Writes use a temp file + `os.replace`.
- **Safe re-indexing**:
  1. Reads all `data/*.pdf` files and parses numbered sections (aborts before touching ChromaDB if none are found).
  2. Snapshots previous document texts from the live collection.
  3. Computes all embeddings upfront (aborts on any API/embedding failure, leaving the old index intact).
  4. Stages vectors into a temporary ChromaDB collection and verifies `count == len(chunks)`.
  5. Upserts into the live collection, deletes stale IDs no longer present, and drops the staging collection in `finally`.
- **Pending-review lock**: each section stores a SHA-256 `content_hash` in `access_rules.json`. Any **new** section or **changed** section text (compared against stored `content_hash`, or against `previous_texts` when no hash existed) is marked `pending_review: true` and hidden from all non-HR users until HR admin explicitly sets and saves a rule. Deleted sections are removed from `access_rules.json`.
- **Feedback & unanswered logs**: thumbs up/down clicks append to `logs/feedback.jsonl`; unanswered refusals (`found=False`, excluding API errors) append to `logs/unanswered.jsonl`. `logs/` is gitignored.

### What Hosted Demo Mode Disables

When `HOSTED_DEMO` is `true` (via environment variable or Streamlit secrets), `admin.require_not_hosted_demo()` raises `PermissionError` in the backend and the Admin UI disables the corresponding controls:
- Policy **upload** (`save_policy_pdf`)
- Policy **replace** (`save_policy_pdf(..., replace=True)`)
- Policy **delete** (`delete_policy_pdf`)
- Policy **re-index** (`reindex_policies`)

Read-only policy listing, access rule viewing/editing, feedback logs, and unanswered logs remain accessible to `hr_admin`.

## Streamlit Community Cloud Deployment

1. **Confirm sensitive/local files are ignored** before pushing:
   ```powershell
   git status
   ```
   Verify `users.json`, `logs/`, `.env`, `chroma_db/`, and `.streamlit/secrets.toml` are excluded by `.gitignore`.
2. **Generate the secrets TOML** from your local `users.json` (prints salted hashes and placeholders—never plaintext passwords or your live API key):
   ```powershell
   .\.venv\Scripts\python.exe -m make_secrets
   ```
3. **Secret format (placeholders only)**:
   ```toml
   GEMINI_API_KEY = "your-gemini-api-key"
   HOSTED_DEMO = true
   MAX_QUESTIONS_PER_SESSION = 10

   [users.hr_admin]
   display_name = "HR Admin"
   type = "full_time"
   grade = "G7"
   status = "confirmed"
   role = "hr_admin"
   salt = "<generated-salt-hex>"
   password_hash = "<generated-pbkdf2-sha256-hex>"

   # Repeat [users.<username>] blocks for probation_emp, g4_emp, g6_emp, and intern
   # (TOML has no null literal; use grade = "" for intern — auth.py normalizes it to None.)
   ```
   Never commit `.streamlit/secrets.toml` to Git.
4. **Push `hr-rag` to GitHub.**
5. **Deploy on Streamlit Community Cloud** (`https://share.streamlit.io`):
   - Click **Create app**, pick your repository and branch, and set **Main file path** to `app.py`.
   - Open **Advanced settings → Secrets** (or **App settings → Secrets** after creation), paste the TOML output with your real `GEMINI_API_KEY` replacing the placeholder, and save.
6. **First startup behavior**:
   - `sync_gemini_key_from_secrets()` loads `GEMINI_API_KEY` into `os.environ` only if not already set.
   - `users.json` is absent on Cloud, so `authenticate()` falls back to `st.secrets["users"]`.
   - `ensure_index_ready()` (cached with `@st.cache_resource`) builds `hr_gemini` once on first sign-in when `chroma_db/` is missing or empty; matching `content_hash` entries in committed `access_rules.json` keep all 28 existing sections immediately active with no pending review.
   - `HOSTED_DEMO = true` disables upload, replace, delete, and re-index in both the UI and backend, and `MAX_QUESTIONS_PER_SESSION` caps questions per session (default `10` in hosted mode, unlimited locally).

## Evaluation

### Retrieval (16 Answerable Questions)

| Method | Top-1 |
|---|---|
| Offline word matching (`HashingVectorizer`) | **13/16** |
| Gemini embeddings (`gemini-embedding-2`) | **16/16** |

### Grounded Answers & Refusals

| Suite | Result | Notes |
|---|---|---|
| First run (`eval/questions.json`, 20 questions) | **19/20** | False refusal on Q16 (*"Can I do freelance work on weekends?"*), which maps to broader wording (*"outside employment or business interest"*) in `code_of_conduct#5`. |
| Latest `eval/results.csv` (20 questions) | **20/20** | 16/16 `ANSWERED` with exact citations (including Q16 → `Code Of Conduct, section 5, page 1`); 4/4 `NOT_FOUND` with empty citations. **Note:** the prompt and `ThinkingLevel.LOW` fix was tuned on Q16, so this score is **not independent**. |
| Latest `eval/extra_results.csv` (4 questions) | **4/4** | 2/2 paraphrased `ANSWERED` (ID 21 → `Code Of Conduct, section 4, page 1`; ID 22 → `Wfh Policy, section 5, page 1`, though ID 22 answered `"Public Wi-Fi must not be used without VPN."` and omitted the company-laptop clause from the expected answer); 2/2 related-but-uncovered `NOT_FOUND` with empty citations (IDs 23–24). |
| Offline unit tests (`tests/`) | **61/61 OK** | Uses mocks, temp directories, generated PDFs, `tomllib`, and `chromadb.EphemeralClient()`. No live API calls. |

Evaluation runs with `user=None` (full access), pauses `6` seconds between questions (`DELAY_SECONDS`), flushes each row immediately to CSV, and records `status` (`ANSWERED`, `NOT_FOUND`, or `ERROR`).

## Project Layout

```text
hr-rag/
├── make_policies.py          # Generates 5 fictional Nimbus Tech policy PDFs in data/
├── data/                     # 5 policy PDFs (28 numbered sections total)
├── common.py                 # Dynamic Gemini / offline embeddings & ChromaDB path
├── ingest.py                 # PDF section parser & CLI indexer
├── search.py                 # Retrieval with optional allowed_ids ChromaDB filter
├── answer.py                 # Grounded Gemini answering, citations, retry, --eval/--eval-extra
├── auth.py                   # PBKDF2 hashing, users.json/secrets auth, ACL evaluation
├── setup_users.py            # Interactive script creating gitignored users.json
├── make_secrets.py           # Generates Streamlit secrets TOML from local users.json
├── users.example.json        # Commit-safe demo user schema template (no passwords/hashes)
├── access_rules.json         # Section-ID access rules + SHA-256 content hashes
├── admin.py                  # Backend-guarded PDF management, safe re-index, startup init, logs
├── app.py                    # Streamlit chat UI, login, follow-up rewriter, admin console, limits
├── requirements.txt          # Python dependencies
├── DEMO.md                   # 5-minute live demo walkthrough
├── eval/
│   ├── make_questions.py     # Generates eval/questions.json
│   ├── questions.json        # 20 evaluation questions (16 answerable, 4 unanswerable)
│   ├── extra_questions.json  # 4 extra questions (2 paraphrased, 2 uncovered)
│   ├── results.csv           # Latest 20-question eval output
│   └── extra_results.csv     # Latest 4-question extra eval output
└── tests/
    ├── test_admin.py         # Admin auth, validation, atomic re-index, pending lock, logs
    ├── test_answer.py        # Answering, citations, retries, eval CSV, extra questions
    ├── test_app.py           # Follow-up rewriting, anti-narrowing, error separation
    ├── test_auth.py          # Password hashing, ACL matrix, ephemeral ChromaDB isolation
    └── test_cloud.py         # Secrets fallback, make_secrets TOML, startup init, hosted guards
```

Gitignored local/runtime files: `chroma_db/`, `users.json`, `logs/`, `.env`, `.streamlit/secrets.toml`, `__pycache__/`.

## Limitations

- **Small fictional dataset**: only 5 single-page synthetic PDFs (28 sections) for a fictional company; results do not generalize to large, noisy enterprise document collections.
- **Demo login only**: local `users.json` or `st.secrets` with PBKDF2 hashes. There is no SSO, MFA, account lockout, password reset, database-backed user store, or signed token/session service.
- **Section-numbered PDFs only**: `ingest.py` splits strictly on lines matching `^(\d+)\. (.+)$`. Unnumbered prose, scanned PDFs without extractable text, multi-column layouts, or complex tables are not reliably parsed.
- **Policy text is sent to Gemini**: retrieved policy text, questions, and asking-user profile metadata (`type`, `grade`, `status`) are sent externally to Google's Gemini API for embedding, follow-up rewriting, and answer generation. There is no local/on-premise LLM mode.
- **Hosted files may not persist**: Streamlit Community Cloud uses an ephemeral filesystem, so `chroma_db/` is rebuilt from committed `data/*.pdf` on fresh container startup, and runtime logs (`logs/`) or any in-app edits will not persist across restarts or redeploys.
- **The per-session question limit can be reset**: `question_count` is stored in `st.session_state`, so clicking **Clear chat** keeps the count, but refreshing the page or opening a new browser session resets it.
- **Follow-up rewriting can add extra context**: even with structured `RewriteDecision`, `ThinkingLevel.LOW`, and anti-narrowing instructions, LLM-based rewriting is probabilistic and may occasionally carry over unwanted phrasing from recent conversation history.
- **Environment variable handling**: `common.py` loads `.env` via `python-dotenv` with `override=False` before reading `GEMINI_API_KEY`. Precedence is: existing environment variable > `.env` > Streamlit Secrets.
