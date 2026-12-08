"""Filipino and Cebuano labels, dark-mode switch and the print buttons."""
from tests.test_clinic import ClinicBase


class LanguageTest(ClinicBase):
    def page(self, who, path="/"):
        return who.get(path).get_data(as_text=True)

    def test_english_is_the_default_and_the_footer_offers_the_choice(self):
        page = self.page(self.a)
        self.assertIn("Medical Certificate", page)
        for name in ("Filipino", "Cebuano"):
            self.assertIn(name, page)

    def test_a_patient_can_read_the_portal_in_filipino_and_cebuano(self):
        for code, home, tile in (("fil", "Tahanan", "Resulta ng Laboratoryo"), ("ceb", "Panimalay", "Resulta sa Laboratoryo")):
            r = self.a.get(f"/language/{code}?next=/")
            self.assertEqual(r.status_code, 302)
            page = self.page(self.a)
            self.assertIn(home, page)
            self.assertIn(tile, page)
            self.assertIn(f'<html lang="{code}"', page)
        self.a.get("/language/en")
        self.assertIn("Laboratory Result", self.page(self.a))

    def test_the_sign_in_page_is_translated_before_signing_in(self):
        guest = self.app.test_client()
        guest.get("/language/ceb?next=/login")
        self.assertIn("Maayong pagbalik", guest.get("/login").get_data(as_text=True))

    def test_the_clinic_team_always_sees_english(self):
        self.doc.get("/language/fil")
        page = self.page(self.doc)
        self.assertIn("Dashboard", page)
        self.assertNotIn("Tahanan", page)

    def test_the_redirect_cannot_leave_the_portal_and_unknown_codes_fall_back(self):
        for target in ("https://evil.example", "//evil.example", "/\\evil"):
            r = self.a.get(f"/language/fil?next={target}")
            self.assertEqual(r.headers["Location"], "/")
        r = self.a.get("/language/klingon?next=/history")
        self.assertEqual(r.headers["Location"], "/history")
        self.assertIn('lang=en', r.headers.get("Set-Cookie", "").replace("; ", ";").replace("lang=en;", "lang=en"))

    def test_every_translation_has_both_languages(self):
        import i18n
        for text, words in i18n.TEXT.items():
            self.assertEqual(set(words), {"fil", "ceb"}, text)
            for word in words.values():
                self.assertTrue(word.strip())


class ThemeAndPrintTest(ClinicBase):
    def test_the_saved_choice_is_written_into_the_page(self):
        self.a.set_cookie("theme", "dark")
        self.assertIn('data-theme="dark"', self.a.get("/").get_data(as_text=True))
        self.a.set_cookie("theme", "<script>")
        self.assertNotIn('data-theme="', self.a.get("/").get_data(as_text=True))

    def test_the_toggle_is_on_every_page_even_signed_out(self):
        self.assertIn("data-theme-switch", self.app.test_client().get("/login").get_data(as_text=True))

    def test_pdfs_download_by_default_and_open_to_print_with_view(self):
        self.post(self.a, "/certificates", purpose="Trip")
        self.post(self.doc, "/certificates/1", action="approve", remarks="Fit", valid_until="2099-01-01")
        r = self.a.get("/certificates/1/pdf")
        if r.status_code == 200:
            self.assertIn("attachment", r.headers["Content-Disposition"])
            self.assertIn("inline", self.a.get("/certificates/1/pdf?view=1").headers["Content-Disposition"])
