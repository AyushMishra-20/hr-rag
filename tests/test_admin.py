"""Isolated offline tests for admin.py using temporary directories and ephemeral ChromaDB."""
import io
import json
import os
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import chromadb
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import admin  # noqa: E402
import answer  # noqa: E402
import app  # noqa: E402
import auth  # noqa: E402


HR_ADMIN = {
    "username": "hr_admin",
    "display_name": "HR Admin",
    "type": "full_time",
    "grade": "G7",
    "status": "confirmed",
    "role": "hr_admin",
}

NON_ADMINS = [
    None,
    {"username": "intern", "type": "intern", "grade": None, "status": "active", "role": "employee"},
    {"username": "probation_emp", "type": "full_time", "grade": "G3", "status": "probation", "role": "employee"},
    {"username": "g4_emp", "type": "full_time", "grade": "G4", "status": "confirmed", "role": "employee"},
    {"username": "g6_emp", "type": "full_time", "grade": "G6", "status": "confirmed", "role": "employee"},
]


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


class TestAdminAuthorization(unittest.TestCase):
    def test_non_admins_blocked_from_all_admin_actions(self):
        pdf = make_pdf_bytes("Temp Policy", [("Rule", "Some rule.")])
        with tempfile.TemporaryDirectory() as tmpdir:
            data_dir = os.path.join(tmpdir, "data")
            rules_path = os.path.join(tmpdir, "access_rules.json")
            log_dir = os.path.join(tmpdir, "logs")
            os.makedirs(data_dir)
            with open(rules_path, "w", encoding="utf-8") as f:
                json.dump({"temp_policy#1": {"allow_all": True}}, f)

            for user in NON_ADMINS:
                with self.subTest(user=user):
                    with self.assertRaises(PermissionError):
                        admin.list_policies(user, data_dir=data_dir)
                    with self.assertRaises(PermissionError):
                        admin.save_policy_pdf(user, "temp_policy.pdf", pdf, data_dir=data_dir)
                    with self.assertRaises(PermissionError):
                        admin.delete_policy_pdf(user, "temp_policy.pdf", data_dir=data_dir)
                    with self.assertRaises(PermissionError):
                        admin.reindex_policies(
                            user,
                            data_dir=data_dir,
                            db_client=chromadb.EphemeralClient(),
                            collection_name="test_col",
                            embed_fn=fake_embed,
                            rules_path=rules_path,
                        )
                    with self.assertRaises(PermissionError):
                        admin.list_access_rules(user, rules_path=rules_path)
                    with self.assertRaises(PermissionError):
                        admin.list_pending_sections(user, rules_path=rules_path)
                    with self.assertRaises(PermissionError):
                        admin.update_access_rule(
                            user, "temp_policy#1", {"allow_all": True}, rules_path=rules_path
                        )
                    with self.assertRaises(PermissionError):
                        admin.read_feedback(user, log_dir=log_dir)
                    with self.assertRaises(PermissionError):
                        admin.read_unanswered(user, log_dir=log_dir)

    def test_admin_ui_refuses_non_admin_even_if_page_forced(self):
        fake_st = MagicMock()
        app._render_admin_page(fake_st, NON_ADMINS[1])
        fake_st.error.assert_called_once()
        fake_st.tabs.assert_not_called()


