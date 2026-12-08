"""The look of the portal's emails: a plain-text message turned into a clean HTML one with the clinic's seal.

Email programs ignore style sheets, so everything is a table with inline styles. The plain text is always
sent as well. Messages never carry names or health information, so nothing private is drawn here.
"""
import io
import os
import re
from html import escape

from PIL import Image, ImageDraw

BASE = os.path.dirname(os.path.abspath(__file__))
NAVY, BLUE, GOLD, INK, MUTED, PAGE = "#0a2260", "#0b3fa8", "#ffcc00", "#16213e", "#5b6785", "#eef1f8"
FONT = "'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif"
URL = re.compile(r"https?://[^\s<>\"]+")
_logo = []


def logo_png():
    """The seal on a white disc with a gold ring, 132 px: small enough for any inbox."""
    if not _logo:
        size = 132
        disc = Image.new("RGBA", (size * 3, size * 3), (0, 0, 0, 0))
        draw = ImageDraw.Draw(disc)
        draw.ellipse((0, 0, size * 3 - 1, size * 3 - 1), fill=GOLD)
        draw.ellipse((9, 9, size * 3 - 10, size * 3 - 10), fill="white")
        with Image.open(os.path.join(BASE, "static", "logo.png")) as seal:
            seal = seal.convert("RGBA").resize((size * 3 - 40, size * 3 - 40), Image.LANCZOS)
            disc.alpha_composite(seal, (20, 20))
        out = io.BytesIO()
        disc.resize((size, size), Image.LANCZOS).save(out, "PNG", optimize=True)
        _logo.append(out.getvalue())
    return _logo[0]


def render(subject, body, src="cid:logo"):
    """HTML for a plain-text email. A web address becomes a button and is also written out below it."""
    link = URL.search(body)
    label = "Reset password" if "reset" in subject.lower() else "Open the portal"
    paragraphs, at = [], None  # the button goes where the address was written
    for block in re.split(r"\n\s*\n", body):
        has_link = bool(link and link.group() in block)
        words = re.sub(r"\s+", " ", block.replace(link.group(), "") if has_link else block).strip()
        if words.endswith(":"):
            words = words[:-1] + "."
        if words:
            paragraphs.append(words)
        if has_link:
            at = len(paragraphs)
    button = fallback = ""
    if link:
        url = escape(link.group(), quote=True)
        button = (f'<table role="presentation" cellpadding="0" cellspacing="0" style="margin:20px 0 22px"><tr>'
                  f'<td bgcolor="{BLUE}" style="border-radius:12px"><a href="{url}" style="display:inline-block;'
                  f'padding:14px 30px;font:700 15.5px/1 {FONT};color:#ffffff;text-decoration:none;border-radius:12px">'
                  f'{label}</a></td></tr></table>')
        fallback = (f'<p style="margin:18px 0 0;font:400 12.5px/1.6 {FONT};color:{MUTED}">If the button does not '
                    f'work, copy this address into your browser:<br><a href="{url}" style="color:{BLUE};'
                    f'word-break:break-all">{url}</a></p>')
    rows = "".join(
        f'<p style="margin:0 0 14px;font:400 15.5px/1.6 {FONT};color:{INK}">{escape(p)}</p>'
        + (button if n == at else "") for n, p in enumerate(paragraphs, 1))
    if at == 0:
        rows = button + rows
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="light"><title>{escape(subject)}</title></head>
<body style="margin:0;padding:0;background:{PAGE}">
<div style="display:none;max-height:0;overflow:hidden;opacity:0">{escape(paragraphs[0] if paragraphs else subject)}</div>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" bgcolor="{PAGE}"><tr><td align="center" style="padding:28px 12px">
<table role="presentation" width="560" cellpadding="0" cellspacing="0" style="width:100%;max-width:560px;background:#ffffff;border-radius:18px;overflow:hidden;box-shadow:0 12px 40px rgba(10,34,96,.12)">
<tr><td align="center" bgcolor="{NAVY}" style="padding:30px 24px 26px;background:{NAVY};background-image:linear-gradient(180deg,#0c2c77,{NAVY})">
<img src="{src}" width="66" height="66" alt="DOrCare" style="display:block;border:0;border-radius:50%">
<div style="margin-top:14px;font:700 19px/1.25 {FONT};color:#ffffff">DOrCare</div>
<div style="margin-top:3px;font:400 13px/1.4 {FONT};color:#c9d4f3">DOrSU Health and Wellness</div></td></tr>
<tr><td height="4" bgcolor="{GOLD}" style="height:4px;line-height:4px;font-size:0">&nbsp;</td></tr>
<tr><td style="padding:34px 36px 30px">
<h1 style="margin:0 0 16px;font:700 22px/1.3 {FONT};color:{NAVY}">{escape(subject)}</h1>
{rows}{fallback}</td></tr>
<tr><td style="padding:0 36px"><div style="border-top:1px solid #e3e8f4"></div></td></tr>
<tr><td style="padding:20px 36px 28px;font:400 12.5px/1.6 {FONT};color:{MUTED}">
Davao Oriental State University, Mati City<br>This is an automatic message. Your records are confidential (RA 10173).</td></tr>
</table></td></tr></table></body></html>"""
