"""Shows Gemini's raw reply for one question under three settings. Changes nothing.
Put this file in the hr-rag folder, then run:  python debug_q16.py
"""
from google import genai
from google.genai import types

import answer
from search import search

QUESTION = "Can I do freelance work on weekends?"

# A general rule about wording. It deliberately does not mention the test question.
EXTRA_RULE = (
    "\n- Employees use everyday words that may not appear in the policy. Before setting "
    "found=false, check whether the activity or situation asked about is a kind of "
    "something a section regulates. If it is, set found=true and state that rule."
)

client = genai.Client()
hits = search(QUESTION, k=answer.TOP_K)
print("Sections sent:", [h["id"] for h in hits])
prompt = f"Policy sections:\n\n{answer.format_context(hits)}\n\nQuestion: {QUESTION}"

tests = [
    ("1. current settings", answer.SYSTEM_INSTRUCTION, types.ThinkingLevel.LOW),
    ("2. more thinking", answer.SYSTEM_INSTRUCTION, types.ThinkingLevel.MEDIUM),
    ("3. extra wording rule", answer.SYSTEM_INSTRUCTION + EXTRA_RULE, types.ThinkingLevel.LOW),
]

for name, instruction, level in tests:
    try:
        response = answer.call_with_retry(
            client.models.generate_content,
            model=answer.MODEL,
            contents=prompt,
            config=types.GenerateContentConfig(
                system_instruction=instruction,
                response_mime_type="application/json",
                response_schema=answer.PolicyAnswer,
                thinking_config=types.ThinkingConfig(thinking_level=level),
            ),
        )
        print(f"\n{name}:\n{response.text}")
    except answer.ServiceUnavailableError as err:
        print(f"\n{name}: {err}")
