"""The repository must hold no secrets and no personal data beyond the author's public contact line."""
import re
import subprocess

from fama_poc.config import ROOT

SECRET_PATTERNS = [r"sk-[A-Za-z0-9]{20,}", r"AKIA[0-9A-Z]{16}", r"-----BEGIN [A-Z ]*PRIVATE KEY-----", r"ghp_[A-Za-z0-9]{30,}",
                   r"xox[baprs]-[A-Za-z0-9-]{10,}", r"(?i)(api[_-]?key|secret|password)\s*[:=]\s*['\"][^'\"]{8,}['\"]"]


def tracked_text_files():
    res = subprocess.run(["git", "ls-files", "-co", "--exclude-standard"], cwd=ROOT, capture_output=True, text=True)
    out = res.stdout.split() if res.returncode == 0 and res.stdout.split() else [  # no git (e.g. an exported tarball): walk the tree instead
        str(p.relative_to(ROOT)) for p in ROOT.rglob("*")
        if p.is_file() and not {".git", "__pycache__", "artifacts", ".pytest_cache"} & set(p.parts)]
    assert out, "hygiene test found no files to scan"
    for rel in out:
        p = ROOT / rel
        if p.suffix in {".py", ".md", ".json", ".toml", ".html", ".css", ".svg", ".txt", ".yml", ".yaml", ".sh", ""} and p.is_file():
            yield rel, p.read_text(encoding="utf-8", errors="ignore")


def test_no_secret_shaped_strings():
    for rel, text in tracked_text_files():
        if rel.endswith("test_repo_hygiene.py"):
            continue
        for pat in SECRET_PATTERNS:
            assert not re.search(pat, text), f"{rel} matches {pat}"


def test_only_documentation_example_emails_exist():
    allowed = re.compile(r"@(example\.com|example\.invalid|b\.co|noreply\.github\.com|users\.noreply\.github\.com)$")
    for rel, text in tracked_text_files():
        for e in re.findall(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", text):
            assert allowed.search(e) or e == "innovagenoi@gmail.com", f"{rel}: {e}"


def test_every_page_and_doc_carries_the_demo_banner():
    for rel in ("README.md", "docs/PRODUCT_DOCUMENT.md"):
        if (ROOT / rel).exists():
            assert "DEMONSTRATION ONLY" in (ROOT / rel).read_text(encoding="utf-8")
