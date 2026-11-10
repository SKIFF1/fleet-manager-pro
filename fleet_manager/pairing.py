"""Phone connection codes: one QR / text code that tells the Android app which Supabase project to use.

Format:  FMP1:<base64url(JSON {"u": project URL, "k": anon key, "n": company name})>   (no padding)
The anon (publishable) key is public by design; access is still decided by each person's sign-in and the
office access granted in Settings > Mobile app.
"""
import base64
import io
import json

PREFIX = "FMP1:"


class PairingError(ValueError):
    pass


def make_code(url: str, anon_key: str, company: str = "") -> str:
    url, anon_key = url.strip().rstrip("/"), anon_key.strip()
    if not url.startswith(("https://", "http://")) or not anon_key:
        raise PairingError("Enter the Supabase project URL (https://...) and the anon key first.")
    raw = json.dumps({"u": url, "k": anon_key, "n": company.strip()}, separators=(",", ":")).encode()
    return PREFIX + base64.urlsafe_b64encode(raw).decode().rstrip("=")


def parse_code(code: str) -> dict[str, str]:
    code = code.strip()
    if not code.startswith(PREFIX):
        raise PairingError("Not a Fleet Manager connection code.")
    body = code[len(PREFIX):]
    try:
        data = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        return {"url": data["u"], "anon_key": data["k"], "company": data.get("n", "")}
    except (ValueError, KeyError) as exc:
        raise PairingError("The connection code is damaged; copy it again.") from exc


def qr_png(code: str, scale: int = 8) -> bytes:
    """QR code PNG for the connection code (segno, pure Python)."""
    import segno
    out = io.BytesIO()
    segno.make(code, error="m").save(out, kind="png", scale=scale, border=3, dark="#0a0f1a", light="#ffffff")
    return out.getvalue()
