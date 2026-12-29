"""Offline unit tests for app.py helpers (no GEMINI_API_KEY or Streamlit server required)."""
import json
import os
import sys
import types
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import answer  # noqa: E402
import app  # noqa: E402


def fake_rewrite_client(needs_rewrite, question):
    client = MagicMock()
    client.models.generate_content.return_value = types.SimpleNamespace(
        text=json.dumps({"needs_rewrite": needs_rewrite, "question": question})
    )
    return client


SAMPLE_SOURCES = [
    {
        "id": "leave_policy#6",
        "title": "Leave Policy",
        "section": 6,
        "page": 1,
        "citation": "Leave Policy, section 6, page 1",
        "text": "Interns. Interns get 1 day of paid leave per completed month and no other paid leave.",
    }
]


class TestAppHelpers(unittest.TestCase):
    def test_requirements_includes_streamlit(self):
        req_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "requirements.txt")
        with open(req_path, encoding="utf-8") as f:
            packages = [line.strip().lower() for line in f if line.strip()]
        self.assertIn("streamlit", packages)

    def test_first_turn_skips_rewrite_api_call(self):
        client = MagicMock()
        question = "How many casual leaves do full-time employees get?"

        rewritten = app.rewrite_question(question, [], client=client)

        self.assertEqual(rewritten, question)
        client.models.generate_content.assert_not_called()

    def test_followup_rewrites_using_history_and_excludes_errors(self):
        client = fake_rewrite_client(True, "How much paid leave do interns get?")
        history = [
            {"role": "user", "content": "How much casual leave do full-time employees get?"},
            {"role": "assistant", "content": "12 days per year."},
            {"role": "error", "content": "Gemini API is temporarily unavailable (503)."},
        ]

        rewritten = app.rewrite_question("What about interns?", history, client=client)

        self.assertEqual(rewritten, "How much paid leave do interns get?")
        sent_prompt = client.models.generate_content.call_args.kwargs["contents"]
        self.assertIn("How much casual leave do full-time employees get?", sent_prompt)
        self.assertNotIn("503", sent_prompt)

    def test_pronoun_followup_rewrites_standalone(self):
        client = fake_rewrite_client(True, "Can I carry forward earned leave?")
        history = [
            {"role": "user", "content": "How many earned leave days do confirmed employees get?"},
            {"role": "assistant", "content": "18 days per year."},
        ]

        rewritten = app.rewrite_question("Can I carry it forward?", history, client=client)

        self.assertEqual(rewritten, "Can I carry forward earned leave?")

    def test_standalone_question_kept_verbatim_when_needs_rewrite_false(self):
        # Even if the model's text field tries to narrow the question using history,
        # needs_rewrite=False guarantees the original question is returned unchanged.
        client = fake_rewrite_client(
            False, "Can full-time employees take casual leave during probation?"
        )
        history = [
            {"role": "user", "content": "How many casual leaves do full-time employees get?"},
            {"role": "assistant", "content": "12 days per year."},
        ]

        rewritten = app.rewrite_question(
            "Can I take leave during probation?", history, client=client
        )

        self.assertEqual(rewritten, "Can I take leave during probation?")

    def test_blank_rewritten_question_falls_back_to_original(self):
        client = fake_rewrite_client(True, "   ")
        history = [{"role": "user", "content": "How many casual leaves?"}]

        rewritten = app.rewrite_question("What about interns?", history, client=client)

        self.assertEqual(rewritten, "What about interns?")

    def test_rewrite_config_uses_structured_schema_low_thinking_and_anti_narrowing(self):
        from google.genai import types as genai_types

        client = fake_rewrite_client(False, "Can I take leave during probation?")
        app.rewrite_question(
            "Can I take leave during probation?",
            [{"role": "user", "content": "How many casual leaves?"}],
            client=client,
        )

        config = client.models.generate_content.call_args.kwargs["config"]
        self.assertEqual(config.response_mime_type, "application/json")
        self.assertIs(config.response_schema, app.RewriteDecision)
        self.assertEqual(config.thinking_config.thinking_level, genai_types.ThinkingLevel.LOW)
        prompt_lower = app.REWRITE_INSTRUCTION.lower()
        self.assertIn("never narrow", prompt_lower)
        self.assertNotIn("probation", prompt_lower)
        self.assertNotIn("casual leave", prompt_lower)

    @patch.dict(os.environ, {"GEMINI_API_KEY": "test-dummy-value"})
    @patch("app.answer_question")
    def test_ask_assistant_rewrites_and_returns_sources(self, mock_answer):
        client = fake_rewrite_client(True, "How much paid leave do interns get?")
        mock_answer.return_value = {
            "answer": "Interns get 1 paid day per completed month.",
            "citations": ["Leave Policy, section 6, page 1"],
            "sources": SAMPLE_SOURCES,
            "found": True,
        }
        history = [
            {"role": "user", "content": "How much leave do full-time employees get?"},
            {"role": "assistant", "content": "12 days of casual leave."},
        ]

        reply = app.ask_assistant("What about interns?", history, client=client)

        mock_answer.assert_called_once_with("How much paid leave do interns get?", client=client)
        self.assertEqual(reply["role"], "assistant")
        self.assertEqual(reply["standalone_question"], "How much paid leave do interns get?")
        self.assertEqual(reply["sources"], SAMPLE_SOURCES)
        self.assertEqual(reply["citations"], ["Leave Policy, section 6, page 1"])

    @patch.dict(os.environ, {"GEMINI_API_KEY": "test-dummy-value"})
    @patch("app.answer_question")
    def test_ask_assistant_omits_standalone_question_when_unchanged(self, mock_answer):
        client = fake_rewrite_client(False, "Can I take leave during probation?")
        mock_answer.return_value = {
            "answer": "Employees on probation may take casual and sick leave, not earned leave.",
            "citations": ["Leave Policy, section 4, page 1"],
            "sources": SAMPLE_SOURCES,
            "found": True,
        }
        history = [
            {"role": "user", "content": "How many casual leaves do full-time employees get?"},
            {"role": "assistant", "content": "12 days of casual leave."},
        ]

        reply = app.ask_assistant("Can I take leave during probation?", history, client=client)

        mock_answer.assert_called_once_with("Can I take leave during probation?", client=client)
        self.assertNotIn("standalone_question", reply)

    def test_missing_api_key_returns_friendly_error_not_not_found(self):
        with patch.dict(os.environ, {}, clear=True):
            reply = app.ask_assistant("How many casual leaves?", [], client=MagicMock())

        self.assertEqual(reply["role"], "error")
        self.assertIn("GEMINI_API_KEY", reply["content"])
        self.assertNotIn("not found", reply["content"].lower())

    @patch.dict(os.environ, {"GEMINI_API_KEY": "test-dummy-value"})
    @patch("app.rewrite_question")
    def test_rewrite_api_error_returns_error_not_not_found(self, mock_rewrite):
        mock_rewrite.side_effect = answer.ServiceUnavailableError(
            "Gemini API is temporarily unavailable (503). Please try again shortly."
        )

        reply = app.ask_assistant("What about interns?", [{"role": "user", "content": "Hi"}], client=MagicMock())

        self.assertEqual(reply["role"], "error")
        self.assertIn("503", reply["content"])
        self.assertNotIn("not found", reply["content"].lower())

    @patch.dict(os.environ, {"GEMINI_API_KEY": "test-dummy-value"})
    @patch("app.answer_question")
    def test_answer_api_error_returns_error_not_not_found(self, mock_answer):
        mock_answer.side_effect = answer.ServiceUnavailableError(
            "Gemini API rate limit reached (429). Please wait a moment and try again."
        )

        reply = app.ask_assistant("How many casual leaves?", [], client=MagicMock())

        self.assertEqual(reply["role"], "error")
        self.assertIn("429", reply["content"])
        self.assertNotIn("not found", reply["content"].lower())


if __name__ == "__main__":
    unittest.main()
