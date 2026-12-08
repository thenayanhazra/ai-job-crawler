"""Real headless-browser E2E tests for the zero-CLI GitHub Pages Web GUI (`site/`)."""

from __future__ import annotations

import functools
import http.server
import threading
from pathlib import Path

import pytest

from ai_job_crawler.catalog import export_taxonomy_json

_REPO_ROOT = Path(__file__).resolve().parents[2]
_SITE_DIR = _REPO_ROOT / "site"


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        del format, args


@pytest.fixture()
def static_site_url() -> str:
    export_taxonomy_json(_SITE_DIR / "data" / "taxonomy.json")
    handler = functools.partial(_QuietHandler, directory=str(_SITE_DIR))
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_port}"
    finally:
        httpd.shutdown()
        httpd.server_close()


@pytest.mark.asyncio
async def test_pages_gui_loads_scores_parses_resumes_and_persists_triage(
    static_site_url: str,
    tmp_path: Path,
) -> None:
    playwright_mod = pytest.importorskip("playwright.async_api")
    from docx import Document

    # Build a real local .docx resume for 100% in-browser DOCX parsing verification
    docx_path = tmp_path / "cloud_sre_resume.docx"
    doc = Document()
    doc.add_heading("Samir Patel", level=1)
    doc.add_paragraph("Staff Cloud Platform & Kubernetes Infrastructure Engineer")
    doc.add_paragraph(
        "9+ years of experience designing AWS, Kubernetes, Terraform, Docker, Linux, Go, "
        "Python, and CI/CD developer platforms. Certified CKA."
    )
    doc.save(str(docx_path))

    console_errors: list[str] = []
    page_errors: list[str] = []

    async with playwright_mod.async_playwright() as p:
        try:
            browser = await p.chromium.launch(
                headless=True, channel="chrome", args=["--no-sandbox", "--disable-dev-shm-usage"]
            )
        except Exception:
            browser = await p.chromium.launch(
                headless=True, args=["--no-sandbox", "--disable-dev-shm-usage"]
            )

        context = await browser.new_context(viewport={"width": 1440, "height": 900})
        page = await context.new_page()
        page.on(
            "console",
            lambda msg: console_errors.append(msg.text) if msg.type == "error" else None,
        )
        page.on("pageerror", lambda exc: page_errors.append(str(exc)))

        await page.goto(f"{static_site_url}/index.html", wait_until="domcontentloaded")
        await page.wait_for_selector(".job-card", timeout=10000)

        # 1. Default AI Security profile ranks Anthropic Principal AI Security #1 (Grade A)
        first_title = await page.locator(".job-card .job-card-title").first.inner_text()
        assert "Principal AI Security Architect" in first_title
        first_badge = await page.locator(".job-card .score-pill").first.inner_text()
        assert first_badge.startswith("A ·")

        # 2. Switching to Staff AI/ML sample profile re-ranks ML/Inference roles to the top
        await page.click('[data-sample="ml_engineer"]')
        await page.wait_for_timeout(150)
        ml_top = await page.locator(".job-card .job-card-title").first.inner_text()
        assert any(k in ml_top for k in ("AI", "ML", "Machine Learning", "Inference"))

        # 3. Uploading a real .docx resume parses 100% locally in-browser (no server upload!)
        await page.set_input_files("#resumeFileInput", str(docx_path))
        await page.wait_for_selector("#parseStatus.ok", timeout=8000)
        status_text = await page.locator("#parseStatus").inner_text()
        assert "Parsed cloud_sre_resume.docx locally" in status_text
        assert await page.locator("#profileName").input_value() == "Samir Patel"

        # Top role after uploading Cloud/Kubernetes/Terraform DOCX should be Platform/SRE/DevOps
        sre_top = await page.locator(".job-card .job-card-title").first.inner_text()
        assert any(k in sre_top for k in ("Platform", "Site Reliability", "DevOps", "Cloud"))

        # 4. Triage status + note persist cleanly in localStorage across reload
        await page.locator(".triage-btn[data-status='saved']").click()
        await page.fill("#detailNotes", "Strong Kubernetes & Terraform match")
        await page.reload(wait_until="domcontentloaded")
        await page.wait_for_selector(".job-card", timeout=10000)
        assert await page.locator("#detailNotes").input_value() == (
            "Strong Kubernetes & Terraform match"
        )
        assert await page.locator(".triage-btn[data-status='saved'].active").count() == 1

        # 5. BYOK LLM modal opens and closes cleanly
        await page.click("#openLlmSettingsBtn")
        assert await page.locator("#llmModal.open").count() == 1
        await page.click("#closeLlmModalBtn")
        assert await page.locator("#llmModal.open").count() == 0

        await browser.close()

    assert page_errors == [], f"Uncaught page errors: {page_errors}"
    # Ignore optional Google Fonts offline network error in sandboxed test environments
    real_console_errors = [e for e in console_errors if "fonts.googleapis.com" not in e]
    assert real_console_errors == [], f"Console errors: {real_console_errors}"
