#!/usr/bin/env python3
"""agent-app-tester: test a web app like different people on different phones.

Each persona in personas.json is one kind of user: a viewport, a language,
a text size, a device scale factor. The tool loads your URL in a real
headless Chromium once per persona, takes a screenshot, and runs
deterministic in-page layout checks: horizontal overflow, elements sticking
out of the viewport, clipped text, and tap targets smaller than 44px.

No model calls, no cloud phones, nothing leaves your machine. The checks
are plain JavaScript measurements, so results are reproducible.

Usage:
    python tester.py test <url> [--personas anna,malik] [--out runs/<id>]
                         [--only-blockers]
    python tester.py report <run-dir>
    python tester.py personas [--file personas.json]

Exit codes for `test`: 0 = run finished, no blocker found.
1 = at least one blocker found. 2 = error (bad URL, unknown persona,
browser failed to start).
"""

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_PERSONAS = HERE / "personas.json"
MIN_TAP_TARGET_PX = 44
SEVERITY_ORDER = {"blocker": 0, "major": 1, "minor": 2}

# In-page layout checks, run with page.evaluate(). Returns a list of
# findings: {type, severity, detail, element, px}.
CHECK_JS = """() => {
  // Use the layout viewport (clientWidth), not window.innerWidth: on a
  // phone the browser widens the visual viewport to fit overflowing
  // content, which would hide the very overflow we are looking for.
  const vw = document.documentElement.clientWidth;
  const findings = [];
  const doc = document.documentElement;
  const hOverflow = doc.scrollWidth - vw;
  if (hOverflow > 0) {
    findings.push({type: 'horizontal-overflow',
      severity: hOverflow >= 40 ? 'blocker' : 'major',
      detail: 'Page is ' + hOverflow + 'px wider than the viewport (' +
        doc.scrollWidth + 'px vs ' + vw + 'px)',
      element: 'document', px: hOverflow});
  }
  const clippedSeen = new Set();
  document.querySelectorAll('body *').forEach(el => {
    const r = el.getBoundingClientRect();
    if (r.width === 0 || r.height === 0) return;
    // Element overflow: only report the outermost overflowing element,
    // so a wide parent and its wide child do not each get a finding.
    const over = Math.max(0, r.right - vw) + Math.max(0, -r.left);
    if (over > 1) {
      const parent = el.parentElement;
      if (parent && parent !== document.body) {
        const pr = parent.getBoundingClientRect();
        if (Math.max(0, pr.right - vw) + Math.max(0, -pr.left) > 1) return;
      }
      const tag = el.tagName.toLowerCase();
      const cls = (typeof el.className === 'string' ? el.className.split(' ')[0] : '');
      const text = (el.textContent || '').trim().replace(/\\s+/g, ' ').slice(0, 60);
      findings.push({type: 'element-overflow',
        severity: over >= 40 ? 'blocker' : 'major',
        detail: '<' + tag + (cls ? '.' + cls : '') + '> sticks out of the viewport by ' +
          Math.round(over) + 'px' + (text ? ': "' + text + '"' : ''),
        element: tag, px: Math.round(over)});
    }
    const cs = getComputedStyle(el);
    if ((cs.overflow === 'hidden' || cs.overflowX === 'hidden' || cs.overflowY === 'hidden') &&
        (el.scrollHeight > el.clientHeight + 1 || el.scrollWidth > el.clientWidth + 1)) {
      const key = el.tagName + '|' + el.className;
      if (!clippedSeen.has(key)) {
        clippedSeen.add(key);
        findings.push({type: 'clipped-text', severity: 'major',
          detail: '<' + el.tagName.toLowerCase() + '> clips its content (' +
            el.scrollWidth + 'x' + el.scrollHeight + ' inside ' +
            el.clientWidth + 'x' + el.clientHeight + ')',
          element: el.tagName.toLowerCase(), px: 0});
      }
    }
  });
  document.querySelectorAll('button, a, input, select, [role="button"]').forEach(el => {
    const r = el.getBoundingClientRect();
    if (r.width === 0 || r.height === 0) return;
    if (r.width < 44 || r.height < 44) {
      const text = (el.textContent || el.value || el.getAttribute('aria-label') || '').trim().slice(0, 40);
      findings.push({type: 'small-tap-target', severity: 'minor',
        detail: '<' + el.tagName.toLowerCase() + '> is ' + Math.round(r.width) + 'x' +
          Math.round(r.height) + 'px, smaller than the 44px minimum' +
          (text ? ': "' + text + '"' : ''),
        element: el.tagName.toLowerCase(), px: 0});
    }
  });
  return findings;
}"""


