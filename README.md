# HR Policy Assistant (RAG + Employee Data)


Live: https://hr-rag-kfrslqsegvkhq8ge6aeytz.streamlit.app/


A retrieval-augmented generation (RAG) and structured-query assistant for the fictional **Nimbus Tech Pvt. Ltd.** HR policies and employee database. Employees ask policy, personal record, salary, leave balance, or promotion-eligibility questions through a Streamlit chat interface (or policy questions via CLI) and receive grounded answers with verified document, section, and page citations.

**All company names, policies, employees, salaries, users, and logs in this project are fictional demo data.**

## Problem Statement

Employees need quick, accurate answers about HR policies (leave, grades, promotions, attendance, work-from-home, code of conduct) as well as their own employment details (salary, leave balance, rating, promotion eligibility). Searching multiple PDFs manually is slow, while general-purpose chatbots can invent rules, miscalculate dates/tenure, omit citations, or leak another employee's record or restricted policies.

This project solves that by:
- Filtering retrieved policy sections inside ChromaDB based on the signed-in user's access permissions before anything is sent to Gemini.
- Storing employee records and salaries in SQLite and exposing only **fixed, `?`-parameterised Python query functions** (never model-written SQL) with server-side RBAC checked against the authenticated user.
- Computing promotion eligibility **deterministically in Python** using `grade_since`, `on_pip`, `performance_rating`, `status`, and today's date so the model only explains the pre-computed result.
- Requiring structured, grounded policy answers citing only verified section IDs (stripped from answer prose), refusing uncovered topics without citations, and keeping sensitive employee/salary data out of logs.
- Providing an HR-admin-only backend and UI to manage PDFs, safely re-index, review access rules for new or changed sections, and monitor feedback and unanswered policy questions.

## Features

- **6 policy PDFs, 33 numbered sections** (`make_policies.py`, `ingest.py`): `leave_policy`, `promotion_policy`, `attendance_policy`, `wfh_policy`, `code_of_conduct`, and `grade_policy` (defining G1–G7 consistently with existing policies). Parsed on `^(\d+)\. (.+)$` using `pdfplumber` and stored in ChromaDB (`hnsw:space: cosine`).
- **`.env` support with `python-dotenv`** (`common.py`): loads `hr-rag/.env` with `override=False` before `GEMINI_API_KEY` is read by any module. Precedence: **existing environment variable > `.env` > Streamlit Secrets**.
- **Gemini embeddings with offline fallback** (`common.py`): dynamically checks `os.getenv("GEMINI_API_KEY")` and resolves `chroma_db/` relative to `common.py`. Uses `gemini-embedding-2` when a key is set (`hr_gemini`), or `scikit-learn`'s `HashingVectorizer(n_features=4096, stop_words="english", alternate_sign=False)` offline (`hr_offline`).
- **Adaptive, grounded answering with clean citations** (`answer.py`):
  - Uses `gemini-3.5-flash-lite` (`ThinkingLevel.LOW`, default temperature, structured Pydantic `PolicyAnswer` schema).
  - **Simple / yes-no questions** use `TOP_K = 5` and concise 1–3 sentence answers stating only relevant conditions.
  - **Broad / open-ended / comparison / multi-part questions** use `BROAD_TOP_K = 12` and detailed, structured bullet/heading answers citing all supporting sections.
  - **Partial coverage**: answers covered parts, cites only supporting sections, explicitly notes missing parts, and suggests contacting HR without guessing.
  - **No raw IDs in prose**: `SYSTEM_INSTRUCTION` forbids internal section IDs in answer text and `strip_section_ids()` removes any leaked `doc_name#N` tokens while preserving bullets and verified `citations` / `sources`.
  - **API resilience**: retries HTTP `429` and `503` errors up to 3 times with exponential backoff (`2s`, `4s`, `8s`). Failures raise `ServiceUnavailableError` and are never reported as `"not found in the HR policies"`.
- **Fictional SQLite employee database & fixed queries** (`seed_employees.py`, `employee_db.py`):
  - 30 deterministic fictional employees with SQL `CHECK` constraints enforcing policy consistency (grades `G1`–`G7` for full-time, `NULL` for interns, leave balances matching `leave_policy`, `grade_since`, `on_pip`, ratings, and INR monthly salaries).
  - Automatically created and schema-upgraded on startup via `ensure_db_ready()`.
  - 5+1 fixed `?`-parameterised query functions (**zero model-written SQL**): `get_my_record`, `lookup_employee`, `check_promotion_eligibility`, `count_employees`, `list_employees`, and `salary_totals`.
