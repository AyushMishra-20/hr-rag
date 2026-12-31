"""Hybrid router sending questions to policies, employee SQLite data, or both.

Keeps answer.py (and all policy-only answers/evals) completely unchanged.
"""
import json
import re
from typing import Literal, Optional
from pydantic import BaseModel

from answer import (
    MODEL,
    answer_question,
    call_with_retry,
    strip_section_ids,
)
from employee_db import preview_salary_change, run_employee_query
from seed_employees import DEFAULT_DB_PATH

ROUTER_INSTRUCTION = (
    "Classify the user's question into one of four routes:\n"
    '- "policy": general HR policy rules only (leave allowances, WFH policy, attendance, '
    "promotion rules, grade definitions, code of conduct, or uncovered policies like "
    "health insurance/notice period).\n"
    '- "employee_data": personal or company employee records only (my salary, my leave '
    "balance, my rating, my manager, my joining date, another employee's record/salary, "
    "headcount, list of employees, total/average salaries).\n"
    '- "both": questions that need BOTH the employee record AND HR policy rules '
    '(for example: "Am I eligible for promotion?", "Can I work from home?", '
    '"How much earned leave can I carry forward and what is my current balance?").\n'
    '- "salary_change": requests to change, update, raise, increase, reduce, or set an '
    "employee's monthly salary (fill salary_change with only the values requested).\n"
    "When route is 'employee_data' or 'both', pick ONE fixed tool in employee_tool:\n"
    "- my_record: when asking about the logged-in user's own record/salary/leave/rating.\n"
    "- lookup_employee: when asking about a specific employee by employee_id (e.g. EMP002) or name.\n"
    "- promotion_eligibility: when asking whether an employee (or the logged-in user) is eligible for promotion.\n"
    "- count_employees: headcount questions with optional filters.\n"
    "- list_employees: listing employees with optional filters.\n"
    "- salary_totals: total, sum, average, min, or max salary questions.\n"
    "Rules:\n"
    "- Questions about what the company defines (how many grades or leave types exist, "
    "or what a grade means) are route='policy', even if they contain 'employee' or "
    "'how many'. Use count_employees or list_employees only when the question asks "
    "for the number or names of people.\n"
    "- For promotion eligibility questions, ALWAYS use route='both' and tool='promotion_eligibility'.\n"
    "- For route='salary_change', ONLY extract employee_id/name and one of new_salary, "
    "amount_change (positive for raise, negative for cut), or percent_change (positive "
    "for increase, negative for decrease). NEVER calculate the new salary yourself. "
    "Leave missing or ambiguous values as null.\n"
    '- Typed confirmations such as "yes", "confirm", "ok", or "go ahead" must NEVER '
    "execute a salary change; classify them as route='policy'.\n"
    "- NEVER write SQL.\n"
    "- Permissions are enforced by the backend; still pick lookup_employee / salary_totals / "
    "list_employees / count_employees accurately so the backend can allow or deny it."
)

DATA_ANSWER_INSTRUCTION = (
    "You are an HR assistant for Nimbus Tech Pvt. Ltd.\n"
    "Answer the user's question strictly using the provided authorized employee data "
    "(and policy answer if supplied).\n"
    "Rules:\n"
    "- Never invent numbers, names, salaries, ratings, or rules.\n"
    "- Never include internal section IDs (such as leave_policy#2) in the answer text.\n"
    "- Never mention internal field names, snake_case keys, or raw JSON (such as "
    '"eligible: true", "months_in_grade", "required_months", "as_of_date", "on_pip", '
    '"grade_since", or "guarantee_note") in the answer text. Write natural, plain English.\n'
    "- When promotion_eligibility data is provided, ONLY explain the pre-computed fields "
    "(eligible, months_in_grade, required_months, as_of_date, reasons, next_steps, guarantee_note). "
    "NEVER calculate dates or months yourself, override eligible, or assume missing facts.\n"
    "- For promotion eligibility answers, ALWAYS clearly state that meeting eligibility does NOT "
    "guarantee promotion because manager nomination and review committee assessment (plus "
    "leadership panel approval for G6 and above) are still required.\n"
    "- Format INR salaries clearly (e.g. INR 1,08,000 or INR 108,000 per month).\n"
    "- Use short bullet points or a clean markdown table when showing multiple employees "
    "or several fields; keep simple lookups concise."
)


