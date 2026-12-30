# 5-Minute Demo Script — HR Policy Assistant

Run this demo **locally** because hosted demo mode (`HOSTED_DEMO = true`) disables policy uploads, replacements, deletions, and re-indexing. All company data, policies, employees, and salaries are fictional.

## Before You Start

1. From `hr-rag/`:
   - `.env` contains `GEMINI_API_KEY` (copied from `.env.example`), or set `$env:GEMINI_API_KEY`.
   - `chroma_db/` is indexed (`.\.venv\Scripts\python.exe -m ingest`, 33 sections across 6 PDFs).
   - `hr_data.db` is seeded (`.\.venv\Scripts\python.exe -m seed_employees`, 30 fictional employees — also created automatically on startup).
   - `users.json` exists (`.\.venv\Scripts\python.exe -m setup_users`).
2. Prepare a tiny sample PDF (`demo_policy.pdf`) with a numbered section, e.g.:
   ```text
   Demo Policy
   1. Scope
   This is a temporary demo section used to show pending-review access approval.
   ```
3. Launch the app locally (without `HOSTED_DEMO=true`):
   ```powershell
   cd "hr-rag"
   .\.venv\Scripts\streamlit.exe run app.py
   ```
4. Know your local demo passwords (never show or commit them) for `g4_emp`, `hr_admin`, and `intern`.

---

## 0:00–0:45 — Cited Simple Answer & Broad Grade Overview (`g4_emp`)

1. Sign in as `g4_emp` (`EMP006`, `type=full_time, grade=G4, status=confirmed, role=employee`).
2. Simple question: **`Can a new joiner on probation work from home?`**
   - **Highlight**: Short, direct answer (*only with written approval from the department head*) using `TOP_K = 5`, with **no internal section IDs** (`wfh_policy#1`) in the prose. Expand **`Wfh Policy, section 1, page 1`** to verify the exact source text.
3. Broad question: **`Explain the company's grade structure from G1 to G7.`**
   - **Highlight**: Automatically retrieves up to `12` allowed sections (`BROAD_TOP_K`) and returns a structured overview—while **`grade_policy#4` (G5–G7)** stays hidden because `g4_emp` is G4!

## 0:45–1:30 — Follow-Up Rewriting, Partial Answer & Refusal (`g4_emp`)

1. Ask: **`How many earned leave days do confirmed employees get?`** → then follow up: **`Can I carry it forward?`**
   - **Highlight**: **`Searched for:`** caption shows `"it"` resolved before search, citing **`Leave Policy, section 3, page 1`**.
2. Ask a partial/refused question: **`How many casual leaves do full-time employees get, and what is the resignation notice period?`**
   - **Highlight**: Answers 12 days casual leave (citing only `Leave Policy, section 2, page 1`), explicitly flags resignation notice period as not found, and suggests contacting HR.
3. Click **👍** or **👎** on a policy answer to log feedback to `logs/feedback.jsonl`.

## 1:30–2:30 — Deterministic Promotion Eligibility (`g4_emp` & `hr_admin`)

1. Still as `g4_emp` (`EMP006`, joined and in G4 since `2024-06-15`, rating `4.2`), ask: **`Am I eligible for promotion?`**
   - **Highlight**: Routed to `both` (Policy + SQLite). Python's `check_promotion_eligibility()` computes **30 completed months** (≥ 18 required) and `eligible=True`. Gemini explains it in plain English (no `eligible: true` or snake_case keys) and states **meeting eligibility does not guarantee promotion** (nomination and committee review are still required).
2. Click **Logout / Switch user** (chat clears automatically) and sign in as `hr_admin` (`EMP001`).
3. Ask: **`Is EMP005 eligible for promotion?`** (G5 with < 30 months in grade → ineligible until 30 months) or **`Is EMP013 eligible for promotion?`** (active PIP → ineligible).

## 2:30–3:30 — Access Control: Policies & Salaries (`hr_admin` → `intern`)

1. Still as `hr_admin`, ask:
   - **`How long must a G5 employee wait before promotion to G6?`** → answered from **`Promotion Policy, section 3, page 1`** (and `Grade Policy, section 4, page 1`).
   - **`What is the total monthly salary for G6 employees?`** → answered via fixed parameterised `salary_totals()` query (zero model-written SQL).
2. Click **Logout / Switch user** and sign in as `intern` (`EMP027`, ungraded, **no Admin view**).
3. Ask **`How long must a G5 employee wait before promotion to G6?`** → `promotion_policy#3` and `grade_policy#4` are filtered out in ChromaDB before Gemini.
4. Ask **`What is my salary and leave balance?`** → returns only Aarav Sethi's own fictional stipend and intern leave balance (zero casual/sick/earned leave).
5. Ask **`What is EMP002's salary?`** → blocked by `employee_db.lookup_employee()` with a polite permission message; zero data leaked or written to logs.

## 3:30–4:30 — Admin Upload, Re-index & Approval Flow (Local Only)

> **Note:** Hosted demo mode disables upload, replace, delete, and re-index in both UI and backend (`require_not_hosted_demo()`), so run this step locally.

1. Sign back in as `hr_admin` and open **Admin** in the sidebar.
   - **Say**: "Every backend function in `admin.py` checks `require_admin(user)` and raises `PermissionError` for non-admins."
2. Open **Feedback & Unanswered**: show the policy feedback recorded earlier (and note that salary/employee answers are redacted and never logged to `unanswered.jsonl`).
3. Open **Policies & Re-index**: upload `demo_policy.pdf` → **Save PDF** → **Re-index policies**.
   - **Highlight**: Upfront embeddings + temp staging collection keep the old index intact on failure. New section `demo_policy#1` is automatically flagged **hidden pending review** (SHA-256 `content_hash`).
4. Open **Access Rules**: select **`demo_policy#1`**, choose visibility, and click **Save access rule**.

## 4:30–5:00 — Wrap-Up

- **Evaluation**:
  - Retrieval Top-1: **13/16** (word matching) → **16/16** (`gemini-embedding-2`).
  - Answers: **19/20** first run → **20/20** `eval/results.csv` (tuned on Q16, so not independent); **4/4** `eval/extra_results.csv`; **6/6** `eval/open_ended_results.csv`; **97/97** offline tests passing.
- **Limitations**: small fictional dataset & salaries, demo login only, section-numbered PDFs only, policy text/authorized records sent to Gemini, ephemeral hosted filesystem, resettable per-session question limit, and probabilistic routing/rewriting.

## Cleanup After the Demo

In **Admin → Policies & Re-index**, delete `demo_policy.pdf` and click **Re-index policies** to return to the original 6 policies (33 sections).