- **Deterministic promotion eligibility** (`employee_db.check_promotion_eligibility`): computes exact calendar `completed_months(grade_since, as_of)` and checks intern, `G7` ceiling, probation, PIP, rating ≥ `4.0`, and tenure (`30` months + leadership panel for `G5`/`G6`; `18` months otherwise), always noting that meeting eligibility does **not** guarantee promotion (nomination and committee review are still required).
- **Hybrid question router** (`router.py`): routes each logged-in chat turn to `policy`, `employee_data`, or `both` via structured `RouteDecision` (`answer.py` stays untouched for policy-only questions). `DATA_ANSWER_INSTRUCTION` forbids recalculating dates or emitting internal JSON field names, and `strip_internal_field_names()` converts leaked keys/flags (like `eligible: true`, `months_in_grade`, `on_pip`) into plain English.
- **Streamlit chat UI & privacy** (`app.py`):
  - Chat history, 4 starter suggested questions, clear-chat button, expandable cited section text, and sidebar profile badge (`type`, `grade`, `status`, `employee_id`, `role`).
  - Follow-up rewriting via structured `RewriteDecision(needs_rewrite, question)` (`ThinkingLevel.LOW`), skipping Turn 1, excluding error turns, and keeping standalone questions verbatim.
  - Thumbs up / down feedback buttons (deduplicated per message). Employee/salary turns are **never** written to `logs/unanswered.jsonl`, and `safe_log_feedback()` redacts question/answer/citations for any turn with `contains_employee_data=True`.
- **Demo login & backend access control** (`auth.py`, `setup_users.py`, `access_rules.json`):
  - Salted PBKDF2-HMAC-SHA256 password hashes (`200,000` iterations, 16-byte random salt, `hmac.compare_digest`) stored in gitignored `users.json` locally—or `st.secrets["users"]` when `users.json` is absent.
  - Fail-closed section-level ACL filtered directly inside ChromaDB (`ids=allowed_ids`) plus defense-in-depth in `answer.py`.
  - Clears chat history and resets the view to `Chat` on logout or user switch.
- **HR admin console & hosted demo mode** (`admin.py`, `app.py`, `make_secrets.py`):
  - Backend-enforced `require_admin(user)` guard on every admin function (`PermissionError` for non-`hr_admin`).
  - Strict PDF validation (safe filename regex, `realpath` containment, non-empty, ≤ 10 MB, `%PDF-` header, `pdfplumber` readability, atomic writes).
  - Safe staging re-index keeping the old index and rules untouched on failure.
  - SHA-256 `content_hash` tracking in `access_rules.json` locking new/changed sections as `pending_review: true` until HR approves access.
  - `HOSTED_DEMO = true` disables upload, replace, delete, and re-index in both UI and backend; `MAX_QUESTIONS_PER_SESSION` caps session questions (`10` default when hosted, unlimited locally).
- **Resilient evaluation runner** (`answer.py`): `--eval` (20 questions), `--eval-extra` (4 questions), and `--eval-open` (6 broad/comparison/partial/refusal questions) run with full access (`user=None`), pause `6s` between calls, flush every CSV row immediately, record `status` (`ANSWERED` / `NOT_FOUND` / `ERROR`), and continue past errors.
- **Offline test suite** (`tests/`): **97 unit tests** across 7 modules using mocks, temp directories, generated PDFs, temp SQLite DBs, `tomllib`, and `chromadb.EphemeralClient()` (zero live API calls).

## Architecture

