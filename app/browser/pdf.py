"""Print a page of HTML to a PDF with the dedicated Chrome, headless (roadmap 3.9b).

A cover letter that goes into a form's *file* box is the letter's own HTML (`cover.letter`)
printed to one US-Letter page. It is a separate, short-lived headless Chrome with a throw-away
profile: no tab opens in the browser I am using, nothing steals focus, and the running profile
is never touched. The HTML is written to a temporary file that is deleted straight after - it
holds the applicant's name and contact details, which stay on the laptop.
"""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

from app.browser.chrome import ChromeError, chrome_for_testing

PRINT_TIMEOUT = 60.0


def print_pdf(html: str, dest: Path, *, chrome: str | None = None) -> None:
    """Write `html` as a PDF at `dest` (its folder is made, an old file replaced)."""
    binary = chrome or chrome_for_testing()
    if binary is None:
        raise ChromeError("Chrome for Testing is not installed (run: playwright install chromium)")
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.unlink(missing_ok=True)
    with tempfile.TemporaryDirectory(prefix="tah-pdf-") as scratch:
        page = Path(scratch) / "page.html"
        page.write_text(html, encoding="utf-8")
        command = [
            binary,
            "--headless=new",
            "--disable-gpu",
            f"--user-data-dir={Path(scratch) / 'profile'}",
            "--no-pdf-header-footer",
            f"--print-to-pdf={dest}",
            page.as_uri(),
        ]
        try:
            subprocess.run(command, capture_output=True, timeout=PRINT_TIMEOUT, check=False)
        except subprocess.TimeoutExpired as exc:
            raise ChromeError("printing the PDF took too long") from exc
    if not dest.is_file() or dest.stat().st_size == 0:
        raise ChromeError("Chrome did not write the PDF")
