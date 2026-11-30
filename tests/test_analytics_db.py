"""Local SQLite store for recorded runs, and the committed analytics files the UI serves."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from backend.analytics import db

ROOT = Path(__file__).resolve().parents[1]
ANALYTICS = ROOT / "frontend" / "public" / "analytics"


class DatabasePathTests(unittest.TestCase):
    def test_db_path_resolution(self) -> None:
        with mock.patch.dict("os.environ", {db.DB_ENV_VAR: "custom/a.sqlite3"}):
            self.assertEqual(db.db_path(), db.REPOSITORY_ROOT / "custom" / "a.sqlite3")
        with mock.patch.dict("os.environ", {}, clear=True):
            self.assertEqual(db.db_path(), db.REPOSITORY_ROOT / "data" / "analytics.sqlite3")

    def test_reading_a_missing_database_raises_without_creating_it(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            database = Path(temporary) / "analytics.sqlite3"
            with self.assertRaises(db.AnalyticsDatabaseMissing):
                db.latest_run_payload(database)
            self.assertFalse(database.exists())

    def test_url_is_rejected_without_echoing_it(self) -> None:
        url = "scheme://user:not-a-real-password@db.example.invalid/analytics"
        with mock.patch.dict("os.environ", {db.DB_ENV_VAR: url}):
            for call in (db.latest_run_payload, db.init_db):
                with self.assertRaises(db.AnalyticsDatabaseUnavailable) as caught:
                    call()
                self.assertNotIn("not-a-real-password", str(caught.exception))


class CommittedAnalyticsTests(unittest.TestCase):
    def test_index_lists_existing_files_of_the_declared_kind(self) -> None:
        index = json.loads((ANALYTICS / "index.json").read_text(encoding="utf-8"))
        self.assertTrue(index)
        for entry in index:
            with self.subTest(entry["id"]):
                payload = json.loads((ANALYTICS / entry["file"]).read_text(encoding="utf-8"))
                self.assertEqual(payload["kind"], entry["kind"])
                self.assertEqual(payload["schema_version"], "1.0")


if __name__ == "__main__":
    unittest.main()
