"""Offline tests for grade_policy, broad/open-ended retrieval, partial answers, and --eval-open."""
import hashlib
import json
import os
import sys
import types
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import answer  # noqa: E402
import auth  # noqa: E402
from ingest import read_sections  # noqa: E402


def fake_client(payload):
    client = MagicMock()
    client.models.generate_content.return_value = types.SimpleNamespace(
        text=json.dumps(payload)
    )
    return client


SAMPLE_HITS = [
    {
        "id": "grade_policy#1",
        "text": "Scope and Grade Structure. Defines grades G1 through G7.",
        "distance": 0.1,
        "doc": "grade_policy",
        "title": "Grade Policy",
        "section": 1,
        "heading": "Scope and Grade Structure",
        "page": 1,
    },
    {
        "id": "grade_policy#4",
        "text": "Senior and Leadership Grades (G5 to G7). G5 Lead, G6 Manager, G7 Director.",
        "distance": 0.15,
        "doc": "grade_policy",
        "title": "Grade Policy",
        "section": 4,
        "heading": "Senior and Leadership Grades (G5 to G7)",
        "page": 1,
    },
    {
        "id": "leave_policy#2",
        "text": "Casual and Sick Leave. Full-time employees get 12 days of casual leave.",
        "distance": 0.2,
        "doc": "leave_policy",
        "title": "Leave Policy",
        "section": 2,
        "heading": "Casual and Sick Leave",
        "page": 1,
    },
]


