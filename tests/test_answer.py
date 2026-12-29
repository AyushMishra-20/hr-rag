"""Offline unit tests for answer.py (no GEMINI_API_KEY required)."""
import csv
import io
import json
import os
import sys
import tempfile
import types
import unittest
from unittest.mock import MagicMock, call, patch

from google.genai import errors

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import answer  # noqa: E402


def make_api_error(code, status="ERROR", message="Simulated API error"):
    return errors.APIError(code, {"error": {"code": code, "status": status, "message": message}})


SAMPLE_HITS = [
    {
        "id": "leave_policy#2",
        "text": "Casual and Sick Leave. Full-time employees get 12 days of casual leave.",
        "distance": 0.12,
        "doc": "leave_policy",
        "title": "Leave Policy",
        "section": 2,
        "heading": "Casual and Sick Leave",
        "page": 1,
    },
    {
        "id": "leave_policy#3",
        "text": "Earned Leave. Up to 30 days can be carried forward.",
        "distance": 0.25,
        "doc": "leave_policy",
        "title": "Leave Policy",
        "section": 3,
        "heading": "Earned Leave",
        "page": 1,
    },
]


def fake_client(payload):
    client = MagicMock()
    client.models.generate_content.return_value = types.SimpleNamespace(
        text=json.dumps(payload)
    )
    return client