def load_personas(path=DEFAULT_PERSONAS):
    """Load and validate the persona list. Raises ValueError on bad data."""
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    personas = data["personas"] if isinstance(data, dict) else data
    if not personas:
        raise ValueError(f"no personas in {path}")
    for p in personas:
        for field in ("name", "viewport", "locale", "text_scale"):
            if field not in p:
                raise ValueError(f"persona {p.get('name', '?')} is missing {field!r}")
        if "width" not in p["viewport"] or "height" not in p["viewport"]:
            raise ValueError(f"persona {p['name']} viewport needs width and height")
    return personas


def select_personas(all_personas, names=None):
    """Return the requested personas, in file order. Unknown names raise."""
    if not names:
        return list(all_personas)
    wanted = [n.strip() for n in names.split(",") if n.strip()]
    by_name = {p["name"]: p for p in all_personas}
    missing = [n for n in wanted if n not in by_name]
    if missing:
        raise ValueError(f"unknown persona(s): {', '.join(missing)}")
    return [by_name[n] for n in wanted]


def sort_findings(findings):
    return sorted(findings, key=lambda f: SEVERITY_ORDER.get(f["severity"], 9))


def run_persona(browser, url, persona, out_dir):
    """Load url as one persona, screenshot it, run the layout checks."""
    context = browser.new_context(
        viewport={"width": persona["viewport"]["width"],
                  "height": persona["viewport"]["height"]},
        locale=persona["locale"],
        device_scale_factor=persona.get("device_scale_factor", 1),
        is_mobile=persona.get("is_mobile", False),
        has_touch=persona.get("is_mobile", False),
    )
    try:
        page = context.new_page()
        page.goto(url, wait_until="networkidle", timeout=30000)
        page.wait_for_timeout(400)
        # Text scaling: grow the root font size, which scales rem-based text
        # the way a phone's larger-text setting does.
        scale = float(persona["text_scale"])
        if scale != 1.0:
            page.add_style_tag(
                content=f"html {{ font-size: {int(scale * 100)}% !important; }}")
            page.wait_for_timeout(300)
        if persona.get("rtl"):
            page.add_style_tag(content="html { direction: rtl; }")
            page.wait_for_timeout(200)
        findings = sort_findings(page.evaluate(CHECK_JS))
        shot = out_dir / f"{persona['name']}.png"
        page.screenshot(path=str(shot))
        return {
            "persona": persona["name"],
            "label": persona.get("label", persona["name"]),
            "viewport": persona["viewport"],
            "locale": persona["locale"],
            "text_scale": scale,
            "screenshot": shot.name,
            "findings": findings,
        }
    finally:
        context.close()


def write_summary(out_dir, run_id, url, results, only_blockers=False):
    """Write SUMMARY.md: blocker-first, one section per persona.

    With only_blockers, only blocker findings are listed (findings.json
    still records everything); the counts then cover listed findings.
    """
    if only_blockers:
        results = [{**r, "findings": [f for f in r["findings"]
                                      if f["severity"] == "blocker"]}
                   for r in results]
    total = sum(len(r["findings"]) for r in results)
    blockers = sum(1 for r in results
                   for f in r["findings"] if f["severity"] == "blocker")
    lines = [f"# Test run {run_id}", "",
             f"URL: {url}", "",
             f"{len(results)} personas, {total} findings, "
             f"{blockers} blocker(s).", ""]
    if only_blockers:
        lines.append("Only blocker findings are listed in this summary; "
                     "see findings.json for the full list.")
        lines.append("")
    ordered = sorted(results, key=lambda r: (
        0 if any(f["severity"] == "blocker" for f in r["findings"]) else 1,
        r["persona"]))
    for r in ordered:
        counts = {}
        for f in r["findings"]:
            counts[f["severity"]] = counts.get(f["severity"], 0) + 1
        summary = ", ".join(f"{n} {s}" for s, n in sorted(counts.items())) \
            or "no findings"
        lines.append(f"## {r['persona']} — {r['label']}")
        lines.append(f"Viewport {r['viewport']['width']}x{r['viewport']['height']}, "
                     f"locale {r['locale']}, text {r['text_scale']}x. "
                     f"{summary}. Screenshot: {r['screenshot']}")
        lines.append("")
        for f in r["findings"]:
            lines.append(f"- **{f['severity']}** [{f['type']}] {f['detail']}")
        lines.append("")
    (out_dir / "SUMMARY.md").write_text("\n".join(lines), encoding="utf-8")
    return blockers


