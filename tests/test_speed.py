"""The things that keep the portal quick: compression, browser caching, indexes and short pages."""
import gzip
import io
import os
import re
import sys
import unittest

from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_portal import PortalBase  # noqa: E402  (a made-up clinic with accounts to sign in with)

import database  # noqa: E402
import security  # noqa: E402

GZIP = {"Accept-Encoding": "gzip"}


class DeliveryTest(PortalBase):
    def test_style_sheet_is_compressed_and_kept_by_the_browser(self):
        c = self.app.test_client()
        link = re.search(r'href="(/static/style\.css\?v=\w+)"', c.get("/login").get_data(as_text=True)).group(1)
        r = c.get(link, headers=GZIP)
        self.assertEqual(r.headers["Content-Encoding"], "gzip")
        self.assertIn("immutable", r.headers["Cache-Control"])
        self.assertEqual(gzip.decompress(r.data), c.get("/static/style.css").data)
        again = c.get(link, headers={**GZIP, "If-None-Match": r.headers["ETag"]})
        self.assertEqual(again.status_code, 304)

    def test_a_wrong_or_missing_fingerprint_is_not_kept_for_a_year(self):
        c = self.app.test_client()
        for path in ("/static/style.css", "/static/style.css?v=0000000000"):
            self.assertNotIn("immutable", c.get(path).headers.get("Cache-Control", ""))

    def test_pages_are_compressed_only_when_it_is_safe(self):
        c = self.app.test_client()
        r = c.get("/login", headers=GZIP)
        self.assertEqual((r.headers["Content-Encoding"], r.headers["Cache-Control"]), ("gzip", "no-store"))
        self.assertIn(b"<form", gzip.decompress(r.data))
        self.assertNotIn("Content-Encoding", c.get("/login?q=x", headers=GZIP).headers)  # BREACH
        self.assertNotIn("Content-Encoding", c.get("/login").headers)  # the browser did not ask


class DatabaseSpeedTest(PortalBase):
    def test_every_index_is_there_for_both_databases(self):
        with self.app.app_context():
            con = self.app.extensions["database"].connect()
            have = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='index'")}
            columns = {r[1] for r in con.execute("PRAGMA table_info(users)")}
            mode = con.execute("PRAGMA journal_mode").fetchone()[0]
            con.close()
        with open(database.SCHEMA_FILE, encoding="utf-8") as f:
            cloud = f.read()
        for name, _ in database.INDEXES:
            self.assertIn(name, have)
            self.assertIn(f"EXISTS {name} ON portal.", cloud)
        self.assertEqual(mode, "wal")
        # a new column in users must be added to the sign-in check too
        self.assertEqual(columns - set(security.ACCOUNT), {"photo", "signature"})


class ShortPageTest(PortalBase):
    def rows(self, sql, values):
        with self.app.app_context():
            con = self.app.extensions["database"].connect()
            with con:
                for value in values:
                    con.execute(sql, value)
            con.close()

    def test_long_lists_come_in_pages_and_nothing_is_lost(self):
        self.rows("INSERT INTO certs(user_id,purpose,created) SELECT id, ?, '2026-01-01 08:00:00' FROM users "
                  "WHERE email='a@t.test'", [(f"purpose {n}",) for n in range(60)])
        seen = []
        for page in (1, 2):
            html = self.a.get(f"/certificates?page={page}").get_data(as_text=True)
            self.assertIn(f"60 found · page {page} of 2", html)
            seen += re.findall(r"purpose \d+", html)
        self.assertEqual(sorted(seen), sorted(f"purpose {n}" for n in range(60)))
        self.assertIn("page 2 of 2", self.a.get("/certificates?page=99").get_data(as_text=True))

    def test_users_page_comes_in_pages_and_search_still_covers_everyone(self):
        self.rows("INSERT INTO users(email,password,name,id_number,role,qr_token) VALUES(?,'x',?,?,'student',?)",
                  [(f"p{n}@t.test", f"Zed {n:03d}", f"Z-{n}", f"q{n}") for n in range(60)])
        first = self.admin.get("/admin?role=student").get_data(as_text=True)
        self.assertIn("page 1 of 2", first)
        self.assertIn("/admin?page=2&amp;role=student", first)
        self.assertNotIn("Zed 059", first)
        self.assertIn("Zed 059", self.admin.get("/admin?q=Zed+059").get_data(as_text=True))

    def test_menu_photo_is_small_and_id_card_still_has_the_full_one(self):
        picture = io.BytesIO()
        Image.new("RGB", (900, 700), (200, 30, 30)).save(picture, "JPEG")
        picture.seek(0)
        self.post(self.a, "/account", action="photo", photo=(picture, "me.jpg"))
        link = re.search(r'src="(/photo/\d+\?s=small)"', self.a.get("/").get_data(as_text=True)).group(1)
        for path, size in ((link, (96, 96)), (link.split("?")[0], (400, 400))):
            with Image.open(io.BytesIO(self.a.get(path).data)) as im:
                self.assertEqual(im.size, size)
        with Image.open(io.BytesIO(self.a.get("/id/card.png").data)) as card:
            red, green, _ = card.convert("RGB").getpixel((106, 242))  # inside the photo circle
        self.assertGreater(red - green, 100)


if __name__ == "__main__":
    unittest.main()
