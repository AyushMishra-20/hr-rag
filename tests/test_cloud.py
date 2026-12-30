"""Offline unit tests for Streamlit Community Cloud preparation."""
import hashlib
import io
import json
import os
import sys
import tempfile
import tomllib
import unittest
from unittest.mock import MagicMock, patch

import chromadb
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import admin  # noqa: E402
import app  # noqa: E402
import auth  # noqa: E402
import make_secrets  # noqa: E402


HR_ADMIN = {
    "username": "hr_admin",
    "display_name": "HR Admin",
    "type": "full_time",
    "grade": "G7",
    "status": "confirmed",
    "role": "hr_admin",
}


def make_pdf_bytes(title, sections):
    buf = io.BytesIO()
    styles = getSampleStyleSheet()
    story = [Paragraph(title, styles["Title"])]
    for number, (heading, body) in enumerate(sections, 1):
        story += [
            Paragraph(f"{number}. {heading}", styles["Heading2"]),
            Paragraph(body, styles["BodyText"]),
        ]
    SimpleDocTemplate(buf).build(story)
    return buf.getvalue()


def fake_embed(texts, titles=None):
    return [[float(i + 1), float(len(t))] for i, t in enumerate(texts)]


class TestSecretsAndAuthFallback(unittest.TestCase):
    def test_sync_gemini_key_reads_secrets_without_overriding_env(self):
        with patch.dict(os.environ, {}, clear=True):
            app.sync_gemini_key_from_secrets({"GEMINI_API_KEY": "from-secrets"})
            self.assertEqual(os.getenv("GEMINI_API_KEY"), "from-secrets")

        with patch.dict(os.environ, {"GEMINI_API_KEY": "from-env"}, clear=True):
            app.sync_gemini_key_from_secrets({"GEMINI_API_KEY": "from-secrets"})
            self.assertEqual(os.getenv("GEMINI_API_KEY"), "from-env")

    def test_missing_secrets_file_is_handled_cleanly(self):
        class StreamlitSecretNotFoundError(Exception):
            pass

        class FakeSecrets:
            def __contains__(self, _key):
                raise StreamlitSecretNotFoundError("no secrets.toml")

        with patch.dict(os.environ, {}, clear=True):
            app.sync_gemini_key_from_secrets(FakeSecrets())
            self.assertIsNone(os.getenv("GEMINI_API_KEY"))
            self.assertIsNone(app.get_secrets_users(FakeSecrets()))
            self.assertFalse(app.get_hosted_demo_setting(FakeSecrets()))
            self.assertIsNone(app.get_max_questions_per_session(FakeSecrets(), hosted_demo=False))

    def test_authenticate_prefers_users_json_and_falls_back_to_secrets(self):
        salt_local, hash_local = auth.hash_password("local-pass")
        salt_secret, hash_secret = auth.hash_password("secret-pass")

        fallback_users = {
            "intern": {
                "display_name": "Intern",
                "type": "intern",
                "grade": "",
                "status": "active",
                "role": "employee",
                "salt": salt_secret,
                "password_hash": hash_secret,
            }
        }

        with tempfile.TemporaryDirectory() as tmpdir:
            users_path = os.path.join(tmpdir, "users.json")

            # When users.json is absent, secrets fallback works and normalizes grade "" -> None.
            user = auth.authenticate("intern", "secret-pass", path=users_path, fallback_users=fallback_users)
            self.assertIsNotNone(user)
            self.assertIsNone(user["grade"])
            self.assertNotIn("password_hash", user)

            # When users.json exists, local file takes precedence over fallback.
            with open(users_path, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "intern": {
                            "display_name": "Intern",
                            "type": "intern",
                            "grade": None,
                            "status": "active",
                            "role": "employee",
                            "salt": salt_local,
                            "password_hash": hash_local,
                        }
                    },
                    f,
                )

            self.assertIsNotNone(
                auth.authenticate("intern", "local-pass", path=users_path, fallback_users=fallback_users)
            )
            self.assertIsNone(
                auth.authenticate("intern", "secret-pass", path=users_path, fallback_users=fallback_users)
            )

    def test_make_secrets_outputs_valid_toml_without_plaintext_key(self):
        salt, digest = auth.hash_password("demo-secret")
        users = {
            "intern": {
                "employee_id": "EMP027",
                "display_name": "Intern",
                "type": "intern",
                "grade": None,
                "status": "active",
                "role": "employee",
                "salt": salt,
                "password_hash": digest,
            },
            # Omit employee_id to verify fallback from DEFAULT_DEMO_EMPLOYEE_IDS.
            "hr_admin": {
                "display_name": "HR Admin",
                "type": "full_time",
                "grade": "G7",
                "status": "confirmed",
                "role": "hr_admin",
                "salt": salt,
                "password_hash": digest,
            },
        }

        with patch.dict(os.environ, {"GEMINI_API_KEY": "real-live-key-do-not-print"}):
            toml_text = make_secrets.format_secrets_toml(users)

        self.assertNotIn("real-live-key-do-not-print", toml_text)
        self.assertNotIn("demo-secret", toml_text)
        parsed = tomllib.loads(toml_text)
        self.assertTrue(parsed["HOSTED_DEMO"])
        self.assertEqual(parsed["MAX_QUESTIONS_PER_SESSION"], 10)
        self.assertEqual(parsed["users"]["intern"]["employee_id"], "EMP027")
        self.assertEqual(parsed["users"]["intern"]["grade"], "")
        self.assertEqual(parsed["users"]["intern"]["password_hash"], digest)
        self.assertEqual(parsed["users"]["hr_admin"]["employee_id"], "EMP001")

    def test_gitignore_excludes_streamlit_secrets(self):
        gitignore_path = os.path.join(auth.BASE_DIR, ".gitignore")
        with open(gitignore_path, encoding="utf-8") as f:
            lines = [line.strip() for line in f if line.strip()]
        self.assertIn(".streamlit/secrets.toml", lines)