class TestPdfValidationAndLifecycle(unittest.TestCase):
    def test_validation_rejects_bad_filenames_types_and_sizes(self):
        valid_pdf = make_pdf_bytes("Valid", [("Scope", "Valid text.")])

        for bad_name in ("../evil.pdf", "sub/a.pdf", "..pdf", "a..pdf", "my policy.pdf", "a.txt", ".hidden.pdf"):
            with self.subTest(bad_name=bad_name):
                with self.assertRaises(ValueError):
                    admin.validate_pdf_upload(bad_name, valid_pdf)

        with self.assertRaises(ValueError):
            admin.validate_pdf_upload("empty.pdf", b"")
        with self.assertRaises(ValueError):
            admin.validate_pdf_upload("fake.pdf", b"not actually a pdf")
        with self.assertRaises(ValueError):
            admin.validate_pdf_upload("broken.pdf", b"%PDF-1.4\ncorrupt bytes")
        with self.assertRaises(ValueError):
            admin.validate_pdf_upload("huge.pdf", b"%PDF-" + b"0" * (admin.MAX_PDF_SIZE_BYTES + 1))

    def test_upload_replace_and_delete_in_temp_dir(self):
        pdf_v1 = make_pdf_bytes("Travel Policy", [("Scope", "Version one.")])
        pdf_v2 = make_pdf_bytes("Travel Policy", [("Scope", "Version two.")])

        with tempfile.TemporaryDirectory() as tmpdir:
            data_dir = os.path.join(tmpdir, "data")
            path = admin.save_policy_pdf(HR_ADMIN, "travel_policy.pdf", pdf_v1, data_dir=data_dir)
            self.assertTrue(os.path.exists(path))
            self.assertEqual(
                [p["filename"] for p in admin.list_policies(HR_ADMIN, data_dir=data_dir)],
                ["travel_policy.pdf"],
            )

            with self.assertRaises(FileExistsError):
                admin.save_policy_pdf(HR_ADMIN, "travel_policy.pdf", pdf_v2, replace=False, data_dir=data_dir)

            admin.save_policy_pdf(HR_ADMIN, "travel_policy.pdf", pdf_v2, replace=True, data_dir=data_dir)
            with open(path, "rb") as f:
                self.assertEqual(f.read(), pdf_v2)

            doc = admin.delete_policy_pdf(HR_ADMIN, "travel_policy.pdf", data_dir=data_dir)
            self.assertEqual(doc, "travel_policy")
            self.assertFalse(os.path.exists(path))

            with self.assertRaises(FileNotFoundError):
                admin.delete_policy_pdf(HR_ADMIN, "travel_policy.pdf", data_dir=data_dir)