class TestGradePolicyAndBroadAnswers(unittest.TestCase):
    def test_grade_policy_pdf_matches_access_rules_hashes(self):
        pdf_path = os.path.join(auth.BASE_DIR, "data", "grade_policy.pdf")
        self.assertTrue(os.path.exists(pdf_path))
        sections = read_sections(pdf_path)
        self.assertEqual(len(sections), 5)

        rules = auth.load_access_rules()
        for c in sections:
            sid = f"{c['doc']}#{c['section']}"
            self.assertIn(sid, rules)
            text = f"{c['heading']}. {c['text']}"
            digest = hashlib.sha256(text.strip().encode("utf-8")).hexdigest()
            self.assertEqual(rules[sid]["content_hash"], digest)

    def test_is_broad_question_and_choose_top_k(self):
        broad_queries = [
            "Give me an overview of all the leave types in the company.",
            "Explain the company's grade structure from G1 to G7.",
            "Compare casual leave, sick leave, and earned leave rules.",
            "Walk me through everything I need to know about working from home.",
            "How many casual leaves do I get? And what is the notice period?",
        ]
        simple_queries = [
            "How many casual leaves do full-time employees get in a year?",
            "When are promotion results announced?",
            "Can I do freelance work on weekends?",
            "What is the health insurance coverage amount?",
            "Can a new joiner on probation work from home?",
            "Can a new employee take earned leave?",
            "Does the company allow cash gifts from a vendor?",
        ]
        for q in broad_queries:
            with self.subTest(broad=q):
                self.assertTrue(answer.is_broad_question(q))
                self.assertEqual(answer.choose_top_k(q), answer.BROAD_TOP_K)
        for q in simple_queries:
            with self.subTest(simple=q):
                self.assertFalse(answer.is_broad_question(q))
                self.assertEqual(answer.choose_top_k(q), answer.TOP_K)

    @patch.dict(os.environ, {"GEMINI_API_KEY": "test-dummy-value"})
    @patch("answer.search", return_value=SAMPLE_HITS)
    def test_answer_question_uses_adaptive_k_and_respects_override(self, mock_search):
        client = fake_client({
            "found": True,
            "answer": "Structured grade overview.",
            "cited_ids": ["grade_policy#1"],
        })

        answer.answer_question("Explain the company's grade structure from G1 to G7.", client=client)
        self.assertEqual(mock_search.call_args.kwargs["k"], answer.BROAD_TOP_K)

        mock_search.reset_mock()
        answer.answer_question("When are promotion results announced?", client=client)
        self.assertEqual(mock_search.call_args.kwargs["k"], answer.TOP_K)

        mock_search.reset_mock()
        answer.answer_question("Explain the grade structure.", k=3, client=client)
        self.assertEqual(mock_search.call_args.kwargs["k"], 3)

    def test_generate_answer_style_prompt_and_partial_coverage_rule(self):
        client = fake_client({
            "found": True,
            "answer": "Ok.",
            "cited_ids": ["grade_policy#1"],
        })

        answer.generate_answer("Give me an overview of the grade structure.", SAMPLE_HITS, client)
        broad_prompt = client.models.generate_content.call_args.kwargs["contents"]
        self.assertIn("detailed, well-structured", broad_prompt.lower())

        answer.generate_answer("When are promotion results announced?", SAMPLE_HITS, client)
        simple_prompt = client.models.generate_content.call_args.kwargs["contents"]
        self.assertIn("concise and direct", simple_prompt.lower())

        sys_inst = answer.SYSTEM_INSTRUCTION.lower()
        self.assertIn("only some are covered", sys_inst)
        self.assertIn("contacting hr", sys_inst)

    @patch.dict(os.environ, {"GEMINI_API_KEY": "test-dummy-value"})
    @patch("answer.search", return_value=SAMPLE_HITS)
    def test_broad_query_still_blocks_restricted_grade_section(self, mock_search):
        g4_user = {
            "username": "g4_emp",
            "type": "full_time",
            "grade": "G4",
            "status": "confirmed",
            "role": "employee",
        }
        client = fake_client({
            "found": True,
            "answer": "Grades G1-G7 apply to full-time employees.",
            "cited_ids": ["grade_policy#1", "grade_policy#4"],
        })

        result = answer.answer_question(
            "Explain the company's grade structure from G1 to G7.",
            client=client,
            user=g4_user,
        )

        self.assertEqual(mock_search.call_args.kwargs["k"], answer.BROAD_TOP_K)
        self.assertNotIn("grade_policy#4", mock_search.call_args.kwargs["allowed_ids"])
        prompt_sent = client.models.generate_content.call_args.kwargs["contents"]
        self.assertNotIn("G5 Lead, G6 Manager, G7 Director", prompt_sent)
        self.assertEqual(result["citations"], ["Grade Policy, section 1, page 1"])

    @patch.dict(os.environ, {"GEMINI_API_KEY": "test-dummy-value"})
    @patch("answer.search", return_value=SAMPLE_HITS)
    def test_partial_coverage_cites_only_covered_sections(self, _mock_search):
        client = fake_client({
            "found": True,
            "answer": (
                "Full-time employees get 12 days of casual leave per leave year. "
                "The resignation notice period was not found in the policies; please contact HR."
            ),
            "cited_ids": ["leave_policy#2"],
        })

        result = answer.answer_question(
            "How many casual leaves do full-time employees get, and what is the resignation notice period?",
            client=client,
        )

        self.assertTrue(result["found"])
        self.assertIn("12 days", result["answer"])
        self.assertIn("contact HR", result["answer"])
        self.assertEqual(result["citations"], ["Leave Policy, section 2, page 1"])

    def test_open_ended_questions_file_is_valid(self):
        path = os.path.join(auth.BASE_DIR, "eval", "open_ended_questions.json")
        with open(path, encoding="utf-8") as f:
            items = json.load(f)

        self.assertEqual(len(items), 6)
        rules = auth.load_access_rules()
        answerable = [q for q in items if q["answerable"]]
        unanswerable = [q for q in items if not q["answerable"]]
        self.assertEqual(len(answerable), 5)
        self.assertEqual(len(unanswerable), 1)
        for q in answerable:
            self.assertTrue(len(q["sources"]) >= 1)
            for sid in q["sources"]:
                self.assertIn(sid, rules)
        for q in unanswerable:
            self.assertEqual(q["sources"], [])

    @patch("answer.evaluate")
    def test_cli_eval_open_dispatches_to_open_ended_files(self, mock_evaluate):
        with patch.object(sys, "argv", ["answer.py", "--eval-open"]):
            answer.main()

        mock_evaluate.assert_called_once_with(
            questions_path="eval/open_ended_questions.json",
            output_path="eval/open_ended_results.csv",
        )

    def test_strip_section_ids_cleans_prose_and_preserves_bullets(self):
        self.assertEqual(
            answer.strip_section_ids("Full-time employees get 12 days (leave_policy#2)."),
            "Full-time employees get 12 days.",
        )
        self.assertEqual(
            answer.strip_section_ids("Yes (see leave_policy#2, leave_policy#3)."),
            "Yes.",
        )
        self.assertEqual(
            answer.strip_section_ids("Details [promotion_policy#3]:\n- 30 months\n- Panel approval"),
            "Details:\n- 30 months\n- Panel approval",
        )
        self.assertEqual(
            answer.strip_section_ids("Only with approval wfh_policy#1."),
            "Only with approval.",
        )

    @patch.dict(os.environ, {"GEMINI_API_KEY": "test-dummy-value"})
    @patch("answer.search", return_value=SAMPLE_HITS)
    def test_answer_question_strips_leaked_ids_but_keeps_citations(self, _mock_search):
        client = fake_client({
            "found": True,
            "answer": "Full-time employees get 12 days of casual leave (leave_policy#2).",
            "cited_ids": ["leave_policy#2"],
        })

        result = answer.answer_question("How many casual leaves?", client=client)

        self.assertTrue(result["found"])
        self.assertNotIn("leave_policy#2", result["answer"])
        self.assertEqual(
            result["answer"],
            "Full-time employees get 12 days of casual leave.",
        )
        self.assertEqual(result["citations"], ["Leave Policy, section 2, page 1"])
        self.assertIn("never include internal section ids", answer.SYSTEM_INSTRUCTION.lower())

    @patch.dict(os.environ, {"GEMINI_API_KEY": "test-dummy-value"})
    @patch("answer.search", return_value=SAMPLE_HITS)
    def test_probation_wfh_yes_no_uses_simple_k_and_concise_style(self, mock_search):
        client = fake_client({
            "found": True,
            "answer": "Only with written approval from the department head.",
            "cited_ids": ["leave_policy#2"],
        })

        answer.answer_question("Can a new joiner on probation work from home?", client=client)

        self.assertEqual(mock_search.call_args.kwargs["k"], answer.TOP_K)
        prompt_sent = client.models.generate_content.call_args.kwargs["contents"]
        self.assertIn("concise and direct", prompt_sent.lower())
        self.assertIn("relevant conditions", prompt_sent.lower())


if __name__ == "__main__":
    unittest.main()
