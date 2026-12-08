"""Certificate PDF with an optional e-signature and a verification QR code."""
import io
from pathlib import Path

import cv2
from PIL import Image
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import ImageReader, simpleSplit
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas

LOGO = str(Path(__file__).with_name("static") / "logo.png")


def draw_logo(c, page_height):
    """The clinic logo at the left of a PDF heading."""
    c.drawImage(LOGO, 55, page_height - 96, 62, 62, mask="auto")


def qr_image(text):
    code = cv2.QRCodeEncoder_create().encode(text)
    img = Image.fromarray(code)
    img = img.resize((img.width * 8, img.height * 8), Image.NEAREST)
    framed = Image.new("L", (img.width + 64, img.height + 64), 255)
    framed.paste(img, (32, 32))
    return framed


def wrap(text, width):
    """Lines no wider than the page, also when one "word" is wider than that."""
    for line in simpleSplit(text, "Helvetica", 11, width) or [""]:
        while stringWidth(line, "Helvetica", 11) > width:
            used = 0
            for cut, letter in enumerate(line):
                used += stringWidth(letter, "Helvetica", 11)
                if used > width:
                    break
            yield line[:cut]
            line = line[cut:]
        yield line


def body(data):
    """The certificate text as paragraphs of wrapped lines."""
    texts = [f"This is to certify that {data['patient']} (ID No. {data['id_number']}) "
             "was evaluated by the University Health Services Unit.",
             *(["Course: " + data["course"]] if data.get("course") else []),  # not on older certificates
             "Purpose: " + data["purpose"],
             "Findings and remarks:\n" + (data["findings"] or "None recorded."),
             "Valid until: " + data["valid_until"]]
    width = A4[0] - 120
    return [[line for block in text.splitlines() for line in wrap(block, width)] for text in texts]


def fits(data):
    """True if the text ends above the signature and QR code."""
    height = sum(16 * len(lines) + 10 for lines in body(data))
    return A4[1] - 210 - height >= 240


def build_pdf(data, signature_png, verify_url):
    out = io.BytesIO()
    c = canvas.Canvas(out, pagesize=A4)
    w, h = A4
    c.setTitle("Medical Certificate " + data["number"])
    draw_logo(c, h)
    c.setFont("Helvetica-Bold", 13)
    c.drawCentredString(w / 2, h - 70, "DAVAO ORIENTAL STATE UNIVERSITY")
    c.setFont("Helvetica", 11)
    c.drawCentredString(w / 2, h - 86, "Health Services Unit, Mati City, Davao Oriental")
    c.line(60, h - 100, w - 60, h - 100)
    c.setFont("Helvetica-Bold", 18)
    c.drawCentredString(w / 2, h - 140, "MEDICAL CERTIFICATE")
    c.setFont("Helvetica", 10)
    c.drawRightString(w - 60, h - 170, f"No. {data['number']}    Date issued: {data['issued']}")

    y = h - 210
    c.setFont("Helvetica", 11)
    for lines in body(data):
        for line in lines:
            c.drawString(60, y, line)
            y -= 16
        y -= 10

    if signature_png:
        c.drawImage(ImageReader(io.BytesIO(signature_png)), w - 240, 175, 170, 60,
                    preserveAspectRatio=True, mask="auto")
    else:  # room above the line to sign by hand
        c.setFont("Helvetica", 8)
        c.drawCentredString(w - 155, 130, "Not digitally signed")
    c.line(w - 250, 172, w - 60, 172)
    c.setFont("Helvetica-Bold", 11)
    c.drawCentredString(w - 155, 157, data["doctor"])
    c.setFont("Helvetica", 9)
    c.drawCentredString(w - 155, 144, "License No. " + data["license"])

    c.drawImage(ImageReader(qr_image(verify_url)), 55, 100, 105, 105)
    c.setFont("Helvetica", 8)
    c.drawString(60, 90, "Scan to check that this certificate is genuine and still valid:")
    c.drawString(60, 78, verify_url)
    c.save()
    out.seek(0)
    return out