```mermaid
flowchart LR
    subgraph Data ["Data & Startup Seeding"]
        MP["make_policies.py"] --> PDFs["data/*.pdf (6 PDFs, 33 sections)"]
        PDFs --> ING["ingest.py / admin.py"]
        ING --> EMB["common.py (gemini-embedding-2 / offline fallback)"]
        EMB --> DB[("ChromaDB: chroma_db/")]
        ING --> ACL["access_rules.json (rules + SHA-256 hashes)"]
        SEED["seed_employees.py"] --> SQL[("SQLite: hr_data.db (30 fictional employees)")]
    end

    subgraph Config ["Config & Auth"]
        DOT[".env (python-dotenv, override=False)"] --> EMB
        ENV["Shell env / users.json"] --> AUTH["auth.py (PBKDF2 + ACL + employee_id)"]
        SEC["st.secrets (make_secrets.py template)"] -.->|"cloud fallback"| AUTH
        SEC -.->|"HOSTED_DEMO / MAX_QUESTIONS"| APP
    end

    subgraph Runtime ["Chat, Routing & RBAC"]
        U["User Browser"] --> APP["app.py (Streamlit)"]
        APP -->|"first run if missing"| INIT["ensure_index_ready() + ensure_db_ready()"]
        INIT --> DB
        INIT --> SQL
        APP --> AUTH
        APP --> RW["rewrite_question (RewriteDecision)"]
        RW --> RT["router.py (policy | employee_data | both)"]
        RT -->|"policy / both"| ANS["answer.py (adaptive k=5/12, verified citations)"]
        RT -->|"employee_data / both"| EDB["employee_db.py (fixed ?-param SQL + eligibility)"]
        ACL --> AUTH
        AUTH -->|"allowed_ids"| SRCH["search.py (ids=allowed_ids)"]
        DB --> SRCH
        SRCH --> ANS
        SQL -->|"own record or HR all"| EDB
        ANS --> GEM["Gemini API (gemini-3.5-flash-lite)"]
        EDB -->|"plain-English explanation only"| GEM
        GEM --> APP
        APP -->|"policy-only unanswered / redacted feedback"| LOGS["logs/*.jsonl (gitignored)"]
    end

    subgraph Eval ["Full-Access Policy Evaluation"]
        EQ["eval/questions, extra, open_ended"] --> EVAL["answer.py --eval / --eval-extra / --eval-open"]
        EVAL --> ANS
        EVAL --> CSV["eval/*_results.csv"]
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

# 3. Configure GEMINI_API_KEY via .env (or set $env:GEMINI_API_KEY in your shell)
Copy-Item .env.example .env
# Edit .env and replace your-gemini-api-key with your real key (never commit .env)

# 4. Ingest the 6 policy PDFs in data/ into ChromaDB (33 sections)
.\.venv\Scripts\python.exe -m ingest

# 5. Seed the fictional SQLite employee database (30 employees -> hr_data.db)
#    Note: app.py also calls ensure_db_ready() automatically on startup if missing.
.\.venv\Scripts\python.exe -m seed_employees

# 6. Set up hashed demo users in gitignored users.json (interactive password prompts)
.\.venv\Scripts\python.exe -m setup_users

# 7. Run the Streamlit app
.\.venv\Scripts\streamlit.exe run app.py
```

*(The 6 policy PDFs in `data/` and evaluation JSON files in `eval/` are already committed; run `.\.venv\Scripts\python.exe -m make_policies` or `-m eval.make_questions` only to regenerate them.)*

### Other Commands

```powershell
# Run all 97 offline unit tests (independent of any real .env; no live calls)
.\.venv\Scripts\python.exe -m unittest discover -s tests -v

# Retrieval evaluation (full access)
.\.venv\Scripts\python.exe -m search --eval

# Ask a single policy question from the CLI (full access)
.\.venv\Scripts\python.exe -m answer "Can a new joiner on probation work from home?"

# Policy evaluations (full access)
.\.venv\Scripts\python.exe -m answer --eval          # 20 questions -> eval/results.csv
.\.venv\Scripts\python.exe -m answer --eval-extra    # 4 questions  -> eval/extra_results.csv
.\.venv\Scripts\python.exe -m answer --eval-open     # 6 questions  -> eval/open_ended_results.csv
```

## Employee Database, Permissions & Promotion Eligibility

### Fictional Employee Database (`seed_employees.py` → `hr_data.db`)

**All 30 employees, ratings, leave balances, and salaries are completely fictional.**

- **Seeding**: `python -m seed_employees` creates and populates gitignored `hr-rag/hr_data.db`. On app startup (including fresh Streamlit Community Cloud containers), `ensure_db_ready()` creates and seeds `hr_data.db` automatically if it is missing or empty, and upgrades older schemas lacking `grade_since` or `on_pip`.
- **Composition**: 20 confirmed full-time (`G1`–`G7`), 6 probation full-time (`G1`–`G3`, 1–5 completed months), and 4 interns across 5 departments (`Engineering`, `Product`, `HR`, `Finance`, `Sales`).
- **Columns**: `employee_id`, `name`, `department`, `grade`, `type`, `status`, `joining_date`, `grade_since`, `on_pip`, `manager_id`, casual/sick/earned/intern leave taken & balance, `performance_rating`, and `monthly_salary` (INR).
- **Policy-consistent SQL `CHECK` constraints**:
  - **Interns**: `grade IS NULL`, `grade_since IS NULL`, `on_pip = 0`, `status = 'active'`, `performance_rating IS NULL`, zero casual/sick/earned leave, and `intern_leave_taken + intern_leave_balance` equal to completed months.
  - **Probation full-time**: `grade IN ('G1'..'G7')`, `grade_since NOT NULL`, `earned_leave_taken/balance = 0`, `performance_rating IS NULL`, and casual/sick totaling completed months (`< 6`).
  - **Confirmed full-time**: `casual_taken + casual_balance = 12`, `sick_taken + sick_balance = 10`, `earned_balance <= 48`, and `performance_rating` in `1.0..5.0` (`EMP013` is seeded with `on_pip = 1`).

