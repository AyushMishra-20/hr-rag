"""Offline tests for auth, access_rules.json, backend ACL filtering, and chat reset."""
import json
import os
import sys
import tempfile
import types
import unittest
from unittest.mock import MagicMock, patch

import chromadb

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import answer  # noqa: E402
import app  # noqa: E402
import auth  # noqa: E402
import search  # noqa: E402


USERS = {
    "probation_emp": {
        "username": "probation_emp",
        "display_name": "Full-time Employee (Probation)",
        "type": "full_time",
        "grade": "G3",
        "status": "probation",
        "role": "employee",
    },
    "g4_emp": {
        "username": "g4_emp",
        "display_name": "Confirmed G4 Employee",
        "type": "full_time",
        "grade": "G4",
        "status": "confirmed",
        "role": "employee",
    },
    "g6_emp": {
        "username": "g6_emp",
        "display_name": "Confirmed G6 Employee",
        "type": "full_time",
        "grade": "G6",
        "status": "confirmed",
        "role": "employee",
    },
    "intern": {
        "username": "intern",
        "display_name": "Intern",
        "type": "intern",
        "grade": None,
        "status": "active",
        "role": "employee",
    },
    "hr_admin": {
        "username": "hr_admin",
        "display_name": "HR Admin",
        "type": "full_time",
        "grade": "G7",
        "status": "confirmed",
        "role": "hr_admin",
    },
}


def fake_answer_client(payload):
    client = MagicMock()
    client.models.generate_content.return_value = types.SimpleNamespace(
        text=json.dumps(payload)
    )
    return client


