from __future__ import annotations

import base64
import json
import re
import time
import io
import tarfile
import subprocess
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


class RateLimitError(RepositoryError):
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
        self._archives: dict[str, dict[str, bytes]] = {}
        self._fallback = False

    def _get(self, path: str) -> dict:
        headers = {"Accept": "application/vnd.github+json", "User-Agent": "code-review-agent"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        last: Exception | None = None
        for attempt in range(self.retries + 1):
            try:
                request = Request(self.api_root + path, headers=headers)
                with urlopen(request, timeout=self.timeout) as response:
                    payload = json.load(response)
                    if not isinstance(payload, dict):
                        raise RepositoryError(f"Expected a JSON object from GitHub: {path}")
                    return payload
            except (HTTPError, URLError, TimeoutError) as exc:
                last = exc
                code = getattr(exc, "code", None)
                if isinstance(exc, HTTPError) and (code == 429 or (code == 403 and (exc.headers.get("X-RateLimit-Remaining") == "0" or exc.headers.get("Retry-After")))):
                    raise RateLimitError("GitHub API rate limit reached") from exc
                if code in (401, 403, 404) or attempt >= self.retries:
                    raise RepositoryError(f"GitHub read failed for {path}: {exc}") from exc
                time.sleep(2**attempt)
        raise RepositoryError(f"GitHub read failed for {path}: {last}")

    def resolve_snapshot(self, branch: str | None = None) -> dict[str, str]:
        try:
            metadata = self._get("")
            selected_branch = branch or metadata["default_branch"]
            commit = self._get(f"/commits/{quote(selected_branch, safe='')}")
            return {"repository": metadata["full_name"], "branch": selected_branch, "commit_sha": commit["sha"]}
        except RateLimitError:
            self._fallback = True
            # ls-remote only reads refs: no checkout, hooks, builds or repository code.
            result = subprocess.run(["git", "-c", "credential.helper=", "ls-remote", "--symref", f"https://github.com/{self.owner}/{self.name}.git", f"refs/heads/{branch}" if branch else "HEAD"], capture_output=True, text=True, timeout=self.timeout, check=True, env={**__import__("os").environ, "GIT_TERMINAL_PROMPT": "0"})
            lines = result.stdout.splitlines()
            sha = next((line.split()[0] for line in lines if re.match(r"^[a-f0-9]{40}\s", line)), None)
            if sha is None:
                raise RepositoryError("Could not resolve a pinned Git commit")
            selected = branch or next((line.split()[1].removeprefix("refs/heads/") for line in lines if line.startswith("ref:")), "HEAD")
            return {"repository": f"{self.owner}/{self.name}", "branch": selected, "commit_sha": sha}

    def _archive(self, commit_sha: str) -> dict[str, bytes]:
        if not re.fullmatch(r"[a-f0-9]{40}", commit_sha):
            raise RepositoryError("Archive fallback requires a full pinned commit SHA")
        if commit_sha not in self._archives:
            request = Request(f"https://codeload.github.com/{self.owner}/{self.name}/tar.gz/{commit_sha}", headers={"User-Agent": "code-review-agent"})
            with urlopen(request, timeout=self.timeout) as response:
                raw = response.read(50_000_001)
            if len(raw) > 50_000_000:
                raise RepositoryError("Archive download exceeds 50 MB limit")
            files = {}
            total = 0
            with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as archive:
                for index, member in enumerate(archive):
                    total += member.size
                    if index >= 100_000 or total > 200_000_000:
                        raise RepositoryError("Archive exceeds expanded size or entry limit")
                    path = member.name.partition("/")[2]
                    if member.isfile() and path and not path.startswith("/") and ".." not in path.split("/"):
                        stream = archive.extractfile(member)
                        if stream is not None:
                            files[path] = stream.read()
            self._archives[commit_sha] = files
        return self._archives[commit_sha]

    def tree(self, commit_sha: str) -> dict:
        try:
            if not self._fallback:
                return self._get(f"/git/trees/{quote(commit_sha, safe='')}?recursive=1")
        except RateLimitError:
            self._fallback = True
        return {"tree": [{"path": p, "type": "blob", "size": len(data)} for p, data in self._archive(commit_sha).items()], "truncated": False}

    def read_file(self, commit_sha: str, path: str, max_bytes: int = 100_000) -> str:
        if self._fallback:
            raw = self._archive(commit_sha).get(path)
            if raw is None or len(raw) > max_bytes:
                raise RepositoryError(f"File unavailable or exceeds byte limit: {path}")
            return raw.decode("utf-8", errors="strict")
        try:
            encoded = self._get(f"/contents/{quote(path, safe='/')}?ref={quote(commit_sha, safe='')}")
        except RateLimitError:
            self._fallback = True
            return self.read_file(commit_sha, path, max_bytes)
        if encoded.get("type") != "file":
            raise RepositoryError(f"Not a file at pinned commit: {path}")
        raw = base64.b64decode(encoded["content"])
        if len(raw) > max_bytes:
            raise RepositoryError(f"File exceeds limit ({len(raw)} > {max_bytes} bytes): {path}")
        return raw.decode("utf-8", errors="strict")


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