class TestAtomicReindexAndPendingRules(unittest.TestCase):
    def test_failed_reindex_keeps_old_index_and_rules(self):
        pdf = make_pdf_bytes("Leave Policy", [("Scope", "Applies to everyone.")])
        db_client = chromadb.EphemeralClient()
        collection_name = "test_keep_old"

        with tempfile.TemporaryDirectory() as tmpdir:
            data_dir = os.path.join(tmpdir, "data")
            rules_path = os.path.join(tmpdir, "access_rules.json")
            admin.save_policy_pdf(HR_ADMIN, "leave_policy.pdf", pdf, data_dir=data_dir)
            with open(rules_path, "w", encoding="utf-8") as f:
                json.dump({"leave_policy#1": {"allow_all": True}}, f)

            # First index: with no prior index or hash, fail-closed marks leave_policy#1 pending.
            first = admin.reindex_policies(
                HR_ADMIN,
                data_dir=data_dir,
                db_client=db_client,
                collection_name=collection_name,
                embed_fn=fake_embed,
                rules_path=rules_path,
            )
            self.assertEqual(first["section_count"], 1)
            self.assertEqual(first["pending_ids"], ["leave_policy#1"])
            admin.update_access_rule(
                HR_ADMIN, "leave_policy#1", {"allow_all": True}, rules_path=rules_path
            )

            def failing_embed(_texts, titles=None):
                raise answer.ServiceUnavailableError("Gemini API is temporarily unavailable (503).")

            # Upload a second PDF, then fail embedding during re-index.
            new_pdf = make_pdf_bytes("Bonus Policy", [("Eligibility", "Secret bonus rules.")])
            admin.save_policy_pdf(HR_ADMIN, "bonus_policy.pdf", new_pdf, data_dir=data_dir)
            with self.assertRaises(answer.ServiceUnavailableError):
                admin.reindex_policies(
                    HR_ADMIN,
                    data_dir=data_dir,
                    db_client=db_client,
                    collection_name=collection_name,
                    embed_fn=failing_embed,
                    rules_path=rules_path,
                )

            col = db_client.get_collection(collection_name)
            self.assertEqual(col.get()["ids"], ["leave_policy#1"])
            self.assertEqual(
                list(auth.load_access_rules(rules_path).keys()), ["leave_policy#1"]
            )
            # Ensure no leftover staging collection remains.
            self.assertEqual([c.name for c in db_client.list_collections()], [collection_name])

    def test_new_and_changed_sections_hidden_until_reviewed(self):
        leave_v1 = make_pdf_bytes(
            "Leave Policy",
            [
                ("Scope", "Applies to all employees."),
                ("Special", "Original special rule."),
            ],
        )
        leave_v2 = make_pdf_bytes(
            "Leave Policy",
            [
                ("Scope", "Applies to all employees."),
                ("Special", "Updated special rule with new limits."),
            ],
        )
        bonus_pdf = make_pdf_bytes("Bonus Policy", [("Payout", "Annual payout info.")])
        db_client = chromadb.EphemeralClient()
        collection_name = "test_pending_review"
        employee = NON_ADMINS[4]  # g6_emp

        with tempfile.TemporaryDirectory() as tmpdir:
            data_dir = os.path.join(tmpdir, "data")
            rules_path = os.path.join(tmpdir, "access_rules.json")
            # Seed existing index with leave_v1 (mirrors the real pre-populated hr_gemini collection).
            from ingest import read_sections
            v1_path = admin.save_policy_pdf(HR_ADMIN, "leave_policy.pdf", leave_v1, data_dir=data_dir)
            v1_chunks = read_sections(v1_path)
            v1_ids = [f"{c['doc']}#{c['section']}" for c in v1_chunks]
            v1_texts = [f"{c['heading']}. {c['text']}" for c in v1_chunks]
            seed_col = db_client.create_collection(collection_name, metadata={"hnsw:space": "cosine"})
            seed_col.add(
                ids=v1_ids,
                embeddings=fake_embed(v1_texts),
                documents=v1_texts,
                metadatas=[{k: c[k] for k in ("doc", "title", "section", "heading", "page")} for c in v1_chunks],
            )
            with open(rules_path, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "leave_policy#1": {"allow_all": True},
                        "leave_policy#2": {"allow_all": True},
                    },
                    f,
                )

            # Baseline re-index: unchanged sections keep existing access and gain hashes.
            base_res = admin.reindex_policies(
                HR_ADMIN,
                data_dir=data_dir,
                db_client=db_client,
                collection_name=collection_name,
                embed_fn=fake_embed,
                rules_path=rules_path,
            )
            self.assertEqual(base_res["pending_ids"], [])
            self.assertTrue(auth.is_allowed("leave_policy#2", employee, auth.load_access_rules(rules_path)))

            # Modify leave_policy#2 and add brand-new bonus_policy#1.
            admin.save_policy_pdf(HR_ADMIN, "leave_policy.pdf", leave_v2, replace=True, data_dir=data_dir)
            admin.save_policy_pdf(HR_ADMIN, "bonus_policy.pdf", bonus_pdf, data_dir=data_dir)
            res = admin.reindex_policies(
                HR_ADMIN,
                data_dir=data_dir,
                db_client=db_client,
                collection_name=collection_name,
                embed_fn=fake_embed,
                rules_path=rules_path,
            )
            self.assertEqual(res["new_ids"], ["bonus_policy#1"])
            self.assertEqual(res["changed_ids"], ["leave_policy#2"])
            self.assertEqual(sorted(res["pending_ids"]), ["bonus_policy#1", "leave_policy#2"])

            rules = auth.load_access_rules(rules_path)
            # Unchanged section remains visible; changed and new sections are hidden from employees.
            self.assertTrue(auth.is_allowed("leave_policy#1", employee, rules))
            self.assertFalse(auth.is_allowed("leave_policy#2", employee, rules))
            self.assertFalse(auth.is_allowed("bonus_policy#1", employee, rules))
            # HR admin still sees everything.
            self.assertTrue(auth.is_allowed("leave_policy#2", HR_ADMIN, rules))
            self.assertTrue(auth.is_allowed("bonus_policy#1", HR_ADMIN, rules))

            # Admin approves bonus_policy#1 for G6+ only and leave_policy#2 for HR only.
            admin.update_access_rule(
                HR_ADMIN,
                "bonus_policy#1",
                {"types": ["full_time"], "grades": ["G6", "G7"]},
                rules_path=rules_path,
            )
            admin.update_access_rule(
                HR_ADMIN, "leave_policy#2", {"hr_only": True}, rules_path=rules_path
            )
            rules = auth.load_access_rules(rules_path)
            self.assertTrue(auth.is_allowed("bonus_policy#1", employee, rules))  # g6_emp
            self.assertFalse(auth.is_allowed("bonus_policy#1", NON_ADMINS[3], rules))  # g4_emp
            self.assertFalse(auth.is_allowed("leave_policy#2", employee, rules))
            self.assertEqual(admin.list_pending_sections(HR_ADMIN, rules_path=rules_path), [])

            # Deleting bonus_policy.pdf removes its stale section from index & rules.
            admin.delete_policy_pdf(HR_ADMIN, "bonus_policy.pdf", data_dir=data_dir)
            del_res = admin.reindex_policies(
                HR_ADMIN,
                data_dir=data_dir,
                db_client=db_client,
                collection_name=collection_name,
                embed_fn=fake_embed,
                rules_path=rules_path,
            )
            self.assertEqual(del_res["removed_ids"], ["bonus_policy#1"])
            self.assertNotIn("bonus_policy#1", db_client.get_collection(collection_name).get()["ids"])
            self.assertNotIn("bonus_policy#1", auth.load_access_rules(rules_path))


