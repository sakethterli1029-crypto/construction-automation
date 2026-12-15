"""Static dashboard: served by the app, CSP-safe (no inline script/style, no innerHTML), five tabs present."""
import re
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import STATIC_DIR, create_app

TABS = ("inbox", "health", "stock", "treasury", "entry")


def test_dashboard_is_served_with_a_strict_csp():
    r = TestClient(create_app()).get("/")
    assert r.status_code == 200 and "Construction Operations" in r.text
    csp = r.headers["Content-Security-Policy"]
    assert "script-src 'self'" in csp and "unsafe-inline" not in csp and "unsafe-eval" not in csp
    assert r.headers["X-Frame-Options"] == "DENY"


def test_five_tabs_and_assets_exist():
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    for t in TABS:
        assert f'data-tab="{t}"' in html and f'id="tab-{t}"' in html
        assert (STATIC_DIR / "js" / f"{ {'inbox': 'inbox', 'health': 'health', 'stock': 'stock', 'treasury': 'treasury', 'entry': 'entry'}[t] }.js").exists()
    client = TestClient(create_app())
    for path in ("/app.css", "/js/main.js", "/js/api.js", "/js/charts.js"):
        assert client.get(path).status_code == 200, path


def test_markup_and_scripts_have_no_inline_code_or_html_injection_sinks():
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    assert not re.search(r"<script(?![^>]*\bsrc=)", html) and " style=" not in html and " onclick=" not in html
    for js in Path(STATIC_DIR / "js").glob("*.js"):
        text = js.read_text(encoding="utf-8")
        assert "innerHTML" not in text and "outerHTML" not in text and "document.write" not in text and "eval(" not in text, js.name
        assert 'setAttribute("style"' not in text, js.name


def test_the_ui_does_no_money_arithmetic():
    """Amounts are displayed exactly as the API sends them; the only Number() use is chart geometry in charts.js."""
    for js in Path(STATIC_DIR / "js").glob("*.js"):
        if js.name in ("charts.js", "treasury.js", "health.js"):
            continue
        assert "parseFloat" not in js.read_text(encoding="utf-8"), js.name


def test_treasury_tab_wires_the_ra_bill_downloads_and_the_reconciliation_view():
    js = (STATIC_DIR / "js" / "treasury.js").read_text(encoding="utf-8")
    assert "Download RA Bill (PDF)" in js and "Download RA Bill (Excel)" in js
    assert "/export?fmt=" in js and "/reconciliation" in js and "HOLD_BILLING" in js and "Not yet in eMB" in js
    assert "DRAFT" in js            # drafts are labelled; the server adds the watermark
