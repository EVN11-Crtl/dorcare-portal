"""The cloud database layer. These need no database server."""
import os, tempfile, unittest
from unittest import mock

from test_portal import PortalBase
import app as app_module
import database


class DatabaseTest(unittest.TestCase):
    def test_queries_are_adapted_for_postgresql(self):
        t = database.translate
        self.assertEqual(t("SELECT * FROM users WHERE id=?"), ("SELECT * FROM users WHERE id=%s", False))
        self.assertEqual(t("SELECT 1 FROM logs WHERE action LIKE 'Changed name from %'")[0],
                         "SELECT 1 FROM logs WHERE action ILIKE 'Changed name from %%'")
        self.assertEqual(t("name LIKE ? OR x='is it? LIKE %'")[0],
                         "name ILIKE %s ESCAPE '' OR x='is it? LIKE %%'")
        self.assertEqual(t("INSERT OR IGNORE INTO attendance(a) VALUES(?)"),
                         ("INSERT INTO attendance(a) VALUES(%s) ON CONFLICT DO NOTHING RETURNING id", True))
        self.assertEqual(t("INSERT INTO sessions(sid) VALUES(?)"), ("INSERT INTO sessions(sid) VALUES(%s)", False))

    def test_rows_read_like_sqlite_rows(self):
        row = database.Row(["id", "name"], (7, "Ana"))
        self.assertEqual((row["name"], row[0], list(row), row.keys()), ("Ana", 7, [7, "Ana"], ["id", "name"]))
        self.assertEqual(dict(row, extra=1), {"id": 7, "name": "Ana", "extra": 1})
        with self.assertRaises(IndexError):
            row["missing"]

    def test_connection_string_gets_the_password_safely(self):
        shown = "postgresql://postgres.abc:[YOUR-PASSWORD]@aws-0-ap-southeast-1.pooler.supabase.com:5432/postgres"
        self.assertEqual(database.build_url(shown, "p@ss:w/rd #1"),
                         "postgresql://postgres.abc:p%40ss%3Aw%2Frd%20%231@"
                         "aws-0-ap-southeast-1.pooler.supabase.com:5432/postgres?sslmode=require")
        for bad in (shown.replace(":5432", ":6543"), "https://abc.supabase.co", ""):
            with self.assertRaises(ValueError):
                database.build_url(bad, "x")

    def test_saved_setting(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(database.SETTING, None)
            self.assertEqual(database.saved_url(folder), "")
            with open(os.path.join(folder, "db.env"), "w") as f:
                f.write(f"{database.SETTING}=postgresql://u:p@h:5432/d?sslmode=require\n")
            self.assertEqual(database.saved_url(folder), "postgresql://u:p@h:5432/d?sslmode=require")

    def test_every_local_column_exists_in_the_cloud_schema(self):
        import re, sqlite3
        with tempfile.TemporaryDirectory() as folder:
            app_module.create_app({"DATA_DIR": folder, "TESTING": True})
            con = sqlite3.connect(os.path.join(folder, "portal.db"))
            local = {name: {r[1] for r in con.execute(f"PRAGMA table_info({name})")}
                     for (name,) in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            con.close()
        with open(database.SCHEMA_FILE, encoding="utf-8") as f:
            script = f.read()
        cloud = {m.group(1): m.group(2) for m in
                 re.finditer(r"CREATE TABLE IF NOT EXISTS portal\.(\w+)\((.*?)\);", script, re.S)}
        self.assertEqual(set(local), set(cloud))
        for table, columns in local.items():
            for column in columns:
                self.assertRegex(cloud[table], rf"(^|,)\s*{column} ", f"{table}.{column}")
            self.assertIn(f"ALTER TABLE portal.{table} ENABLE ROW LEVEL SECURITY", script)


class LocalByDefaultTest(PortalBase):
    def test_tests_and_new_installs_use_the_local_file(self):
        self.assertFalse(self.app.extensions["database"].cloud)
        self.assertNotIn(b"Supabase", self.app.test_client().get("/register").data)


if __name__ == "__main__":
    unittest.main()
