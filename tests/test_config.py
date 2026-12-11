import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tharos.config import load_env


class ConfigEnvironmentTests(unittest.TestCase):
    def test_environment_only_config(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(
            os.environ, {"TELEGRAM_BOT_TOKEN": "synthetic-token", "OWNER_CHAT_ID": "123"}, clear=True
        ):
            values = load_env(Path(tmp) / ".env")
            self.assertEqual(values["TELEGRAM_BOT_TOKEN"], "synthetic-token")
            self.assertEqual(values["OWNER_CHAT_ID"], "123")

    def test_explicit_empty_override_and_unrelated_variables(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(
            os.environ, {"CLAUDE_MODEL": "", "CUSTOM_SETTING": "override", "UNRELATED_SECRET": "synthetic"}, clear=True
        ):
            path = Path(tmp) / ".env"
            path.write_text("CLAUDE_MODEL=old\nCUSTOM_SETTING=original\n", encoding="utf-8")
            values = load_env(path)
            self.assertEqual(values["CLAUDE_MODEL"], "")
            self.assertEqual(values["CUSTOM_SETTING"], "override")
            self.assertNotIn("UNRELATED_SECRET", values)