class TestAnswer(unittest.TestCase):
    @patch.dict(os.environ, {"GEMINI_API_KEY": "test-dummy-value"})
    @patch("answer.search", return_value=SAMPLE_HITS)
    def test_answerable_question_returns_verified_citation(self, mock_search):
        client = fake_client({
            "found": True,
            "answer": "Full-time employees get 12 days of casual leave per year.",
            "cited_ids": ["leave_policy#2"],
        })

        result = answer.answer_question("How many casual leaves?", client=client)

        mock_search.assert_called_once_with("How many casual leaves?", k=answer.TOP_K)
        client.models.generate_content.assert_called_once()
        self.assertTrue(result["found"])
        self.assertEqual(
            result["answer"],
            "Full-time employees get 12 days of casual leave per year.",
        )
        self.assertEqual(result["citations"], ["Leave Policy, section 2, page 1"])
        self.assertEqual(len(result["sources"]), 1)
        self.assertEqual(result["sources"][0]["id"], "leave_policy#2")
        self.assertEqual(result["sources"][0]["citation"], "Leave Policy, section 2, page 1")
        self.assertEqual(result["sources"][0]["text"], SAMPLE_HITS[0]["text"])

    @patch.dict(os.environ, {"GEMINI_API_KEY": "test-dummy-value"})
    @patch("answer.search", return_value=SAMPLE_HITS)
    def test_unanswerable_question_has_no_citations(self, _mock_search):
        # Even if the model mistakenly returns a cited_id when found=False, strip it.
        client = fake_client({
            "found": False,
            "answer": "Maybe check elsewhere.",
            "cited_ids": ["leave_policy#2"],
        })

        result = answer.answer_question("What is the health insurance amount?", client=client)

        self.assertFalse(result["found"])
        self.assertEqual(result["answer"], answer.NOT_FOUND_MESSAGE)
        self.assertIn("HR", result["answer"])
        self.assertEqual(result["citations"], [])
        self.assertEqual(result["sources"], [])

    @patch.dict(os.environ, {"GEMINI_API_KEY": "test-dummy-value"})
    @patch("answer.search", return_value=SAMPLE_HITS)
    def test_hallucinated_citation_id_falls_back_to_not_found(self, _mock_search):
        client = fake_client({
            "found": True,
            "answer": "Invented policy answer.",
            "cited_ids": ["fake_policy#99"],
        })

        result = answer.answer_question("Something unknown?", client=client)

        self.assertFalse(result["found"])
        self.assertEqual(result["answer"], answer.NOT_FOUND_MESSAGE)
        self.assertEqual(result["citations"], [])
        self.assertEqual(result["sources"], [])

    @patch.dict(os.environ, {"GEMINI_API_KEY": "test-dummy-value"})
    @patch("answer.search", return_value=SAMPLE_HITS)
    def test_empty_cited_ids_falls_back_to_not_found(self, _mock_search):
        client = fake_client({
            "found": True,
            "answer": "Unsupported claim.",
            "cited_ids": [],
        })

        result = answer.answer_question("Something unsupported?", client=client)

        self.assertFalse(result["found"])
        self.assertEqual(result["answer"], answer.NOT_FOUND_MESSAGE)
        self.assertEqual(result["citations"], [])

    def test_build_citations_deduplicates_and_preserves_order(self):
        citations = answer.build_citations(
            ["leave_policy#3", "leave_policy#2", "leave_policy#3", "missing#1"],
            SAMPLE_HITS,
        )
        self.assertEqual(
            citations,
            [
                "Leave Policy, section 3, page 1",
                "Leave Policy, section 2, page 1",
            ],
        )

    @patch.dict(os.environ, {"GEMINI_API_KEY": "test-dummy-value"})
    @patch("answer.search", return_value=[])
    def test_empty_retrieval_skips_gemini_call(self, _mock_search):
        client = MagicMock()

        result = answer.answer_question("Any question?", client=client)

        client.models.generate_content.assert_not_called()
        self.assertFalse(result["found"])
        self.assertEqual(result["answer"], answer.NOT_FOUND_MESSAGE)
        self.assertEqual(result["citations"], [])

    def test_missing_api_key_exits_cleanly(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(SystemExit) as ctx:
                answer.answer_question("How many casual leaves?")
        self.assertIn("GEMINI_API_KEY", str(ctx.exception))

    @patch.dict(os.environ, {"GEMINI_API_KEY": "test-dummy-value"})
    @patch("answer.time.sleep")
    @patch("answer.answer_question")
    @patch("google.genai.Client")
    def test_evaluate_writes_csv_and_pauses_between_calls(
        self, mock_client_cls, mock_answer, mock_sleep
    ):
        mock_client_cls.return_value = MagicMock()

        def side_effect(question, client=None):
            if "health insurance" in question:
                return {
                    "answer": answer.NOT_FOUND_MESSAGE,
                    "citations": [],
                    "found": False,
                }
            return {
                "answer": "Sample grounded answer.",
                "citations": ["Leave Policy, section 2, page 1"],
                "found": True,
            }

        mock_answer.side_effect = side_effect
        questions_path = os.path.join(
            os.path.dirname(os.path.dirname(__file__)), "eval", "questions.json"
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            out_csv = os.path.join(tmpdir, "eval", "results.csv")
            answer.evaluate(
                delay_seconds=6,
                output_path=out_csv,
                questions_path=questions_path,
            )

            with open(out_csv, encoding="utf-8", newline="") as f:
                rows = list(csv.DictReader(f))

        self.assertEqual(len(rows), 20)
        self.assertEqual(
            list(rows[0].keys()),
            [
                "id",
                "question",
                "answerable",
                "status",
                "expected_answer",
                "actual_answer",
                "citations",
            ],
        )
        self.assertEqual(mock_sleep.call_count, 19)
        mock_sleep.assert_called_with(6)
        self.assertEqual(rows[0]["status"], "ANSWERED")
        self.assertEqual(rows[0]["citations"], "Leave Policy, section 2, page 1")
        self.assertEqual(rows[-1]["status"], "NOT_FOUND")
        self.assertEqual(rows[-1]["citations"], "")
        self.assertEqual(rows[-1]["actual_answer"], answer.NOT_FOUND_MESSAGE)

    @patch.dict(os.environ, {"GEMINI_API_KEY": "test-dummy-value"})
    @patch("answer.time.sleep")
    @patch("answer.search", return_value=SAMPLE_HITS)
    def test_retries_503_then_succeeds(self, _mock_search, mock_sleep):
        client = MagicMock()
        ok_response = types.SimpleNamespace(
            text=json.dumps({
                "found": True,
                "answer": "12 days.",
                "cited_ids": ["leave_policy#2"],
            })
        )
        client.models.generate_content.side_effect = [
            make_api_error(503, "UNAVAILABLE"),
            make_api_error(503, "UNAVAILABLE"),
            ok_response,
        ]

        result = answer.answer_question("How many casual leaves?", client=client)

        self.assertTrue(result["found"])
        self.assertEqual(result["answer"], "12 days.")
        self.assertEqual(client.models.generate_content.call_count, 3)
        self.assertEqual(mock_sleep.call_args_list, [call(2), call(4)])

    @patch.dict(os.environ, {"GEMINI_API_KEY": "test-dummy-value"})
    @patch("answer.time.sleep")
    @patch("answer.search", return_value=SAMPLE_HITS)
    def test_retries_429_then_succeeds(self, _mock_search, mock_sleep):
        client = MagicMock()
        ok_response = types.SimpleNamespace(
            text=json.dumps({
                "found": True,
                "answer": "12 days.",
                "cited_ids": ["leave_policy#2"],
            })
        )
        client.models.generate_content.side_effect = [
            make_api_error(429, "RESOURCE_EXHAUSTED"),
            ok_response,
        ]

        result = answer.answer_question("How many casual leaves?", client=client)

        self.assertTrue(result["found"])
        self.assertEqual(client.models.generate_content.call_count, 2)
        self.assertEqual(mock_sleep.call_args_list, [call(2)])

    @patch.dict(os.environ, {"GEMINI_API_KEY": "test-dummy-value"})
    @patch("answer.time.sleep")
    @patch("answer.search", return_value=SAMPLE_HITS)
    def test_exhausted_503_raises_service_error_not_not_found(self, _mock_search, mock_sleep):
        client = MagicMock()
        client.models.generate_content.side_effect = make_api_error(503, "UNAVAILABLE")

        with self.assertRaises(answer.ServiceUnavailableError) as ctx:
            answer.answer_question("How many casual leaves?", client=client)

        self.assertEqual(client.models.generate_content.call_count, 4)
        self.assertEqual(mock_sleep.call_args_list, [call(2), call(4), call(8)])
        self.assertIn("503", str(ctx.exception))
        self.assertNotIn("not found", str(ctx.exception).lower())

    @patch.dict(os.environ, {"GEMINI_API_KEY": "test-dummy-value"})
    @patch("answer.time.sleep")
    @patch("answer.search", return_value=SAMPLE_HITS)
    def test_non_retryable_error_fails_immediately(self, _mock_search, mock_sleep):
        client = MagicMock()
        client.models.generate_content.side_effect = make_api_error(400, "INVALID_ARGUMENT")

        with self.assertRaises(answer.ServiceUnavailableError) as ctx:
            answer.answer_question("How many casual leaves?", client=client)

        self.assertEqual(client.models.generate_content.call_count, 1)
        mock_sleep.assert_not_called()
        self.assertIn("400", str(ctx.exception))

    @patch.dict(os.environ, {"GEMINI_API_KEY": "test-dummy-value"})
    @patch("answer.time.sleep")
    @patch("answer.search")
    def test_retries_embedding_search_on_503(self, mock_search, mock_sleep):
        mock_search.side_effect = [make_api_error(503, "UNAVAILABLE"), SAMPLE_HITS]
        client = fake_client({
            "found": True,
            "answer": "12 days.",
            "cited_ids": ["leave_policy#2"],
        })

        result = answer.answer_question("How many casual leaves?", client=client)

        self.assertTrue(result["found"])
        self.assertEqual(mock_search.call_count, 2)
        self.assertEqual(mock_sleep.call_args_list, [call(2)])

    @patch("answer.answer_question")
    def test_cli_shows_friendly_message_on_api_error(self, mock_answer):
        mock_answer.side_effect = answer.ServiceUnavailableError(
            "Gemini API is temporarily unavailable (503). Please try again shortly."
        )
        stderr_buf = io.StringIO()
        stdout_buf = io.StringIO()

        with patch.object(sys, "argv", ["answer.py", "Can I work from home?"]):
            with patch.object(sys, "stderr", stderr_buf), patch.object(sys, "stdout", stdout_buf):
                with self.assertRaises(SystemExit) as ctx:
                    answer.main()

        self.assertEqual(ctx.exception.code, 1)
        self.assertIn("503", stderr_buf.getvalue())
        self.assertNotIn("Traceback", stderr_buf.getvalue())
        self.assertNotIn("not found", stdout_buf.getvalue().lower())

    @patch.dict(os.environ, {"GEMINI_API_KEY": "test-dummy-value"})
    @patch("answer.time.sleep")
    @patch("answer.answer_question")
    @patch("google.genai.Client")
    def test_evaluate_marks_error_continues_and_flushes_each_row(
        self, mock_client_cls, mock_answer, mock_sleep
    ):
        mock_client_cls.return_value = MagicMock()
        mock_answer.side_effect = [
            {"answer": "12 days.", "citations": ["Leave Policy, section 2, page 1"], "found": True},
            answer.ServiceUnavailableError(
                "Gemini API is temporarily unavailable (503). Please try again shortly."
            ),
            {"answer": answer.NOT_FOUND_MESSAGE, "citations": [], "found": False},
        ]

        sample_questions = [
            {"id": 1, "question": "Q1", "answerable": True, "expected_answer": "12 days."},
            {"id": 2, "question": "Q2", "answerable": True, "expected_answer": "A2."},
            {"id": 3, "question": "Q3", "answerable": False, "expected_answer": "Not covered."},
        ]

        with tempfile.TemporaryDirectory() as tmpdir:
            q_path = os.path.join(tmpdir, "questions.json")
            out_csv = os.path.join(tmpdir, "results.csv")
            with open(q_path, "w", encoding="utf-8") as f:
                json.dump(sample_questions, f)

            flush_count = 0
            real_open = open

            class FlushCountingFile:
                def __init__(self, wrapped):
                    self._wrapped = wrapped

                def flush(self):
                    nonlocal flush_count
                    flush_count += 1
                    return self._wrapped.flush()

                def __getattr__(self, name):
                    return getattr(self._wrapped, name)

                def __enter__(self):
                    self._wrapped.__enter__()
                    return self

                def __exit__(self, *exc):
                    return self._wrapped.__exit__(*exc)

            def counting_open(path, *args, **kwargs):
                fh = real_open(path, *args, **kwargs)
                if path == out_csv and args and "w" in args[0]:
                    return FlushCountingFile(fh)
                return fh

            with patch("builtins.open", side_effect=counting_open):
                answer.evaluate(delay_seconds=6, output_path=out_csv, questions_path=q_path)

            with open(out_csv, encoding="utf-8", newline="") as f:
                rows = list(csv.DictReader(f))

        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0]["status"], "ANSWERED")
        self.assertEqual(rows[1]["status"], "ERROR")
        self.assertTrue(rows[1]["actual_answer"].startswith("ERROR:"))
        self.assertNotIn("not found", rows[1]["actual_answer"].lower())
        self.assertEqual(rows[1]["citations"], "")
        self.assertEqual(rows[2]["status"], "NOT_FOUND")
        self.assertEqual(rows[2]["citations"], "")
        # 1 flush for header + 1 flush after each of the 3 rows.
        self.assertEqual(flush_count, 4)
        self.assertEqual(mock_sleep.call_count, 2)

    def test_generate_answer_uses_low_thinking_and_general_prompt(self):
        from google.genai import types as genai_types

        client = fake_client({
            "found": True,
            "answer": "12 days.",
            "cited_ids": ["leave_policy#2"],
        })

        answer.generate_answer("How many casual leaves?", SAMPLE_HITS, client)

        config = client.models.generate_content.call_args.kwargs["config"]
        self.assertEqual(config.thinking_config.thinking_level, genai_types.ThinkingLevel.LOW)
        prompt_lower = answer.SYSTEM_INSTRUCTION.lower()
        self.assertNotIn("freelance", prompt_lower)
        self.assertNotIn("weekend", prompt_lower)

    def test_extra_questions_file_is_valid(self):
        extra_path = os.path.join(
            os.path.dirname(os.path.dirname(__file__)), "eval", "extra_questions.json"
        )
        with open(extra_path, encoding="utf-8") as f:
            items = json.load(f)

        self.assertEqual(len(items), 4)
        answerable = [q for q in items if q["answerable"]]
        unanswerable = [q for q in items if not q["answerable"]]
        self.assertEqual(len(answerable), 2)
        self.assertEqual(len(unanswerable), 2)
        for q in answerable:
            self.assertTrue(q["source"] and "#" in q["source"])
        for q in unanswerable:
            self.assertIsNone(q["source"])

    @patch("answer.evaluate")
    def test_cli_eval_extra_dispatches_to_extra_files(self, mock_evaluate):
        with patch.object(sys, "argv", ["answer.py", "--eval-extra"]):
            answer.main()

        mock_evaluate.assert_called_once_with(
            questions_path="eval/extra_questions.json",
            output_path="eval/extra_results.csv",
        )


if __name__ == "__main__":
    unittest.main()
