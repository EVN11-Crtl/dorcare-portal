"""Digital clinic ID card with QR code, and server-side QR reading."""
import functools
import io
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageOps

from certificates import qr_image

PREFIX = "DORSU-ID:"
LOGO = Path(__file__).with_name("static") / "logo.png"


@functools.lru_cache(maxsize=64)  # a font file is read once, not for every line of every card
def font(size, bold=False):
    names = ("DejaVuSans-Bold.ttf", "arialbd.ttf") if bold else ("DejaVuSans.ttf", "arial.ttf")
    for name in names:  # Linux, then Windows
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            pass
    return ImageFont.load_default(size=size)


def qr_png(token):
    out = io.BytesIO()
    qr_image(PREFIX + token).save(out, "PNG")
    out.seek(0)
    return out


WIDTH, HEIGHT = 720, 920
GOLD, DEEP, LIGHT = (255, 204, 0), (10, 34, 96), (22, 76, 184)


def card_image(user):
    # background: blue gradient with a soft ring
    ramp = Image.linear_gradient("L").resize((WIDTH, int(HEIGHT * 0.62)))
    mask = Image.new("L", (WIDTH, HEIGHT), 255)
    mask.paste(ramp, (0, 0))
    card = Image.composite(Image.new("RGB", (WIDTH, HEIGHT), DEEP), Image.new("RGB", (WIDTH, HEIGHT), LIGHT), mask)
    d = ImageDraw.Draw(card, "RGBA")
    d.ellipse((520, -120, 840, 200), outline=(255, 255, 255, 20), width=46)

    # header with the university seal
    with Image.open(LOGO) as seal:
        seal = seal.convert("RGBA").resize((112, 112), Image.LANCZOS)
    card.paste(seal, (32, 28), seal)
    d.text((164, 66), "DOrSU Clinic ID", font=font(34, True), fill="white", anchor="lm")
    d.text((164, 108), "Health Services Unit", font=font(24), fill=(255, 255, 255, 190), anchor="lm")
    d.line((40, 150, WIDTH - 40, 150), fill=(255, 255, 255, 50), width=2)

    # photo or initial, in a gold circle
    size = 132
    if user["photo"]:
        face = ImageOps.fit(Image.open(io.BytesIO(user["photo"])).convert("RGB"), (size, size))
    else:
        face = Image.new("RGB", (size, size), (232, 238, 251))
        ImageDraw.Draw(face).text((size // 2, size // 2), (user["name"][:1] or "?").upper(),
                                  font=font(66, True), fill=(11, 63, 168), anchor="mm")
    circle = Image.new("L", (size * 4, size * 4), 0)
    ImageDraw.Draw(circle).ellipse((0, 0, size * 4 - 1, size * 4 - 1), fill=255)
    card.paste(face, (40, 176), circle.resize((size, size), Image.LANCZOS))
    d.ellipse((36, 172, 44 + size, 180 + size), outline=GOLD, width=6)

    def line(text, y, points, bold=False, fill="white"):
        while points > 18 and d.textlength(text, font=font(points, bold)) > 480:
            points -= 2
        while len(text) > 4 and d.textlength(text, font=font(points, bold)) > 480:
            text = text[:-2] + "…"
        d.text((200, y), text, font=font(points, bold), fill=fill, anchor="lm")

    line(user["name"], 212, 36, True)
    line(f"{user['role'].title()}  ·  ID {user['id_number']}", 256, 25, fill=(255, 255, 255, 220))
    study = user["course"] or user["department"]
    if study:
        line(study, 292, 23, fill=(255, 255, 255, 200))

    # QR code on a white tile with gold corner brackets
    left, top, tile = 130, 370, 460
    d.rounded_rectangle((left, top, left + tile, top + tile), radius=32, fill="white")
    card.paste(qr_image(PREFIX + user["qr_token"]).resize((420, 420), Image.NEAREST), (left + 20, top + 20))
    for x, dx in ((left - 28, 1), (left + tile + 28, -1)):
        for y, dy in ((top - 28, 1), (top + tile + 28, -1)):
            d.line([(x, y + dy * 62), (x, y), (x + dx * 62, y)], fill=GOLD, width=10, joint="curve")
    return card


def card_png(user):
    card = card_image(user).convert("RGBA")
    corners = Image.new("L", card.size, 0)
    ImageDraw.Draw(corners).rounded_rectangle((0, 0, WIDTH - 1, HEIGHT - 1), radius=48, fill=255)
    card.putalpha(corners)
    out = io.BytesIO()
    card.save(out, "PNG")
    out.seek(0)
    return out


def card_pdf(user):
    """The same card on its own page, 90 mm wide."""
    out = io.BytesIO()
    image = Image.new("RGB", (WIDTH, HEIGHT), "white")
    with Image.open(card_png(user)) as card:
        image.paste(card, (0, 0), card)
    image.save(out, "PDF", resolution=WIDTH / (90 / 25.4), quality=95)
    out.seek(0)
    return out


def decode(stream):
    """Return the text of a QR code in an uploaded image or camera frame, or ''."""
    with Image.open(stream) as im:
        if im.width * im.height > 64_000_000:
            return ""
        im = ImageOps.exif_transpose(im).convert("L")
        im.thumbnail((1600, 1600))
        gray = np.array(im)
    # the ArUco-based detector reads far more codes; the standard one is a backup
    detectors = [cv2.QRCodeDetectorAruco(), cv2.QRCodeDetector()]
    padded = cv2.copyMakeBorder(gray, 40, 40, 40, 40, cv2.BORDER_CONSTANT, value=255)
    for candidate in (gray, padded,
                      cv2.resize(padded, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA),
                      cv2.threshold(padded, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1]):
        for detector in detectors:
            text = detector.detectAndDecode(candidate)[0]
            if text:
                return text
    return ""
