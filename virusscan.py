import glob
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zlib

SETTING = "PORTAL_SCANNER"
ACTIVE = re.compile(rb"/(JavaScript|Launch|EmbeddedFile|EmbeddedFiles|RichMedia|ImportData)(?![A-Za-z0-9])")
ENCRYPTED = re.compile(rb"/Encrypt(?![A-Za-z0-9])")
MOST_PER_STREAM, MOST_UNPACKED, MOST_STREAMS = 8 * 1024 * 1024, 200 * 1024 * 1024, 20_000
STEP = 4096


def plain_names(data):
    return re.sub(rb"#([0-9A-Fa-f]{2})", lambda m: bytes([int(m.group(1), 16)]), data)


def unpack(view, start):
    packed, out, size = zlib.decompressobj(), [], 0
    for at in range(start, len(view), STEP):
        part = packed.decompress(view[at:at + STEP], MOST_PER_STREAM - size)
        out.append(part)
        size += len(part)
        if packed.eof or size >= MOST_PER_STREAM:
            break
    return b"".join(out)


def pdf_problem(data):
    active = "This PDF contains a script or an attached file. Save it as a plain PDF, or upload a photo of it."
    names = plain_names(data)
    if ENCRYPTED.search(names):
        return "Password-protected PDFs cannot be checked. Remove the password, or upload a photo of it."
    if ACTIVE.search(names):
        return active
    too_big = "This PDF is too large to check. Upload a smaller file or a photo of it."
    unpacked, view = 0, memoryview(data)
    for count, found in enumerate(re.finditer(rb"stream\r?\n", data)):
        if count >= MOST_STREAMS:
            return too_big
        try:
            part = unpack(view, found.end())
        except zlib.error:
            continue
        unpacked += len(part)
        if unpacked > MOST_UNPACKED:
            return too_big
        if ACTIVE.search(plain_names(part)):
            return active
    return ""


def defender():
    data = os.environ.get("ProgramData", r"C:\ProgramData")
    newest = sorted(glob.glob(os.path.join(data, "Microsoft", "Windows Defender", "Platform", "*", "MpCmdRun.exe")),
                    reverse=True)
    fixed = os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "Windows Defender", "MpCmdRun.exe")
    return next((p for p in newest + [fixed] if os.path.isfile(p)), None)


def scanners():
    found = []
    for name in ("clamdscan", "clamscan"):
        path = shutil.which(name)
        if path:
            found.append((name, [path, "--no-summary"], clam_answer))
    if os.name == "nt" and defender():
        found.append(("Microsoft Defender", [defender(), "-Scan", "-ScanType", "3", "-DisableRemediation", "-File"],
                      defender_answer))
    return found


def clam_answer(code, output):
    return {0: "clean", 1: "infected"}.get(code, "failed")


def defender_answer(code, output):
    if code == 0:
        return "clean"
    if code == 2 and re.search(r"found [1-9]\d* threat|^Threat\s*:", output, re.IGNORECASE | re.MULTILINE):
        return "infected"
    return "failed"


def scan(path):
    for name, command, answer in scanners():
        try:
            done = subprocess.run(command + [os.path.abspath(path)], capture_output=True, timeout=120,
                                  text=True, errors="replace")
        except (OSError, subprocess.SubprocessError):
            continue
        verdict = answer(done.returncode, done.stdout + done.stderr)
        if verdict != "failed":
            return verdict, name
    return "unavailable", ""


def check_upload(path, kind):
    mode = os.environ.get(SETTING, "").strip().lower()
    try:
        if kind == "pdf":
            with open(path, "rb") as f:
                problem = pdf_problem(f.read())
            if problem:
                raise ValueError(problem)
        verdict, name = ("unavailable", "") if mode == "off" else scan(path)
        if verdict == "infected":
            raise ValueError("This file was refused: the virus scanner found a threat in it.")
        if not os.path.isfile(path):
            raise ValueError("This file was refused: the antivirus on the server removed it.")
    except OSError:
        raise ValueError("This file was refused: the antivirus on the server blocked it.")
    if verdict == "unavailable" and mode == "require":
        raise ValueError("The file could not be virus-scanned, so it was not accepted. Tell the clinic.")
    return name


def main(args):
    if args:
        try:
            name = check_upload(args[0], "pdf" if args[0].lower().endswith(".pdf") else "other")
        except ValueError as e:
            print(e)
            return 1
        print(f"Accepted. Virus-scanned by {name}." if name else "Accepted, but NOT virus-scanned.")
        return 0
    if not scanners():
        print("No antivirus scanner found. On Windows this needs Microsoft Defender; or install ClamAV.")
        return 1
    with tempfile.TemporaryDirectory() as folder:
        sample = os.path.join(folder, "harmless.txt")
        with open(sample, "w") as f:
            f.write("A harmless test file.\n")
        verdict, name = scan(sample)
    if verdict == "clean":
        print(f"Working: uploads are scanned by {name}.")
        return 0
    print("A scanner is installed but did not answer: " + ", ".join(s[0] for s in scanners()) + ".")
    print("Try again from a terminal opened with 'Run as administrator', or install ClamAV.")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
