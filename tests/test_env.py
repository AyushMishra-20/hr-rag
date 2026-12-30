"""Isolated offline tests for .env loading with python-dotenv (independent of any real .env)."""
import importlib
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import app  # noqa: E402
import common  # noqa: E402


class TestDotenvSupport(unittest.TestCase):
    def test_load_env_reads_temp_file_when_unset(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            env_path = os.path.join(tmpdir, ".env")
            with open(env_path, "w", encoding="utf-8") as f:
                f.write("GEMINI_API_KEY=temp-dotenv-value\n")

            with patch.dict(os.environ, {}, clear=True):
                loaded = common.load_env(dotenv_path=env_path)
                self.assertTrue(loaded)
                self.assertEqual(os.getenv("GEMINI_API_KEY"), "temp-dotenv-value")

    def test_load_env_does_not_override_existing_env_var(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            env_path = os.path.join(tmpdir, ".env")
            with open(env_path, "w", encoding="utf-8") as f:
                f.write("GEMINI_API_KEY=from-dotenv\n")

            with patch.dict(os.environ, {"GEMINI_API_KEY": "from-shell-env"}, clear=True):
                common.load_env(dotenv_path=env_path)
                self.assertEqual(os.getenv("GEMINI_API_KEY"), "from-shell-env")

    def test_load_env_missing_file_returns_false(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            missing = os.path.join(tmpdir, ".env")
            with patch.dict(os.environ, {}, clear=True):
                self.assertFalse(common.load_env(dotenv_path=missing))
                self.assertIsNone(os.getenv("GEMINI_API_KEY"))

    def test_precedence_env_over_dotenv_over_streamlit_secrets(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            env_path = os.path.join(tmpdir, ".env")
            with open(env_path, "w", encoding="utf-8") as f:
                f.write("GEMINI_API_KEY=from-dotenv\n")

            # No shell env, .env present, secrets present -> .env wins over secrets.
            with patch.dict(os.environ, {}, clear=True):
                common.load_env(dotenv_path=env_path)
                app.sync_gemini_key_from_secrets({"GEMINI_API_KEY": "from-secrets"})
                self.assertEqual(os.getenv("GEMINI_API_KEY"), "from-dotenv")

            # Shell env present, .env present, secrets present -> shell env wins over both.
            with patch.dict(os.environ, {"GEMINI_API_KEY": "from-shell"}, clear=True):
                common.load_env(dotenv_path=env_path)
                app.sync_gemini_key_from_secrets({"GEMINI_API_KEY": "from-secrets"})
                self.assertEqual(os.getenv("GEMINI_API_KEY"), "from-shell")

            # Neither shell env nor .env -> Streamlit secrets fallback works.
            missing = os.path.join(tmpdir, "missing.env")
            with patch.dict(os.environ, {}, clear=True):
                common.load_env(dotenv_path=missing)
                app.sync_gemini_key_from_secrets({"GEMINI_API_KEY": "from-secrets"})
                self.assertEqual(os.getenv("GEMINI_API_KEY"), "from-secrets")

    def test_common_reload_calls_load_dotenv_before_reading_use_gemini(self):
        def fake_load_dotenv(dotenv_path=None, override=None):
            os.environ["GEMINI_API_KEY"] = "reloaded-dummy-value"
            return True

        with patch.dict(os.environ, {}, clear=True):
            with patch("dotenv.load_dotenv", side_effect=fake_load_dotenv) as mock_load:
                importlib.reload(common)
                mock_load.assert_called_once_with(
                    dotenv_path=common.ENV_PATH, override=False
                )
                self.assertTrue(common.USE_GEMINI)

        # Restore common module cleanly without depending on any real .env.
        with patch("dotenv.load_dotenv", return_value=False):
            importlib.reload(common)

    def test_requirements_env_example_and_gitignore(self):
        req_path = os.path.join(common.BASE_DIR, "requirements.txt")
        with open(req_path, encoding="utf-8") as f:
            packages = [line.strip().lower() for line in f if line.strip()]
        self.assertIn("python-dotenv", packages)

        example_path = os.path.join(common.BASE_DIR, ".env.example")
        self.assertTrue(os.path.exists(example_path))
        with open(example_path, encoding="utf-8") as f:
            content = f.read()
        self.assertIn("GEMINI_API_KEY=your-gemini-api-key", content)

        gitignore_path = os.path.join(common.BASE_DIR, ".gitignore")
        with open(gitignore_path, encoding="utf-8") as f:
            lines = [line.strip() for line in f if line.strip()]
        self.assertIn(".env", lines)
        self.assertNotIn(".env.example", lines)


if __name__ == "__main__":
    unittest.main()