### Demo Users & Linked Employee IDs

Stored as salted PBKDF2-HMAC-SHA256 hashes in gitignored `users.json` (or `st.secrets["users"]` when absent; `auth.DEFAULT_DEMO_EMPLOYEE_IDS` also supplies fallback links for legacy records):

| Username | `employee_id` | Display Name | `type` | `grade` | `status` | `role` |
|---|---|---|---|---|---|---|
| `probation_emp` | `EMP021` | Full-time Employee (Probation) | `full_time` | `G3` | `probation` | `employee` |
| `g4_emp` | `EMP006` | Confirmed G4 Employee | `full_time` | `G4` | `confirmed` | `employee` |
| `g6_emp` | `EMP002` | Confirmed G6 Employee | `full_time` | `G6` | `confirmed` | `employee` |
| `intern` | `EMP027` | Intern | `intern` | `null` | `active` | `employee` |
| `hr_admin` | `EMP001` | HR Admin | `full_time` | `G7` | `confirmed` | `hr_admin` |

### Fixed Employee Queries & Salary Permissions (`employee_db.py`)

Gemini **never writes SQL**. It only selects one fixed function in `router.py`, and permissions are checked strictly against the authenticated server-side `user` dict (never an ID or role from the prompt or tool call):

| Function | Non-HR Employee | HR Admin |
|---|---|---|
| `get_my_record` | Own record only (`user["employee_id"]`) | Own record |
| `lookup_employee` | Own record only; `PermissionError` for any other ID/name | Any employee by ID or name |
| `check_promotion_eligibility` | Own record only; `PermissionError` for any other ID/name | Any employee |
| `count_employees` | `PermissionError` | All / filtered headcount |
| `list_employees` | `PermissionError` | All / filtered list (`limit` 1–30) |
| `salary_totals` | `PermissionError` | Total, average, min, max monthly salary |

Turns routed to `employee_data` or `both` set `contains_employee_data=True`: they are **never** written to `logs/unanswered.jsonl`, and `safe_log_feedback()` redacts `question`, `answer`, and `citations` to `"[redacted: employee data]"` so salaries and employee records never enter `logs/`.

### Deterministic Promotion Eligibility Check

`employee_db.check_promotion_eligibility()` evaluates Promotion Policy rules in Python using `as_of` (defaults to `datetime.date.today()`):
- **Intern**: not eligible (ungraded).
- **`G7`**: not eligible (highest defined grade).
- **Tenure**: exact calendar `completed_months(grade_since, as_of)` — requires **30 months** + leadership panel approval for `G5` and `G6` (G5→G6 and above), and **18 months** for `G1`–`G4`.
- **Checks**: rejects probation (`status == "probation"`), active PIP (`on_pip == 1`), missing `grade_since`, insufficient tenure, or missing/below-`4.0` performance rating (collecting all unmet reasons).
- **Explanation & disclaimer**: Gemini only explains the pre-computed result (never recalculating dates or assuming missing facts). `strip_internal_field_names()` converts leaked keys/flags (`eligible: true`, `months_in_grade`, `on_pip`, etc.) into plain English, and every result notes that **meeting eligibility does not guarantee promotion** because manager nomination and review committee assessment (plus leadership panel approval for G6+) are still required.

## Policy Access Control, Admin Re-index & Hosted Demo Mode

### Rules in `access_rules.json` (33 Sections)

Evaluated **fail-closed** (any missing ID, `pending_review: true`, or `hr_only: true` is denied to non-HR users; `hr_admin` sees all 33):

