"""Filipino and Cebuano labels for patients.

Only the words a patient sees around the portal are translated: the menu, the home page, the sign-in page
and the footer. Anything not in the table stays in English, so a missing word never breaks a page. The
choice is a cookie (it works before signing in too). The clinic team always sees English.
The translations are a first draft: have a Filipino and a Cebuano speaker at the clinic read them.
"""
from flask import redirect, request
from jinja2 import pass_context

LANGUAGES = {"en": "English", "fil": "Filipino", "ceb": "Cebuano"}

TEXT = {
    "Home": {"fil": "Tahanan", "ceb": "Panimalay"},
    "e-Prescription": {"fil": "e-Reseta", "ceb": "e-Reseta"},
    "e-Rx": {"fil": "e-Reseta", "ceb": "e-Reseta"},
    "AI Reader": {"fil": "AI Reader", "ceb": "AI Reader"},
    "Laboratory Result": {"fil": "Resulta ng Laboratoryo", "ceb": "Resulta sa Laboratoryo"},
    "Laboratory": {"fil": "Laboratoryo", "ceb": "Laboratoryo"},
    "Medical Certificate": {"fil": "Sertipikong Medikal", "ceb": "Medikal nga Sertipiko"},
    "Certificate": {"fil": "Sertipiko", "ceb": "Sertipiko"},
    "Health Chat": {"fil": "Usapang Pangkalusugan", "ceb": "Istorya sa Panglawas"},
    "Chat": {"fil": "Chat", "ceb": "Chat"},
    "History": {"fil": "Kasaysayan", "ceb": "Kasaysayan"},
    "Notifications": {"fil": "Mga Abiso", "ceb": "Mga Pahibalo"},
    "Account": {"fil": "Account", "ceb": "Account"},
    "Sign out": {"fil": "Mag-sign out", "ceb": "Mag-sign out"},
    "Consultations": {"fil": "Mga Konsultasyon", "ceb": "Mga Konsultasyon"},
    "My health record": {"fil": "Aking talaan ng kalusugan", "ceb": "Akong rekord sa panglawas"},
    "My submissions": {"fil": "Aking mga isinumite", "ceb": "Akong mga gipadala"},
    "My QR ID": {"fil": "Aking QR ID", "ceb": "Akong QR ID"},
    "Hello": {"fil": "Kumusta", "ceb": "Kumusta"},
    "Prescriptions the clinic doctor wrote for you": {
        "fil": "Mga reseta na isinulat para sa iyo ng doktor ng klinika",
        "ceb": "Mga reseta nga gisulat sa doktor sa klinika para nimo"},
    "Upload a paper prescription and the AI reads it": {
        "fil": "Mag-upload ng papel na reseta at babasahin ito ng AI",
        "ceb": "Pag-upload og papel nga reseta ug basahon kini sa AI"},
    "Send a Laboratory Result to the clinic": {
        "fil": "Magpadala ng resulta ng laboratoryo sa klinika",
        "ceb": "Pagpadala og resulta sa laboratoryo ngadto sa klinika"},
    "Request a Medical Certificate": {"fil": "Humiling ng sertipikong medikal", "ceb": "Mohangyo og medikal nga sertipiko"},
    "What the clinic wrote down at your visits": {
        "fil": "Ang isinulat ng klinika sa iyong mga pagbisita",
        "ceb": "Unsa ang gisulat sa klinika sa imong mga pagbisita"},
    "Everything the clinic has for you, in one place": {
        "fil": "Lahat ng nasa klinika tungkol sa iyo, sa isang lugar",
        "ceb": "Tanan nga anaa sa klinika bahin nimo, sa usa ka dapit"},
    "Ask the AI assistant or request a doctor": {
        "fil": "Magtanong sa AI assistant o humiling ng doktor",
        "ceb": "Pangutana sa AI assistant o mohangyo og doktor"},
    "Nothing sent yet. Pick one of the options above to get started.": {
        "fil": "Wala ka pang naipapadala. Pumili ng isa sa mga opsyon sa itaas para magsimula.",
        "ceb": "Wala pa kay napadala. Pili og usa sa mga kapilian sa ibabaw aron magsugod."},
    "Privacy Notice": {"fil": "Paunawa sa Privacy", "ceb": "Pahibalo sa Privacy"},
    "Report a problem": {"fil": "Mag-ulat ng problema", "ceb": "Mo-report og problema"},
    "Dark mode": {"fil": "Madilim na mode", "ceb": "Ngitngit nga mode"},
    "Light mode": {"fil": "Maliwanag na mode", "ceb": "Hayag nga mode"},
    "Language": {"fil": "Wika", "ceb": "Pinulongan"},
    "Welcome back": {"fil": "Maligayang pagbabalik", "ceb": "Maayong pagbalik"},
    "Sign in to your clinic account.": {"fil": "Mag-sign in sa iyong account sa klinika.", "ceb": "Mag-sign in sa imong account sa klinika."},
    "Email": {"fil": "Email", "ceb": "Email"},
    "Password": {"fil": "Password", "ceb": "Password"},
    "Show": {"fil": "Ipakita", "ceb": "Ipakita"},
    "Sign in": {"fil": "Mag-sign in", "ceb": "Mag-sign in"},
    "New here?": {"fil": "Bago ka ba rito?", "ceb": "Bag-o ka ra dinhi?"},
    "Create an account": {"fil": "Gumawa ng account", "ceb": "Paghimo og account"},
    "Forgot your password?": {"fil": "Nakalimutan ang password?", "ceb": "Nakalimot sa password?"},
    "Back to the home page": {"fil": "Bumalik sa home page", "ceb": "Balik sa home page"},
}


def chosen(cookie):
    return cookie if cookie in ("fil", "ceb") else "en"


def translate(text, lang):
    return TEXT.get(text, {}).get(lang, text)


def safe_next(value):
    value = (value or "").strip()
    if not value.startswith("/") or value.startswith("//") or "\\" in value or len(value) > 200:
        return "/"
    return value


def register(app, h):
    from flask import g

    def language():
        """The language for this page. The clinic team always reads English."""
        u = g.get("user")
        if u and u["role"] in h.desk_roles:
            return "en"
        return chosen(request.cookies.get("lang"))

    @pass_context  # a context filter is never folded away when a template is compiled, so each page is translated for its reader
    def t(context, text):
        return translate(text, language())

    app.add_template_filter(t, "t")
    app.jinja_env.globals["page_language"] = language
    app.jinja_env.globals["LANGUAGES"] = LANGUAGES

    @app.route("/language/<code>")
    def set_language(code):
        if code not in LANGUAGES:
            code = "en"
        response = redirect(safe_next(request.args.get("next")))
        response.set_cookie("lang", code, max_age=31536000, samesite="Lax", secure=request.is_secure, path="/")
        return response