def run_test(url, personas, out_dir, personas_file=DEFAULT_PERSONAS, browser=None,
             only_blockers=False):
    """Run every persona against url. Returns (results, blockers).

    Pass a Playwright browser to reuse it (tests do); otherwise a fresh
    browser is launched. The sync API allows only one Playwright session
    per thread, so callers must not open a second one while one is live.
    """
    from playwright.sync_api import sync_playwright

    out_dir.mkdir(parents=True, exist_ok=True)
    run_id = out_dir.name
    results = []
    if browser is None:
        with sync_playwright() as p:
            owned = p.chromium.launch()
            try:
                for persona in personas:
                    results.append(run_persona(owned, url, persona, out_dir))
            finally:
                owned.close()
    else:
        for persona in personas:
            results.append(run_persona(browser, url, persona, out_dir))
    payload = {"run_id": run_id, "url": url,
               "ran_at": datetime.now(timezone.utc).isoformat(),
               "personas": results}
    (out_dir / "findings.json").write_text(
        json.dumps(payload, indent=2), encoding="utf-8")
    blockers = write_summary(out_dir, run_id, url, results,
                             only_blockers=only_blockers)
    return results, blockers


def cmd_test(args):
    try:
        all_personas = load_personas(args.file)
        personas = select_personas(all_personas, args.personas)
    except (OSError, ValueError, json.JSONDecodeError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    out_dir = Path(args.out) if args.out else Path("runs") / datetime.now(
        timezone.utc).strftime("%Y%m%d-%H%M%S")
    try:
        results, blockers = run_test(args.url, personas, out_dir,
                                     only_blockers=args.only_blockers)
    except Exception as e:  # browser failed, bad URL, timeout
        print(f"error: {e}", file=sys.stderr)
        return 2
    total = sum(len(r["findings"]) for r in results)
    print(f"run {out_dir}: {len(results)} personas, {total} findings, "
          f"{blockers} blocker(s)")
    for r in results:
        n = len(r["findings"])
        b = sum(1 for f in r["findings"] if f["severity"] == "blocker")
        print(f"  {r['persona']}: {n} finding(s), {b} blocker(s) — "
              f"{r['screenshot']}")
    print(f"summary: {out_dir / 'SUMMARY.md'}")
    return 1 if blockers else 0


def cmd_report(args):
    run_dir = Path(args.run)
    summary = run_dir / "SUMMARY.md"
    if not summary.is_file():
        print(f"error: no SUMMARY.md in {run_dir}", file=sys.stderr)
        return 2
    print(summary.read_text(encoding="utf-8"))
    return 0


def cmd_personas(args):
    try:
        personas = load_personas(args.file)
    except (OSError, ValueError, json.JSONDecodeError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    for p in personas:
        vp = p["viewport"]
        print(f"{p['name']}: {p.get('label', '')} — "
              f"{vp['width']}x{vp['height']}, {p['locale']}, "
              f"text {p['text_scale']}x")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Test a web app like different people on different phones.")
    sub = parser.add_subparsers(dest="command", required=True)

    t = sub.add_parser("test", help="run all personas against a URL")
    t.add_argument("url")
    t.add_argument("--personas", default=None,
                   help="comma-separated persona names, default all")
    t.add_argument("--out", default=None,
                   help="run directory, default runs/<timestamp>")
    t.add_argument("--file", default=str(DEFAULT_PERSONAS),
                   help="personas file, default personas.json")
    t.add_argument("--only-blockers", action="store_true",
                   help="list only blocker findings in SUMMARY.md")
    t.set_defaults(func=cmd_test)

    r = sub.add_parser("report", help="print the summary of a run")
    r.add_argument("run")
    r.set_defaults(func=cmd_report)

    p = sub.add_parser("personas", help="list the personas")
    p.add_argument("--file", default=str(DEFAULT_PERSONAS))
    p.set_defaults(func=cmd_personas)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
