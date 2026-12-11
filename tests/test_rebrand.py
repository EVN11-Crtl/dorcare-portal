import os
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import create_app

OLD = """
CREATE TABLE users(id INTEGER PRIMARY KEY, email TEXT UNIQUE NOT NULL, password TEXT NOT NULL, name TEXT NOT NULL,
 id_number TEXT, role TEXT NOT NULL, license TEXT DEFAULT '', active INTEGER DEFAULT 1, course TEXT DEFAULT '',
 department TEXT DEFAULT '', verified INTEGER DEFAULT 0, created TEXT);
CREATE UNIQUE INDEX users_idno ON users(lower(id_number));
CREATE TABLE school_records(id_number TEXT, last_name TEXT);
INSERT INTO users(id,email,password,name,id_number,role,course) VALUES
 (1,'admin@t.test','x','Admin','A-1','admin',''),(2,'s@t.test','x','Stu','2026-1','student','BSIT'),
 (3,'i@t.test','x','Inst','I-1','instructor',''),(4,'f@t.test','x','Staff','F-1','staff','');
INSERT INTO school_records VALUES('2026-1','Stu');
"""


class LegacyTest(unittest.TestCase):
    def test_a_school_database_becomes_an_elderly_care_database(self):
        with tempfile.TemporaryDirectory() as tmp:
            con = sqlite3.connect(os.path.join(tmp, "portal.db"))
            con.executescript(OLD)
            con.commit()
            con.close()
            create_app({"DATA_DIR": tmp, "TESTING": True})
            con = sqlite3.connect(os.path.join(tmp, "portal.db"))
            columns = {r[1] for r in con.execute("PRAGMA table_info(users)")}
            self.assertIn("member_no", columns)
            self.assertFalse(columns & {"id_number", "course", "department", "verified"})
            tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertNotIn("school_records", tables)
            self.assertTrue({"reminders", "reminder_doses"} <= tables)
            rows = {r[0]: (r[1], r[2]) for r in con.execute("SELECT id, role, member_no FROM users")}
            self.assertEqual(rows[1], ("admin", "EC-00001"))
            self.assertEqual(rows[2], ("senior", "EC-00002"))
            self.assertEqual(rows[3], ("senior", "EC-00003"))
            self.assertEqual(rows[4], ("senior", "EC-00004"))
            con.close()
            create_app({"DATA_DIR": tmp, "TESTING": True})


if __name__ == "__main__":
    unittest.main()