class TestLogsAndGitignore(unittest.TestCase):
    def test_feedback_and_unanswered_logs(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            log_dir = os.path.join(tmpdir, "logs")
            admin.log_feedback(
                NON_ADMINS[1],
                "Can I work from home?",
                "Only with written approval.",
                ["Wfh Policy, section 1, page 1"],
                "up",
                log_dir=log_dir,
            )
            admin.log_unanswered(
                NON_ADMINS[1],
                "What is the dental insurance limit?",
                log_dir=log_dir,
            )

            fb = admin.read_feedback(HR_ADMIN, log_dir=log_dir)
            ua = admin.read_unanswered(HR_ADMIN, log_dir=log_dir)
            self.assertEqual(len(fb), 1)
            self.assertEqual(fb[0]["rating"], "up")
            self.assertEqual(fb[0]["username"], "intern")
            self.assertEqual(len(ua), 1)
            self.assertEqual(ua[0]["question"], "What is the dental insurance limit?")

    @patch.dict(os.environ, {"GEMINI_API_KEY": "test-dummy-value"})
    @patch("app.route_and_answer")
    def test_ask_assistant_logs_not_found_but_not_api_errors(self, mock_route):
        with tempfile.TemporaryDirectory() as tmpdir:
            log_dir = os.path.join(tmpdir, "logs")
            mock_route.return_value = {
                "answer": answer.NOT_FOUND_MESSAGE,
                "citations": [],
                "sources": [],
                "found": False,
                "contains_employee_data": False,
            }
            app.ask_assistant("What is dental cover?", [], client=MagicMock(), user=NON_ADMINS[1], log_dir=log_dir)

            mock_route.side_effect = answer.ServiceUnavailableError("Gemini API error (503).")
            app.ask_assistant("Can I work from home?", [], client=MagicMock(), user=NON_ADMINS[1], log_dir=log_dir)

            unanswered = admin.read_unanswered(HR_ADMIN, log_dir=log_dir)
            self.assertEqual(len(unanswered), 1)
            self.assertEqual(unanswered[0]["question"], "What is dental cover?")

    def test_gitignore_excludes_logs_and_users(self):
        gitignore_path = os.path.join(auth.BASE_DIR, ".gitignore")
        with open(gitignore_path, encoding="utf-8") as f:
            lines = [line.strip() for line in f if line.strip()]
        self.assertIn("logs/", lines)
        self.assertIn("users.json", lines)


if __name__ == "__main__":
    unittest.main()
