import base64
import datetime
import hashlib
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
