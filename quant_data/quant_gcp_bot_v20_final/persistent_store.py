import json
from pathlib import Path
from token_vault import load_enc_from_github, save_text_to_github


class PersistentStore:
    """Saves & restores JSON files on local disk AND GitHub quant_data/ so restarts never lose state, positions, or AI cache."""

    def __init__(self, data_dir: Path, github_repo: str = "", github_token: str = "", github_branch: str = "main"):
        self.data_dir = data_dir
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.gh_folder = data_dir.name.strip("/")
        self.github_repo = github_repo
        self.github_token = github_token
        self.github_branch = github_branch

    def load_json(self, filename: str, default):
        local_path = self.data_dir / filename
        if local_path.exists():
            try:
                return json.loads(local_path.read_text(encoding="utf-8"))
            except Exception:
                pass
        # If local file missing (e.g. fresh deploy), restore from GitHub
        if self.github_repo and self.github_token:
            try:
                txt = load_enc_from_github(
                    self.github_repo,
                    f"{self.gh_folder}/{filename}",
                    self.github_token,
                    self.github_branch,
                )
                if txt:
                    data = json.loads(txt)
                    local_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
                    return data
            except Exception:
                pass
        return default

    def save_json(self, filename: str, data, sync_github: bool = True, commit_msg: str = "") -> None:
        local_path = self.data_dir / filename
        text = json.dumps(data, ensure_ascii=False, indent=2)
        local_path.write_text(text, encoding="utf-8")
        if sync_github and self.github_repo and self.github_token:
            try:
                save_text_to_github(
                    self.github_repo,
                    f"{self.gh_folder}/{filename}",
                    self.github_token,
                    text,
                    commit_msg or f"chore(store): update {filename} [skip ci]",
                    self.github_branch,
                )
            except Exception:
                pass
