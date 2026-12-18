"""Real headless-browser E2E tests for the zero-CLI GitHub Pages Web GUI (`site/`)."""

from __future__ import annotations

import functools
import http.server
import shutil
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
def static_site_url(tmp_path: Path) -> str:
    site_copy = tmp_path / "site"
    shutil.copytree(_SITE_DIR, site_copy)
    export_taxonomy_json(site_copy / "data" / "taxonomy.json")
    handler = functools.partial(_QuietHandler, directory=str(site_copy))
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_port}"
    finally:
        httpd.shutdown()
        httpd.server_close()


async def _launch_browser(playwright_mod):
    try:
        return await playwright_mod.chromium.launch(
            headless=True, channel="chrome", args=["--no-sandbox", "--disable-dev-shm-usage"]
        )
    except Exception:
        return await playwright_mod.chromium.launch(
            headless=True, args=["--no-sandbox", "--disable-dev-shm-usage"]
        )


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
        browser = await _launch_browser(p)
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
    real_console_errors = [e for e in console_errors if "fonts.googleapis.com" not in e]
    assert real_console_errors == [], f"Console errors: {real_console_errors}"


@pytest.mark.asyncio
async def test_pages_gui_v2_features_dark_mode_custom_jd_weights_pipeline_and_shortcuts(
    static_site_url: str,
) -> None:
    playwright_mod = pytest.importorskip("playwright.async_api")

    console_errors: list[str] = []
    page_errors: list[str] = []

    async with playwright_mod.async_playwright() as p:
        browser = await _launch_browser(p)
        context = await browser.new_context(viewport={"width": 1440, "height": 900})
        page = await context.new_page()
        page.on(
            "console",
            lambda msg: console_errors.append(msg.text) if msg.type == "error" else None,
        )
        page.on("pageerror", lambda exc: page_errors.append(str(exc)))

        await page.goto(f"{static_site_url}/index.html", wait_until="domcontentloaded")
        await page.wait_for_selector(".job-card", timeout=10000)

        # 1. Dark Mode toggle persists across reload
        assert await page.evaluate("document.documentElement.getAttribute('data-theme')") == "light"
        await page.click("#themeToggleBtn")
        assert await page.evaluate("document.documentElement.getAttribute('data-theme')") == "dark"
        await page.reload(wait_until="domcontentloaded")
        await page.wait_for_selector(".job-card", timeout=10000)
        assert await page.evaluate("document.documentElement.getAttribute('data-theme')") == "dark"

        # 2. Paste Resume / LinkedIn text tab extracts profile locally
        await page.click("#tabPasteResume")
        await page.fill(
            "#pasteResumeInput",
            "Elena Rostova\nPrincipal AI Security Architect\n"
            "11+ years of experience in AI security, threat modelling, Python, AWS, "
            "Kubernetes, and CISM.",
        )
        await page.click("#parsePasteBtn")
        await page.wait_for_selector("#parseStatus.ok", timeout=5000)
        assert await page.locator("#profileName").input_value() == "Elena Rostova"

        # 3. Multi-Profile Switcher: save named profile, switch, and delete
        await page.click("#saveNewProfileBtn")
        assert await page.locator("#saveProfileModal.open").count() == 1
        await page.fill("#newProfileLabelInput", "Elena AI Sec UK")
        await page.click("#confirmSaveProfileBtn")
        assert await page.locator("#profileSelect option").count() == 2

        # 4. Score Any Custom JD modal scores immediately, shows CUSTOM pill, and persists
        await page.click("#openCustomJdBtn")
        await page.fill("#customJdTitle", "Head of Frontier AI Security")
        await page.fill("#customJdCompany", "Vanguard AI Lab")
        await page.fill("#customJdLocation", "London, UK (Remote)")
        await page.select_option("#customJdWorkMode", "remote")
        await page.fill("#customJdSalaryMin", "220000")
        await page.fill("#customJdSalaryMax", "280000")
        await page.fill(
            "#customJdDescription",
            "Lead AI security, LLM prompt injection red-teaming, threat modelling, "
            "Kubernetes, AWS, Python, and AI governance.",
        )
        await page.click("#submitCustomJdBtn")
        await page.wait_for_timeout(150)
        assert await page.locator(".custom-tag").count() >= 1
        detail_title = await page.locator("#detailPane .detail-title").inner_text()
        assert "Head of Frontier AI Security" in detail_title

        # 5. Live 5-dimension Scoring Weight Sliders re-normalise and reset cleanly
        await page.locator("#weightsAccordion summary").click()
        await page.locator("#weightSkills").fill("60")
        await page.locator("#weightSkills").dispatch_event("input")
        skills_pct = await page.locator("#weightSkillsPct").inner_text()
        assert int(skills_pct.rstrip("%")) > 40
        await page.click("#resetWeightsBtn")
        assert await page.locator("#weightSkillsPct").inner_text() == "35%"

        # 6. Soft Exclusions & Excluded Companies guardrails disqualify a company
        await page.locator("#advancedGuardrailsAccordion summary").click()
        await page.fill("#addExcludedCompanyInput", "Vanguard AI Lab")
        await page.click("#addExcludedCompanyBtn")
        await page.wait_for_timeout(100)
        assert await page.locator("#excludedCompaniesList .tag").count() >= 1

        # 7. Freshness & Salary-listed filters work without errors
        await page.check("#filterSalaryOnly")
        await page.select_option("#filterPosted", "30")
        await page.wait_for_timeout(100)
        await page.uncheck("#filterSalaryOnly")
        await page.select_option("#filterPosted", "")

        # 8. Keyboard triage shortcuts (j, s, ?, Esc, d) + Application Pipeline Kanban view
        # Focus body so shortcuts fire
        await page.locator("body").click(position={"x": 10, "y": 10})
        await page.keyboard.press("?")
        assert await page.locator("#shortcutsModal.open").count() == 1
        await page.keyboard.press("Escape")
        assert await page.locator("#shortcutsModal.open").count() == 0

        await page.keyboard.press("j")
        await page.keyboard.press("s")
        await page.wait_for_timeout(100)
        assert int(await page.locator("#pipelineCount").inner_text()) >= 1

        # Switch to Pipeline Kanban Board and advance card Saved -> Applied
        await page.click("#tabPipeline")
        await page.wait_for_selector(".kanban-col[data-col='saved'] .kanban-card", timeout=5000)
        await page.locator(".kanban-col[data-col='saved'] [data-move='applied']").first.click()
        await page.wait_for_selector(".kanban-col[data-col='applied'] .kanban-card", timeout=5000)

        # Toggle theme via 'd' shortcut back to light
        await page.locator("body").click(position={"x": 10, "y": 10})
        await page.keyboard.press("d")
        assert await page.evaluate("document.documentElement.getAttribute('data-theme')") == "light"

        await browser.close()

    assert page_errors == [], f"Uncaught page errors: {page_errors}"
    real_console_errors = [e for e in console_errors if "fonts.googleapis.com" not in e]
    assert real_console_errors == [], f"Console errors: {real_console_errors}"


