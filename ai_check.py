"""Test the AI reader without the website:  python ai_check.py [photo.jpg]"""
import json
import os
import sys
import tempfile
import time
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

BASE_DIR = Path(__file__).resolve().parent
ENV_CANDIDATES = [
    BASE_DIR / "instance" / "ai.env",
    BASE_DIR / ".env",
]
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)


def _load_env_files() -> None:
    """Load key=value pairs from instance/ai.env or .env without overriding existing env vars."""
    for env_path in ENV_CANDIDATES:
        if not env_path.exists():
            continue
        try:
            for raw_line in env_path.read_text(encoding="utf-8").splitlines():
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                key = key.strip()
                value = value.strip().strip('"').strip("'")
                if key and key not in os.environ:
                    os.environ[key] = value
        except OSError:
            continue


def _ensure_user_agent_env() -> None:
    """Ensure User-Agent is set in environment if needed by HTTP clients."""
    os.environ.setdefault("USER_AGENT", USER_AGENT)


def sample() -> str:
    """Generate a sample prescription image for testing."""
    image = Image.new("RGB", (900, 400), "white")
    draw = ImageDraw.Draw(image)
    lines = (
        "TEST ONLY - SAMPLE PRESCRIPTION",
        "Amoxicillin 500 mg",
        "1 capsule three times a day for 7 days",
    )
    font = ImageFont.load_default(size=42)
    for i, line in enumerate(lines):
        draw.text((60, 60 + i * 95), line, fill="black", font=font)
    path = os.path.join(tempfile.mkdtemp(), "sample.png")
    image.save(path)
    return path


def main() -> int:
    _load_env_files()
    _ensure_user_agent_env()

    import ai_reader

    state = ai_reader.status(fresh=True)
    print(state.get("message", "No status message returned."))
    if not state.get("ok"):
        return 1

    if sys.argv[1:] == ["models"]:  # which model names does the main service offer?
        import requests
        cfg = ai_reader.settings()
        for one in (cfg, cfg.get("backup")):
            if one:
                names = [m.get("id") for m in requests.get(one["url"] + "/models", timeout=15, headers={
                    "Authorization": "Bearer " + one["key"], "User-Agent": USER_AGENT}).json().get("data", [])]
                print(one["provider"], "offers:", ", ".join(str(n) for n in names))
        return 0
    path = sys.argv[1] if len(sys.argv) > 1 else sample()
    if not os.path.exists(path):
        print(f"FAILED: Image file not found: {path}")
        return 1

    print(f"Reading {path} - only send sample or anonymised photos...")
    started = time.time()
    try:
        result = ai_reader.read_prescription(path)
    except Exception as error:
        print("FAILED:", error)
        return 1

    elapsed = time.time() - started
    print(f"Finished in {elapsed:.1f} seconds")
    why = ai_reader.fell_back["why"]
    print("Answered by:", f"the BACKUP, because {why}" if why else ai_reader.settings()["provider"])
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())