class EmployeeToolCall(BaseModel):
    """Fixed tool selection returned by Gemini (never raw SQL)."""
    tool: Literal[
        "my_record",
        "lookup_employee",
        "promotion_eligibility",
        "count_employees",
        "list_employees",
        "salary_totals",
    ]
    employee_id: Optional[str] = None
    name: Optional[str] = None
    department: Optional[str] = None
    grade: Optional[str] = None
    emp_type: Optional[str] = None
    status: Optional[str] = None
    limit: Optional[int] = None


class SalaryChangeRequest(BaseModel):
    """Extracted salary-change request (never executes directly; Python computes amounts)."""
    employee_id: Optional[str] = None
    name: Optional[str] = None
    new_salary: Optional[float] = None
    amount_change: Optional[float] = None
    percent_change: Optional[float] = None


class RouteDecision(BaseModel):
    """Structured routing decision for a single user question."""
    route: Literal["policy", "employee_data", "both", "salary_change"]
    employee_tool: Optional[EmployeeToolCall] = None
    salary_change: Optional[SalaryChangeRequest] = None


def _call_router_model(question, client):
    from google.genai import types

    response = client.models.generate_content(
        model=MODEL,
        contents=f"Question: {question}",
        config=types.GenerateContentConfig(
            system_instruction=ROUTER_INSTRUCTION,
            response_mime_type="application/json",
            response_schema=RouteDecision,
            thinking_config=types.ThinkingConfig(
                thinking_level=types.ThinkingLevel.LOW
            ),
        ),
    )
    return RouteDecision.model_validate_json(response.text)


_FIELD_LABELS = {
    "months_in_grade": "months in grade",
    "required_months": "required months",
    "as_of_date": "as of date",
    "grade_since": "current grade start date",
    "performance_rating": "performance rating",
    "monthly_salary": "monthly salary",
    "joining_date": "joining date",
    "employee_id": "employee ID",
    "manager_id": "manager ID",
    "manager_name": "manager name",
    "casual_leave_taken": "casual leave taken",
    "casual_leave_balance": "casual leave balance",
    "sick_leave_taken": "sick leave taken",
    "sick_leave_balance": "sick leave balance",
    "earned_leave_taken": "earned leave taken",
    "earned_leave_balance": "earned leave balance",
    "intern_leave_taken": "intern leave taken",
    "intern_leave_balance": "intern leave balance",
    "total_monthly_salary": "total monthly salary",
    "average_monthly_salary": "average monthly salary",
    "min_monthly_salary": "minimum monthly salary",
    "max_monthly_salary": "maximum monthly salary",
    "guarantee_note": "note",
    "next_steps": "next steps",
    "leadership_panel_required": "leadership panel approval required",
    "on_pip": "on PIP",
}


