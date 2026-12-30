import base64
import datetime
import hashlib
import hmac
import os
import secrets
from pathlib import Path
import json
import time
from zoneinfo import ZoneInfo

import requests
from cryptography.fernet import Fernet, InvalidToken

IST = ZoneInfo("Asia/Kolkata")


def next_7am_ist(now_dt: datetime.datetime | None = None) -> datetime.datetime:
    """
    Exact INDstocks official token lifecycle rule:
    - Token generated at 03:00 IST or later expires at 07:00 IST the NEXT day.
    - Token generated before 03:00 IST expires at 07:00 IST the SAME day.
    """
    now_ist = (now_dt.astimezone(IST) if now_dt else datetime.datetime.now(IST))
    cutoff_same_day = now_ist.replace(hour=7, minute=0, second=0, microsecond=0)
    if now_ist.hour < 3:
        return cutoff_same_day
    return cutoff_same_day + datetime.timedelta(days=1)


def build_fernet(secret_key: str) -> Fernet:
    raw = secret_key.strip().encode("utf-8")
    try:
        Fernet(raw)
        return Fernet(raw)
    except Exception:
        digest = hashlib.sha256(raw).digest()
        return Fernet(base64.urlsafe_b64encode(digest))


def encrypt_token(token: str, secret_key: str) -> tuple[str, int, str]:
    f = build_fernet(secret_key)
    now_ts = int(time.time())
    cutoff_dt = next_7am_ist()
    expires_ts = int(cutoff_dt.timestamp())
    expires_label = cutoff_dt.strftime("%d %b, 07:00 AM IST")
    payload = {
        "token": token.strip(),
        "created_at": now_ts,
        "expires_at": expires_ts,
        "expires_label": expires_label,
    }
    cipher = f.encrypt(json.dumps(payload).encode("utf-8")).decode("utf-8")
    return cipher, expires_ts, expires_label


def decrypt_token_meta(ciphertext: str, secret_key: str) -> dict:
    f = build_fernet(secret_key)
    try:
        raw = f.decrypt(ciphertext.strip().encode("utf-8"))
    except InvalidToken as exc:
        raise ValueError("गलत मास्टर पासवर्ड (TOKEN_ENC_KEY) या करप्ट token.enc फ़ाइल।") from exc
    data = json.loads(raw.decode("utf-8"))
    expires_at = int(data.get("expires_at", 0))
    now_ts = int(time.time())
    if now_ts >= expires_at:
        raise TimeoutError(
            "INDmoney API टोकन सुबह 7:00 AM IST पर एक्सपायर हो गया है। कृपया नया टोकन डालें।"
        )
    exp_dt = datetime.datetime.fromtimestamp(expires_at, tz=IST)
    return {
        "token": str(data["token"]),
        "expires_at": expires_at,
        "expires_label": data.get("expires_label") or exp_dt.strftime("%d %b, 07:00 AM IST"),
    }


def save_text_to_github(
    repo: str,
    path: str,
    github_token: str,
    text_content: str,
    commit_message: str = "chore: update file [skip ci]",
    branch: str = "main",
) -> None:
    if not (repo and github_token):
        return
    url = f"https://api.github.com/repos/{repo}/contents/{path}"
    headers = {
        "Authorization": f"Bearer {github_token}",
        "Accept": "application/vnd.github+json",
    }
    sha = None
    get_res = requests.get(url, headers=headers, params={"ref": branch}, timeout=15)
    if get_res.status_code == 200:
        sha = get_res.json().get("sha")

    body = {
        "message": commit_message,
        "content": base64.b64encode(text_content.encode("utf-8")).decode("utf-8"),
        "branch": branch,
    }
    if sha:
        body["sha"] = sha

    put_res = requests.put(url, headers=headers, json=body, timeout=15)
    put_res.raise_for_status()


def save_enc_to_github(repo: str, path: str, github_token: str, ciphertext: str, branch: str = "main") -> None:
    save_text_to_github(repo, path, github_token, ciphertext, "chore(vault): update encrypted token [skip ci]", branch)


def load_enc_from_github(repo: str, path: str, github_token: str, branch: str = "main") -> str | None:
    if not (repo and github_token):
        return None
    url = f"https://api.github.com/repos/{repo}/contents/{path}"
    headers = {
        "Authorization": f"Bearer {github_token}",
        "Accept": "application/vnd.github+json",
    }
    res = requests.get(url, headers=headers, params={"ref": branch}, timeout=15)
    if res.status_code == 404:
        return None
    res.raise_for_status()
    content_b64 = res.json()["content"].replace("\n", "")
    return base64.b64decode(content_b64).decode("utf-8")