| Sections | Rule | Visible To |
|---|---|---|
| `leave_policy#1`, `grade_policy#1`, `attendance_policy#1`–`#5`, `wfh_policy#1`–`#5`, `code_of_conduct#1`–`#6` | `allow_all: true` | Everyone |
| `leave_policy#2`, `#5`, `promotion_policy#1`, `#2`, `#4`, `#6`, `grade_policy#2`, `#3`, `#5` | `types: ["full_time"]` | `probation_emp`, `g4_emp`, `g6_emp`, `hr_admin` |
| `leave_policy#3`, `promotion_policy#5` | `types: ["full_time"], statuses: ["confirmed"]` | `g4_emp`, `g6_emp`, `hr_admin` |
| `leave_policy#4` | `types: ["full_time"], statuses: ["probation"]` | `probation_emp`, `hr_admin` |
| `leave_policy#6` | `types: ["intern"]` | `intern`, `hr_admin` |
| `promotion_policy#3`, `grade_policy#4` | `types: ["full_time"], grades: ["G5", "G6", "G7"]` | `g6_emp`, `hr_admin` |

### Admin Re-index & Hosted Demo Restrictions

Every function in `admin.py` enforces `require_admin(user)`.
- **PDF validation**: filename regex `^[A-Za-z0-9][A-Za-z0-9_-]*\.pdf$`, `realpath` containment inside `data/`, non-empty, ≤ 10 MB, `%PDF-` magic header, `pdfplumber` readability, atomic temp-file writes.
- **Safe re-index**: parses all PDFs, snapshots existing texts, computes all embeddings upfront, stages into a temporary ChromaDB collection, then upserts and deletes stale IDs—keeping the old index and rules intact on any failure.
- **Pending-review lock**: SHA-256 `content_hash` marks any new or changed section `pending_review: true` (hidden from employees) until HR admin approves access.
- **What `HOSTED_DEMO = true` disables** (enforced in both UI and `admin.require_not_hosted_demo()`): policy **upload**, **replace**, **delete**, and **re-index**. Read-only policy listing, access rules, feedback, and unanswered logs remain accessible to `hr_admin`.

## Streamlit Community Cloud Deployment

1. **Verify ignored files** before pushing:
   ```powershell
   git status
   ```
   Confirm `users.json`, `hr_data.db`, `logs/`, `.env`, `chroma_db/`, and `.streamlit/secrets.toml` are not tracked.
2. **Generate secrets TOML** from local `users.json` (prints salted hashes, `employee_id`, and placeholders—never plaintext passwords or your live API key):
   ```powershell
   .\.venv\Scripts\python.exe -m make_secrets
   ```
3. **Secret format (placeholders only)**:
   ```toml
   GEMINI_API_KEY = "your-gemini-api-key"
   HOSTED_DEMO = true
   MAX_QUESTIONS_PER_SESSION = 10

   [users.hr_admin]
   employee_id = "EMP001"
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
   Never commit `.streamlit/secrets.toml`.
4. **Push `hr-rag` to GitHub** and deploy on `https://share.streamlit.io` with **Main file path** set to `app.py`.
5. **Paste the TOML snippet** (with your real `GEMINI_API_KEY`) into **App settings → Secrets**. On first startup, `ensure_db_ready()` creates `hr_data.db` (30 fictional employees) and `ensure_index_ready()` builds `hr_gemini` from committed `data/*.pdf` while keeping all 33 `access_rules.json` permissions active via matching `content_hash`.

## Evaluation

### Retrieval (16 Answerable Questions)

| Method | Top-1 |
|---|---|
| Offline word matching (`HashingVectorizer`) | **13/16** |
| Gemini embeddings (`gemini-embedding-2`) | **16/16** |

### Grounded Answers & Refusals (Latest Files in `eval/`)

| Suite | Result | Notes |
|---|---|---|
| First run (`eval/questions.json`, 20 questions) | **19/20** | False refusal on Q16 (*"Can I do freelance work on weekends?"*), which maps to broader wording (*"outside employment or business interest"*) in `code_of_conduct#5`. |
| Latest `eval/results.csv` (20 questions) | **20/20** | 16/16 `ANSWERED` with exact citations (including Q16 → `Code Of Conduct, section 5, page 1`; Q14 concise); 4/4 `NOT_FOUND` with empty citations. **Note:** the Q16 prompt/`ThinkingLevel.LOW` fix was tuned on Q16, so this score is **not independent**. |
| Latest `eval/extra_results.csv` (4 questions) | **4/4** | 2/2 paraphrased `ANSWERED` (ID 21 → `Code Of Conduct, section 4, page 1`; ID 22 → `Wfh Policy, section 5, page 1`, omitting the company-laptop clause from the expected answer); 2/2 uncovered `NOT_FOUND` (IDs 23–24). |
| Latest `eval/open_ended_results.csv` (6 questions) | **6/6** | 4/4 broad/comparison `ANSWERED` with structured output (ID 32 cited `grade_policy#1`–`#4` and omitted `#5`); ID 35 partial coverage answered casual leave (`Leave Policy, section 2, page 1`) and explicitly flagged notice period as missing; ID 36 uncovered refusal (`NOT_FOUND`, no citations). |
| Offline unit tests (`tests/`) | **97/97 OK** | Independent of any real `.env`; uses mocks, temp directories, generated PDFs, temp SQLite DBs, `tomllib`, and `chromadb.EphemeralClient()`. No live API calls. |