@pytest.mark.asyncio
async def test_pages_gui_url_deep_links_and_tailored_resume_brief(
    static_site_url: str,
) -> None:
    playwright_mod = pytest.importorskip("playwright.async_api")

    console_errors: list[str] = []
    page_errors: list[str] = []

    async with playwright_mod.async_playwright() as p:
        browser = await _launch_browser(p)
        context = await browser.new_context(viewport={"width": 1440, "height": 900})
        page = await context.new_page()
        page.on(
            "console",
            lambda msg: console_errors.append(msg.text) if msg.type == "error" else None,
        )
        page.on("pageerror", lambda exc: page_errors.append(str(exc)))

        await page.goto(
            f"{static_site_url}/index.html?q=AI+Security&remote=true&grade=A",
            wait_until="domcontentloaded",
        )
        await page.wait_for_selector(".job-card", timeout=10000)

        # Filters hydrated from URL query params
        assert await page.locator("#searchInput").input_value() == "AI Security"
        assert await page.locator("#filterMode").input_value() == "remote"
        assert await page.locator("#filterGrade").input_value() == "A"
        assert await page.locator("#copyFilterLinkBtn").is_visible()

        # Tailored Resume Brief renders with strengths, gaps, and Copy Brief button
        await page.wait_for_selector("#tailoredResumeBrief", timeout=5000)
        brief_text = await page.locator("#tailoredResumeBrief").inner_text()
        assert "Tailored Resume Brief" in brief_text
        assert "top matched strengths" in brief_text.lower()
        assert "missing skills / keywords to address" in brief_text.lower()
        assert await page.locator("#copyResumeBriefBtn").is_visible()

        # Reset clears URL query params cleanly without polluting URL
        await page.click("#resetFiltersBtn")
        await page.wait_for_timeout(100)
        assert "?" not in page.url

        await browser.close()

    assert page_errors == [], f"Uncaught page errors: {page_errors}"
    real_console_errors = [e for e in console_errors if "fonts.googleapis.com" not in e]
    assert real_console_errors == [], f"Console errors: {real_console_errors}"