def get_vault_password_path(token_file_path: str = "vault/token.enc") -> str:
    """Saves app password hash in the EXACT same GitHub folder as token.enc (e.g. vault/app_password.json)."""
    p = (token_file_path or "vault/token.enc").strip().replace("\\", "/")
    folder = p.rsplit("/", 1)[0] if "/" in p else "vault"
    return f"{folder}/app_password.json"


def hash_app_password(password: str) -> dict:
    """Hashes user password with PBKDF2-HMAC-SHA256 + 16-byte random salt (NEVER stores plaintext!)."""
    pw = (password or "").strip()
    if len(pw) < 4:
        raise ValueError("पासवर्ड कम से कम 4 अक्षरों का होना चाहिए।")
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"), salt.encode("utf-8"), 120_000)
    return {
        "algo": "pbkdf2_sha256",
        "iterations": 120_000,
        "salt": salt,
        "hash": dk.hex(),
        "updated_ist": datetime.datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S IST"),
    }


def verify_app_password(password: str, record: dict | None) -> bool:
    if not (password and isinstance(record, dict) and record.get("salt") and record.get("hash")):
        return False
    try:
        iters = int(record.get("iterations") or 120_000)
        dk = hashlib.pbkdf2_hmac(
            "sha256",
            password.strip().encode("utf-8"),
            str(record["salt"]).encode("utf-8"),
            iters,
        )
        return hmac.compare_digest(dk.hex(), str(record["hash"]))
    except Exception:
        return False


def load_app_password_from_vault(
    repo: str,
    token_file_path: str,
    github_token: str,
    branch: str = "main",
    local_dir: str = "quant_data",
) -> dict | None:
    gh_path = get_vault_password_path(token_file_path)
    local_p = Path(local_dir) / "app_password.json"
    if local_p.exists():
        try:
            obj = json.loads(local_p.read_text(encoding="utf-8"))
            if isinstance(obj, dict) and obj.get("hash"):
                return obj
        except Exception:
            pass
    if repo and github_token:
        try:
            txt = load_enc_from_github(repo, gh_path, github_token, branch)
            if txt:
                obj = json.loads(txt)
                if isinstance(obj, dict) and obj.get("hash"):
                    local_p.parent.mkdir(parents=True, exist_ok=True)
                    local_p.write_text(json.dumps(obj, indent=2), encoding="utf-8")
                    return obj
        except Exception:
            pass
    return None


def save_app_password_to_vault(
    password: str,
    repo: str,
    token_file_path: str,
    github_token: str,
    branch: str = "main",
    local_dir: str = "quant_data",
) -> dict:
    rec = hash_app_password(password)
    text = json.dumps(rec, indent=2)
    local_p = Path(local_dir) / "app_password.json"
    local_p.parent.mkdir(parents=True, exist_ok=True)
    local_p.write_text(text, encoding="utf-8")
    if repo and github_token:
        gh_path = get_vault_password_path(token_file_path)
        save_text_to_github(repo, gh_path, github_token, text, "chore(vault): save hashed app password [skip ci]", branch)
    return rec


def create_session_cookie(secret_key: str, ttl_seconds: int = 86400) -> str:
    """Creates HMAC-SHA256 signed session cookie value `exp.nonce.sig` (works cleanly over HTTP)."""
    exp = int(time.time()) + max(300, int(ttl_seconds))
    nonce = secrets.token_hex(12)
    msg = f"{exp}.{nonce}".encode("utf-8")
    key = (secret_key or "quantpulse-fallback-key").encode("utf-8")
    sig = hmac.new(key, msg, hashlib.sha256).hexdigest()
    return f"{exp}.{nonce}.{sig}"


def verify_session_cookie(cookie_val: str | None, secret_key: str) -> bool:
    if not cookie_val or "." not in cookie_val:
        return False
    parts = str(cookie_val).strip().split(".")
    if len(parts) != 3:
        return False
    exp_s, nonce, sig = parts
    try:
        if int(exp_s) < int(time.time()):
            return False
    except Exception:
        return False
    msg = f"{exp_s}.{nonce}".encode("utf-8")
    key = (secret_key or "quantpulse-fallback-key").encode("utf-8")
    expected = hmac.new(key, msg, hashlib.sha256).hexdigest()
    return hmac.compare_digest(sig, expected)
