from __future__ import annotations

import base64
import json
import re
import time
from dataclasses import dataclass
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlparse
from urllib.request import Request, urlopen


SUPPORTED_EXTENSIONS = {
    # Documentation and text
    ".md", ".txt", ".rst",
    # CI, data, and project configuration
    ".yml", ".yaml", ".json", ".toml", ".xml", ".properties", ".cfg", ".in", ".lock",
    # Web and frontend
    ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".html", ".css", ".scss", ".svg",
    # Backend and systems code
    ".py", ".java", ".c", ".h", ".cpp", ".cs", ".go", ".rs", ".php", ".rb",
    # Shell and automation
    ".sh",
}
SUPPORTED_FILENAMES = {".gitignore"}
BINARY_ASSET_EXTENSIONS = {".png", ".jpg", ".jpeg"}


class RepositoryError(RuntimeError):
    pass


def validate_repository_url(url: str) -> tuple[str, str]:
    parsed = urlparse(url.strip())
    parts = [p for p in parsed.path.split("/") if p]
    if parsed.scheme != "https" or parsed.netloc.lower() != "github.com" or len(parts) != 2:
        raise ValueError("Use https://github.com/OWNER/REPO")
    owner, repo = parts
    repo = repo[:-4] if repo.endswith(".git") else repo
    if not all(re.fullmatch(r"[A-Za-z0-9_.-]+", value) for value in (owner, repo)):
        raise ValueError("Invalid GitHub owner or repository name")
    return owner, repo


@dataclass
class GitHubRepository:
    url: str
    token: str | None = None
    timeout: int = 30
    retries: int = 2

    def __post_init__(self) -> None:
        self.owner, self.name = validate_repository_url(self.url)
        self.api_root = f"https://api.github.com/repos/{quote(self.owner)}/{quote(self.name)}"

    def _get(self, path: str) -> dict | list:
        headers = {"Accept": "application/vnd.github+json", "User-Agent": "code-review-agent"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        last: Exception | None = None
        for attempt in range(self.retries + 1):
            try:
                request = Request(self.api_root + path, headers=headers)
                with urlopen(request, timeout=self.timeout) as response:
                    return json.load(response)
            except (HTTPError, URLError, TimeoutError) as exc:
                last = exc
                code = getattr(exc, "code", None)
                if code in (401, 403, 404) or attempt >= self.retries:
                    raise RepositoryError(f"GitHub read failed for {path}: {exc}") from exc
                time.sleep(2**attempt)
        raise RepositoryError(f"GitHub read failed for {path}: {last}")

    def resolve_snapshot(self, branch: str | None = None) -> dict[str, str]:
        metadata = self._get("")
        selected_branch = branch or metadata["default_branch"]
        commit = self._get(f"/commits/{quote(selected_branch, safe='')}")
        return {"repository": metadata["full_name"], "branch": selected_branch, "commit_sha": commit["sha"]}

    def tree(self, commit_sha: str) -> dict:
        return self._get(f"/git/trees/{quote(commit_sha, safe='')}?recursive=1")

    def read_file(self, commit_sha: str, path: str, max_bytes: int = 100_000) -> str:
        encoded = self._get(f"/contents/{quote(path, safe='/')}?ref={quote(commit_sha, safe='')}")
        if encoded.get("type") != "file":
            raise RepositoryError(f"Not a file at pinned commit: {path}")
        raw = base64.b64decode(encoded["content"])
        if len(raw) > max_bytes:
            raise RepositoryError(f"File exceeds limit ({len(raw)} > {max_bytes} bytes): {path}")
        return raw.decode("utf-8", errors="replace")


def classify_entry(entry: dict) -> dict:
    path = entry.get("path", "")
    lower = path.lower()
    filename = path.rsplit("/", 1)[-1].lower()
    ext = "." + lower.rsplit(".", 1)[-1] if "." in lower.rsplit("/", 1)[-1] else ""
    if entry.get("type") != "blob":
        reason = entry.get("type", "non-file")
        eligible = False
    elif any(part in {".git", ".venv", "venv", "node_modules", "vendor", "dist", "build", "__pycache__"} for part in path.split("/")):
        reason, eligible = "excluded-directory", False
    elif ext in BINARY_ASSET_EXTENSIONS:
        reason, eligible = "binary-asset-inventory-only", False
    elif filename in SUPPORTED_FILENAMES:
        reason, eligible = "supported-filename", True
    elif ext not in SUPPORTED_EXTENSIONS:
        reason, eligible = "unsupported-extension", False
    elif "/test" in lower or lower.startswith("test") or lower.endswith("_test.py") or ".test." in lower or ".spec." in lower:
        reason, eligible = "test-source", True
    else:
        reason, eligible = "supported-source", True
    return {"path": path, "type": entry.get("type"), "size": entry.get("size", 0), "eligible": eligible, "reason": reason}