Evaluation runs with `user=None` (full policy access), pauses `6` seconds between questions, flushes every row immediately, and records `status` (`ANSWERED`, `NOT_FOUND`, or `ERROR`).

## Project Layout

```text
hr-rag/
├── make_policies.py          # Generates 6 fictional Nimbus Tech policy PDFs in data/
├── data/                     # 6 policy PDFs (33 numbered sections total)
├── seed_employees.py         # Seeds/upgrades SQLite hr_data.db (30 fictional employees)
├── employee_db.py            # Fixed ?-param SQLite queries, RBAC, promotion eligibility
├── router.py                 # Hybrid policy | employee_data | both router & field sanitizer
├── common.py                 # .env loading (python-dotenv), embeddings, ChromaDB path
├── ingest.py                 # PDF section parser & CLI indexer
├── search.py                 # Retrieval with optional allowed_ids ChromaDB filter
├── answer.py                 # Grounded answers, adaptive k, ID sanitizer, retry, eval CLI
├── auth.py                   # PBKDF2 hashing, users.json/secrets auth, ACL, employee_id map
├── setup_users.py            # Interactive script creating gitignored users.json
├── make_secrets.py           # Generates Streamlit secrets TOML (with employee_id)
├── users.example.json        # Commit-safe demo user schema (no passwords/hashes)
├── .env.example              # Commit-safe .env template (placeholder only)
├── access_rules.json         # 33 section-ID access rules + SHA-256 content hashes
├── admin.py                  # Backend-guarded PDF management, safe re-index, startup init, logs
├── app.py                    # Streamlit chat UI, login, follow-up rewriter, admin console, limits
├── requirements.txt          # Python dependencies (incl. python-dotenv & streamlit)
├── DEMO.md                   # 5-minute live demo walkthrough
├── eval/                     # questions, extra_questions, open_ended_questions + *_results.csv
└── tests/                    # 7 offline test modules (97 tests total)
```

Gitignored local/runtime files: `chroma_db/`, `hr_data.db`, `users.json`, `logs/`, `.env`, `.streamlit/secrets.toml`, `__pycache__/`.

## Limitations

- **Small fictional dataset & salaries**: only 6 single-page synthetic PDFs (33 sections) and 30 fictional employees/salaries for Nimbus Tech Pvt. Ltd.; results do not generalize to large, noisy enterprise data.
- **Demo login only**: local `users.json` or `st.secrets` with PBKDF2 hashes. No SSO, MFA, account lockout, password reset, database-backed auth, or signed tokens.
- **Section-numbered PDFs only**: `ingest.py` splits strictly on lines matching `^(\d+)\. (.+)$`; unnumbered prose, scanned PDFs, multi-column layouts, or complex tables are not reliably parsed.
- **Policy text & authorized data are sent to Gemini**: retrieved policy sections, questions, user profile metadata, and already-authorized employee query outputs are sent to Google's Gemini API. There is no local/on-premise LLM mode.
- **Hosted files may not persist**: Streamlit Community Cloud uses an ephemeral filesystem, so `chroma_db/` and `hr_data.db` are rebuilt on fresh startup, and `logs/` or in-app edits do not survive restarts/redeploys.
- **The per-session question limit can be reset**: `question_count` lives in `st.session_state`; **Clear chat** keeps the count, but refreshing the page or starting a new browser session resets it.
- **Probabilistic routing & follow-up rewriting**: despite structured schemas (`RouteDecision`, `RewriteDecision`), `ThinkingLevel.LOW`, and anti-narrowing instructions, LLM routing/rewriting may occasionally misroute edge-case phrasing or carry over extra context from history (permissions themselves remain strictly enforced in Python).
