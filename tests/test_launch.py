import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import create_app


class LaunchTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.app = create_app({"DATA_DIR": self.tmp.name, "TESTING": True, "BASE_URL": "https://kalinga.example"})
        self.c = self.app.test_client()

    def tearDown(self):
        self.tmp.cleanup()

    def test_public_pages_have_meta_and_social_preview(self):
        for path in ("/", "/privacy", "/terms", "/login", "/register"):
            html = self.c.get(path).get_data(as_text=True)
            self.assertIn('name="description"', html, path)
            self.assertIn('property="og:image" content="https://kalinga.example/static/social.png', html, path)
            self.assertIn('rel="canonical"', html, path)

    def test_terms_robots_sitemap_favicon(self):
        self.assertIn("Terms of Use", self.c.get("/terms").get_data(as_text=True))
        robots = self.c.get("/robots.txt")
        self.assertEqual(robots.mimetype, "text/plain")
        self.assertIn("Sitemap: https://kalinga.example/sitemap.xml", robots.get_data(as_text=True))
        site = self.c.get("/sitemap.xml").get_data(as_text=True)
        self.assertIn("https://kalinga.example/terms", site)
        self.assertNotIn("/login", site)
        self.assertEqual(self.c.get("/favicon.ico").status_code, 200)

    def test_only_public_pages_may_be_indexed(self):
        self.assertEqual(self.c.get("/terms").headers["X-Robots-Tag"], "index, follow")
        self.assertEqual(self.c.get("/login").headers["X-Robots-Tag"], "noindex, nofollow")

    def test_custom_404(self):
        r = self.c.get("/no-such-page")
        self.assertEqual(r.status_code, 404)
        html = r.get_data(as_text=True)
        self.assertIn("We cannot find that page", html)
        self.assertIn("Back to home", html)

    def test_cookie_notice_shows_once(self):
        self.assertIn('class="cookie"', self.c.get("/").get_data(as_text=True))
        self.assertNotIn("Set-Cookie", self.c.get("/").headers)
        r = self.c.get("/cookies/ok?next=/terms")
        self.assertEqual((r.status_code, r.headers["Location"]), (302, "/terms"))
        self.assertNotIn('class="cookie"', self.c.get("/").get_data(as_text=True))

    def test_honeypot_stops_bots_quietly(self):
        page = self.c.get("/register").get_data(as_text=True)
        token = page.split('name="csrf" value="')[1].split('"')[0]
        r = self.c.post("/register", data={"csrf": token, "company_site": "http://spam.example", "name": "Bot Bot",
                                           "role": "senior", "email": "bot@example.com",
                                           "password": "some unrelated words here", "consent": "1"})
        self.assertEqual(r.status_code, 302)
        with self.app.app_context():
            n = self.app.extensions["database"].connect().execute("SELECT COUNT(*) n FROM users").fetchone()["n"]
        self.assertEqual(n, 0)

    def test_public_visits_are_counted_without_personal_data(self):
        self.c.get("/", headers={"User-Agent": "Mozilla/5.0 Safari"})
        self.c.get("/", headers={"User-Agent": "Googlebot/2.1"})
        with self.app.app_context():
            rows = self.app.extensions["database"].connect().execute("SELECT path, n FROM page_views").fetchall()
        self.assertEqual([(r["path"], r["n"]) for r in rows], [("/", 1)])


if __name__ == "__main__":
    unittest.main()
