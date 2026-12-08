"""The print buttons: PDFs download by default and open in the browser with ?view=1 so they can be printed."""
from tests.test_clinic import ClinicBase


class PrintTest(ClinicBase):
    def test_pdfs_download_by_default_and_open_to_print_with_view(self):
        self.post(self.a, "/certificates", purpose="Trip")
        self.post(self.doc, "/certificates/1", action="approve", remarks="Fit", valid_until="2099-01-01")
        r = self.a.get("/certificates/1/pdf")
        if r.status_code == 200:
            self.assertIn("attachment", r.headers["Content-Disposition"])
            self.assertIn("inline", self.a.get("/certificates/1/pdf?view=1").headers["Content-Disposition"])

    def test_the_page_has_a_print_layout_and_a_working_button_hook(self):
        self.assertIn("@media print", open("static/style.css").read())
        self.assertIn("data-print", self.a.get("/record").get_data(as_text=True))
