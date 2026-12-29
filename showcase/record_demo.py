"""Record the ~44 s silent showcase walkthrough of the REAL dashboard (1280x720) and export demo_45s.mp4.

Prerequisites (once):   pip install playwright imageio-ffmpeg && python -m playwright install chromium
Run:                    python showcase/seed_demo.py      # resets TEST_DATABASE_URL, never DATABASE_URL
                        python showcase/record_demo.py    # starts showcase/demo_server.py itself, writes showcase/out/demo_45s.mp4

The recording drives the real UI with a real mouse. Chapter banners, the cursor and the click ripple are injected
in-page (the context bypasses the dashboard's strict CSP for that only). Nothing is faked on screen: every figure
is read from the database by the app.
"""
import _testdb  # noqa: F401  (must be first: DATABASE_URL -> TEST_DATABASE_URL)

import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import imageio_ffmpeg
import psycopg
from playwright.sync_api import sync_playwright

from _testdb import ROOT, TEST_DATABASE_URL
from demo_server import EMAIL, PASSWORD, PORT

OUT = ROOT / "showcase" / "out"
BASE = f"http://127.0.0.1:{PORT}"
PROJECT = "PRJ-SBX-2"
STAGE_SECONDS = 8.0           # each chapter holds for this long, whatever the clicks took
SIZE = {"width": 1280, "height": 720}

OVERLAY_JS = r"""
(() => {
  const css = `
  #demo-banner{position:fixed;left:50%;top:10px;transform:translateX(-50%);z-index:2147483646;max-width:1000px;
    background:rgba(16,24,40,.93);color:#fff;border-radius:10px;padding:9px 20px;font:600 17px/1.3 system-ui,"Segoe UI",sans-serif;
    box-shadow:0 6px 24px rgba(0,0,0,.35);text-align:center;pointer-events:none;transition:opacity .35s}
  #demo-banner small{display:block;font:400 13px/1.35 system-ui,"Segoe UI",sans-serif;color:#c7d2e4;margin-top:2px}
  #demo-banner b{color:#7dd3a8} #demo-banner.hide{opacity:0}
  #demo-chip{position:fixed;right:14px;bottom:14px;z-index:2147483646;background:rgba(16,24,40,.93);color:#e6edf7;border-radius:8px;
    padding:7px 12px;font:12px/1.4 ui-monospace,Consolas,monospace;pointer-events:none;opacity:0;transition:opacity .35s}
  #demo-chip.show{opacity:1}
  #demo-cursor{position:fixed;left:0;top:0;width:22px;height:22px;margin:-11px 0 0 -11px;border-radius:50%;z-index:2147483647;
    background:rgba(255,196,0,.55);border:2px solid #ff9f00;pointer-events:none;transition:transform .08s}
  #demo-cursor.down{transform:scale(.7)}
  .demo-ripple{position:fixed;width:12px;height:12px;margin:-6px 0 0 -6px;border-radius:50%;border:3px solid #ff9f00;z-index:2147483645;
    pointer-events:none;animation:demo-rip .6s ease-out forwards}
  @keyframes demo-rip{to{transform:scale(5);opacity:0}}`;
  const boot = () => {
    if (document.getElementById('demo-banner')) return;
    const st = document.createElement('style'); st.textContent = css; document.head.append(st);
    for (const [id, cls] of [['demo-banner','hide'],['demo-chip',''],['demo-cursor','']]) {
      const d = document.createElement('div'); d.id = id; if (cls) d.className = cls; document.body.append(d);
    }
    const cur = document.getElementById('demo-cursor');
    addEventListener('mousemove', e => { cur.style.left = e.clientX + 'px'; cur.style.top = e.clientY + 'px'; }, true);
    addEventListener('mousedown', e => { cur.classList.add('down');
      const r = document.createElement('div'); r.className = 'demo-ripple'; r.style.left = e.clientX + 'px'; r.style.top = e.clientY + 'px';
      document.body.append(r); setTimeout(() => r.remove(), 700); }, true);
    addEventListener('mouseup', () => cur.classList.remove('down'), true);
  };
  window.__banner = (title, sub) => { const b = document.getElementById('demo-banner');
    b.innerHTML = '<span></span><small></small>'; b.firstChild.textContent = title; b.lastChild.textContent = sub || '';
    b.classList.remove('hide'); };
  window.__chip = (text) => { const c = document.getElementById('demo-chip'); c.textContent = text || ''; c.classList.toggle('show', !!text); };
  if (document.readyState === 'loading') addEventListener('DOMContentLoaded', boot); else boot();
})();
"""


