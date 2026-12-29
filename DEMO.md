# 5-Minute Demo Script — HR Policy Assistant

Run this demo **locally** because hosted demo mode (`HOSTED_DEMO = true`) disables policy uploads, replacements, deletions, and re-indexing.

## Before You Start

1. From `hr-rag/`, ensure `users.json` exists (`.\.venv\Scripts\python.exe -m setup_users`) and `chroma_db/` is indexed (`.\.venv\Scripts\python.exe -m ingest`).
2. Prepare a tiny sample PDF (`demo_policy.pdf`) containing at least one numbered section, e.g.:
   ```text
   Demo Policy
   1. Scope
   This is a temporary demo section used to show pending-review access approval.
   ```
3. Start the app locally (without `HOSTED_DEMO=true`):
   ```powershell
   cd "hr-rag"
   $env:GEMINI_API_KEY="your-gemini-api-key"
   .\.venv\Scripts\streamlit.exe run app.py
   ```
4. Know your local demo passwords (never show or commit them) for `hr_admin` and `intern`.

---

## 0:00–0:45 — Cited Answer (`hr_admin`)

1. Sign in as `hr_admin` (`type=full_time, grade=G7, status=confirmed, role=hr_admin`).
2. Ask: **`How many earned leave days do confirmed employees get?`**
   - **Highlight**: Concise grounded answer (*18 days per year, credited at 1.5 days/month*).
   - **Action**: Expand **`Leave Policy, section 3, page 1`** under the answer to show the exact retrieved policy text verified from metadata.

## 0:45–1:30 — Follow-Up Rewriting (`hr_admin`)

1. In the same chat, ask: **`Can I carry it forward?`**
   - **Highlight**: The subtle **`Searched for: ...`** caption shows the pronoun `"it"` resolved into a standalone earned-leave question before retrieval, answering *up to 30 days* from **`Leave Policy, section 3, page 1`**.
   - **Mention**: Questions that already make sense alone bypass rewriting via `RewriteDecision(needs_rewrite=False)` so general terms are not narrowed—though because rewriting uses an LLM, it can occasionally add extra context.

## 1:30–2:15 — Refused Question & Feedback (`hr_admin`)

1. Ask: **`What is the health insurance coverage amount?`**
   - **Highlight**: Returns *"This information was not found in the HR policies. Please contact HR."* with **no citation** and **no expander**.
   - **Mention**: Automatically logged to gitignored `logs/unanswered.jsonl` (API errors like `429`/`503` are never logged as unanswered or shown as "not found").
2. Click **👍** or **👎** on the first answer to record feedback in `logs/feedback.jsonl`.

## 2:15–3:15 — Access Control: G5 → G6 as `hr_admin`, then `intern`

1. Still as `hr_admin`, ask: **`How long must a G5 employee wait before promotion to G6?`**
   - **Highlight**: Answered (*30 months* and leadership panel approval) with citation **`Promotion Policy, section 3, page 1`**.
2. Click **Logout / Switch user** in the sidebar.
   - **Highlight**: Chat history clears automatically and the view resets to `Chat`.
3. Sign in as `intern` (`type=intern, grade=N/A, status=active, role=employee`).
   - **Highlight**: Notice **no Admin view** appears in the sidebar.
4. Ask the exact same question: **`How long must a G5 employee wait before promotion to G6?`**
   - **Highlight**: `promotion_policy#3` is restricted to grades `G5–G7`, so ChromaDB filters it out using `ids=allowed_ids` **before** anything reaches Gemini. It cannot be retrieved or cited.

## 3:15–4:30 — Admin Upload, Re-index & Approval Flow (Local Only)

> **Note:** Hosted demo mode disables upload, replace, delete, and re-index in both the UI and backend (`admin.require_not_hosted_demo()`), so run this section locally.

1. Click **Logout / Switch user** and sign back in as `hr_admin`.
2. Select **Admin** in the sidebar.
   - **Say**: "Every backend function in `admin.py` checks `require_admin(user)` and raises `PermissionError` for non-admins—it's not just hidden in the UI."
3. Open **Feedback & Unanswered**: show the 👍/👎 rating and the unanswered health-insurance question captured earlier.
4. Open **Policies & Re-index**:
   - Upload `demo_policy.pdf` and click **Save PDF** (mention strict filename regex, `realpath` check, ≤ 10 MB, `%PDF-` header, and `pdfplumber` readability).
   - Click **Re-index policies**.
   - **Say**: "All embeddings are computed upfront and staged in a temporary ChromaDB collection first—if anything fails, the old index stays intact."
   - **Highlight**: Warning banner reports **`demo_policy#1`** is **hidden pending review** (`pending_review: true`, tracked by SHA-256 `content_hash`).
5. Open **Access Rules**:
   - Select **`demo_policy#1`**, choose who can view it (e.g., **Everyone** or **Custom**), and click **Save access rule**.
   - **Highlight**: It is no longer pending review and is now visible only to the selected group.

## 4:30–5:00 — Wrap-Up

- **Evaluation**:
  - Retrieval Top-1: **13/16** (word matching) → **16/16** (`gemini-embedding-2`).
  - Answers: **19/20** first run → **20/20** in latest `eval/results.csv` (tuned on Q16, so not independent); **4/4** in `eval/extra_results.csv`; **61/61** offline unit tests passing.
- **Limitations**: small fictional 5-PDF dataset, demo login only, section-numbered PDFs only, policy text sent to Gemini API, ephemeral hosted filesystem, resettable per-session question limit, and probabilistic follow-up rewriting.

## Cleanup After the Demo

In **Admin → Policies & Re-index**, delete `demo_policy.pdf` and click **Re-index policies** so the repository returns to the original 5 policies (28 sections).