class TestStartupIndexAndHostedGuards(unittest.TestCase):
    def test_ensure_index_ready_builds_when_missing_and_skips_when_present(self):
        pdf = make_pdf_bytes("Leave Policy", [("Scope", "Applies to everyone.")])
        db_client = chromadb.EphemeralClient()
        collection_name = "startup_test"
        embed_mock = MagicMock(side_effect=fake_embed)

        with tempfile.TemporaryDirectory() as tmpdir:
            data_dir = os.path.join(tmpdir, "data")
            rules_path = os.path.join(tmpdir, "access_rules.json")
            admin.save_policy_pdf(HR_ADMIN, "leave_policy.pdf", pdf, data_dir=data_dir, hosted_demo=False)

            # Seed committed-style access_rules.json with matching content_hash.
            from ingest import read_sections
            chunk = read_sections(os.path.join(data_dir, "leave_policy.pdf"))[0]
            text = f"{chunk['heading']}. {chunk['text']}"
            digest = hashlib.sha256(text.strip().encode("utf-8")).hexdigest()
            with open(rules_path, "w", encoding="utf-8") as f:
                json.dump({"leave_policy#1": {"allow_all": True, "content_hash": digest}}, f)

            first = admin.ensure_index_ready(
                data_dir=data_dir,
                db_client=db_client,
                collection_name=collection_name,
                embed_fn=embed_mock,
                rules_path=rules_path,
            )
            self.assertTrue(first["built"])
            self.assertEqual(first["section_count"], 1)
            self.assertEqual(first["pending_ids"], [])
            self.assertEqual(embed_mock.call_count, 1)

            # Second call sees populated collection and skips embedding entirely.
            second = admin.ensure_index_ready(
                data_dir=data_dir,
                db_client=db_client,
                collection_name=collection_name,
                embed_fn=embed_mock,
                rules_path=rules_path,
            )
            self.assertFalse(second["built"])
            self.assertEqual(second["section_count"], 1)
            self.assertEqual(embed_mock.call_count, 1)

    def test_hosted_demo_blocks_policy_mutations_and_reindex_for_admin(self):
        pdf = make_pdf_bytes("Travel Policy", [("Scope", "Travel rules.")])
        with tempfile.TemporaryDirectory() as tmpdir:
            data_dir = os.path.join(tmpdir, "data")
            with self.assertRaises(PermissionError):
                admin.save_policy_pdf(HR_ADMIN, "travel.pdf", pdf, data_dir=data_dir, hosted_demo=True)
            with self.assertRaises(PermissionError):
                admin.delete_policy_pdf(HR_ADMIN, "travel.pdf", data_dir=data_dir, hosted_demo=True)
            with self.assertRaises(PermissionError):
                admin.reindex_policies(
                    HR_ADMIN,
                    data_dir=data_dir,
                    db_client=chromadb.EphemeralClient(),
                    collection_name="col",
                    embed_fn=fake_embed,
                    hosted_demo=True,
                )

    @patch.dict(os.environ, {"GEMINI_API_KEY": "test-dummy-value"})
    @patch("app.route_and_answer")
    def test_session_question_limit_blocks_when_reached(self, mock_route):
        reply = app.ask_assistant(
            "How many casual leaves?",
            [],
            client=MagicMock(),
            user=HR_ADMIN,
            log_dir=None,
            max_questions=2,
            question_count=2,
        )
        self.assertEqual(reply["role"], "error")
        self.assertIn("limit reached", reply["content"].lower())
        mock_route.assert_not_called()

        # When max_questions is None (local default), calls proceed normally.
        mock_route.return_value = {
            "answer": "12 days.",
            "citations": ["Leave Policy, section 2, page 1"],
            "sources": [],
            "found": True,
            "contains_employee_data": False,
        }
        ok = app.ask_assistant(
            "How many casual leaves?",
            [],
            client=MagicMock(),
            user=HR_ADMIN,
            log_dir=None,
            max_questions=None,
            question_count=50,
        )
        self.assertEqual(ok["role"], "assistant")

    def test_hosted_demo_and_limit_settings(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertTrue(app.get_hosted_demo_setting({"HOSTED_DEMO": True}))
            self.assertEqual(os.getenv("HOSTED_DEMO"), "true")
            self.assertEqual(app.get_max_questions_per_session({}, hosted_demo=True), 10)
            self.assertEqual(
                app.get_max_questions_per_session({"MAX_QUESTIONS_PER_SESSION": 5}, hosted_demo=True),
                5,
            )


if __name__ == "__main__":
    unittest.main()