def wait_for_server(proc: subprocess.Popen, timeout: float = 60.0) -> None:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if proc.poll() is not None:
            raise SystemExit("demo server exited early")
        try:
            urllib.request.urlopen(f"{BASE}/health", timeout=2).read()
            return
        except OSError:
            time.sleep(0.5)
    raise SystemExit("demo server did not become ready")


def checkpoint_facts() -> str:
    """Real facts about the paused gate, read straight from Postgres (the PostgresSaver tables)."""
    with psycopg.connect(TEST_DATABASE_URL, prepare_threshold=None) as c:
        row = c.execute("SELECT approval_request_id::text, thread_id, status FROM public.approval_requests "
                        "WHERE gate_type = 'NCR_CLOSURE' ORDER BY created_at DESC LIMIT 1").fetchone()
        if not row:
            raise SystemExit("no NCR_CLOSURE gate exists: the cube approval did not open one")
        n = c.execute("SELECT count(*) FROM langgraph.checkpoints WHERE thread_id = %s", (row[1],)).fetchone()[0]
    return f"thread {row[1][:8]}.. | status {row[2]} | {n} checkpoints saved in Postgres"


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    for old in OUT.glob("*.webm"):
        old.unlink()
    # the child re-resolves the test database itself; it must not inherit the redirected DATABASE_URL
    env = {k: v for k, v in os.environ.items() if k != "DATABASE_URL"}
    server = subprocess.Popen([sys.executable, str(ROOT / "showcase" / "demo_server.py")], cwd=str(ROOT), env=env)
    try:
        wait_for_server(server)
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            ctx = browser.new_context(viewport=SIZE, record_video_dir=str(OUT), record_video_size=SIZE,
                                      bypass_csp=True, color_scheme="light")
            ctx.add_init_script(OVERLAY_JS)
            page = ctx.new_page()
            t0 = time.monotonic()

            def banner(title, sub=""):
                page.evaluate("([t, s]) => window.__banner(t, s)", [title, sub])

            def chip(text=""):
                page.evaluate("(t) => window.__chip(t)", text)

            cuts = []                      # (start, end) in recording time: server waits cut from the final video
            keep = 0.8                     # seconds of any wait that stay visible

            def waited(fn, *a, **kw):
                """Run a wait that depends on the (remote) database; cut the dead time from the exported video."""
                a0 = time.monotonic() - t0
                out = fn(*a, **kw)
                a1 = time.monotonic() - t0
                if a1 - a0 > keep + 0.4:
                    cuts.append((a0 + keep, a1))
                    print(f"  cut {a1 - a0 - keep:.1f}s of waiting at {a0:.1f}s")
                return out

            def active():
                return time.monotonic() - t0 - sum(b - a for a, b in cuts)

            def hold_until(seconds):
                left = seconds - active()
                if left > 0:
                    page.wait_for_timeout(int(left * 1000))
                else:
                    print(f"  (running {-left:.1f}s behind schedule)")

            def click(locator, steps=22):
                locator.scroll_into_view_if_needed()
                box = locator.bounding_box()
                page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2, steps=steps)
                page.wait_for_timeout(180)
                page.mouse.down()
                page.wait_for_timeout(80)
                page.mouse.up()

            # ---- intro + sign-in (0 - 6 s) --------------------------------------------------------------
            page.goto(BASE)
            page.wait_for_selector("#login-form")
            banner("Construction Operations Engine", "Human truth + automated pre-fill · AI drafts, humans lock")
            page.mouse.move(640, 360)
            click(page.locator("input[name=email]"))
            page.keyboard.type(EMAIL, delay=25)
            click(page.locator("input[name=password]"))
            page.keyboard.type(PASSWORD, delay=25)
            click(page.locator("#login-form button[type=submit]"))
            page.wait_for_selector("#app:not([hidden])")
            page.select_option("#project", PROJECT)
            hold_until(5.0)

            # ---- 1. parsed field update (5 - 13 s) ------------------------------------------------------
            banner("1 · Field message → typed JSON",
                   "WhatsApp cube-test text parsed into structured fields: Decimal strengths + per-field confidence")
            click(page.locator("button[data-tab=capture]"))
            waited(page.wait_for_selector, ".capture")
            page.wait_for_timeout(900)
            click(page.locator("pre.json"), steps=30)
            page.mouse.wheel(0, 0)
            page.wait_for_timeout(1500)
            click(page.locator(".conf progress").first, steps=20)
            hold_until(13.0)

            # ---- 2. failed cube locks billing (13 - 21 s) -----------------------------------------------
            banner("2 · Failed cube test → billing locked",
                   "18.00 MPa vs 25 MPa target: the linked eMB rows flip to HOLD_BILLING and an NCR opens")
            page.mouse.wheel(0, 260)
            page.wait_for_timeout(500)
            click(page.locator("#approve-qc"))
            waited(page.wait_for_selector, ".capture .pill.bad", timeout=90000)
            page.wait_for_timeout(500)
            held = page.locator(".pill.bad", has_text="HOLD_BILLING").first
            page.mouse.wheel(0, 200)
            page.wait_for_timeout(400)
            click(held, steps=25)
            hold_until(21.0)

            # ---- 3. LangGraph interrupt() gate (21 - 29 s) ----------------------------------------------
            banner("3 · Workflow paused at interrupt()",
                   "LangGraph gate waits for the Director · state checkpointed with PostgresSaver")
            chip(checkpoint_facts())
            click(page.locator("button[data-tab=inbox]"))
            card = page.locator(".card", has_text="NCR-").first
            waited(card.wait_for, timeout=60000)
            card.scroll_into_view_if_needed()
            page.wait_for_timeout(600)
            click(card.get_by_role("button", name="Show evidence"))
            waited(page.wait_for_selector, "th:has-text('ncr id')", timeout=60000)
            page.wait_for_timeout(1200)
            hold_until(29.0)

            # ---- 4. Director sign-off + audit log (29 - 40 s) -------------------------------------------
            banner("4 · Director signs off → gate resumes",
                   "Only a Director can close the NCR; the decision lands in the approval log")
            chip("")
            card.locator("textarea").click()
            page.keyboard.type("Core test ordered; slab retest + corrective action agreed.", delay=18)
            click(card.get_by_role("button", name="Approve", exact=True))
            waited(page.wait_for_selector, "#toast div", timeout=90000)
            page.wait_for_timeout(900)
            click(page.locator("button[data-tab=capture]"))
            waited(page.wait_for_selector, "#decision-log")
            waited(page.wait_for_selector, "tbody tr:has-text('NCR_CLOSURE')", timeout=60000)
            page.wait_for_timeout(600)
            page.locator("#decision-log").scroll_into_view_if_needed()
            row = page.locator("tbody tr", has_text="NCR_CLOSURE").first
            click(row, steps=28)
            hold_until(37.0)
            page.evaluate("window.scrollTo(0, 0)")
            page.wait_for_timeout(600)
            click(page.locator(".pill.good", has_text="READY").first, steps=25)
            hold_until(40.5)

            # ---- outro (to ~44 s) -----------------------------------------------------------------------
            banner("Physical truth stays human · AI drafts, humans lock",
                   "Parsed → staged → approved → audited. Math is deterministic Decimal, never an LLM.")
            hold_until(44.0)
            print(f"recorded {time.monotonic() - t0:.1f}s, {active():.1f}s after cuts")
            video = page.video
            ctx.close()
            webm = Path(video.path())
            browser.close()
    finally:
        server.terminate()
        try:
            server.wait(10)
        except subprocess.TimeoutExpired:
            server.kill()

    mp4 = OUT / "demo_45s.mp4"
    vf = "fps=30"
    if cuts:
        drop = "+".join(f"between(t,{a:.3f},{b:.3f})" for a, b in cuts)
        vf += f",select='not({drop})',setpts=N/(30*TB)"
    subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-i", str(webm), "-vf", vf, "-an", "-c:v", "libx264",
                    "-pix_fmt", "yuv420p", "-r", "30", "-movflags", "+faststart", str(mp4)], check=True)
    print(f"wrote {mp4}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