def strip_internal_field_names(text):
    """Replace leaked internal JSON field names/flags with plain-English wording."""
    if not text:
        return ""
    cleaned = strip_section_ids(text)
    cleaned = re.sub(
        r"`?eligible`?\s*:\s*`?true`?", "eligible", cleaned, flags=re.IGNORECASE
    )
    cleaned = re.sub(
        r"`?eligible`?\s*:\s*`?false`?", "not eligible", cleaned, flags=re.IGNORECASE
    )
    cleaned = re.sub(
        r"`?on_pip`?\s*:\s*`?true`?",
        "on a performance improvement plan",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(
        r"`?on_pip`?\s*:\s*`?false`?",
        "not on a performance improvement plan",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(
        r"`?leadership_panel_required`?\s*:\s*`?true`?",
        "leadership panel approval is required",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(
        r"`?leadership_panel_required`?\s*:\s*`?false`?",
        "leadership panel approval is not required",
        cleaned,
        flags=re.IGNORECASE,
    )
    for field_name, label in _FIELD_LABELS.items():
        cleaned = re.sub(
            rf"`?\b{re.escape(field_name)}\b`?",
            label,
            cleaned,
            flags=re.IGNORECASE,
        )
    return cleaned.strip()


def _call_data_answer_model(prompt, client):
    from google.genai import types

    response = client.models.generate_content(
        model=MODEL,
        contents=prompt,
        config=types.GenerateContentConfig(
            system_instruction=DATA_ANSWER_INSTRUCTION,
            thinking_config=types.ThinkingConfig(
                thinking_level=types.ThinkingLevel.LOW
            ),
        ),
    )
    return strip_internal_field_names(response.text or "")


def route_question(question, client):
    """Classify a question as policy, employee_data, or both."""
    return call_with_retry(_call_router_model, question, client)


def format_salary_preview(preview):
    """Format a deterministic Python salary-change preview for explicit UI confirmation."""
    diff = preview["difference"]
    sign = "+" if diff >= 0 else "-"
    return (
        "Please review this salary change preview. **No change has been made yet.**\n"
        f"- **Name:** {preview['name']}\n"
        f"- **Employee ID:** {preview['employee_id']}\n"
        f"- **Department:** {preview['department']}\n"
        f"- **Current salary:** INR {preview['current_salary']:,} / month\n"
        f"- **New salary:** INR {preview['new_salary']:,} / month\n"
        f"- **Difference:** {sign}INR {abs(diff):,} / month\n\n"
        "Click **Confirm** or **Cancel** below. Typing \"yes\" will not apply this change."
    )


def route_and_answer(question, user, client=None, db_path=DEFAULT_DB_PATH, hosted_demo=None):
    """Route question to policies, authorized SQLite employee data, both, or salary preview."""
    if client is None:
        from google import genai
        client = genai.Client()

    decision = route_question(question, client)

    if decision.route == "salary_change":
        req = decision.salary_change or SalaryChangeRequest()
        try:
            preview = preview_salary_change(
                user,
                employee_id=req.employee_id,
                name=req.name,
                new_salary=req.new_salary,
                amount_change=req.amount_change,
                percent_change=req.percent_change,
                hosted_demo=hosted_demo,
                db_path=db_path,
            )
        except PermissionError as err:
            return {
                "answer": str(err),
                "citations": [],
                "sources": [],
                "found": True,
                "route": "salary_change",
                "contains_employee_data": True,
                "pending_salary_change": None,
            }

        if preview["status"] == "preview":
            return {
                "answer": format_salary_preview(preview),
                "citations": [],
                "sources": [],
                "found": True,
                "route": "salary_change",
                "contains_employee_data": True,
                "pending_salary_change": preview,
            }

        msg = preview["message"]
        if preview.get("candidates"):
            lines = [
                f"- {c['name']} ({c['employee_id']}, {c['department']}, {c['grade']})"
                for c in preview["candidates"]
            ]
            msg = msg + "\n" + "\n".join(lines)
        return {
            "answer": msg,
            "citations": [],
            "sources": [],
            "found": True,
            "route": "salary_change",
            "contains_employee_data": True,
            "pending_salary_change": None,
        }

    if decision.route == "policy":
        result = answer_question(question, client=client, user=user)
        return {**result, "route": "policy", "contains_employee_data": False}

    tool_call = decision.employee_tool or EmployeeToolCall(tool="my_record")
    policy_result = None
    if decision.route == "both":
        policy_result = answer_question(question, client=client, user=user)

    try:
        query_result = run_employee_query(user, tool_call, db_path=db_path)
    except PermissionError as err:
        if policy_result is not None:
            combined = f"{policy_result['answer']}\n\n*Note: {err}*"
            return {
                "answer": combined,
                "citations": policy_result["citations"],
                "sources": policy_result.get("sources", []),
                "found": policy_result["found"],
                "route": "both",
                "contains_employee_data": True,
            }
        return {
            "answer": str(err),
            "citations": [],
            "sources": [],
            "found": True,
            "route": "employee_data",
            "contains_employee_data": True,
        }

    data = query_result["data"]
    if data == [] or data is None:
        empty_msg = "No matching employee records were found."
        if policy_result is not None:
            return {
                "answer": f"{policy_result['answer']}\n\n*Employee lookup: {empty_msg}*",
                "citations": policy_result["citations"],
                "sources": policy_result.get("sources", []),
                "found": policy_result["found"],
                "route": "both",
                "contains_employee_data": True,
            }
        return {
            "answer": empty_msg,
            "citations": [],
            "sources": [],
            "found": True,
            "route": "employee_data",
            "contains_employee_data": True,
        }

    data_json = json.dumps(data, indent=2)
    prompt_parts = [f"Authorized employee data ({query_result['tool']}):\n{data_json}"]
    if policy_result is not None:
        prompt_parts.append(f"Policy answer:\n{policy_result['answer']}")
    prompt_parts.append(f"Question: {question}")
    answer_text = call_with_retry(_call_data_answer_model, "\n\n".join(prompt_parts), client)

    return {
        "answer": answer_text,
        "citations": policy_result["citations"] if policy_result else [],
        "sources": policy_result.get("sources", []) if policy_result else [],
        "found": True,
        "route": decision.route,
        "contains_employee_data": True,
    }
