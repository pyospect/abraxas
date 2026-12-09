"""Check all localized docs and optionally verify the one-time CSS extraction."""
import argparse
import functools
import re
import shutil
import subprocess
import tempfile
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urljoin
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
LOCALES = ("", "de", "en", "fr", "ja", "zh-Hant")
DOCS = tuple(str(Path(locale) / f"{kind}.html") for locale in LOCALES
             for kind in ("privacy", "support"))
INLINE_STYLE = re.compile(r"<style\b[^>]*>.*?</style>\r?\n?", re.DOTALL | re.IGNORECASE)
CSS_LINK = re.compile(r'<link rel="stylesheet" href="([^"]+)">\r?\n?')
REQUIRED = (r"<html\s+lang=", r"<meta\s+name=\"viewport\"", r"<title>.+?</title>",
            r'<meta\s+name="description"', r"<main>", r"<h1>.+?</h1>")


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, *_args):
        pass


def check(base):
    css = (ROOT / "docs.css").read_bytes()
    assert css and b"prefers-color-scheme" in css, "missing shared theme stylesheet"
    with tempfile.TemporaryDirectory() as parent:
        # Verify links even when the site is served under a project subdirectory.
        for relative in (*DOCS, "docs.css"):
            target = Path(parent, "abraxas", relative)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / relative, target)
        handler = functools.partial(QuietHandler, directory=parent)
        with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                check_pages(f"http://127.0.0.1:{server.server_port}/abraxas/", css, base)
            finally:
                server.shutdown()
                thread.join()


def check_pages(site, css, base):
    for relative in DOCS:
        source = (ROOT / relative).read_text(encoding="utf-8")
        matches = CSS_LINK.findall(source)
        assert len(matches) == 1, f"{relative}: expected one shared stylesheet"
        assert not INLINE_STYLE.search(source), f"{relative}: unexpected inline style block"
        for pattern in REQUIRED:
            assert re.search(pattern, source), f"{relative}: missing required HTML {pattern}"
        if base:
            prior = subprocess.check_output(
                ["git", "show", f"{base}:{relative}"], cwd=ROOT, encoding="utf-8")
            # After the extraction is merged, future PRs can legitimately edit content.
            if INLINE_STYLE.search(prior) and not CSS_LINK.search(prior):
                assert INLINE_STYLE.sub("", prior) == CSS_LINK.sub("", source), (
                    f"{relative}: content or metadata changed during CSS extraction"
                )
        page = urljoin(site, relative)
        stylesheet = urljoin(page, matches[0])
        assert stylesheet == urljoin(site, "docs.css"), f"{relative}: wrong stylesheet path"
        with urlopen(page, timeout=5) as response:
            assert response.headers.get_content_type() == "text/html"
            assert response.read().decode("utf-8") == source, f"{relative}: unexpected response"
        with urlopen(stylesheet, timeout=5) as response:
            assert response.headers.get_content_type() == "text/css"
            assert response.read() == css, f"{relative}: stylesheet content mismatch"
        print(f"PASS {relative}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", help="PR base commit for comparison during CSS extraction")
    check(parser.parse_args().base)