class TestAuthAndPasswords(unittest.TestCase):
    def test_hash_and_verify_password(self):
        salt, digest = auth.hash_password("demo-pass-123")
        self.assertNotEqual(digest, "demo-pass-123")
        self.assertTrue(auth.verify_password("demo-pass-123", salt, digest))
        self.assertFalse(auth.verify_password("wrong-pass", salt, digest))
        self.assertFalse(auth.verify_password("", salt, digest))

    def test_authenticate_strips_hash_and_rejects_bad_password(self):
        salt, digest = auth.hash_password("secret-test-value")
        records = {
            "intern": {
                **{k: v for k, v in USERS["intern"].items() if k != "username"},
                "salt": salt,
                "password_hash": digest,
            }
        }
        with tempfile.TemporaryDirectory() as tmpdir:
            path = os.path.join(tmpdir, "users.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump(records, f)

            user = auth.authenticate("intern", "secret-test-value", path=path)
            self.assertIsNotNone(user)
            self.assertEqual(user["username"], "intern")
            self.assertNotIn("salt", user)
            self.assertNotIn("password_hash", user)
            self.assertIsNone(auth.authenticate("intern", "nope", path=path))
            self.assertIsNone(auth.authenticate("unknown", "secret-test-value", path=path))

    def test_authenticate_missing_file_returns_none(self):
        self.assertIsNone(
            auth.authenticate("intern", "pw", path=os.path.join("nonexistent", "users.json"))
        )

    def test_users_example_contains_no_passwords_or_hashes(self):
        example_path = os.path.join(auth.BASE_DIR, "users.example.json")
        with open(example_path, encoding="utf-8") as f:
            data = json.load(f)
        self.assertEqual(set(data.keys()), set(USERS.keys()))
        for record in data.values():
            self.assertEqual(record["salt"], "")
            self.assertEqual(record["password_hash"], "")


class TestAccessRulesAndFiltering(unittest.TestCase):
    def setUp(self):
        self.rules = auth.load_access_rules()

    def test_access_rules_cover_all_33_sections(self):
        self.assertEqual(len(self.rules), 33)

    def test_fail_closed_for_unlisted_section(self):
        self.assertFalse(auth.is_allowed("secret_policy#1", USERS["g6_emp"], self.rules))
        self.assertTrue(auth.is_allowed("secret_policy#1", USERS["hr_admin"], self.rules))

    def test_role_grade_status_matrix(self):
        # Intern sees intern leave + shared policies, not FT leave or promotions.
        intern_ids = set(auth.get_allowed_ids(USERS["intern"], self.rules))
        self.assertIn("leave_policy#6", intern_ids)
        self.assertIn("wfh_policy#1", intern_ids)
        self.assertNotIn("leave_policy#2", intern_ids)
        self.assertNotIn("leave_policy#3", intern_ids)
        self.assertNotIn("leave_policy#4", intern_ids)
        self.assertNotIn("promotion_policy#1", intern_ids)
        self.assertNotIn("promotion_policy#3", intern_ids)
        self.assertIn("grade_policy#1", intern_ids)
        self.assertNotIn("grade_policy#2", intern_ids)
        self.assertNotIn("grade_policy#3", intern_ids)
        self.assertNotIn("grade_policy#4", intern_ids)
        self.assertNotIn("grade_policy#5", intern_ids)

        # Probation FT sees probation leave + FT leave + G1-G4 grades, not earned/salary/G5+.
        prob_ids = set(auth.get_allowed_ids(USERS["probation_emp"], self.rules))
        self.assertIn("leave_policy#2", prob_ids)
        self.assertIn("leave_policy#4", prob_ids)
        self.assertIn("grade_policy#1", prob_ids)
        self.assertIn("grade_policy#2", prob_ids)
        self.assertIn("grade_policy#3", prob_ids)
        self.assertIn("grade_policy#5", prob_ids)
        self.assertNotIn("grade_policy#4", prob_ids)
        self.assertNotIn("leave_policy#3", prob_ids)
        self.assertNotIn("leave_policy#6", prob_ids)
        self.assertNotIn("promotion_policy#3", prob_ids)
        self.assertNotIn("promotion_policy#5", prob_ids)

        # Confirmed G4 sees earned leave + salary revision + G1-G4, not probation/intern/G5+.
        g4_ids = set(auth.get_allowed_ids(USERS["g4_emp"], self.rules))
        self.assertIn("leave_policy#3", g4_ids)
        self.assertIn("promotion_policy#5", g4_ids)
        self.assertIn("grade_policy#3", g4_ids)
        self.assertNotIn("grade_policy#4", g4_ids)
        self.assertNotIn("leave_policy#4", g4_ids)
        self.assertNotIn("leave_policy#6", g4_ids)
        self.assertNotIn("promotion_policy#3", g4_ids)

        # Confirmed G6 sees senior grades rules (G5->G6+ and G5-G7), not probation or intern leave.
        g6_ids = set(auth.get_allowed_ids(USERS["g6_emp"], self.rules))
        self.assertIn("promotion_policy#3", g6_ids)
        self.assertIn("grade_policy#4", g6_ids)
        self.assertNotIn("leave_policy#4", g6_ids)
        self.assertNotIn("leave_policy#6", g6_ids)

        # HR admin and eval (None) get full unfiltered access.
        self.assertIsNone(auth.get_allowed_ids(USERS["hr_admin"], self.rules))
        self.assertIsNone(auth.get_allowed_ids(None, self.rules))

    def test_chromadb_search_never_returns_restricted_sections(self):
        # Use a real ephemeral ChromaDB collection where the restricted section is
        # literally the closest vector match to the query.
        client = chromadb.EphemeralClient()
        col = client.create_collection("acl_test", metadata={"hnsw:space": "cosine"})
        col.add(
            ids=["leave_policy#2", "leave_policy#6", "wfh_policy#1"],
            embeddings=[[1.0, 0.0], [0.0, 1.0], [0.5, 0.5]],
            documents=[
                "Full-time casual leave 12 days.",
                "Intern leave 1 paid day per month.",
                "WFH eligibility rules.",
            ],
            metadatas=[
                {"doc": "leave_policy", "title": "Leave Policy", "section": 2, "heading": "Casual", "page": 1},
                {"doc": "leave_policy", "title": "Leave Policy", "section": 6, "heading": "Interns", "page": 1},
                {"doc": "wfh_policy", "title": "Wfh Policy", "section": 1, "heading": "Eligibility", "page": 1},
            ],
        )

        with patch("search.get_collection", return_value=col), patch(
            "search.embed", return_value=[[1.0, 0.0]]
        ):
            intern_hits = search.search(
                "How many casual leaves?", k=5, allowed_ids=["leave_policy#6", "wfh_policy#1"]
            )
            full_hits = search.search("How many casual leaves?", k=5, allowed_ids=None)

        self.assertNotIn("leave_policy#2", [h["id"] for h in intern_hits])
        self.assertEqual([h["id"] for h in intern_hits], ["wfh_policy#1", "leave_policy#6"])
        # Unfiltered search (eval / HR admin) still sees leave_policy#2 first.
        self.assertEqual(full_hits[0]["id"], "leave_policy#2")

    @patch("search.embed")
    @patch("search.get_collection")
    def test_search_empty_allowed_ids_short_circuits(self, mock_col, mock_embed):
        self.assertEqual(search.search("anything", allowed_ids=[]), [])
        mock_embed.assert_not_called()
        mock_col.assert_not_called()

    @patch.dict(os.environ, {"GEMINI_API_KEY": "test-dummy-value"})
    @patch("answer.search")
    def test_answer_question_blocks_restricted_sections_before_gemini(self, mock_search):
        # Even if search were buggy and returned a restricted section, defense-in-depth
        # must drop it before calling Gemini or building citations.
        mock_search.return_value = [
            {
                "id": "leave_policy#2",
                "text": "Full-time employees get 12 casual leaves.",
                "distance": 0.1,
                "doc": "leave_policy",
                "title": "Leave Policy",
                "section": 2,
                "heading": "Casual and Sick Leave",
                "page": 1,
            },
            {
                "id": "wfh_policy#1",
                "text": "Interns need written approval from the department head.",
                "distance": 0.2,
                "doc": "wfh_policy",
                "title": "Wfh Policy",
                "section": 1,
                "heading": "Eligibility",
                "page": 1,
            },
        ]
        client = fake_answer_client({
            "found": True,
            "answer": "You need written approval from the department head.",
            "cited_ids": ["leave_policy#2", "wfh_policy#1"],
        })

        result = answer.answer_question("Can I work from home?", client=client, user=USERS["intern"])

        passed_allowed_ids = mock_search.call_args.kwargs["allowed_ids"]
        self.assertNotIn("leave_policy#2", passed_allowed_ids)
        prompt_sent = client.models.generate_content.call_args.kwargs["contents"]
        self.assertNotIn("12 casual leaves", prompt_sent)
        self.assertIn("type=intern", prompt_sent)
        self.assertIn("grade=N/A", prompt_sent)
        self.assertIn("status=active", prompt_sent)
        self.assertEqual(result["citations"], ["Wfh Policy, section 1, page 1"])
        self.assertEqual([s["id"] for s in result["sources"]], ["wfh_policy#1"])

    @patch.dict(os.environ, {"GEMINI_API_KEY": "test-dummy-value"})
    @patch("answer.search")
    def test_answer_question_full_access_for_eval(self, mock_search):
        mock_search.return_value = [
            {
                "id": "promotion_policy#3",
                "text": "G5 to G6 needs 30 months and leadership panel approval.",
                "distance": 0.1,
                "doc": "promotion_policy",
                "title": "Promotion Policy",
                "section": 3,
                "heading": "Senior Grades",
                "page": 1,
            }
        ]
        client = fake_answer_client({
            "found": True,
            "answer": "30 months and leadership panel approval.",
            "cited_ids": ["promotion_policy#3"],
        })

        result = answer.answer_question("G5 to G6?", client=client, user=None)

        self.assertNotIn("allowed_ids", mock_search.call_args.kwargs)
        self.assertEqual(result["citations"], ["Promotion Policy, section 3, page 1"])


class TestSessionChatReset(unittest.TestCase):
    def test_logout_and_user_switch_clear_chat_history(self):
        state = {
            "user": USERS["intern"],
            "messages": [{"role": "user", "content": "Private intern chat"}],
            "pending_question": "What about leave?",
        }

        app.set_logged_in_user(state, USERS["g4_emp"])
        self.assertEqual(state["user"]["username"], "g4_emp")
        self.assertEqual(state["messages"], [])
        self.assertNotIn("pending_question", state)

        state["messages"].append({"role": "user", "content": "G4 chat"})
        app.logout_user(state)
        self.assertNotIn("user", state)
        self.assertEqual(state["messages"], [])

    @patch.dict(os.environ, {"GEMINI_API_KEY": "test-dummy-value"})
    @patch("app.route_and_answer")
    def test_ask_assistant_forwards_user_profile(self, mock_route):
        mock_route.return_value = {
            "answer": "Only with written approval from the department head.",
            "citations": ["Wfh Policy, section 1, page 1"],
            "sources": [],
            "found": True,
            "contains_employee_data": False,
        }
        client = MagicMock()

        app.ask_assistant("Can I work from home?", [], client=client, user=USERS["intern"])

        mock_route.assert_called_once_with(
            "Can I work from home?",
            user=USERS["intern"],
            client=client,
            db_path=app.DEFAULT_DB_PATH,
        )


if __name__ == "__main__":
    unittest.main()
