"""Tests for agent-app-tester. All browser tests run against the local
demo page over file://, so no network is needed."""

import csv
import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import tester

DEMO_URL = (Path(__file__).resolve().parent / "demo-app" / "index.html").as_uri()

CLEAN_HTML = """<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Clean page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{margin:0;font-family:system-ui}button{padding:14px 24px;font-size:16px}</style>
</head><body><main><h1>Hello</h1><p>A short clean page.</p>
<button>Send</button></main></body></html>"""

MINOR_ONLY_HTML = """<!DOCTYPE html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{margin:0;font-family:system-ui}button{padding:2px 4px;font-size:10px}</style>
</head><body><main><h1>Hello</h1><p>A short page with one tiny button.</p>
<button>OK</button></main></body></html>"""


def header_page(header_css, body_css=""):
    """A page whose header uses header_css; body_css pads for it or not."""
    return f"""<!DOCTYPE html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;{body_css}}}
header{{background:#111;color:#fff;{header_css}}}
main{{padding:16px}}</style></head><body>
<header>Site header</header>
<main><h1>Page title</h1><p>Body text under the header.</p></main>
</body></html>"""


# Fixed header, no padding: it sits on top of the page title.
FIXED_COVER_HTML = header_page(
    "position:fixed;top:0;left:0;right:0;height:80px")
# Same fixed header, but the page pads for it: nothing is covered.
FIXED_PADDED_HTML = header_page(
    "position:fixed;top:0;left:0;right:0;height:80px",
    body_css="padding-top:80px")
# Sticky header in normal flow pushes content down: nothing covered.
STICKY_OK_HTML = header_page("position:sticky;top:0;height:60px")
# Sticky header taking 40% of the viewport height covers the page
# while scrolling even though it starts in flow.
TALL_STICKY_HTML = header_page("position:sticky;top:0;height:40vh")


@pytest.fixture()
def browser():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        b = p.chromium.launch()
        yield b
        b.close()


def persona(name):
    return next(p for p in tester.load_personas() if p["name"] == name)


def test_personas_load():
    personas = tester.load_personas()
    assert len(personas) == 6
    for p in personas:
        assert p["viewport"]["width"] > 0 and p["viewport"]["height"] > 0
        assert p["locale"] and p["text_scale"] >= 1.0


def test_select_personas_subset():
    all_personas = tester.load_personas()
    picked = tester.select_personas(all_personas, "anna,malik")
    assert [p["name"] for p in picked] == ["anna", "malik"]


def test_select_unknown_persona_raises():
    with pytest.raises(ValueError, match="unknown persona"):
        tester.select_personas(tester.load_personas(), "nobody")


def test_demo_horizontal_overflow(browser, tmp_path):
    result = tester.run_persona(browser, DEMO_URL, persona("anna"), tmp_path)
    types = [f["type"] for f in result["findings"]]
    assert "horizontal-overflow" in types
    blocker = next(f for f in result["findings"]
                   if f["type"] == "horizontal-overflow")
    assert blocker["severity"] == "blocker"
    assert blocker["px"] > 0
    assert (tmp_path / "anna.png").is_file()


def test_demo_element_overflow(browser, tmp_path):
    result = tester.run_persona(browser, DEMO_URL, persona("anna"), tmp_path)
    assert any(f["type"] == "element-overflow" for f in result["findings"])


def test_demo_clipped_text_at_large_text(browser, tmp_path):
    result = tester.run_persona(browser, DEMO_URL, persona("malik"), tmp_path)
    assert any(f["type"] == "clipped-text" for f in result["findings"])


def test_demo_small_tap_target(browser, tmp_path):
    result = tester.run_persona(browser, DEMO_URL, persona("jonas"), tmp_path)
    small = [f for f in result["findings"]
             if f["type"] == "small-tap-target"]
    assert small and all(f["severity"] == "minor" for f in small)


def test_clean_page_no_blockers(browser, tmp_path):
    page_path = tmp_path / "clean.html"
    page_path.write_text(CLEAN_HTML, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    assert not any(f["severity"] == "blocker" for f in result["findings"])


def sticky_findings(browser, tmp_path, html):
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"] if f["type"] == "sticky-header"]


def test_fixed_header_covering_content_is_blocker(browser, tmp_path):
    found = sticky_findings(browser, tmp_path, FIXED_COVER_HTML)
    assert len(found) == 1
    assert found[0]["severity"] == "blocker"
    assert found[0]["px"] == 80
    assert "fixed header" in found[0]["detail"]
    assert "Page title" in found[0]["detail"]


def test_fixed_header_with_padding_not_flagged(browser, tmp_path):
    assert sticky_findings(browser, tmp_path, FIXED_PADDED_HTML) == []


def test_sticky_header_in_flow_not_flagged(browser, tmp_path):
    assert sticky_findings(browser, tmp_path, STICKY_OK_HTML) == []


def test_tall_sticky_header_is_blocker(browser, tmp_path):
    found = sticky_findings(browser, tmp_path, TALL_STICKY_HTML)
    assert len(found) == 1
    assert found[0]["severity"] == "blocker"
    assert "sticky header" in found[0]["detail"]
    assert "40% of the viewport" in found[0]["detail"]


def input_zoom_findings(browser, tmp_path, body_html):
    html = f"""<!DOCTYPE html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui}}</style></head>
<body><main>{body_html}</main></body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    # jonas is 1x text, so a 14px field stays 14px computed.
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"] if f["type"] == "input-zoom"]


def test_small_input_font_is_input_zoom(browser, tmp_path):
    found = input_zoom_findings(
        browser, tmp_path,
        '<input type="email" placeholder="Email" '
        'style="font-size:14px;padding:12px">'
        '<textarea aria-label="Notes" '
        'style="font-size:12px;padding:12px"></textarea>')
    assert len(found) == 2
    assert all(f["severity"] == "major" for f in found)
    assert "14px" in found[0]["detail"] and "Email" in found[0]["detail"]


def test_16px_input_not_flagged(browser, tmp_path):
    assert input_zoom_findings(
        browser, tmp_path,
        '<input type="text" style="font-size:16px;padding:12px">'
        '<select style="font-size:1rem;padding:12px">'
        "<option>One</option></select>") == []


def test_non_text_and_disabled_inputs_not_flagged(browser, tmp_path):
    assert input_zoom_findings(
        browser, tmp_path,
        '<input type="checkbox" style="font-size:10px">'
        '<input type="submit" value="Go" style="font-size:10px">'
        '<input type="text" disabled style="font-size:10px;padding:12px">'
        '<input type="text" readonly style="font-size:10px;padding:12px">'
        '<input type="hidden" style="font-size:10px">') == []


def viewport_zoom_findings(browser, tmp_path, viewport_content):
    html = f"""<!DOCTYPE html><html><head><meta charset="utf-8">
<meta name="viewport" content="{viewport_content}">
<style>body{{margin:0;font-family:system-ui}}</style></head>
<body><main><p>Hello</p></main></body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"] if f["type"] == "viewport-zoom"]


def test_user_scalable_no_is_viewport_zoom(browser, tmp_path):
    found = viewport_zoom_findings(
        browser, tmp_path,
        "width=device-width, initial-scale=1, user-scalable=no")
    assert len(found) == 1
    assert found[0]["severity"] == "major"
    assert "user-scalable=no" in found[0]["detail"]


def test_maximum_scale_under_2_is_viewport_zoom(browser, tmp_path):
    found = viewport_zoom_findings(
        browser, tmp_path,
        "width=device-width, initial-scale=1, maximum-scale=1.5")
    assert len(found) == 1
    assert "maximum-scale=1.5" in found[0]["detail"]


def test_zoomable_viewport_not_flagged(browser, tmp_path):
    assert viewport_zoom_findings(
        browser, tmp_path, "width=device-width, initial-scale=1") == []
    assert viewport_zoom_findings(
        browser, tmp_path,
        "width=device-width, initial-scale=1, user-scalable=yes, "
        "maximum-scale=5") == []


def image_alt_findings(browser, tmp_path, body_html):
    html = f"""<!DOCTYPE html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui}}
img,input{{width:80px;height:60px}}</style></head>
<body><main>{body_html}</main></body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"] if f["type"] == "image-alt"]


def test_image_without_alt_is_image_alt(browser, tmp_path):
    found = image_alt_findings(
        browser, tmp_path,
        '<img src="team-photo.jpg">'
        '<input type="image" src="search-icon.png">')
    assert len(found) == 2
    assert all(f["severity"] == "major" for f in found)
    assert "team-photo.jpg" in found[0]["detail"]
    assert "search-icon.png" in found[1]["detail"]


def test_alt_decorative_and_aria_images_not_flagged(browser, tmp_path):
    assert image_alt_findings(
        browser, tmp_path,
        '<img src="team.jpg" alt="The team in the office">'
        '<img src="divider.png" alt="">'
        '<img src="chart.png" aria-label="Sales by month">'
        '<span id="cap">Office map</span>'
        '<img src="map.png" aria-labelledby="cap">') == []


def test_hidden_and_presentation_images_not_flagged(browser, tmp_path):
    assert image_alt_findings(
        browser, tmp_path,
        '<img src="a.png" role="presentation">'
        '<img src="b.png" role="none">'
        '<img src="c.png" aria-hidden="true">'
        '<img src="d.png" style="display:none">') == []


def form_label_findings(browser, tmp_path, body_html):
    html = f"""<!DOCTYPE html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui}}
input,select,textarea{{font-size:16px;padding:12px}}</style></head>
<body><main>{body_html}</main></body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"] if f["type"] == "form-label"]


def test_unlabelled_fields_are_form_label(browser, tmp_path):
    found = form_label_findings(
        browser, tmp_path,
        '<input type="email" placeholder="Email address">'
        '<select><option>One</option></select>'
        '<textarea title="Notes"></textarea>')
    assert len(found) == 3
    assert all(f["severity"] == "major" for f in found)
    assert 'type="email"' in found[0]["detail"]
    assert "Email address" in found[0]["detail"]


def test_labelled_fields_not_flagged(browser, tmp_path):
    assert form_label_findings(
        browser, tmp_path,
        '<label for="email">Email</label>'
        '<input id="email" type="email">'
        '<label>City <input type="text"></label>'
        '<input type="search" aria-label="Search">'
        '<span id="notes-label">Notes</span>'
        '<textarea aria-labelledby="notes-label"></textarea>') == []


def test_button_like_and_hidden_fields_not_flagged(browser, tmp_path):
    assert form_label_findings(
        browser, tmp_path,
        '<input type="submit" value="Go">'
        '<input type="button" value="More">'
        '<input type="hidden" value="x">'
        '<input type="text" style="display:none">'
        '<input type="text" aria-hidden="true">') == []


def control_name_findings(browser, tmp_path, body_html):
    html = f"""<!DOCTYPE html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui}}
button,a,div{{display:inline-block;min-width:48px;min-height:48px}}
img{{width:48px;height:48px}}</style></head>
<body><main>{body_html}</main></body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"] if f["type"] == "control-name"]


def test_unnamed_controls_are_control_name(browser, tmp_path):
    found = control_name_findings(
        browser, tmp_path,
        '<button class="icon-close"></button>'
        '<a href="/home"><img src="home.png" alt=""></a>'
        '<div role="button" title="Menu"></div>')
    assert len(found) == 3
    assert all(f["severity"] == "major" for f in found)
    assert "icon-close" in found[0]["detail"]
    assert 'role="button"' in found[2]["detail"]


def test_named_controls_not_flagged(browser, tmp_path):
    assert control_name_findings(
        browser, tmp_path,
        '<button>Save</button>'
        '<button aria-label="Close"></button>'
        '<span id="menu-label">Menu</span>'
        '<button aria-labelledby="menu-label"></button>'
        '<a href="/home"><img src="home.png" alt="Home"></a>'
        '<a href="/about">About</a>') == []


def test_hidden_unnamed_controls_not_flagged(browser, tmp_path):
    assert control_name_findings(
        browser, tmp_path,
        '<button style="display:none"></button>'
        '<a href="/x" aria-hidden="true"></a>') == []


def html_lang_findings(browser, tmp_path, html_attrs):
    html = f"""<!DOCTYPE html><html{html_attrs}><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui}}</style></head>
<body><main><p>Hello</p></main></body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"] if f["type"] == "html-lang"]


def test_missing_html_lang_is_flagged(browser, tmp_path):
    found = html_lang_findings(browser, tmp_path, "")
    assert len(found) == 1
    assert found[0]["severity"] == "major"
    assert "no lang" in found[0]["detail"]
    assert len(html_lang_findings(browser, tmp_path, ' lang=""')) == 1


def test_malformed_html_lang_is_flagged(browser, tmp_path):
    found = html_lang_findings(browser, tmp_path, ' lang="en_GB"')
    assert len(found) == 1
    assert "en_GB" in found[0]["detail"]
    assert len(html_lang_findings(browser, tmp_path,
                                  ' lang="english"')) == 1


def test_valid_html_lang_not_flagged(browser, tmp_path):
    for attrs in (' lang="en"', ' lang="en-GB"', ' lang="ar"',
                  ' lang="zh-Hans-CN"'):
        assert html_lang_findings(browser, tmp_path, attrs) == []


def document_title_findings(browser, tmp_path, head_extra):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
{head_extra}
<style>body{{margin:0;font-family:system-ui}}</style></head>
<body><main><p>Hello</p></main></body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "document-title"]


def test_missing_document_title_is_flagged(browser, tmp_path):
    found = document_title_findings(browser, tmp_path, "")
    assert len(found) == 1
    assert found[0]["severity"] == "major"
    assert "no <title>" in found[0]["detail"]


def test_empty_document_title_is_flagged(browser, tmp_path):
    assert len(document_title_findings(
        browser, tmp_path, "<title></title>")) == 1
    assert len(document_title_findings(
        browser, tmp_path, "<title>   </title>")) == 1


def test_present_document_title_not_flagged(browser, tmp_path):
    assert document_title_findings(
        browser, tmp_path, "<title>Hello page</title>") == []


def frame_title_findings(browser, tmp_path, body_extra):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Frame page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui}}
iframe{{width:300px;height:200px;border:0}}</style></head>
<body><main><p>Hello</p>{body_extra}</main></body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"] if f["type"] == "frame-title"]


def test_untitled_iframe_is_flagged(browser, tmp_path):
    found = frame_title_findings(
        browser, tmp_path, '<iframe src="about:blank"></iframe>')
    assert len(found) == 1
    assert found[0]["severity"] == "major"
    assert "no title" in found[0]["detail"]
    assert len(frame_title_findings(
        browser, tmp_path,
        '<iframe src="about:blank" title="  "></iframe>')) == 1


def test_named_iframe_not_flagged(browser, tmp_path):
    for extra in (
            '<iframe src="about:blank" title="Video player"></iframe>',
            '<iframe src="about:blank" aria-label="Map"></iframe>',
            '<span id="cap">Signup form</span>'
            '<iframe src="about:blank" aria-labelledby="cap"></iframe>'):
        assert frame_title_findings(browser, tmp_path, extra) == []


def test_hidden_iframe_not_flagged(browser, tmp_path):
    assert frame_title_findings(
        browser, tmp_path,
        '<iframe src="about:blank" style="display:none"></iframe>'
        '<iframe src="about:blank" aria-hidden="true"></iframe>'
        '<iframe src="about:blank" role="presentation"></iframe>'
        '<iframe src="about:blank" '
        'style="width:1px;height:1px"></iframe>') == []


def positive_tabindex_findings(browser, tmp_path, body_extra):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Tabindex page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui}}</style></head>
<body><main><p>Hello</p>{body_extra}</main></body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "positive-tabindex"]


def test_positive_tabindex_is_flagged(browser, tmp_path):
    found = positive_tabindex_findings(
        browser, tmp_path,
        '<button tabindex="2">Jump first</button>'
        '<a href="#x" tabindex=" 5 ">Later link</a>')
    assert len(found) == 2
    assert found[0]["severity"] == "major"
    assert 'tabindex="2"' in found[0]["detail"]


def test_zero_and_negative_tabindex_not_flagged(browser, tmp_path):
    assert positive_tabindex_findings(
        browser, tmp_path,
        '<button tabindex="0">Natural</button>'
        '<div tabindex="-1">Script focus</div>'
        '<button>No tabindex</button>') == []


def test_hidden_or_disabled_positive_tabindex_not_flagged(
        browser, tmp_path):
    assert positive_tabindex_findings(
        browser, tmp_path,
        '<button tabindex="1" disabled>Disabled</button>'
        '<button tabindex="1" style="display:none">Hidden</button>'
        '<input type="hidden" tabindex="1">') == []


def meta_refresh_findings(browser, tmp_path, head_extra):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Refresh page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
{head_extra}
<style>body{{margin:0;font-family:system-ui}}</style></head>
<body><main><p>Hello</p></main></body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"] if f["type"] == "meta-refresh"]


def test_delayed_meta_refresh_is_flagged(browser, tmp_path):
    found = meta_refresh_findings(
        browser, tmp_path,
        '<meta http-equiv="refresh" content="30">')
    assert len(found) == 1
    assert found[0]["severity"] == "major"
    assert "30 second" in found[0]["detail"]
    assert len(meta_refresh_findings(
        browser, tmp_path,
        '<meta http-equiv="Refresh" '
        'content=" 5 ; url=https://example.com/">')) == 1


def test_no_meta_refresh_not_flagged(browser, tmp_path):
    assert meta_refresh_findings(browser, tmp_path, "") == []
    assert meta_refresh_findings(
        browser, tmp_path,
        '<meta http-equiv="content-type" content="text/html">') == []


def test_over_20_hour_meta_refresh_not_flagged(browser, tmp_path):
    assert meta_refresh_findings(
        browser, tmp_path,
        '<meta http-equiv="refresh" content="72001">') == []


def aria_hidden_focus_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Hidden page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui}}
a,button{{display:inline-block;min-width:44px;min-height:44px}}</style>
</head><body><main>{body}</main></body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "aria-hidden-focus"]


def test_focusable_inside_aria_hidden_is_flagged(browser, tmp_path):
    found = aria_hidden_focus_findings(
        browser, tmp_path,
        '<div aria-hidden="true"><a href="#x">Hidden link</a>'
        '<button>Hidden button</button></div>'
        '<button aria-hidden="true">Self hidden</button>'
        '<a href="#y">Visible link</a>')
    assert len(found) == 3
    assert found[0]["severity"] == "major"
    assert "Hidden link" in found[0]["detail"]


def test_aria_hidden_without_focusable_not_flagged(browser, tmp_path):
    assert aria_hidden_focus_findings(
        browser, tmp_path,
        '<span aria-hidden="true">*</span>'
        '<div aria-hidden="true"><p>Decorative copy</p></div>'
        '<a href="#y">Visible link</a>') == []


def test_removed_from_tab_order_not_flagged(browser, tmp_path):
    assert aria_hidden_focus_findings(
        browser, tmp_path,
        '<div aria-hidden="true">'
        '<a href="#x" tabindex="-1">Skipped link</a>'
        '<button disabled>Disabled</button>'
        '<button style="display:none">Not rendered</button>'
        '<input type="hidden"></div>'
        '<div aria-hidden="true" inert>'
        '<a href="#z">Inert link</a></div>') == []


def duplicate_id_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Duplicate page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui}}
input{{display:block;min-width:44px;min-height:44px;font-size:16px}}</style>
</head><body><main>{body}</main></body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "duplicate-id"]


def test_referenced_duplicate_id_is_flagged(browser, tmp_path):
    found = duplicate_id_findings(
        browser, tmp_path,
        '<label for="email">First email</label>'
        '<input id="email" type="email">'
        '<label for="email">Second email</label>'
        '<input id="email" type="email">'
        '<span id="hint">First hint</span><span id="hint">Second</span>'
        '<input type="text" aria-label="Name" '
        'aria-describedby="hint">')
    assert len(found) == 2
    assert found[0]["severity"] == "major"
    assert 'id="email" is used 2 times' in found[0]["detail"]
    assert "label for" in found[0]["detail"]
    assert "aria-describedby" in found[1]["detail"]


def test_unique_and_unreferenced_ids_not_flagged(browser, tmp_path):
    assert duplicate_id_findings(
        browser, tmp_path,
        '<label for="email">Email</label>'
        '<input id="email" type="email">'
        '<div id="card">One</div><div id="card">Two</div>') == []


def autocomplete_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Autocomplete page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui}}
input,select,textarea{{display:block;min-width:44px;min-height:44px;
font-size:16px}}</style>
</head><body><main>{body}</main></body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "autocomplete-valid"]


def test_invalid_autocomplete_is_flagged(browser, tmp_path):
    found = autocomplete_findings(
        browser, tmp_path,
        '<input type="email" aria-label="Email" '
        'autocomplete="email-address">'
        '<input type="text" aria-label="First name" '
        'autocomplete="given name">'
        '<input type="text" aria-label="Home name" '
        'autocomplete="home name">')
    assert len(found) == 3
    assert found[0]["severity"] == "major"
    assert 'autocomplete="email-address"' in found[0]["detail"]


def test_valid_autocomplete_not_flagged(browser, tmp_path):
    assert autocomplete_findings(
        browser, tmp_path,
        '<input type="email" aria-label="Email" '
        'autocomplete="work email">'
        '<input type="tel" aria-label="Phone" '
        'autocomplete="mobile tel">'
        '<input type="text" aria-label="Street" '
        'autocomplete="section-blue shipping street-address">'
        '<input type="text" aria-label="User" '
        'autocomplete="username webauthn">'
        '<input type="text" aria-label="Search" autocomplete="off">'
        '<input type="text" aria-label="No token">'
        '<input type="text" aria-label="Disabled" '
        'autocomplete="bogus" disabled>') == []


def nested_interactive_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Nested page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui}}
a,button,input{{display:inline-block;min-width:44px;min-height:44px;
font-size:16px}}</style>
</head><body><main>{body}</main></body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "nested-interactive"]


def test_nested_interactive_is_flagged(browser, tmp_path):
    found = nested_interactive_findings(
        browser, tmp_path,
        '<a href="/card">Card <button>Save</button></a>'
        '<div role="tab" tabindex="0">Tab '
        '<button aria-label="Close tab">x</button></div>'
        '<button>Outer <span tabindex="0">Inner</span></button>')
    assert len(found) == 3
    assert found[0]["severity"] == "major"
    assert "<button> is nested inside <a>" in found[0]["detail"]
    assert 'role="tab"' in found[1]["detail"]


def test_sibling_and_unreachable_controls_not_flagged(browser, tmp_path):
    assert nested_interactive_findings(
        browser, tmp_path,
        '<a href="/card">Card</a><button>Save</button>'
        '<label>Email <input type="email"></label>'
        '<a href="/x">Link <button disabled>Off</button></a>'
        '<button>Outer <span tabindex="-1">Inner</span></button>'
        '<div role="menu"><div role="menuitem" tabindex="0">'
        'Item</div></div>') == []


def empty_heading_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Heading page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}</style>
</head><body><main>{body}</main></body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "empty-heading"]


def test_empty_heading_is_flagged(browser, tmp_path):
    found = empty_heading_findings(
        browser, tmp_path,
        '<h1></h1><h2>   </h2>'
        '<h3><img src="logo.png" alt=""></h3>'
        '<div role="heading" aria-level="3">'
        '<span aria-hidden="true">Hidden words</span></div>')
    assert len(found) == 4
    assert found[0]["severity"] == "major"
    assert "heading level 1" in found[0]["detail"]
    assert "heading level 3" in found[3]["detail"]


def test_named_and_hidden_headings_not_flagged(browser, tmp_path):
    assert empty_heading_findings(
        browser, tmp_path,
        '<h1>Welcome</h1>'
        '<h2 aria-label="Section"></h2>'
        '<span id="sec">Named section</span>'
        '<h2 aria-labelledby="sec"></h2>'
        '<h2><img src="logo.png" alt="Acme"></h2>'
        '<h2 style="display:none"></h2>'
        '<div aria-hidden="true"><h2></h2></div>') == []


def heading_order_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Heading order page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}</style>
</head><body><main>{body}</main></body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "heading-order"]


def test_skipped_heading_level_is_flagged(browser, tmp_path):
    found = heading_order_findings(
        browser, tmp_path,
        '<h1>Welcome</h1><h3>Too deep</h3><h3>Same level</h3>'
        '<div role="heading" aria-level="5">Deeper still</div>')
    assert len(found) == 2
    assert found[0]["severity"] == "minor"
    assert "level 3 follows a level 1" in found[0]["detail"]
    assert "Too deep" in found[0]["detail"]
    assert "level 5 follows a level 3" in found[1]["detail"]


def test_sequential_and_rising_headings_not_flagged(browser, tmp_path):
    assert heading_order_findings(
        browser, tmp_path,
        '<h2>First may be any level</h2><h3>Subsection</h3>'
        '<h4>Detail</h4><h2>New section</h2>'
        '<div role="heading">Defaults to level 2</div>'
        '<h3 style="display:none">Hidden, not counted</h3>'
        '<div aria-hidden="true"><h5>Not announced</h5></div>'
        '<h3>Still one below the last announced heading</h3>') == []


def heading_one_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Heading one page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}</style>
</head><body><main>{body}</main></body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "page-has-heading-one"]


def test_page_without_heading_one_is_flagged(browser, tmp_path):
    found = heading_one_findings(
        browser, tmp_path,
        '<h2>Starts at level two</h2><p>Body text.</p>'
        '<h1 style="display:none">Hidden title</h1>'
        '<div aria-hidden="true"><h1>Not announced</h1></div>')
    assert len(found) == 1
    assert found[0]["severity"] == "minor"
    assert "no level-one heading" in found[0]["detail"]


def test_page_with_heading_one_not_flagged(browser, tmp_path):
    assert heading_one_findings(
        browser, tmp_path, '<h1>Welcome</h1><h2>Section</h2>') == []
    assert heading_one_findings(
        browser, tmp_path,
        '<div role="heading" aria-level="1">Welcome</div>') == []
    # A visually hidden h1 is still announced, so it counts.
    assert heading_one_findings(
        browser, tmp_path,
        '<h1 style="position:absolute;width:1px;height:1px;'
        'overflow:hidden;clip:rect(0 0 0 0)">Welcome</h1>') == []


def landmark_one_main_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Landmark page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}</style>
</head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "landmark-one-main"]


def test_page_without_main_landmark_is_flagged(browser, tmp_path):
    found = landmark_one_main_findings(
        browser, tmp_path,
        '<header>Site</header><div><h1>Welcome</h1>'
        '<p>Body text.</p></div>'
        '<main style="display:none"><p>Hidden main</p></main>'
        '<div aria-hidden="true"><main><p>Not announced</p>'
        '</main></div>')
    assert len(found) == 1
    assert found[0]["severity"] == "minor"
    assert "no main landmark" in found[0]["detail"]


def test_page_with_main_landmark_not_flagged(browser, tmp_path):
    assert landmark_one_main_findings(
        browser, tmp_path,
        '<header>Site</header><main><h1>Welcome</h1></main>') == []
    assert landmark_one_main_findings(
        browser, tmp_path,
        '<div role="main"><h1>Welcome</h1></div>') == []
    # An open modal dialog skips the check: the content behind it
    # is meant to be unreachable until the dialog closes.
    assert landmark_one_main_findings(
        browser, tmp_path,
        '<div role="dialog" aria-modal="true" '
        'aria-label="Sign in"><h1>Sign in</h1></div>') == []


def landmark_duplicate_main_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Landmark page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}</style>
</head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "landmark-no-duplicate-main"]


def test_duplicate_main_landmarks_are_flagged(browser, tmp_path):
    found = landmark_duplicate_main_findings(
        browser, tmp_path,
        '<main><h1>Welcome</h1></main>'
        '<div role="main"><p>Sidebar picks</p></div>')
    assert len(found) == 1
    assert found[0]["severity"] == "minor"
    assert found[0]["element"] == "div"
    assert "2 main landmarks" in found[0]["detail"]
    # One finding per extra main beyond the first.
    found = landmark_duplicate_main_findings(
        browser, tmp_path,
        '<main><h1>Welcome</h1><main><p>Nested</p></main></main>'
        '<main><p>Third</p></main>')
    assert len(found) == 2
    assert "3 main landmarks" in found[0]["detail"]


def test_single_or_hidden_main_not_flagged_as_duplicate(browser, tmp_path):
    assert landmark_duplicate_main_findings(
        browser, tmp_path,
        '<header>Site</header><main><h1>Welcome</h1></main>') == []
    # Hidden inactive views do not count as duplicate mains.
    assert landmark_duplicate_main_findings(
        browser, tmp_path,
        '<main><h1>Welcome</h1></main>'
        '<main hidden><p>Inactive view</p></main>'
        '<div aria-hidden="true"><main><p>Not announced</p>'
        '</main></div>') == []
    # No main at all is the landmark-one-main check, not this one.
    assert landmark_duplicate_main_findings(
        browser, tmp_path, '<div><h1>Welcome</h1></div>') == []


def landmark_duplicate_banner_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Landmark page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}</style>
</head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "landmark-no-duplicate-banner"]


def test_duplicate_banner_landmarks_are_flagged(browser, tmp_path):
    found = landmark_duplicate_banner_findings(
        browser, tmp_path,
        '<header>Sale ends soon</header>'
        '<header>Site name and menu</header>'
        '<main><h1>Welcome</h1></main>')
    assert len(found) == 1
    assert found[0]["severity"] == "minor"
    assert found[0]["element"] == "header"
    assert "2 banner landmarks" in found[0]["detail"]
    # An explicit role="banner" counts too, one finding per extra.
    found = landmark_duplicate_banner_findings(
        browser, tmp_path,
        '<header>Site</header><div role="banner">Promo</div>'
        '<div role="banner">Cookie bar</div>'
        '<main><h1>Welcome</h1></main>')
    assert len(found) == 2
    assert "3 banner landmarks" in found[0]["detail"]


def test_single_or_nested_banner_not_flagged_as_duplicate(browser, tmp_path):
    assert landmark_duplicate_banner_findings(
        browser, tmp_path,
        '<header>Site</header><main><h1>Welcome</h1></main>') == []
    # A header inside article/main/section is that section's
    # header, not a banner, and a hidden variant is not announced.
    assert landmark_duplicate_banner_findings(
        browser, tmp_path,
        '<header>Site</header>'
        '<main><article><header>Post title</header></article>'
        '<h1>Welcome</h1></main>'
        '<header hidden>Mobile header</header>'
        '<div aria-hidden="true"><header>Not announced</header></div>'
        ) == []
    # No banner at all is not this check.
    assert landmark_duplicate_banner_findings(
        browser, tmp_path,
        '<main><h1>Welcome</h1></main>') == []


def landmark_duplicate_contentinfo_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Landmark page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}</style>
</head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "landmark-no-duplicate-contentinfo"]


def test_duplicate_contentinfo_landmarks_are_flagged(browser, tmp_path):
    found = landmark_duplicate_contentinfo_findings(
        browser, tmp_path,
        '<main><h1>Welcome</h1></main>'
        '<footer>We use cookies</footer>'
        '<footer>Contact and copyright</footer>')
    assert len(found) == 1
    assert found[0]["severity"] == "minor"
    assert found[0]["element"] == "footer"
    assert "2 contentinfo landmarks" in found[0]["detail"]
    # An explicit role="contentinfo" counts too, one finding
    # per extra.
    found = landmark_duplicate_contentinfo_findings(
        browser, tmp_path,
        '<main><h1>Welcome</h1></main><footer>Site footer</footer>'
        '<div role="contentinfo">Promo</div>'
        '<div role="contentinfo">Cookie bar</div>')
    assert len(found) == 2
    assert "3 contentinfo landmarks" in found[0]["detail"]


def test_single_or_nested_contentinfo_not_flagged(browser, tmp_path):
    assert landmark_duplicate_contentinfo_findings(
        browser, tmp_path,
        '<main><h1>Welcome</h1></main>'
        '<footer>Contact and copyright</footer>') == []
    # A footer inside article/main/section is that section's
    # footer, not a contentinfo, and a hidden variant is not
    # announced.
    assert landmark_duplicate_contentinfo_findings(
        browser, tmp_path,
        '<main><article><h1>Post</h1>'
        '<footer>Written by Sam</footer></article></main>'
        '<footer>Contact and copyright</footer>'
        '<footer hidden>Mobile footer</footer>'
        '<div aria-hidden="true"><footer>Not announced</footer></div>'
        ) == []
    # No contentinfo at all is not this check.
    assert landmark_duplicate_contentinfo_findings(
        browser, tmp_path,
        '<main><h1>Welcome</h1></main>') == []


def landmark_unique_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Landmark page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}</style>
</head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "landmark-unique"]


def test_duplicate_unnamed_landmarks_are_flagged(browser, tmp_path):
    found = landmark_unique_findings(
        browser, tmp_path,
        '<nav>Main menu</nav><main><h1>Welcome</h1></main>'
        '<nav>Footer links</nav>')
    assert len(found) == 1
    assert found[0]["severity"] == "minor"
    assert found[0]["element"] == "nav"
    assert "2 navigation landmarks" in found[0]["detail"]
    # Same name counts as duplicate too, one finding per extra.
    found = landmark_unique_findings(
        browser, tmp_path,
        '<main><h1>Welcome</h1></main>'
        '<aside aria-label="Related">One</aside>'
        '<aside aria-label="Related">Two</aside>'
        '<div role="complementary" aria-label="related">Three</div>')
    assert len(found) == 2
    assert "3 complementary landmarks" in found[0]["detail"]
    # A named section is a region; two with one name flag.
    found = landmark_unique_findings(
        browser, tmp_path,
        '<main><h1>Welcome</h1>'
        '<section aria-label="Offers">One</section>'
        '<section aria-label="Offers">Two</section></main>')
    assert len(found) == 1
    assert "region" in found[0]["detail"]


def test_distinct_or_single_landmarks_not_flagged(browser, tmp_path):
    # Distinct names, a single nav, and unnamed section/form
    # (not landmarks at all) all pass.
    assert landmark_unique_findings(
        browser, tmp_path,
        '<nav aria-label="Primary">Main menu</nav>'
        '<main><h1>Welcome</h1><section>Plain</section>'
        '<form><label>Name <input></label></form></main>'
        '<nav aria-label="Footer">Footer links</nav>') == []
    # A hidden or aria-hidden duplicate is not announced, and an
    # aside inside an article is not a complementary landmark.
    assert landmark_unique_findings(
        browser, tmp_path,
        '<nav>Main menu</nav><main><article><h1>Post</h1>'
        '<aside>Pull quote</aside></article></main>'
        '<nav hidden>Mobile menu</nav>'
        '<div aria-hidden="true"><nav>Not announced</nav></div>'
        '<aside>Sidebar</aside>') == []


def landmark_banner_top_level_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Landmark page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}</style>
</head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "landmark-banner-is-top-level"]


def test_nested_banner_landmark_is_flagged(browser, tmp_path):
    found = landmark_banner_top_level_findings(
        browser, tmp_path,
        '<main><div role="banner">Site name</div>'
        '<h1>Welcome</h1></main>')
    assert len(found) == 1
    assert found[0]["severity"] == "minor"
    assert found[0]["element"] == "div"
    assert "nested inside the main landmark" in found[0]["detail"]
    # A banner inside a nav, and one inside a named region, flag too.
    found = landmark_banner_top_level_findings(
        browser, tmp_path,
        '<nav><header role="banner">Site name</header></nav>'
        '<main><h1>Welcome</h1></main>')
    assert len(found) == 1
    assert "navigation landmark" in found[0]["detail"]
    found = landmark_banner_top_level_findings(
        browser, tmp_path,
        '<section aria-label="Promo">'
        '<div role="banner">Site name</div></section>'
        '<main><h1>Welcome</h1></main>')
    assert len(found) == 1
    assert "region landmark" in found[0]["detail"]


def test_top_level_banner_not_flagged(browser, tmp_path):
    # Top-level header, plain div wrapper, and a plain header
    # inside an article (not a banner at all) all pass.
    assert landmark_banner_top_level_findings(
        browser, tmp_path,
        '<div><header>Site name</header></div>'
        '<main><article><header><h1>Post</h1></header>'
        '</article></main>') == []
    # An unnamed section/form ancestor is not a landmark, and a
    # hidden nested banner is not announced.
    assert landmark_banner_top_level_findings(
        browser, tmp_path,
        '<section><div role="banner">Site name</div></section>'
        '<main><h1>Welcome</h1>'
        '<div role="banner" hidden>Hidden</div></main>') == []


def landmark_contentinfo_top_level_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Landmark page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}</style>
</head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "landmark-contentinfo-is-top-level"]


def test_nested_contentinfo_landmark_is_flagged(browser, tmp_path):
    found = landmark_contentinfo_top_level_findings(
        browser, tmp_path,
        '<main><h1>Welcome</h1>'
        '<div role="contentinfo">Copyright</div></main>')
    assert len(found) == 1
    assert found[0]["severity"] == "minor"
    assert found[0]["element"] == "div"
    assert "nested inside the main landmark" in found[0]["detail"]
    # A contentinfo inside a nav, and one inside a named region,
    # flag too.
    found = landmark_contentinfo_top_level_findings(
        browser, tmp_path,
        '<main><h1>Welcome</h1></main>'
        '<nav><footer role="contentinfo">Copyright</footer></nav>')
    assert len(found) == 1
    assert "navigation landmark" in found[0]["detail"]
    found = landmark_contentinfo_top_level_findings(
        browser, tmp_path,
        '<main><h1>Welcome</h1></main>'
        '<section aria-label="Promo">'
        '<div role="contentinfo">Copyright</div></section>')
    assert len(found) == 1
    assert "region landmark" in found[0]["detail"]


def test_top_level_contentinfo_not_flagged(browser, tmp_path):
    # Top-level footer, plain div wrapper, and a plain footer
    # inside an article (not a contentinfo at all) all pass.
    assert landmark_contentinfo_top_level_findings(
        browser, tmp_path,
        '<main><article><h1>Post</h1>'
        '<footer>Post footer</footer></article></main>'
        '<div><footer>Copyright</footer></div>') == []
    # An unnamed section/form ancestor is not a landmark, and a
    # hidden nested contentinfo is not announced.
    assert landmark_contentinfo_top_level_findings(
        browser, tmp_path,
        '<main><h1>Welcome</h1>'
        '<div role="contentinfo" hidden>Hidden</div></main>'
        '<section><div role="contentinfo">Copyright</div>'
        '</section>') == []


def landmark_main_top_level_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Landmark page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}</style>
</head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "landmark-main-is-top-level"]


def test_nested_main_landmark_is_flagged(browser, tmp_path):
    found = landmark_main_top_level_findings(
        browser, tmp_path,
        '<nav>Menu<main><h1>Welcome</h1></main></nav>')
    assert len(found) == 1
    assert found[0]["severity"] == "minor"
    assert found[0]["element"] == "main"
    assert "nested inside the navigation landmark" in found[0]["detail"]
    # A main inside a banner, and one inside a named region,
    # flag too.
    found = landmark_main_top_level_findings(
        browser, tmp_path,
        '<header>Site name<main><h1>Welcome</h1></main></header>')
    assert len(found) == 1
    assert "banner landmark" in found[0]["detail"]
    found = landmark_main_top_level_findings(
        browser, tmp_path,
        '<section aria-label="Page">'
        '<div role="main"><h1>Welcome</h1></div></section>')
    assert len(found) == 1
    assert found[0]["element"] == "div"
    assert "region landmark" in found[0]["detail"]


def test_top_level_main_not_flagged(browser, tmp_path):
    # Top-level main beside header/footer, and main in a plain
    # div wrapper, both pass.
    assert landmark_main_top_level_findings(
        browser, tmp_path,
        '<header>Site name</header>'
        '<div><main><h1>Welcome</h1></main></div>'
        '<footer>Copyright</footer>') == []
    # An unnamed section/form ancestor is not a landmark, and a
    # hidden nested main is not announced.
    assert landmark_main_top_level_findings(
        browser, tmp_path,
        '<section><main><h1>Welcome</h1></main></section>'
        '<nav><main hidden>Hidden view</main></nav>') == []


def landmark_complementary_top_level_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Landmark page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}</style>
</head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "landmark-complementary-is-top-level"]


def test_nested_complementary_landmark_is_flagged(browser, tmp_path):
    found = landmark_complementary_top_level_findings(
        browser, tmp_path,
        '<main><h1>Welcome</h1>'
        '<div role="complementary">Related links</div></main>')
    assert len(found) == 1
    assert found[0]["severity"] == "minor"
    assert found[0]["element"] == "div"
    assert "nested inside the main landmark" in found[0]["detail"]
    # A plain aside inside the site header is a complementary
    # landmark inside the banner, and one inside a named region
    # with an explicit role flags too.
    found = landmark_complementary_top_level_findings(
        browser, tmp_path,
        '<header>Site name<aside>Promo</aside></header>'
        '<main><h1>Welcome</h1></main>')
    assert len(found) == 1
    assert found[0]["element"] == "aside"
    assert "banner landmark" in found[0]["detail"]
    found = landmark_complementary_top_level_findings(
        browser, tmp_path,
        '<main><h1>Welcome</h1></main>'
        '<section aria-label="Promo">'
        '<div role="complementary">Related</div></section>')
    assert len(found) == 1
    assert "region landmark" in found[0]["detail"]


def test_top_level_complementary_not_flagged(browser, tmp_path):
    # Top-level aside beside main, and one in a plain div
    # wrapper, both pass.
    assert landmark_complementary_top_level_findings(
        browser, tmp_path,
        '<main><h1>Welcome</h1></main>'
        '<div><aside>Sidebar</aside></div>') == []
    # A plain aside inside an article or main is that section's
    # aside, not a complementary landmark, an unnamed section
    # ancestor is not a landmark, and a hidden nested
    # complementary landmark is not announced.
    assert landmark_complementary_top_level_findings(
        browser, tmp_path,
        '<main><article><h1>Post</h1>'
        '<aside>Pull quote</aside></article>'
        '<aside>Related</aside>'
        '<div role="complementary" hidden>Hidden</div></main>'
        '<section><div role="complementary">Related</div>'
        '</section>') == []


def listitem_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>List page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}</style>
</head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"] if f["type"] == "listitem"]


def test_list_item_outside_list_is_flagged(browser, tmp_path):
    found = listitem_findings(
        browser, tmp_path,
        '<main><h1>Drinks</h1><div><li>Coffee</li>'
        '<li>Tea</li></div></main>')
    assert len(found) == 2
    assert found[0]["severity"] == "major"
    assert found[0]["element"] == "li"
    assert "inside <div> instead of a <ul>" in found[0]["detail"]
    assert '"Coffee"' in found[0]["detail"]
    # A wrapper between the list and the item, and a list whose
    # role overrides its list semantics, flag too.
    found = listitem_findings(
        browser, tmp_path,
        '<main><h1>Drinks</h1><ul><div><li>Coffee</li></div></ul>'
        '<ul role="navigation"><li>Home</li></ul></main>')
    assert len(found) == 2


def test_list_item_inside_list_not_flagged(browser, tmp_path):
    # ul, ol, menu and a role="list" parent all pass.
    assert listitem_findings(
        browser, tmp_path,
        '<main><h1>Drinks</h1><ul><li>Coffee</li></ul>'
        '<ol><li>First</li></ol><menu><li>Save</li></menu>'
        '<div role="list"><li>Custom</li></div></main>') == []
    # A hidden item, an aria-hidden item and an item whose role
    # overrides its list-item semantics are out of scope.
    assert listitem_findings(
        browser, tmp_path,
        '<main><h1>Drinks</h1><div><li hidden>Coffee</li>'
        '<li aria-hidden="true">Tea</li>'
        '<li role="menuitem">Save</li></div></main>') == []


def list_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>List page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}</style>
</head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"] if f["type"] == "list"]


def test_list_with_non_li_children_is_flagged(browser, tmp_path):
    found = list_findings(
        browser, tmp_path,
        '<main><h1>Drinks</h1><ul><li>Coffee</li>'
        '<div>Tea</div><a href="/menu">Menu</a></ul></main>')
    assert len(found) == 2
    assert found[0]["severity"] == "major"
    assert found[0]["element"] == "div"
    assert "<div> sits directly inside <ul>" in found[0]["detail"]
    assert '"Tea"' in found[0]["detail"]
    # A nested list between items, loose text, and an li whose
    # role overrides its list-item semantics flag too.
    found = list_findings(
        browser, tmp_path,
        '<main><h1>Drinks</h1><ol><li>First</li>'
        '<ol><li>Nested</li></ol>Loose text'
        '<li role="menuitem">Save</li></ol></main>')
    assert len(found) == 3
    assert "loose text sits directly inside <ol>" in found[1]["detail"]


def test_list_with_only_li_children_not_flagged(browser, tmp_path):
    # li, script, template and a role="listitem" child all pass,
    # and a nested list inside its parent li is fine.
    assert list_findings(
        browser, tmp_path,
        '<main><h1>Drinks</h1><ul><li>Coffee'
        '<ul><li>Espresso</li></ul></li>'
        '<script>var x = 1;</script>'
        '<template><li>Tea</li></template>'
        '<div role="listitem">Custom</div></ul></main>') == []
    # A list whose role overrides its list semantics, a hidden
    # list and a hidden stray child are out of scope.
    assert list_findings(
        browser, tmp_path,
        '<main><h1>Drinks</h1>'
        '<ul role="navigation"><div>Home</div></ul>'
        '<ul hidden><div>Coffee</div></ul>'
        '<ul><li>Coffee</li><div hidden>Tea</div></ul>'
        '</main>') == []


def dlitem_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Definition list page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}</style>
</head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"] if f["type"] == "dlitem"]


def test_definition_item_outside_dl_is_flagged(browser, tmp_path):
    found = dlitem_findings(
        browser, tmp_path,
        '<main><h1>Exams</h1><div><dt>Biology</dt>'
        '<dd>Hall B, 9am</dd></div></main>')
    assert len(found) == 2
    assert found[0]["severity"] == "major"
    assert found[0]["element"] == "dt"
    assert "inside <div> instead of a <dl>" in found[0]["detail"]
    assert '"Biology"' in found[0]["detail"]
    # A wrapper deeper than the one allowed div, and a dl whose
    # role overrides its list semantics, flag too.
    found = dlitem_findings(
        browser, tmp_path,
        '<main><h1>Exams</h1><dl><div><div><dt>Biology</dt>'
        '</div></div></dl>'
        '<dl role="navigation"><dt>Home</dt></dl></main>')
    assert len(found) == 2


def test_definition_item_inside_dl_not_flagged(browser, tmp_path):
    # Direct children and the one allowed div group wrapper pass.
    assert dlitem_findings(
        browser, tmp_path,
        '<main><h1>Exams</h1><dl><dt>Biology</dt>'
        '<dd>Hall B, 9am</dd><div><dt>Chemistry</dt>'
        '<dd>Hall A, 11am</dd></div></dl></main>') == []
    # A hidden item, an aria-hidden item and an item whose role
    # overrides its term semantics are out of scope.
    assert dlitem_findings(
        browser, tmp_path,
        '<main><h1>Exams</h1><div><dt hidden>Biology</dt>'
        '<dd aria-hidden="true">Hall B</dd>'
        '<dt role="heading">Chemistry</dt></div></main>') == []


def definition_list_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Definition list page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}</style>
</head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "definition-list"]


def test_definition_list_with_stray_children_is_flagged(
        browser, tmp_path):
    found = definition_list_findings(
        browser, tmp_path,
        '<main><h1>Exams</h1><dl><dt>Biology</dt>'
        '<dd>Hall B, 9am</dd><p>Note</p>Loose text</dl></main>')
    assert len(found) == 2
    assert found[0]["severity"] == "major"
    assert found[0]["element"] == "p"
    assert "<p> sits directly inside <dl>" in found[0]["detail"]
    assert '"Note"' in found[0]["detail"]
    assert "loose text sits directly inside <dl>" in found[1]["detail"]
    # A description before any term, a term with no description
    # after it, and stray content inside the allowed div wrapper
    # flag too.
    found = definition_list_findings(
        browser, tmp_path,
        '<main><h1>Exams</h1><dl><dd>Hall B, 9am</dd>'
        '<dt>Biology</dt></dl>'
        '<dl><div><dt>Chemistry</dt><span>Hall A</span>'
        '<dd>11am</dd></div></dl>'
        '</main>')
    assert len(found) == 3
    assert "<dd> comes before any <dt>" in found[0]["detail"]
    assert "<dt> inside <dl> has no <dd>" in found[1]["detail"]
    assert "<span> sits directly inside <div>" in found[2]["detail"]


def test_definition_list_with_ordered_groups_not_flagged(
        browser, tmp_path):
    # Direct groups, multiple terms and descriptions, script and
    # template, and the allowed div group wrapper all pass.
    assert definition_list_findings(
        browser, tmp_path,
        '<main><h1>Exams</h1><dl><dt>Biology</dt>'
        '<dt>Life science</dt><dd>Hall B, 9am</dd>'
        '<dd>Dr Rao</dd><script>var x = 1;</script>'
        '<template><dt>Chemistry</dt></template>'
        '<div><dt>Chemistry</dt><dd>Hall A, 11am</dd></div>'
        '</dl></main>') == []
    # A dl whose role overrides its list semantics, a hidden dl
    # and a hidden stray child are out of scope.
    assert definition_list_findings(
        browser, tmp_path,
        '<main><h1>Exams</h1>'
        '<dl role="navigation"><p>Home</p></dl>'
        '<dl hidden><p>Biology</p></dl>'
        '<dl><dt>Biology</dt><dd>Hall B</dd>'
        '<p hidden>Note</p></dl></main>') == []


def scope_attr_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Scope page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}</style>
</head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "scope-attr-valid"]


def test_invalid_scope_attribute_is_flagged(browser, tmp_path):
    found = scope_attr_findings(
        browser, tmp_path,
        '<main><h1>Exams</h1><table><tr>'
        '<th scope="column">Subject</th>'
        '<td scope="col">Biology</td></tr></table>'
        '<div scope="row">Note</div></main>')
    assert len(found) == 3
    assert found[0]["severity"] == "minor"
    assert found[0]["element"] == "th"
    assert 'scope="column"' in found[0]["detail"]
    assert '"Subject"' in found[0]["detail"]
    assert "instead of a <th>" in found[1]["detail"]
    assert found[2]["element"] == "div"


def test_valid_scope_attribute_not_flagged(browser, tmp_path):
    # All four valid values, any case, pass, as do a th with no
    # scope and hidden or aria-hidden misuse.
    assert scope_attr_findings(
        browser, tmp_path,
        '<main><h1>Exams</h1><table><tr>'
        '<th scope="col">Subject</th><th scope="COLGROUP">When</th>'
        '<th>Room</th></tr><tr><th scope="row">Biology</th>'
        '<th scope="rowgroup">Morning</th><td>Hall B</td></tr>'
        '</table><div scope="col" hidden>Note</div>'
        '<td scope="row" aria-hidden="true">9am</td></main>') == []


def td_headers_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Headers page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}</style>
</head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "td-headers-attr"]


def test_broken_headers_attribute_is_flagged(browser, tmp_path):
    found = td_headers_findings(
        browser, tmp_path,
        '<main><h1>Exams</h1><table><tr>'
        '<th id="subject">Subject</th><td id="room">Hall B</td></tr>'
        '<tr><td headers="subject rom">Biology</td>'
        '<td headers="room">9am</td>'
        '<td id="self" headers="self">Noon</td></tr></table>'
        '<table><tr><td headers="subject">Chemistry</td></tr>'
        '</table></main>')
    assert len(found) == 4
    assert found[0]["severity"] == "major"
    assert found[0]["element"] == "td"
    assert '"rom" is not the id of a <th>' in found[0]["detail"]
    assert '"Biology"' in found[0]["detail"]
    assert '"room" is not' in found[1]["detail"]
    assert '"self" is not' in found[2]["detail"]
    assert '"subject" is not' in found[3]["detail"]


def test_valid_headers_attribute_not_flagged(browser, tmp_path):
    # Ids of th cells in the same table pass, as do cells with
    # no headers attribute and hidden or aria-hidden misuse.
    assert td_headers_findings(
        browser, tmp_path,
        '<main><h1>Exams</h1><table><tr>'
        '<th id="subject">Subject</th><th id="when">When</th></tr>'
        '<tr><th id="bio" headers="subject">Biology</th>'
        '<td headers="bio when">9am</td><td>Hall B</td></tr>'
        '</table><table><tr><td headers="nope" hidden>X</td>'
        '<td headers="gone" aria-hidden="true">Y</td></tr>'
        '</table></main>') == []


def th_has_data_cells_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Header data page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}</style>
</head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "th-has-data-cells"]


def test_header_with_no_data_cells_is_flagged(browser, tmp_path):
    found = th_has_data_cells_findings(
        browser, tmp_path,
        '<main><h1>Exams</h1><table><tr>'
        '<th scope="col">Subject</th><th scope="col">Room</th>'
        '</tr><tr><td>Biology</td></tr></table>'
        '<table><tr><th>Friday</th><th>6</th></tr></table>'
        '</main>')
    assert len(found) == 3
    assert found[0]["severity"] == "major"
    assert found[0]["element"] == "th"
    assert "no <td> data cell in the column" in found[0]["detail"]
    assert '"Room"' in found[0]["detail"]
    assert '"Friday"' in found[1]["detail"]
    assert '"6"' in found[2]["detail"]


def test_header_with_data_cells_not_flagged(browser, tmp_path):
    # Column and row headers, colspan/rowspan headers and a
    # headers= association all pass, as do hidden, aria-hidden
    # and layout-table headers.
    assert th_has_data_cells_findings(
        browser, tmp_path,
        '<main><h1>Exams</h1><table>'
        '<tr><th scope="col" colspan="2">Exam</th></tr>'
        '<tr><th scope="row" rowspan="2">Biology</th>'
        '<td>Hall B</td></tr><tr><td>9am</td></tr></table>'
        '<table><tr><th id="note" scope="row">Note</th>'
        '<th scope="col">Room</th></tr>'
        '<tr><td>Hall A</td>'
        '<td headers="note">Bring a pen</td></tr></table>'
        '<table hidden><tr><th>Ghost</th></tr></table>'
        '<table role="presentation"><tr><th>Layout</th></tr>'
        '</table><table><tr>'
        '<th aria-hidden="true">Icon</th></tr></table>'
        '</main>') == []


def valid_lang_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Language parts page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}</style>
</head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"] if f["type"] == "valid-lang"]


def test_malformed_element_lang_is_flagged(browser, tmp_path):
    found = valid_lang_findings(
        browser, tmp_path,
        '<main><h1>Quotes</h1>'
        '<p lang="english">Hello there</p>'
        '<blockquote lang="fr_FR">Bonjour le monde</blockquote>'
        '<span xml:lang="spanish">Hola</span></main>')
    assert len(found) == 3
    assert found[0]["severity"] == "major"
    assert found[0]["element"] == "p"
    assert 'lang="english"' in found[0]["detail"]
    assert '"Hello there"' in found[0]["detail"]
    assert 'lang="fr_FR"' in found[1]["detail"]
    assert 'lang="spanish"' in found[2]["detail"]


def test_valid_element_lang_not_flagged(browser, tmp_path):
    # Valid tags, an empty lang (unknown language marker), and
    # hidden or aria-hidden passages all pass; the page-level
    # lang="en" is left to the html-lang check.
    assert valid_lang_findings(
        browser, tmp_path,
        '<main><h1>Quotes</h1>'
        '<p lang="fr">Bonjour le monde</p>'
        '<p lang="zh-Hans-CN">你好</p>'
        '<p lang="">Language unknown</p>'
        '<p lang="english" hidden>Ghost</p>'
        '<p lang="english" aria-hidden="true">Icon text</p>'
        '</main>') == []


def svg_img_alt_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>SVG page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}
svg{{width:40px;height:40px}}</style>
</head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "svg-img-alt"]


def test_unnamed_svg_image_is_flagged(browser, tmp_path):
    found = svg_img_alt_findings(
        browser, tmp_path,
        '<main><h1>Sales</h1>'
        '<svg role="img"><circle cx="20" cy="20" r="18"/></svg>'
        '<svg role="graphics-symbol">'
        '<rect width="40" height="40"/></svg>'
        '<svg role="img" aria-labelledby="missing">'
        '<circle cx="20" cy="20" r="18"/></svg>'
        '<svg role="img"><g><title>Nested title</title></g>'
        '<circle cx="20" cy="20" r="18"/></svg></main>')
    assert len(found) == 4
    assert found[0]["severity"] == "major"
    assert found[0]["element"] == "svg"
    assert 'role="img"' in found[0]["detail"]
    assert 'role="graphics-symbol"' in found[1]["detail"]


def test_named_or_decorative_svg_not_flagged(browser, tmp_path):
    # aria-label, aria-labelledby to real text and a direct
    # <title> child name it; no role, hidden and aria-hidden
    # svgs pass.
    assert svg_img_alt_findings(
        browser, tmp_path,
        '<main><h1>Sales</h1>'
        '<svg role="img" aria-label="Sales chart">'
        '<circle cx="20" cy="20" r="18"/></svg>'
        '<p id="chart-name">Revenue by month</p>'
        '<svg role="img" aria-labelledby="chart-name">'
        '<circle cx="20" cy="20" r="18"/></svg>'
        '<svg role="img"><title>Company logo</title>'
        '<circle cx="20" cy="20" r="18"/></svg>'
        '<svg aria-hidden="true">'
        '<circle cx="20" cy="20" r="18"/></svg>'
        '<svg role="img" aria-hidden="true">'
        '<circle cx="20" cy="20" r="18"/></svg>'
        '<svg role="img" hidden>'
        '<circle cx="20" cy="20" r="18"/></svg></main>') == []


def scrollable_region_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Scrollable page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}
.box{{height:60px;overflow-y:auto}}
.wide{{width:200px;overflow-x:auto;white-space:nowrap}}
.tall{{height:300px}}</style>
</head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "scrollable-region-focusable"]


def test_unfocusable_scrollable_region_is_flagged(browser, tmp_path):
    found = scrollable_region_findings(
        browser, tmp_path,
        '<main><h1>Log</h1>'
        '<div class="box"><div class="tall">Chat history</div></div>'
        '<pre class="wide">' + "x" * 120 + '</pre>'
        '<div class="box" tabindex="-1">'
        '<div class="tall">Removed from tab order</div></div>'
        '<div class="box"><div class="tall">'
        '<a href="#x" tabindex="-1">Unreachable link</a>'
        '</div></div></main>')
    assert len(found) == 4
    assert found[0]["severity"] == "major"
    assert found[0]["element"] == "div"
    assert "scrolls down" in found[0]["detail"]
    assert "Chat history" in found[0]["detail"]
    assert "scrolls sideways" in found[1]["detail"]


def test_focusable_or_fitting_scrollable_region_not_flagged(
        browser, tmp_path):
    # tabindex="0", a tabbable control inside, content that fits,
    # overflow hidden, and hidden or aria-hidden regions pass.
    assert scrollable_region_findings(
        browser, tmp_path,
        '<main><h1>Log</h1>'
        '<div class="box" tabindex="0">'
        '<div class="tall">Focusable log</div></div>'
        '<div class="box"><div class="tall">'
        '<button>Load more</button></div></div>'
        '<div class="box"><p>Short, fits the box.</p></div>'
        '<div style="height:60px;overflow:hidden">'
        '<div class="tall">Clipped, not scrollable</div></div>'
        '<div class="box" hidden>'
        '<div class="tall">Hidden</div></div>'
        '<div class="box" aria-hidden="true">'
        '<div class="tall">Not announced</div></div></main>') == []


def object_alt_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Object page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}
object{{width:200px;height:120px}}</style>
</head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "object-alt"]


def test_unnamed_embedded_object_is_flagged(browser, tmp_path):
    found = object_alt_findings(
        browser, tmp_path,
        '<main><h1>Timetable</h1>'
        '<object data="timetable.pdf"></object>'
        '<object data="chart.pdf" title="  "></object>'
        '<object data="map.pdf" aria-labelledby="missing">'
        '</object>'
        '<object data="report.pdf">Fallback text only</object>'
        '</main>')
    assert len(found) == 4
    assert found[0]["severity"] == "major"
    assert found[0]["element"] == "object"
    assert 'data="timetable.pdf"' in found[0]["detail"]


def test_named_or_decorative_object_not_flagged(browser, tmp_path):
    # aria-label, aria-labelledby to real text and a title name
    # it; no data, role presentation, hidden and aria-hidden
    # objects pass.
    assert object_alt_findings(
        browser, tmp_path,
        '<main><h1>Timetable</h1>'
        '<object data="timetable.pdf" '
        'aria-label="Year 7 timetable"></object>'
        '<p id="chart-name">Revenue by month</p>'
        '<object data="chart.pdf" '
        'aria-labelledby="chart-name"></object>'
        '<object data="map.pdf" title="Campus map"></object>'
        '<object>Fallback shown as page content</object>'
        '<object data="deco.pdf" role="presentation"></object>'
        '<object data="hidden.pdf" hidden></object>'
        '<object data="quiet.pdf" aria-hidden="true"></object>'
        '</main>') == []


def area_alt_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Map page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}</style>
</head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "area-alt"]


def test_unnamed_image_map_area_is_flagged(browser, tmp_path):
    found = area_alt_findings(
        browser, tmp_path,
        '<main><h1>Campus</h1>'
        '<img src="campus.png" usemap="#campus" '
        'alt="Campus map">'
        '<map name="campus">'
        '<area shape="rect" coords="0,0,50,50" href="/library">'
        '<area shape="rect" coords="50,0,100,50" href="/gym" '
        'alt="">'
        '<area shape="rect" coords="0,50,50,100" href="/cafe" '
        'alt="  ">'
        '<area shape="rect" coords="50,50,100,100" href="/lab" '
        'aria-labelledby="missing">'
        '</map></main>')
    assert len(found) == 4
    assert found[0]["severity"] == "major"
    assert found[0]["element"] == "area"
    assert 'href="/library"' in found[0]["detail"]


def test_named_or_inactive_image_map_area_not_flagged(browser,
                                                      tmp_path):
    # alt, aria-label, aria-labelledby to real text and a
    # title name it; an area with no href is not a link, one
    # outside a map renders nothing, and hidden or
    # aria-hidden maps pass.
    assert area_alt_findings(
        browser, tmp_path,
        '<main><h1>Campus</h1>'
        '<img src="campus.png" usemap="#campus" '
        'alt="Campus map">'
        '<p id="cafe-name">Cafe</p>'
        '<map name="campus">'
        '<area shape="rect" coords="0,0,50,50" href="/library" '
        'alt="Library">'
        '<area shape="rect" coords="50,0,100,50" href="/gym" '
        'aria-label="Gym">'
        '<area shape="rect" coords="0,50,50,100" href="/cafe" '
        'aria-labelledby="cafe-name">'
        '<area shape="rect" coords="50,50,100,100" href="/lab" '
        'title="Science lab">'
        '<area shape="default" alt="">'
        '</map>'
        '<area shape="rect" coords="0,0,10,10" href="/stray">'
        '<map name="hidden-map" hidden>'
        '<area shape="rect" coords="0,0,10,10" href="/hidden">'
        '</map>'
        '<map name="quiet-map" aria-hidden="true">'
        '<area shape="rect" coords="0,0,10,10" href="/quiet">'
        '</map></main>') == []


def test_run_writes_report(browser, tmp_path):
    out_dir = tmp_path / "run1"
    results, blockers = tester.run_test(
        DEMO_URL, tester.select_personas(tester.load_personas(), "anna,malik"),
        out_dir, browser=browser)
    assert blockers >= 1
    assert len(results) == 2
    data = json.loads((out_dir / "findings.json").read_text(encoding="utf-8"))
    assert data["url"] == DEMO_URL and len(data["personas"]) == 2
    summary = (out_dir / "SUMMARY.md").read_text(encoding="utf-8")
    assert "anna" in summary and "malik" in summary
    assert "blocker" in summary
    assert (out_dir / "anna.png").is_file()


def test_cli_personas_lists(capsys):
    assert tester.main(["personas"]) == 0
    assert "anna" in capsys.readouterr().out


def test_cli_test_exit_code_blocker(tmp_path):
    code = tester.main(["test", DEMO_URL, "--personas", "anna",
                        "--out", str(tmp_path / "run")])
    assert code == 1  # demo page has a blocker


class SlowHandler(BaseHTTPRequestHandler):
    """Answers every request after a 5-second pause: a page that loads
    too slowly for a short --timeout."""

    def do_GET(self):
        time.sleep(5)
        body = b"<html><body><h1>slow</h1></body></html>"
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture()
def slow_url():
    server = ThreadingHTTPServer(("127.0.0.1", 0), SlowHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}/"
    server.shutdown()
    server.server_close()


def test_cli_test_timeout_slow_page_exit_2(tmp_path, slow_url, capsys):
    code = tester.main(["test", slow_url, "--personas", "anna",
                        "--timeout", "1", "--out", str(tmp_path / "run")])
    assert code == 2
    err = capsys.readouterr().err
    assert "page did not load within 1s" in err
    assert "Traceback" not in err


def test_cli_test_timeout_long_enough_loads(tmp_path):
    # A normal page still loads when the timeout is generous.
    code = tester.main(["test", DEMO_URL, "--personas", "anna",
                        "--timeout", "10", "--out", str(tmp_path / "run")])
    assert code == 1  # demo page has a blocker, so it ran and found it


def test_cli_test_timeout_zero_exit_2(tmp_path, capsys):
    code = tester.main(["test", DEMO_URL, "--personas", "anna",
                        "--timeout", "0", "--out", str(tmp_path / "run")])
    assert code == 2
    assert "--timeout must be greater than 0" in capsys.readouterr().err


def test_run_persona_timeout_raises_value_error(browser, tmp_path, slow_url):
    with pytest.raises(ValueError, match="did not load within 1s"):
        tester.run_persona(browser, slow_url, persona("anna"), tmp_path,
                           timeout=1)


def write_run(tmp_path, name, findings_by_persona):
    run_dir = tmp_path / name
    run_dir.mkdir()
    payload = {"run_id": name, "url": DEMO_URL,
               "personas": [{"persona": p, "findings": fs}
                            for p, fs in findings_by_persona.items()]}
    (run_dir / "findings.json").write_text(
        json.dumps(payload), encoding="utf-8")
    return run_dir


def finding(type_, detail, severity="major"):
    return {"type": type_, "severity": severity, "detail": detail,
            "element": "div", "px": 0}


def test_compare_counts_added_fixed_unchanged(tmp_path):
    old = write_run(tmp_path, "run1", {
        "anna": [finding("horizontal-overflow", "Page is 50px wider"),
                 finding("clipped-text", "card clips its content")],
        "malik": [finding("small-tap-target", "button is 24x24px",
                          severity="minor")]})
    new = write_run(tmp_path, "run2", {
        "anna": [finding("horizontal-overflow", "Page is 50px wider"),
                 finding("element-overflow", "banner sticks out by 60px")],
        "malik": [finding("small-tap-target", "button is 24x24px",
                          severity="minor")]})
    diff = tester.compare_runs(tester.load_run(old), tester.load_run(new))
    assert [f["type"] for f in diff["anna"]["unchanged"]] == [
        "horizontal-overflow"]
    assert [f["type"] for f in diff["anna"]["added"]] == ["element-overflow"]
    assert [f["type"] for f in diff["anna"]["fixed"]] == ["clipped-text"]
    assert not diff["malik"]["added"] and not diff["malik"]["fixed"]
    assert len(diff["malik"]["unchanged"]) == 1


def test_compare_persona_only_in_one_run(tmp_path):
    old = write_run(tmp_path, "run1", {
        "anna": [finding("horizontal-overflow", "Page is 50px wider")]})
    new = write_run(tmp_path, "run2", {
        "anna": [],
        "jonas": [finding("small-tap-target", "button is 24x24px",
                          severity="minor")]})
    diff = tester.compare_runs(tester.load_run(old), tester.load_run(new))
    assert len(diff["anna"]["fixed"]) == 1
    assert len(diff["jonas"]["added"]) == 1


def test_cli_compare_two_recorded_runs(tmp_path, capsys):
    run1 = tmp_path / "run1"
    run2 = tmp_path / "run2"
    tester.main(["test", DEMO_URL, "--personas", "anna",
                 "--out", str(run1)])
    clean = tmp_path / "clean.html"
    clean.write_text(CLEAN_HTML, encoding="utf-8")
    tester.main(["test", clean.as_uri(), "--personas", "anna",
                 "--out", str(run2)])
    assert tester.main(["compare", str(run1), str(run2)]) == 0
    out = capsys.readouterr().out
    assert "anna:" in out
    assert "0 added" in out
    assert "fixed" in out
    assert "Fixed:" in out


def test_cli_compare_same_run_no_changes(tmp_path, capsys):
    run1 = tmp_path / "run1"
    tester.main(["test", DEMO_URL, "--personas", "anna",
                 "--out", str(run1)])
    assert tester.main(["compare", str(run1), str(run1)]) == 0
    out = capsys.readouterr().out
    assert "0 added, 0 fixed" in out
    assert "Added:" not in out and "Fixed:" not in out


def test_cli_compare_missing_run_exit_2(tmp_path, capsys):
    assert tester.main(["compare", str(tmp_path / "nope"),
                        str(tmp_path / "alsono")]) == 2
    assert "no findings.json" in capsys.readouterr().err


def test_cli_report_prints_summary(tmp_path):
    out_dir = tmp_path / "run"
    tester.main(["test", DEMO_URL, "--personas", "jonas",
                 "--out", str(out_dir)])
    assert tester.main(["report", str(out_dir)]) == 0


def test_cli_unknown_persona_exit_2(capsys):
    code = tester.main(["test", DEMO_URL, "--personas", "nobody"])
    assert code == 2


def test_only_blockers_summary_lists_blockers_only(browser, tmp_path):
    out_dir = tmp_path / "run"
    results, blockers = tester.run_test(
        DEMO_URL, tester.select_personas(tester.load_personas(), "anna,malik"),
        out_dir, browser=browser, only_blockers=True)
    assert blockers >= 1
    summary = (out_dir / "SUMMARY.md").read_text(encoding="utf-8")
    assert "- **blocker**" in summary
    assert "- **major**" not in summary
    assert "- **minor**" not in summary
    assert "Only blocker findings are listed" in summary
    # findings.json still records everything, only the summary is filtered.
    data = json.loads((out_dir / "findings.json").read_text(encoding="utf-8"))
    all_findings = [f for r in data["personas"] for f in r["findings"]]
    assert any(f["severity"] != "blocker" for f in all_findings)


def test_only_blockers_non_blocker_run_exit_0(tmp_path):
    page_path = tmp_path / "minor.html"
    page_path.write_text(MINOR_ONLY_HTML, encoding="utf-8")
    out_dir = tmp_path / "run"
    code = tester.main(["test", page_path.as_uri(), "--personas", "jonas",
                        "--out", str(out_dir), "--only-blockers"])
    assert code == 0
    summary = (out_dir / "SUMMARY.md").read_text(encoding="utf-8")
    assert "0 blocker(s)" in summary
    assert "- **" not in summary  # empty blocker list
    data = json.loads((out_dir / "findings.json").read_text(encoding="utf-8"))
    minors = [f for r in data["personas"] for f in r["findings"]
              if f["severity"] == "minor"]
    assert minors  # the minor finding was found, just not listed


def test_export_csv_round_trip(tmp_path, capsys):
    out_dir = tmp_path / "run"
    tester.main(["test", DEMO_URL, "--personas", "anna,malik",
                 "--out", str(out_dir)])
    assert tester.main(["export", str(out_dir)]) == 0
    assert "exported" in capsys.readouterr().out
    csv_path = out_dir / "findings.csv"
    assert csv_path.is_file()
    with open(csv_path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        assert reader.fieldnames == [
            "persona", "severity", "check", "detail", "screenshot"]
        rows = list(reader)
    data = json.loads((out_dir / "findings.json").read_text(encoding="utf-8"))
    expected = [(p["persona"], f["severity"], f["type"], f["detail"],
                 p["screenshot"])
                for p in data["personas"] for f in p["findings"]]
    got = [(r["persona"], r["severity"], r["check"], r["detail"],
            r["screenshot"]) for r in rows]
    assert got == expected
    assert rows  # the demo run really has findings to round-trip


def test_export_csv_quotes_and_commas_round_trip(tmp_path):
    run_dir = write_run(tmp_path, "run", {
        "anna": [finding("clipped-text",
                         'card clips "long, tricky" text')]})
    out = tmp_path / "out.csv"
    assert tester.main(["export", str(run_dir), "--out", str(out)]) == 0
    with open(out, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 1
    assert rows[0]["persona"] == "anna"
    assert rows[0]["check"] == "clipped-text"
    assert rows[0]["detail"] == 'card clips "long, tricky" text'
    assert rows[0]["screenshot"] == ""


def test_export_csv_empty_run(tmp_path):
    run_dir = write_run(tmp_path, "run", {"anna": []})
    assert tester.main(["export", str(run_dir)]) == 0
    with open(run_dir / "findings.csv", newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert rows == []


def test_cli_export_missing_run_exit_2(tmp_path, capsys):
    assert tester.main(["export", str(tmp_path / "nope")]) == 2
    assert "no findings.json" in capsys.readouterr().err


def test_cli_export_bad_format_exit_2(tmp_path, capsys):
    run_dir = write_run(tmp_path, "run", {
        "anna": [finding("clipped-text", "card clips its content")]})
    assert tester.main(["export", str(run_dir), "--format", "json"]) == 2
    assert "unsupported export format" in capsys.readouterr().err


def input_button_name_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Form page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}
input{{min-width:44px;min-height:44px}}</style>
</head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "input-button-name"]


def test_unnamed_input_button_is_flagged(browser, tmp_path):
    found = input_button_name_findings(
        browser, tmp_path,
        '<main><h1>Checkout</h1><form>'
        '<input type="button">'
        '<input type="submit" value="">'
        '<input type="reset" value="  ">'
        '<input type="button" aria-labelledby="missing">'
        '</form></main>')
    assert len(found) == 4
    assert found[0]["severity"] == "major"
    assert found[0]["element"] == "input"
    assert 'type="button"' in found[0]["detail"]


def test_named_or_default_input_button_not_flagged(browser,
                                                   tmp_path):
    # A value, aria-label, aria-labelledby to real text and a
    # title name it; submit and reset with no value attribute
    # keep the browser default text, and role presentation,
    # hidden and aria-hidden inputs pass.
    assert input_button_name_findings(
        browser, tmp_path,
        '<main><h1>Checkout</h1><form>'
        '<input type="button" value="More options">'
        '<input type="submit">'
        '<input type="reset">'
        '<input type="button" aria-label="Close">'
        '<span id="pay-name">Pay now</span>'
        '<input type="submit" value="" '
        'aria-labelledby="pay-name">'
        '<input type="button" title="Help">'
        '<input type="button" role="presentation">'
        '<input type="button" hidden>'
        '<span aria-hidden="true">'
        '<input type="button"></span>'
        '</form></main>') == []


def role_img_alt_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Rating page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}
[role="img"]{{display:inline-block;min-width:24px;min-height:24px}}
</style>
</head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "role-img-alt"]


def test_unnamed_role_img_is_flagged(browser, tmp_path):
    # Text inside does not name it (children are
    # presentational), alt is invalid on a div, and an empty
    # aria-label or dangling aria-labelledby names nothing.
    found = role_img_alt_findings(
        browser, tmp_path,
        '<main><h1>Reviews</h1>'
        '<span role="img">★★★★★</span>'
        '<div role="img" alt="Sales chart"></div>'
        '<span role="img" aria-label=""></span>'
        '<span role="img" aria-labelledby="missing"></span>'
        '</main>')
    assert len(found) == 4
    assert found[0]["severity"] == "major"
    assert found[0]["element"] == "span"
    assert 'role="img"' in found[0]["detail"]


def test_named_or_hidden_role_img_not_flagged(browser, tmp_path):
    # aria-label, aria-labelledby to real text and a title
    # name it; native img/svg are covered by their own
    # checks, and hidden and aria-hidden elements pass.
    assert role_img_alt_findings(
        browser, tmp_path,
        '<main><h1>Reviews</h1>'
        '<span role="img" aria-label="4.5 out of 5 stars">'
        '★★★★★</span>'
        '<span id="rating-name">4.5 out of 5 stars</span>'
        '<span role="img" aria-labelledby="rating-name">'
        '★★★★★</span>'
        '<div role="img" title="Sales chart"></div>'
        '<img role="img" src="chart.png" alt="Sales chart">'
        '<svg role="img" aria-label="Logo" width="24" '
        'height="24"></svg>'
        '<span role="img" hidden>★</span>'
        '<span aria-hidden="true">'
        '<span role="img">★</span></span>'
        '</main>') == []


def accesskeys_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Shortcuts page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}
a,button{{display:inline-block;min-width:44px;min-height:44px}}
</style>
</head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "accesskeys"]


def test_duplicate_accesskeys_are_flagged(browser, tmp_path):
    # Keys clash case-insensitively, a fallback key in a
    # space-separated list clashes too, and three owners of
    # one key produce one finding naming all of them.
    found = accesskeys_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<a href="/search" accesskey="s">Search</a>'
        '<button accesskey="S">Subscribe</button>'
        '<a href="/home" accesskey="h">Home</a>'
        '<a href="/top" accesskey="t h">Back to top</a>'
        '<a href="/help" accesskey="h">Help</a>'
        '</main>')
    assert len(found) == 2
    by_key = {f["detail"].split('"')[1]: f for f in found}
    assert by_key["S"]["severity"] == "major"
    assert "shared by 2 elements" in by_key["S"]["detail"]
    assert "shared by 3 elements" in by_key["H"]["detail"]
    assert "Back to top" in by_key["H"]["detail"]


def test_unique_or_hidden_accesskeys_not_flagged(browser,
                                                 tmp_path):
    # Distinct keys, a repeat within one element, an empty
    # accesskey and a hidden duplicate all pass; an
    # aria-hidden element still counts, so it is not used
    # as a passing case here.
    assert accesskeys_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<a href="/search" accesskey="s">Search</a>'
        '<a href="/home" accesskey="h H">Home</a>'
        '<button accesskey="">Subscribe</button>'
        '<a href="/old" accesskey="s" hidden>Old search</a>'
        '<span style="display:none">'
        '<a href="/older" accesskey="h">Older home</a></span>'
        '</main>') == []


def aria_valid_attr_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>ARIA page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}
a,button{{display:inline-block;min-width:44px;min-height:44px}}
</style>
</head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "aria-valid-attr"]


def test_unknown_aria_attributes_are_flagged(browser, tmp_path):
    # A misspelling gets a close-match suggestion, two bad
    # attributes on one element share one finding, and an
    # invented attribute with no close match gets none.
    found = aria_valid_attr_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<span id="save-name">Save</span>'
        '<button aria-labeledby="save-name">Save</button>'
        '<button aria-lable="Close" aria-expandedd="false">'
        'Close</button>'
        '<div aria-teleport="true">Panel</div>'
        '</main>')
    assert len(found) == 3
    assert found[0]["severity"] == "major"
    assert found[0]["element"] == "button"
    assert "aria-labeledby" in found[0]["detail"]
    assert "did you mean aria-labelledby?" in found[0]["detail"]
    assert "aria-lable" in found[1]["detail"]
    assert "aria-expandedd" in found[1]["detail"]
    assert "did you mean aria-expanded?" in found[1]["detail"]
    assert "aria-teleport" in found[2]["detail"]
    assert "did you mean" not in found[2]["detail"]


def test_valid_or_hidden_aria_attributes_not_flagged(
        browser, tmp_path):
    # Real WAI-ARIA names pass, including 1.3 additions and
    # the deprecated dropeffect/grabbed; a typo on a hidden
    # or aria-hidden element is skipped like other checks.
    assert aria_valid_attr_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<button aria-label="Save" aria-expanded="false" '
        'aria-keyshortcuts="s">Save</button>'
        '<div role="img" aria-description="Sales chart" '
        'aria-braillelabel="Sales chart"></div>'
        '<div aria-dropeffect="move" aria-grabbed="false">'
        'Draggable</div>'
        '<button aria-lable="Old" hidden>Old</button>'
        '<span aria-hidden="true">'
        '<span aria-lable="Icon">★</span></span>'
        '<span style="display:none">'
        '<span aria-lable="Gone">Gone</span></span>'
        '</main>') == []


def aria_valid_attr_value_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>ARIA page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}
a,button{{display:inline-block;min-width:44px;min-height:44px}}
</style>
</head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "aria-valid-attr-value"]


def test_invalid_aria_attribute_values_are_flagged(browser,
                                                   tmp_path):
    # A boolean written as yes, a token outside its list, a
    # non-integer level and two bad values sharing one
    # finding; an invalid aria-hidden hides nothing, so it
    # is caught too.
    found = aria_valid_attr_value_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<button aria-expanded="yes">Menu</button>'
        '<a href="/home" aria-current="active">Home</a>'
        '<h2 aria-level="two">Section</h2>'
        '<div role="checkbox" aria-checked="checked" '
        'aria-required="1">Agree</div>'
        '<span aria-hidden="yes">Icon</span>'
        '</main>')
    assert len(found) == 5
    assert found[0]["severity"] == "major"
    assert found[0]["element"] == "button"
    assert 'aria-expanded="yes"' in found[0]["detail"]
    assert "expected true, false, undefined" in found[0]["detail"]
    assert 'aria-current="active"' in found[1]["detail"]
    assert "page, step, location" in found[1]["detail"]
    assert 'aria-level="two"' in found[2]["detail"]
    assert "whole number of 1 or more" in found[2]["detail"]
    assert 'aria-checked="checked"' in found[3]["detail"]
    assert 'aria-required="1"' in found[3]["detail"]
    assert 'aria-hidden="yes"' in found[4]["detail"]


def test_valid_or_hidden_aria_values_not_flagged(browser,
                                                 tmp_path):
    # Real values for every type pass, including mixed,
    # undefined, token lists, -1 counts and a decimal value;
    # free text and ID references are not value-checked,
    # and bad values on hidden or aria-hidden elements are
    # skipped like other checks.
    assert aria_valid_attr_value_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<button aria-expanded="false" aria-haspopup="menu">'
        'Menu</button>'
        '<a href="/home" aria-current="page">Home</a>'
        '<div role="checkbox" aria-checked="mixed" '
        'aria-required="true">Agree</div>'
        '<div role="slider" aria-valuenow="2.5" '
        'aria-valuemin="0" aria-valuemax="10" '
        'aria-label="Volume"></div>'
        '<div aria-live="polite" aria-relevant="additions text" '
        'aria-atomic="true">Updates</div>'
        '<div role="row" aria-rowindex="2" '
        'aria-rowcount="-1" aria-selected="undefined"></div>'
        '<span id="hint">Hint</span>'
        '<button aria-describedby="hint later">Save</button>'
        '<button aria-expanded="yes" hidden>Old</button>'
        '<span aria-hidden="true">'
        '<span aria-expanded="yes">Icon</span></span>'
        '</main>') == []


def aria_roles_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>ARIA page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}
a,button{{display:inline-block;min-width:44px;min-height:44px}}
</style>
</head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "aria-roles"]


def test_unknown_aria_roles_are_flagged(browser, tmp_path):
    # A misspelling gets a close-match suggestion, an
    # invented role gets none, an abstract role is named as
    # such, and a bad fallback token flags even beside a
    # valid one.
    found = aria_roles_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<span role="buton">Save</span>'
        '<div role="carousel">Panel</div>'
        '<div role="landmark">Region</div>'
        '<span role="switch togle">Wi-Fi</span>'
        '</main>')
    assert len(found) == 4
    assert found[0]["severity"] == "major"
    assert found[0]["element"] == "span"
    assert "buton" in found[0]["detail"]
    assert "did you mean button?" in found[0]["detail"]
    assert "carousel" in found[1]["detail"]
    assert "did you mean" not in found[1]["detail"]
    assert "landmark" in found[2]["detail"]
    assert "abstract role" in found[2]["detail"]
    assert "togle" in found[3]["detail"]
    assert "did you mean toggle?" not in found[3]["detail"]


def test_valid_or_hidden_aria_roles_not_flagged(browser,
                                                tmp_path):
    # Real roles pass, including a fallback list, 1.3 and
    # doc-* roles; a bad role on a hidden or aria-hidden
    # element is skipped like other checks.
    assert aria_roles_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<span role="button">Save</span>'
        '<span role="switch checkbox">Wi-Fi</span>'
        '<span role="mark">Highlighted</span>'
        '<section role="doc-chapter">Chapter</section>'
        '<span role="buton" hidden>Old</span>'
        '<span aria-hidden="true">'
        '<span role="buton">Icon</span></span>'
        '<span style="display:none">'
        '<span role="buton">Gone</span></span>'
        '</main>') == []


def aria_required_attr_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>ARIA page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}
a,button{{display:inline-block;min-width:44px;min-height:44px}}
</style>
</head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "aria-required-attr"]


def test_widget_roles_missing_required_attrs_are_flagged(
        browser, tmp_path):
    # Each widget role without its required state flags once,
    # naming the missing attribute; a scrollbar names both,
    # and an expanded combobox also needs aria-controls.
    found = aria_required_attr_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<div role="checkbox">Wi-Fi</div>'
        '<div role="switch">Dark mode</div>'
        '<div role="slider" aria-label="Volume"></div>'
        '<div role="combobox" aria-label="City"></div>'
        '<div role="combobox" aria-expanded="true" '
        'aria-label="Town"></div>'
        '<div role="heading">Section</div>'
        '<div role="scrollbar" aria-label="Feed"></div>'
        '<div role="separator" tabindex="0" '
        'aria-label="Split"></div>'
        '</main>')
    assert len(found) == 8
    assert all(f["severity"] == "major" for f in found)
    assert 'role="checkbox"' in found[0]["detail"]
    assert "aria-checked" in found[0]["detail"]
    assert "aria-checked" in found[1]["detail"]
    assert "aria-valuenow" in found[2]["detail"]
    assert "aria-expanded" in found[3]["detail"]
    assert "aria-controls" in found[4]["detail"]
    assert "aria-expanded" not in found[4]["detail"]
    assert "aria-level" in found[5]["detail"]
    assert "aria-controls" in found[6]["detail"]
    assert "aria-valuenow" in found[6]["detail"]
    assert "aria-valuenow" in found[7]["detail"]


def test_complete_or_native_widget_roles_not_flagged(
        browser, tmp_path):
    # Supplied state passes, native elements that carry the
    # state themselves pass, a slider with aria-valuetext
    # passes, a closed combobox needs no aria-controls, a
    # non-focusable separator needs no value, and hidden or
    # aria-hidden widgets are skipped like other checks.
    assert aria_required_attr_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<div role="checkbox" aria-checked="true">Wi-Fi</div>'
        '<input type="checkbox" role="checkbox" '
        'aria-label="Native">'
        '<input type="checkbox" role="switch" '
        'aria-label="Native switch">'
        '<input type="range" role="slider" '
        'aria-label="Native slider">'
        '<div role="slider" aria-valuetext="Medium" '
        'aria-label="Volume"></div>'
        '<div role="combobox" aria-expanded="false" '
        'aria-label="City"></div>'
        '<div role="combobox" aria-expanded="true" '
        'aria-controls="towns" aria-label="Town"></div>'
        '<ul id="towns" role="listbox" aria-label="Towns">'
        '<li role="option" aria-selected="false">A</li></ul>'
        '<h2 role="heading">Section</h2>'
        '<div role="heading" aria-level="3">Sub</div>'
        '<div role="separator"></div>'
        '<div role="checkbox" hidden>Old</div>'
        '<span aria-hidden="true">'
        '<span role="switch">Icon</span></span>'
        '</main>') == []


def aria_required_parent_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>ARIA page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}
a,button{{display:inline-block;min-width:44px;min-height:44px}}
</style>
</head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "aria-required-parent"]


def test_item_roles_without_required_parent_are_flagged(
        browser, tmp_path):
    # Each orphaned item role flags once, naming the parent
    # it needs; a wrapper with the wrong role, or a native
    # list whose role overrides its list semantics, does
    # not count as the required parent.
    found = aria_required_parent_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<div role="tab">Overview</div>'
        '<div role="option" aria-selected="false">Red</div>'
        '<div role="menuitem">Rename</div>'
        '<div role="treeitem">Documents</div>'
        '<div role="row"><span>Cells</span></div>'
        '<div role="cell">42</div>'
        '<ul role="navigation">'
        '<li role="listitem">Home</li></ul>'
        '</main>')
    assert len(found) == 7
    assert all(f["severity"] == "major" for f in found)
    assert 'role="tab"' in found[0]["detail"]
    assert "tablist" in found[0]["detail"]
    assert "listbox" in found[1]["detail"]
    assert "menu" in found[2]["detail"]
    assert "tree" in found[3]["detail"]
    assert "grid" in found[4]["detail"]
    assert "row" in found[5]["detail"]
    assert "list" in found[6]["detail"]


def test_item_roles_with_required_parent_not_flagged(
        browser, tmp_path):
    # Explicit containers, native parents, a group wrapper,
    # aria-owns from elsewhere in the DOM, and hidden or
    # aria-hidden orphans all pass.
    assert aria_required_parent_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<div role="tablist" aria-label="Sections">'
        '<button role="tab" aria-selected="true">One</button>'
        '</div>'
        '<ul><li role="listitem">Native list</li></ul>'
        '<div role="listbox" aria-label="Colours">'
        '<div role="group" aria-label="Warm">'
        '<div role="option" aria-selected="false">Red</div>'
        '</div></div>'
        '<table><tbody><tr><td role="cell">42</td></tr>'
        '</tbody></table>'
        '<div role="menu" aria-owns="owned-item" '
        'aria-label="Actions"></div>'
        '<div id="owned-item" role="menuitem">Rename</div>'
        '<div role="tab" hidden>Old</div>'
        '<span aria-hidden="true">'
        '<span role="option">Icon</span></span>'
        '</main>') == []


def aria_required_children_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>ARIA page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}
a,button{{display:inline-block;min-width:44px;min-height:44px}}
</style>
</head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "aria-required-children"]


def test_containers_without_required_children_are_flagged(
        browser, tmp_path):
    # Each container role with content but none of the
    # child roles it requires flags once, naming the child
    # it needs; a native child whose explicit role
    # overrides it does not count.
    found = aria_required_children_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<div role="tablist" aria-label="Sections">'
        '<button>Overview</button></div>'
        '<div role="menu" aria-label="Actions">'
        '<button>Rename</button></div>'
        '<div role="listbox" aria-label="Colours">'
        '<div>Red</div></div>'
        '<div role="grid" aria-label="Scores">'
        '<div>42</div></div>'
        '<div role="list"><li role="button">Home</li></div>'
        '<div role="radiogroup" aria-label="Size">'
        '<label><input type="checkbox"> Large</label></div>'
        '</main>')
    assert len(found) == 6
    assert all(f["severity"] == "major" for f in found)
    assert 'role="tablist"' in found[0]["detail"]
    assert "tab" in found[0]["detail"]
    assert "menuitem" in found[1]["detail"]
    assert "option" in found[2]["detail"]
    assert "row" in found[3]["detail"]
    assert "listitem" in found[4]["detail"]
    assert "radio" in found[5]["detail"]


def test_containers_with_required_children_not_flagged(
        browser, tmp_path):
    # Explicit child roles, native children, a group
    # wrapper, aria-owns from elsewhere in the DOM, an
    # empty container that may be filled later, and hidden
    # or aria-hidden containers all pass.
    assert aria_required_children_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<div role="tablist" aria-label="Sections">'
        '<button role="tab" aria-selected="true">One</button>'
        '</div>'
        '<div role="list"><li>Native item</li></div>'
        '<div role="listbox" aria-label="Colours">'
        '<div role="group" aria-label="Warm">'
        '<div role="option" aria-selected="false">Red</div>'
        '</div></div>'
        '<div role="grid" aria-label="Scores">'
        '<table><tbody><tr><td>42</td></tr></tbody></table>'
        '</div>'
        '<div role="radiogroup" aria-label="Size">'
        '<label><input type="radio" name="size"> Large</label>'
        '</div>'
        '<div role="menu" aria-owns="owned-item" '
        'aria-label="Actions"></div>'
        '<div id="owned-item" role="menuitem">Rename</div>'
        '<div role="tree" aria-label="Files"></div>'
        '<div role="tablist" hidden><button>Old</button></div>'
        '<span aria-hidden="true">'
        '<span role="menu"><button>Icon</button></span></span>'
        '</main>') == []


def aria_allowed_attr_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>ARIA page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}
a,button{{display:inline-block;min-width:44px;min-height:44px}}
</style>
</head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "aria-allowed-attr"]


def test_state_attrs_on_wrong_roles_are_flagged(
        browser, tmp_path):
    # A state attribute copied onto a role that does not
    # support it flags once per attribute, whether the
    # role is explicit or the native element's implicit
    # one, and a bare div has no role that supports one.
    found = aria_allowed_attr_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<button aria-checked="true">Bold</button>'
        '<a href="/next" aria-selected="true">Next</a>'
        '<div role="link" aria-pressed="true">Go</div>'
        '<label><input type="checkbox" aria-valuenow="3">'
        ' Agree</label>'
        '<p aria-level="2">Not a heading</p>'
        '<div aria-modal="true">Not a dialog</div>'
        '</main>')
    assert len(found) == 6
    assert all(f["severity"] == "major" for f in found)
    assert "aria-checked" in found[0]["detail"]
    assert "button" in found[0]["detail"]
    assert "aria-selected" in found[1]["detail"]
    assert "aria-pressed" in found[2]["detail"]
    assert "aria-valuenow" in found[3]["detail"]
    assert "aria-level" in found[4]["detail"]
    assert "aria-modal" in found[5]["detail"]


def test_state_attrs_on_right_roles_not_flagged(
        browser, tmp_path):
    # The same attributes on roles that support them,
    # explicit or implicit, pass, as do global attributes
    # and hidden or aria-hidden elements.
    assert aria_allowed_attr_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<button aria-pressed="true">Bold</button>'
        '<div role="switch" aria-checked="true" '
        'aria-label="Wi-Fi"></div>'
        '<label><input type="checkbox" aria-checked="true">'
        ' Agree</label>'
        '<div role="tablist" aria-label="Sections">'
        '<button role="tab" aria-selected="true">One</button>'
        '</div>'
        '<div role="slider" aria-valuenow="3" '
        'aria-valuemin="0" aria-valuemax="10" '
        'aria-label="Volume"></div>'
        '<h2 aria-level="2">Section</h2>'
        '<div role="dialog" aria-modal="true" '
        'aria-label="Settings"></div>'
        '<button aria-checked="true" hidden>Old</button>'
        '<span aria-hidden="true">'
        '<button aria-checked="true">Icon</button></span>'
        '</main>') == []


def aria_prohibited_attr_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>ARIA page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}
a,button{{display:inline-block;min-width:44px;min-height:44px}}
</style>
</head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "aria-prohibited-attr"]


def test_naming_attrs_on_prohibited_roles_are_flagged(
        browser, tmp_path):
    # A label on a plain div or span, a paragraph, a text
    # element or an explicit presentation or paragraph role
    # is dropped by assistive technology, so each flags.
    found = aria_prohibited_attr_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<div aria-label="Wrapper">Text</div>'
        '<span aria-labelledby="h">Stars</span>'
        '<p aria-label="Intro">Welcome</p>'
        '<strong aria-label="Important">Sale</strong>'
        '<div role="presentation" aria-label="Icon">x</div>'
        '<span role="paragraph" aria-label="Note">Note</span>'
        '</main>')
    assert len(found) == 6
    assert all(f["severity"] == "major" for f in found)
    assert "aria-label" in found[0]["detail"]
    assert "generic" in found[0]["detail"]
    assert "aria-labelledby" in found[1]["detail"]
    assert "paragraph" in found[2]["detail"]
    assert "strong" in found[3]["detail"]
    assert "presentation" in found[4]["detail"]
    assert "paragraph" in found[5]["detail"]


def test_naming_attrs_on_nameable_roles_not_flagged(
        browser, tmp_path):
    # Labels on controls, landmarks, a section a label turns
    # into a region, nameable explicit roles, a focusable
    # element, and hidden or aria-hidden elements all pass,
    # as does an empty label that names nothing.
    assert aria_prohibited_attr_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<button aria-label="Close">x</button>'
        '<nav aria-label="Primary"><a href="/a">A</a></nav>'
        '<section aria-label="Offers"><p>Deals</p></section>'
        '<span role="img" aria-label="4 out of 5 stars">'
        '****</span>'
        '<div role="group" aria-label="Size">'
        '<button>Large</button></div>'
        '<div tabindex="0" aria-label="Scrollable notes">'
        'Notes</div>'
        '<div aria-label="">Text</div>'
        '<div aria-label="Old" hidden>Old</div>'
        '<span aria-hidden="true">'
        '<span aria-label="Icon">x</span></span>'
        '</main>') == []


def label_in_name_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Label in name page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}
a,button{{display:inline-block;min-width:44px;min-height:44px}}
</style>
</head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "label-content-name-mismatch"]


def test_visible_text_missing_from_name_is_flagged(
        browser, tmp_path):
    # An aria-label or aria-labelledby that replaces the
    # visible words breaks speech-input activation.
    found = label_in_name_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<button aria-label="Pricing details">Read more</button>'
        '<a href="/buy" aria-label="Checkout">Buy now</a>'
        '<span id="other">Account settings</span>'
        '<button aria-labelledby="other">Profile</button>'
        '<div role="tab" tabindex="0" '
        'aria-label="Second panel">Reviews</div>'
        '</main>')
    assert len(found) == 4
    assert all(f["severity"] == "major" for f in found)
    assert "Read more" in found[0]["detail"]
    assert "Pricing details" in found[0]["detail"]
    assert "Buy now" in found[1]["detail"]


def test_visible_text_inside_name_not_flagged(
        browser, tmp_path):
    # Visible words inside the name (extra context after
    # them, case and punctuation aside), no aria naming at
    # all, icon-only controls, and hidden controls pass.
    assert label_in_name_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<button aria-label="Read more about pricing">'
        'Read more</button>'
        '<a href="/buy" aria-label="buy NOW!">Buy now</a>'
        '<button>Save</button>'
        '<button aria-label="Close">x</button>'
        '<button aria-label="Dismiss"></button>'
        '<button aria-label="Old" hidden>Archive</button>'
        '<span aria-hidden="true">'
        '<button aria-label="Gone">Delete</button></span>'
        '</main>') == []


def aria_hidden_body_findings(browser, tmp_path, body_attrs,
                              body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Aria hidden body page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}
a,button{{display:inline-block;min-width:44px;min-height:44px}}
</style>
</head><body{body_attrs}>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "aria-hidden-body"]


def test_aria_hidden_true_on_body_is_flagged(browser, tmp_path):
    # Hiding the body hides the whole page from assistive
    # technology, so it is a blocker however it is spelled.
    for attrs in (' aria-hidden="true"',
                  ' class="has-dialog" aria-hidden=" TRUE "'):
        found = aria_hidden_body_findings(
            browser, tmp_path, attrs,
            '<main><h1>Site</h1>'
            '<button>Sign in</button></main>')
        assert len(found) == 1
        assert found[0]["severity"] == "blocker"
        assert "aria-hidden" in found[0]["detail"]
        assert "body" in found[0]["detail"]


def test_aria_hidden_elsewhere_not_flagged(browser, tmp_path):
    # No attribute, aria-hidden="false", and aria-hidden on
    # a decorative wrapper inside the page all pass.
    for attrs, body in (
            ('', '<main><h1>Site</h1></main>'),
            (' aria-hidden="false"',
             '<main><h1>Site</h1></main>'),
            ('', '<main><h1>Site</h1>'
                 '<span aria-hidden="true">****</span></main>')):
        assert aria_hidden_body_findings(
            browser, tmp_path, attrs, body) == []


def aria_meter_name_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Aria meter name page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}
meter,div[role="meter"]{{display:block;width:200px;height:20px}}
</style>
</head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "aria-meter-name"]


def test_meter_with_no_name_is_flagged(browser, tmp_path):
    # The value alone does not say what is measured: text
    # inside, an empty aria-label, a dangling
    # aria-labelledby and a <label> pointed at a div all
    # leave the meter unnamed.
    found = aria_meter_name_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<div role="meter" aria-valuenow="75">75%</div>'
        '<meter value="0.6" max="1">60%</meter>'
        '<div role="meter" aria-label=" " '
        'aria-valuenow="3"></div>'
        '<div role="meter" aria-labelledby="missing" '
        'aria-valuenow="3"></div>'
        '<label for="disk">Disk usage</label>'
        '<div id="disk" role="meter" aria-valuenow="80"></div>'
        '</main>')
    assert len(found) == 5
    assert all(f["severity"] == "major" for f in found)
    assert "meter" in found[0]["detail"]


def test_named_meter_not_flagged(browser, tmp_path):
    # aria-label, aria-labelledby to real text and a title
    # name a role="meter"; a native meter also takes an
    # associated label. Hidden meters pass.
    assert aria_meter_name_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<div role="meter" aria-label="Password strength" '
        'aria-valuenow="3"></div>'
        '<span id="storage">Storage used</span>'
        '<div role="meter" aria-labelledby="storage" '
        'aria-valuenow="80"></div>'
        '<div role="meter" title="Battery level" '
        'aria-valuenow="60"></div>'
        '<label for="fuel">Fuel</label>'
        '<meter id="fuel" value="0.5" max="1"></meter>'
        '<label>Signal <meter value="4" max="5"></meter></label>'
        '<div role="meter" aria-valuenow="1" hidden></div>'
        '<span aria-hidden="true">'
        '<div role="meter" aria-valuenow="1"></div></span>'
        '</main>') == []


def aria_progressbar_name_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Aria progressbar name page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}
progress,div[role="progressbar"]{{display:block;width:200px;height:20px}}
</style>
</head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "aria-progressbar-name"]


def test_progressbar_with_no_name_is_flagged(browser, tmp_path):
    # The percentage alone does not say what is
    # progressing: text inside, an empty aria-label, a
    # dangling aria-labelledby and a <label> pointed at a
    # div all leave the bar unnamed.
    found = aria_progressbar_name_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<div role="progressbar" aria-valuenow="62">62%</div>'
        '<progress value="0.4" max="1">40%</progress>'
        '<div role="progressbar" aria-label=" " '
        'aria-valuenow="3"></div>'
        '<div role="progressbar" aria-labelledby="missing" '
        'aria-valuenow="3"></div>'
        '<label for="upload">Uploading photo</label>'
        '<div id="upload" role="progressbar" '
        'aria-valuenow="80"></div>'
        '</main>')
    assert len(found) == 5
    assert all(f["severity"] == "major" for f in found)
    assert "progressbar" in found[0]["detail"]


def test_named_progressbar_not_flagged(browser, tmp_path):
    # aria-label, aria-labelledby to real text and a title
    # name a role="progressbar"; a native progress element
    # also takes an associated label. Hidden bars pass.
    assert aria_progressbar_name_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<div role="progressbar" '
        'aria-label="Uploading photo" '
        'aria-valuenow="62"></div>'
        '<span id="install">Installing update</span>'
        '<div role="progressbar" aria-labelledby="install" '
        'aria-valuenow="80"></div>'
        '<div role="progressbar" title="Checkout step" '
        'aria-valuenow="2"></div>'
        '<label for="download">Downloading</label>'
        '<progress id="download" value="0.5" max="1">'
        '</progress>'
        '<label>Syncing <progress value="4" max="5">'
        '</progress></label>'
        '<div role="progressbar" aria-valuenow="1" hidden>'
        '</div>'
        '<span aria-hidden="true">'
        '<div role="progressbar" aria-valuenow="1"></div>'
        '</span>'
        '</main>') == []


def aria_dialog_name_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Aria dialog name page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}
dialog,div[role="dialog"],div[role="alertdialog"]{{
display:block;width:200px}}
</style>
</head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "aria-dialog-name"]


def test_dialog_with_no_name_is_flagged(browser, tmp_path):
    # A heading inside, aria-describedby, an empty
    # aria-label and a dangling aria-labelledby all leave
    # the dialog unnamed, and a native open dialog counts.
    found = aria_dialog_name_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<div role="dialog"><h2>Settings</h2></div>'
        '<div role="alertdialog" aria-describedby="msg">'
        '<p id="msg">Delete this file?</p></div>'
        '<div role="dialog" aria-label=" "></div>'
        '<div role="dialog" aria-labelledby="missing"></div>'
        '<dialog open><p>Sign in</p></dialog>'
        '</main>')
    assert len(found) == 5
    assert all(f["severity"] == "major" for f in found)
    assert "dialog" in found[0]["detail"]


def test_named_dialog_not_flagged(browser, tmp_path):
    # aria-label, aria-labelledby to real text and a title
    # name a dialog; a closed native dialog and hidden
    # dialogs pass.
    assert aria_dialog_name_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<div role="dialog" aria-label="Settings"></div>'
        '<div role="alertdialog" aria-labelledby="confirm">'
        '<h2 id="confirm">Delete file?</h2></div>'
        '<div role="dialog" title="Choose a slot"></div>'
        '<dialog open aria-label="Sign in"></dialog>'
        '<dialog><p>Closed</p></dialog>'
        '<div role="dialog" hidden></div>'
        '<span aria-hidden="true">'
        '<div role="dialog"></div></span>'
        '</main>') == []


def aria_toggle_field_name_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Aria toggle field name page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}
div[role]{{display:block;width:200px}}
</style>
</head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "aria-toggle-field-name"]


def test_toggle_field_with_no_name_is_flagged(browser, tmp_path):
    # Text beside the toggle, a <label> pointed at a div, an
    # empty aria-label and a dangling aria-labelledby all
    # leave it unnamed, and the radios inside a radiogroup
    # do not name the group itself.
    found = aria_toggle_field_name_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<span>Dark mode</span>'
        '<div role="switch" aria-checked="false"></div>'
        '<label for="agree">I agree</label>'
        '<div id="agree" role="checkbox" '
        'aria-checked="false"></div>'
        '<div role="radio" aria-label=" " '
        'aria-checked="false"></div>'
        '<div role="menuitemcheckbox" '
        'aria-labelledby="missing" '
        'aria-checked="true"></div>'
        '<div role="radiogroup">'
        '<div role="radio" aria-label="Small" '
        'aria-checked="true"></div>'
        '<div role="radio" aria-label="Large" '
        'aria-checked="false"></div></div>'
        '</main>')
    assert len(found) == 5
    assert all(f["severity"] == "major" for f in found)
    assert "switch" in found[0]["detail"]


def test_named_toggle_field_not_flagged(browser, tmp_path):
    # aria-label, text inside, aria-labelledby to real text
    # and a title name a toggle; a native checkbox is left
    # to the form-label check, and hidden toggles pass.
    assert aria_toggle_field_name_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<div role="switch" aria-label="Dark mode" '
        'aria-checked="false"></div>'
        '<div role="checkbox" aria-checked="true">'
        'I agree to the terms</div>'
        '<span id="size-small">Small</span>'
        '<div role="radio" aria-labelledby="size-small" '
        'aria-checked="false"></div>'
        '<div role="menuitemradio" title="Sort by name" '
        'aria-checked="true"></div>'
        '<div role="radiogroup" aria-label="Size">'
        '<div role="radio" aria-label="Small" '
        'aria-checked="true"></div></div>'
        '<label><input type="checkbox"> Email me</label>'
        '<div role="switch" aria-checked="false" hidden>'
        '</div>'
        '<span aria-hidden="true">'
        '<div role="switch" aria-checked="false"></div>'
        '</span>'
        '</main>') == []


def aria_input_field_name_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Aria input field name page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}
div[role]{{display:block;width:200px}}
</style>
</head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "aria-input-field-name"]


def test_input_field_with_no_name_is_flagged(browser, tmp_path):
    # The text inside a field is its value, not its name,
    # and a <label> pointed at a div, a placeholder, an
    # empty aria-label and a dangling aria-labelledby all
    # leave it unnamed.
    found = aria_input_field_name_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<span>City</span>'
        '<div role="textbox">Pune</div>'
        '<label for="when">When</label>'
        '<div id="when" role="combobox" '
        'aria-expanded="false">Any time</div>'
        '<div role="listbox"><div role="option" '
        'aria-selected="true">Small</div></div>'
        '<div role="slider" aria-valuenow="40" '
        'aria-valuemin="0" aria-valuemax="100"></div>'
        '<div role="spinbutton" aria-label=" " '
        'aria-valuenow="2"></div>'
        '<div role="searchbox" '
        'aria-labelledby="missing"></div>'
        '</main>')
    assert len(found) == 6
    assert all(f["severity"] == "major" for f in found)
    assert "textbox" in found[0]["detail"]


def test_named_input_field_not_flagged(browser, tmp_path):
    # aria-label, aria-labelledby to real text and a title
    # name a field; native fields are left to the
    # form-label check, and hidden fields pass.
    assert aria_input_field_name_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<div role="textbox" aria-label="City"></div>'
        '<span id="when-label">When</span>'
        '<div role="combobox" aria-expanded="false" '
        'aria-labelledby="when-label">Any time</div>'
        '<div role="slider" title="Volume" '
        'aria-valuenow="40" aria-valuemin="0" '
        'aria-valuemax="100"></div>'
        '<label>Search <input type="search"></label>'
        '<div role="textbox" hidden></div>'
        '<span aria-hidden="true">'
        '<div role="spinbutton" aria-valuenow="1"></div>'
        '</span>'
        '</main>') == []


def summary_name_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Summary name page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}
summary{{display:block;width:200px;height:44px}}
</style>
</head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "summary-name"]


def test_summary_with_no_name_is_flagged(browser, tmp_path):
    # An empty summary, whitespace only, text hidden from
    # assistive technology, an empty aria-label and a
    # dangling aria-labelledby all leave the disclosure
    # control unnamed; text beside it does not name it.
    found = summary_name_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<details><summary></summary><p>One</p></details>'
        '<details><summary>  </summary><p>Two</p></details>'
        '<span>Delivery options</span>'
        '<details><summary><span aria-hidden="true">'
        'Delivery</span></summary><p>Three</p></details>'
        '<details><summary aria-label=" "></summary>'
        '<p>Four</p></details>'
        '<details><summary aria-labelledby="missing">'
        '</summary><p>Five</p></details>'
        '</main>')
    assert len(found) == 5
    assert all(f["severity"] == "major" for f in found)
    assert "summary" in found[0]["detail"]


def test_named_summary_not_flagged(browser, tmp_path):
    # Text, aria-label, aria-labelledby to real text, a
    # title and an image alt name a summary; hidden and
    # aria-hidden summaries, an extra summary, a summary
    # outside details and one with an explicit role pass.
    assert summary_name_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<details><summary>Delivery options</summary>'
        '<p>One</p></details>'
        '<details><summary aria-label="Returns"></summary>'
        '<p>Two</p></details>'
        '<span id="sizes-label">Sizes</span>'
        '<details><summary aria-labelledby="sizes-label">'
        '</summary><p>Three</p></details>'
        '<details><summary title="Warranty"></summary>'
        '<p>Four</p></details>'
        '<details><summary><img alt="Care guide" '
        'src="data:,"></summary><p>Five</p></details>'
        '<details hidden><summary></summary><p>Six</p>'
        '</details>'
        '<span aria-hidden="true"><details><summary>'
        '</summary><p>Seven</p></details></span>'
        '<details><summary>More</summary><summary>'
        '</summary><p>Eight</p></details>'
        '<summary></summary>'
        '<details><summary role="button"></summary>'
        '<p>Nine</p></details>'
        '</main>') == []


def aria_tooltip_name_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Aria tooltip name page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}
div[role]{{display:block;width:200px}}
</style>
</head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "aria-tooltip-name"]


def test_tooltip_with_no_name_is_flagged(browser, tmp_path):
    # An empty tooltip, whitespace only, text hidden from
    # assistive technology, an empty aria-label and a
    # dangling aria-labelledby all leave it unnamed; text
    # beside it does not name it.
    found = aria_tooltip_name_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<button aria-describedby="tip1">?</button>'
        '<div id="tip1" role="tooltip"></div>'
        '<div role="tooltip">  </div>'
        '<span>Your card security code</span>'
        '<div role="tooltip"><span aria-hidden="true">'
        'The 3 digits on the back</span></div>'
        '<div role="tooltip" aria-label=" "></div>'
        '<div role="tooltip" aria-labelledby="missing">'
        '</div>'
        '</main>')
    assert len(found) == 5
    assert all(f["severity"] == "major" for f in found)
    assert "tooltip" in found[0]["detail"]


def test_named_tooltip_not_flagged(browser, tmp_path):
    # Text inside, aria-label, aria-labelledby to real
    # text, a title and an image alt name a tooltip;
    # hidden and aria-hidden tooltips pass.
    assert aria_tooltip_name_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<div role="tooltip">The 3 digits on the back</div>'
        '<div role="tooltip" aria-label="Card code"></div>'
        '<span id="tip-label">Expiry date</span>'
        '<div role="tooltip" aria-labelledby="tip-label">'
        '</div>'
        '<div role="tooltip" title="Postcode"></div>'
        '<div role="tooltip"><img alt="Help" src="data:,">'
        '</div>'
        '<div role="tooltip" hidden></div>'
        '<span aria-hidden="true">'
        '<div role="tooltip"></div></span>'
        '</main>') == []


def presentation_role_conflict_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Presentation role conflict page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}
</style>
</head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "presentation-role-conflict"]


def test_presentation_role_conflict_is_flagged(browser, tmp_path):
    # A focusable element, a natively focusable control, a
    # link and an element carrying a global ARIA attribute
    # all make browsers ignore role=presentation/none.
    found = presentation_role_conflict_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<img role="presentation" tabindex="0" alt="" '
        'src="data:,">'
        '<button role="none">Save</button>'
        '<a role="presentation" href="/next">Next</a>'
        '<table role="presentation" aria-label="Prices">'
        '<tr><td>One</td></tr></table>'
        '<div role="none" aria-live="polite">Saved</div>'
        '</main>')
    assert len(found) == 5
    assert all(f["severity"] == "minor" for f in found)
    assert "aria-label" in found[3]["detail"]


def test_plain_presentation_role_not_flagged(browser, tmp_path):
    # Plain decorative elements, an empty aria-label, a
    # disabled control, a link with no href, a hidden input
    # and hidden or aria-hidden elements pass.
    assert presentation_role_conflict_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<img role="presentation" alt="" src="data:,">'
        '<ul role="none"><li>One</li></ul>'
        '<div role="presentation" aria-label="">Two</div>'
        '<button role="none" disabled>Save</button>'
        '<a role="presentation">Next</a>'
        '<input role="none" type="hidden" value="x">'
        '<div role="presentation" tabindex="0" hidden>'
        'Three</div>'
        '<span aria-hidden="true">'
        '<div role="none" aria-label="Icon">Four</div></span>'
        '</main>') == []


def aria_deprecated_role_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Aria deprecated role page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}
</style>
</head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "aria-deprecated-role"]


def test_deprecated_aria_role_is_flagged(browser, tmp_path):
    # directory, doc-endnote and doc-biblioentry are
    # retired roles; a modern fallback after the
    # deprecated first token does not rescue it.
    found = aria_deprecated_role_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<ul role="directory"><li>One</li></ul>'
        '<div role="directory list">Two</div>'
        '<section role="doc-endnotes"><p role="doc-endnote">'
        'Note</p></section>'
        '<section role="doc-bibliography">'
        '<p role="doc-biblioentry">Book</p></section>'
        '</main>')
    assert len(found) == 4
    assert all(f["severity"] == "minor" for f in found)
    assert "directory" in found[0]["detail"]
    assert "doc-endnotes" in found[2]["detail"]


def test_modern_aria_role_not_flagged(browser, tmp_path):
    # The modern replacements, a deprecated token after a
    # modern first role, and hidden or aria-hidden
    # elements pass.
    assert aria_deprecated_role_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<nav aria-label="On this page"><ul><li>One</li>'
        '</ul></nav>'
        '<div role="list"><div role="listitem">Two</div></div>'
        '<section role="doc-endnotes"><p>Note</p></section>'
        '<section role="doc-bibliography"><p>Book</p>'
        '</section>'
        '<div role="list directory">Three</div>'
        '<div role="directory" hidden>Four</div>'
        '<span aria-hidden="true">'
        '<div role="doc-endnote">Five</div></span>'
        '</main>') == []


def empty_table_header_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Empty table header page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}
</style>
</head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "empty-table-header"]


def test_empty_table_header_is_flagged(browser, tmp_path):
    # An empty, whitespace-only or aria-label-only <th>,
    # an empty role header, and a header whose only text
    # is aria-hidden all leave the column unlabelled.
    found = empty_table_header_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<table><tr><th></th><th>   </th>'
        '<th aria-label="Price"></th>'
        '<th><span aria-hidden="true">Stock</span></th>'
        '<th><img alt="" src="data:,"></th></tr>'
        '<tr><td>One</td><td>Two</td><td>Three</td>'
        '<td>Four</td><td>Five</td></tr></table>'
        '<div role="table"><div role="row">'
        '<div role="columnheader"></div>'
        '<div role="cell">Six</div></div></div>'
        '</main>')
    assert len(found) == 6
    assert all(f["severity"] == "minor" for f in found)
    assert "aria-label" in found[0]["detail"]


def test_labelled_table_header_not_flagged(browser, tmp_path):
    # Header text, visually hidden text, image alt, an
    # empty data cell, a header role overridden to cell,
    # a layout table, and hidden or aria-hidden headers
    # pass.
    assert empty_table_header_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<table><tr><th scope="col">Name</th>'
        '<th scope="col"><span>Price</span></th>'
        '<th scope="col"><img alt="Stock" src="data:,"></th>'
        '<th role="cell"></th><td></td></tr>'
        '<tr><td>One</td><td>Two</td><td>Three</td>'
        '<td>Four</td><td>Five</td></tr></table>'
        '<table role="presentation"><tr><th></th>'
        '<td>Six</td></tr></table>'
        '<table><tr><th hidden></th>'
        '<th aria-hidden="true"></th><td>Seven</td></tr>'
        '</table>'
        '<div role="rowheader">Total</div>'
        '</main>') == []


def image_redundant_alt_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Image redundant alt page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}
</style>
</head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "image-redundant-alt"]


def test_image_redundant_alt_is_flagged(browser, tmp_path):
    # Alt text that exactly repeats the enclosing link,
    # button, paragraph, list item or table cell text is
    # announced twice; case and extra whitespace in the
    # alt do not save it.
    found = image_redundant_alt_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<a href="/home"><img alt="Home" src="data:,">Home</a>'
        '<button><img alt="Save  changes" src="data:,">'
        'save changes</button>'
        '<p><img alt="Cats" src="data:,">Cats</p>'
        '<ul><li><img alt="Dogs" src="data:,">Dogs</li></ul>'
        '<table><tr><td><img alt="Fish" src="data:,">Fish'
        '</td></tr></table>'
        '</main>')
    assert len(found) == 5
    assert all(f["severity"] == "minor" for f in found)
    assert "Home" in found[0]["detail"]


def test_image_alt_that_adds_detail_not_flagged(browser, tmp_path):
    # An image alone in a link (its alt is the link name),
    # alt text with more detail than the visible text, an
    # empty alt, a presentational or hidden image, text
    # that is aria-hidden, and an image outside the checked
    # containers all pass.
    assert image_redundant_alt_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<a href="/home"><img alt="Home" src="data:,"></a>'
        '<a href="/shoes"><img alt="Red running shoes, side '
        'view" src="data:,">Red shoes</a>'
        '<a href="/away"><img alt="" src="data:,">Away</a>'
        '<p><img alt="Cats" role="presentation" src="data:,">'
        'Cats</p>'
        '<p><img alt="Dogs" hidden src="data:,">Dogs</p>'
        '<p><span aria-hidden="true">'
        '<img alt="Fish" src="data:,"></span>Fish</p>'
        '<p><img alt="Birds" src="data:,">'
        '<span aria-hidden="true">Birds</span></p>'
        '<div><img alt="Bees" src="data:,">Bees</div>'
        '</main>') == []


def identical_links_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Identical links page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}
</style>
</head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "identical-links-same-purpose"]


def test_identical_links_to_different_places_flagged(browser, tmp_path):
    # Same name, different destinations: one finding per
    # duplicated name. Case, extra whitespace and trailing
    # punctuation do not save it, and an image alt name
    # counts the same as link text.
    found = identical_links_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<a href="/cats">Read more</a>'
        '<a href="/dogs">read  more!</a>'
        '<a href="/fish">Read more</a>'
        '<a href="/red"><img alt="View product" src="data:,"></a>'
        '<a href="/blue"><img alt="View product" src="data:,"></a>'
        '</main>')
    assert len(found) == 2
    assert all(f["severity"] == "minor" for f in found)
    assert "Read more" in found[0]["detail"]
    assert "/cats" in found[0]["detail"]


def test_identical_links_to_same_place_not_flagged(browser, tmp_path):
    # Same name to the same destination, distinct
    # aria-labels, an aria-labelledby name, empty-name
    # links, and hidden or aria-hidden duplicates pass.
    assert identical_links_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<a href="/home">Home</a><a href="/home">Home</a>'
        '<a href="/cats" aria-label="Read more about cats">'
        'Read more</a>'
        '<a href="/dogs" aria-label="Read more about dogs">'
        'Read more</a>'
        '<span id="fish">Read more about fish</span>'
        '<a href="/fish" aria-labelledby="fish">Read more</a>'
        '<a href="/a"></a><a href="/b"></a>'
        '<a href="/x" hidden>Secret</a>'
        '<a href="/y" aria-hidden="true">Secret</a>'
        '<a href="/z">Secret</a>'
        '</main>') == []


def multiple_labels_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Multiple labels page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}
input,select,textarea{{font-size:16px;width:200px;height:44px}}
</style>
</head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "form-field-multiple-labels"]


def test_field_with_multiple_labels_flagged(browser, tmp_path):
    # Two for/id labels, a wrapping label plus a for/id
    # label, and the same label text twice all stitch
    # into one announced name.
    found = multiple_labels_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<label for="a">Email</label>'
        '<label for="a">Work email</label>'
        '<input id="a" type="email">'
        '<label>City <input id="b" type="text"></label>'
        '<label for="b">Town</label>'
        '<label for="c">Name</label>'
        '<label for="c">Name</label>'
        '<textarea id="c"></textarea>'
        '</main>')
    assert len(found) == 3
    assert all(f["severity"] == "minor" for f in found)
    assert "Email" in found[0]["detail"]
    assert "Work email" in found[0]["detail"]


def test_field_with_one_label_not_flagged(browser, tmp_path):
    # One label, an empty extra label, an aria-hidden
    # extra label, an aria-label beside one label, and
    # hidden or aria-hidden fields all pass.
    assert multiple_labels_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<label for="a">Email</label>'
        '<input id="a" type="email">'
        '<label for="b">City</label><label for="b"></label>'
        '<input id="b" type="text">'
        '<label for="c">Name</label>'
        '<span aria-hidden="true">'
        '<label for="c">Full name</label></span>'
        '<input id="c" type="text">'
        '<label for="d">Phone</label>'
        '<input id="d" type="tel" aria-label="Mobile">'
        '<label for="e">Secret</label>'
        '<label for="e">Hidden secret</label>'
        '<input id="e" type="text" hidden>'
        '<label for="f">Ghost</label>'
        '<label for="f">Other ghost</label>'
        '<span aria-hidden="true">'
        '<input id="f" type="text"></span>'
        '</main>') == []


def frame_title_unique_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Frame titles page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}
iframe{{width:200px;height:100px;border:0}}
</style>
</head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "frame-title-unique"]


def test_frames_sharing_a_title_flagged(browser, tmp_path):
    # Same title on different embeds, case and extra
    # whitespace aside, and an aria-label name counts
    # the same as a title.
    found = frame_title_unique_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<iframe title="Video" src="/monday"></iframe>'
        '<iframe title=" video " src="/tuesday"></iframe>'
        '<iframe title="Video" src="/wednesday"></iframe>'
        '<iframe aria-label="Map" src="/north"></iframe>'
        '<iframe title="Map" src="/south"></iframe>'
        '</main>')
    assert len(found) == 2
    assert all(f["severity"] == "major" for f in found)
    assert "Video" in found[0]["detail"]
    assert "/monday" in found[0]["detail"]


def test_frames_with_unique_titles_not_flagged(browser, tmp_path):
    # Distinct titles, the same embed repeated under
    # one name, empty names, and hidden, aria-hidden,
    # presentational or 1px tracking duplicates pass.
    assert frame_title_unique_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<iframe title="Video: Monday" src="/monday"></iframe>'
        '<iframe title="Video: Tuesday" src="/tuesday"></iframe>'
        '<iframe title="Map" src="/map"></iframe>'
        '<iframe title="Map" src="/map"></iframe>'
        '<iframe src="/a"></iframe><iframe src="/b"></iframe>'
        '<iframe title="Secret" src="/x" hidden></iframe>'
        '<iframe title="Secret" src="/y" '
        'aria-hidden="true"></iframe>'
        '<iframe title="Secret" src="/z"></iframe>'
        '<iframe title="Ghost" src="/p" '
        'role="presentation"></iframe>'
        '<iframe title="Ghost" src="/q"></iframe>'
        '<iframe title="Pixel" src="/r" '
        'style="width:1px;height:1px"></iframe>'
        '<iframe title="Pixel" src="/s"></iframe>'
        '</main>') == []


def video_caption_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Video captions page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}
video{{width:200px;height:100px}}
</style>
</head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "video-caption"]


def test_video_without_captions_flagged(browser, tmp_path):
    # No track at all, a subtitles-only track, and a
    # captions track with no src all leave the viewer
    # with no captions.
    found = video_caption_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<video controls src="/tour.mp4"></video>'
        '<video controls><source src="/talk.mp4">'
        '<track kind="subtitles" src="/talk.en.vtt">'
        '</video>'
        '<video controls src="/demo.mp4">'
        '<track kind="captions">'
        '</video>'
        '</main>')
    assert len(found) == 3
    assert all(f["severity"] == "major" for f in found)
    assert "captions" in found[0]["detail"]


def test_video_with_captions_not_flagged(browser, tmp_path):
    # A captions track with a src, a muted autoplay
    # background loop, hidden, aria-hidden and
    # presentational videos, and a source-less video
    # all pass.
    assert video_caption_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<video controls src="/tour.mp4">'
        '<track kind="captions" src="/tour.en.vtt">'
        '</video>'
        '<video muted autoplay loop src="/bg.mp4"></video>'
        '<video controls src="/a.mp4" hidden></video>'
        '<span aria-hidden="true">'
        '<video controls src="/b.mp4"></video></span>'
        '<video controls src="/c.mp4" '
        'role="presentation"></video>'
        '<video controls></video>'
        '</main>') == []


def autoplay_audio_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Autoplay audio page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}
video{{width:200px;height:100px}}
</style>
</head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "no-autoplay-audio"]


def test_autoplay_sound_without_controls_flagged(browser, tmp_path):
    # Autoplaying audio, a looping video, and hidden
    # autoplaying audio all make sound the visitor
    # cannot stop.
    found = autoplay_audio_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<audio autoplay src="/jingle.mp3"></audio>'
        '<video autoplay loop><source src="/tour.mp4">'
        '<track kind="captions" src="/tour.en.vtt">'
        '</video>'
        '<audio autoplay src="/hidden.mp3" hidden></audio>'
        '</main>')
    assert len(found) == 3
    assert all(f["severity"] == "major" for f in found)
    assert "controls" in found[0]["detail"]


def test_autoplay_sound_with_a_way_out_not_flagged(browser, tmp_path):
    # Controls, muted, no autoplay, no source, and a
    # known one-second clip that does not loop pass.
    import base64
    import io
    import wave

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(1)
        wav.setframerate(8000)
        wav.writeframes(bytes([128]) * 8000)
    short = "data:audio/wav;base64," + base64.b64encode(
        buf.getvalue()).decode()
    assert autoplay_audio_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<audio autoplay controls src="/a.mp3"></audio>'
        '<video autoplay muted loop src="/bg.mp4">'
        '<track kind="captions" src="/bg.en.vtt"></video>'
        '<audio controls src="/b.mp3"></audio>'
        '<audio autoplay></audio>'
        f'<audio autoplay src="{short}"></audio>'
        '</main>') == []


def marquee_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Marquee page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}
</style>
</head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "marquee"]


def test_visible_marquee_flagged(browser, tmp_path):
    # A plain marquee, one with scrolling attributes,
    # and an empty one all scroll (or would scroll)
    # with no pause, stop or hide control.
    found = marquee_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<marquee>Platform 2 closed for repairs</marquee>'
        '<marquee behavior="alternate" scrollamount="2">'
        'Slow still scrolls</marquee>'
        '<marquee></marquee>'
        '</main>')
    assert len(found) == 3
    assert all(f["severity"] == "major" for f in found)
    assert "Platform 2" in found[0]["detail"]
    assert "pause" in found[0]["detail"]


def test_static_text_and_hidden_marquee_not_flagged(
        browser, tmp_path):
    # Static text, and hidden, aria-hidden and
    # display:none marquees, put nothing scrolling in
    # front of the visitor.
    assert marquee_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<p>Platform 2 closed for repairs</p>'
        '<marquee hidden>Hidden</marquee>'
        '<span aria-hidden="true">'
        '<marquee>Decorative copy</marquee></span>'
        '<marquee style="display:none">Gone</marquee>'
        '</main>') == []


def blink_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Blink page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}
</style>
</head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "blink"]


def test_visible_blink_flagged(browser, tmp_path):
    # A blink with text and an empty one are both
    # deprecated flashing markup with no control.
    found = blink_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<p><blink>Sale ends today</blink></p>'
        '<blink></blink>'
        '</main>')
    assert len(found) == 2
    assert all(f["severity"] == "major" for f in found)
    assert "Sale ends today" in found[0]["detail"]
    assert "statically" in found[0]["detail"]


def test_static_emphasis_and_hidden_blink_not_flagged(
        browser, tmp_path):
    # Bold static emphasis, and hidden, aria-hidden
    # and display:none blinks, flash nothing in
    # front of the visitor.
    assert blink_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<p><strong>Sale ends today</strong></p>'
        '<blink hidden>Hidden</blink>'
        '<span aria-hidden="true">'
        '<blink>Decorative copy</blink></span>'
        '<blink style="display:none">Gone</blink>'
        '</main>') == []


def server_side_image_map_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Image map page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}
</style>
</head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "server-side-image-map"]


def test_server_side_image_map_flagged(browser, tmp_path):
    # An ismap image inside a link sends click
    # coordinates to the server; a second one with
    # no alt is flagged too.
    found = server_side_image_map_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<a href="/nav.map"><img ismap src="nav.png" '
        'alt="Site navigation"></a>'
        '<a href="/other.map"><img ismap src="o.png"></a>'
        '</main>')
    assert len(found) == 2
    assert all(f["severity"] == "minor" for f in found)
    assert "Site navigation" in found[0]["detail"]
    assert "client-side" in found[0]["detail"]


def test_client_side_and_hidden_image_maps_not_flagged(
        browser, tmp_path):
    # A client-side usemap with named areas, an
    # ismap image with no enclosing link, and
    # hidden or display:none maps pass.
    assert server_side_image_map_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<img usemap="#nav" src="nav.png" alt="Site navigation">'
        '<map name="nav">'
        '<area shape="rect" coords="0,0,50,50" '
        'href="/home" alt="Home"></map>'
        '<img ismap src="loose.png" alt="Loose">'
        '<a href="/h.map"><img ismap hidden src="h.png"></a>'
        '<a href="/g.map">'
        '<img ismap style="display:none" src="g.png"></a>'
        '</main>') == []


def html_xml_lang_mismatch_findings(browser, tmp_path, attrs):
    html = f"""<!DOCTYPE html><html {attrs}><head><meta charset="utf-8">
<title>Language page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}
</style>
</head><body><main><h1>Site</h1><p>Hello.</p></main>
</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "html-xml-lang-mismatch"]


def test_html_xml_lang_mismatch_flagged(browser, tmp_path):
    # lang says English, xml:lang says French: tools
    # disagree about the page language.
    found = html_xml_lang_mismatch_findings(
        browser, tmp_path, 'lang="en" xml:lang="fr"')
    assert len(found) == 1
    assert found[0]["severity"] == "minor"
    assert 'lang="en"' in found[0]["detail"]
    assert 'xml:lang="fr"' in found[0]["detail"]


def test_matching_base_language_not_flagged(browser, tmp_path):
    # Same base language with a different region, only
    # one of the two attributes, and a malformed value
    # (left to the html-lang check) all pass here.
    for attrs in ('lang="en-US" xml:lang="en-GB"',
                  'lang="EN" xml:lang="en"',
                  'lang="en"',
                  'xml:lang="fr"',
                  'lang="english" xml:lang="fr"'):
        assert html_xml_lang_mismatch_findings(
            browser, tmp_path, attrs) == [], attrs


def audio_caption_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Audio page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}
</style>
</head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "audio-caption"]


def test_audio_without_captions_or_transcript_flagged(
        browser, tmp_path):
    # A plain audio file and one with only a
    # subtitles track both leave deaf listeners
    # with nothing.
    found = audio_caption_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<audio controls src="interview.mp3"></audio>'
        '<audio controls><source src="talk.mp3">'
        '<track kind="subtitles" src="talk.vtt">'
        '</audio></main>')
    assert len(found) == 2
    assert all(f["severity"] == "major" for f in found)
    assert "transcript" in found[0]["detail"]


def test_audio_with_captions_or_transcript_not_flagged(
        browser, tmp_path):
    # A captions track, a transcript link, a
    # described-by transcript, and hidden, muted or
    # source-less audio all pass.
    for body in (
            '<main><h1>Site</h1>'
            '<audio controls src="a.mp3">'
            '<track kind="captions" src="a.vtt">'
            '</audio></main>',
            '<main><h1>Site</h1>'
            '<audio controls src="a.mp3"></audio>'
            '<a href="a-transcript.html">Transcript</a>'
            '</main>',
            '<main><h1>Site</h1>'
            '<audio controls src="a.mp3" '
            'aria-describedby="words"></audio>'
            '<p id="words">Presenter: welcome.</p>'
            '</main>',
            '<main><h1>Site</h1>'
            '<audio controls hidden src="a.mp3"></audio>'
            '<audio controls muted src="b.mp3"></audio>'
            '<audio controls></audio></main>'):
        assert audio_caption_findings(
            browser, tmp_path, body) == [], body


def table_duplicate_name_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Table page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}
</style>
</head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "table-duplicate-name"]


def test_table_summary_repeating_caption_flagged(
        browser, tmp_path):
    # Identical text, and text differing only in
    # letter case and whitespace, both repeat.
    found = table_duplicate_name_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<table summary="Monthly sales">'
        '<caption>Monthly sales</caption>'
        '<tr><th>Month</th></tr>'
        '<tr><td>January</td></tr></table>'
        '<table summary="  shipping   COSTS ">'
        '<caption>Shipping costs</caption>'
        '<tr><th>State</th></tr>'
        '<tr><td>Goa</td></tr></table></main>')
    assert len(found) == 2
    assert all(f["severity"] == "minor" for f in found)
    assert "monthly sales" in found[0]["detail"]


def test_table_without_duplicate_name_not_flagged(
        browser, tmp_path):
    # Different summary and caption, either one on
    # its own, an empty summary, and a hidden table
    # all pass.
    for body in (
            '<main><h1>Site</h1>'
            '<table summary="Rows are months">'
            '<caption>Monthly sales</caption>'
            '<tr><td>January</td></tr></table></main>',
            '<main><h1>Site</h1>'
            '<table><caption>Monthly sales</caption>'
            '<tr><td>January</td></tr></table>'
            '<table summary="Monthly sales">'
            '<tr><td>January</td></tr></table>'
            '<table summary="">'
            '<caption>Monthly sales</caption>'
            '<tr><td>January</td></tr></table></main>',
            '<main><h1>Site</h1>'
            '<table hidden summary="Monthly sales">'
            '<caption>Monthly sales</caption>'
            '<tr><td>January</td></tr></table></main>'):
        assert table_duplicate_name_findings(
            browser, tmp_path, body) == [], body


def table_fake_caption_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Table page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}
</style>
</head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "table-fake-caption"]


def test_table_fake_caption_flagged(browser, tmp_path):
    # A td and a th each spanning every column in
    # the first row, with no caption, both fake it.
    found = table_fake_caption_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<table><tr><td colspan="2">Monthly sales</td></tr>'
        '<tr><th>Month</th><th>Total</th></tr>'
        '<tr><td>January</td><td>10</td></tr></table>'
        '<table><tr><th colspan="3">Shipping costs</th></tr>'
        '<tr><td>Goa</td><td>5</td><td>2</td></tr></table>'
        '</main>')
    assert len(found) == 2
    assert all(f["severity"] == "major" for f in found)
    assert "Monthly sales" in found[0]["detail"]


def test_table_without_fake_caption_not_flagged(
        browser, tmp_path):
    # A real caption, a partial span, a one-column
    # table, a layout table and a hidden table pass.
    for body in (
            '<main><h1>Site</h1>'
            '<table><caption>Monthly sales</caption>'
            '<tr><td colspan="2">January</td></tr>'
            '<tr><td>Month</td><td>Total</td></tr>'
            '</table></main>',
            '<main><h1>Site</h1>'
            '<table><tr><td colspan="2">Group</td></tr>'
            '<tr><td>a</td><td>b</td><td>c</td></tr>'
            '</table>'
            '<table><tr><td>Only column</td></tr>'
            '<tr><td>January</td></tr></table></main>',
            '<main><h1>Site</h1>'
            '<table role="presentation">'
            '<tr><td colspan="2">Layout</td></tr>'
            '<tr><td>a</td><td>b</td></tr></table>'
            '<table hidden>'
            '<tr><td colspan="2">Hidden</td></tr>'
            '<tr><td>a</td><td>b</td></tr></table>'
            '</main>'):
        assert table_fake_caption_findings(
            browser, tmp_path, body) == [], body


def skip_link_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Skip page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}
</style>
</head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "skip-link"]


def test_skip_link_with_missing_target_flagged(
        browser, tmp_path):
    # Off screen to the left and off screen above,
    # both pointing at ids that are not on the page.
    found = skip_link_findings(
        browser, tmp_path,
        '<a href="#main" style="position:absolute;'
        'left:-9999px">Skip to content</a>'
        '<a href="#content" style="position:absolute;'
        'top:-100px;left:0">Skip to main</a>'
        '<nav><a href="about.html">About</a></nav>'
        '<main><h1>Site</h1></main>')
    assert len(found) == 2
    assert all(f["severity"] == "minor" for f in found)
    assert "#main" in found[0]["detail"]


def test_skip_link_with_target_not_flagged(
        browser, tmp_path):
    # A target id, a named anchor, a visible broken
    # fragment link, a broken one after an other-page
    # link, and a display:none link all pass.
    for body in (
            '<a href="#main" style="position:absolute;'
            'left:-9999px">Skip to content</a>'
            '<main id="main" tabindex="-1">'
            '<h1>Site</h1></main>',
            '<a href="#main" style="position:absolute;'
            'left:-9999px">Skip to content</a>'
            '<main><a name="main"></a>'
            '<h1>Site</h1></main>',
            '<a href="#missing">Jump to section</a>'
            '<main><h1>Site</h1></main>',
            '<a href="about.html">About</a>'
            '<a href="#missing" style="position:absolute;'
            'left:-9999px">Skip to content</a>'
            '<main><h1>Site</h1></main>',
            '<a href="#missing" style="display:none">'
            'Skip to content</a>'
            '<main><h1>Site</h1></main>'):
        assert skip_link_findings(
            browser, tmp_path, body) == [], body


def color_contrast_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Contrast page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}
</style></head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "color-contrast"]


def test_low_contrast_text_is_flagged(browser, tmp_path):
    # #999 on white is 2.85:1, and translucent black
    # text composites to a grey that also fails.
    found = color_contrast_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<p style="color:#999999">Faint offer text</p>'
        '<p style="color:rgba(0,0,0,0.4)">Washed out</p>'
        '<div style="background:#000000">'
        '<p style="color:#555555">Dark on dark</p></div>'
        '</main>')
    assert len(found) == 3
    assert all(f["severity"] == "major" for f in found)
    assert "2.85:1" in found[0]["detail"]
    assert "4.5:1" in found[0]["detail"]
    assert "Faint offer text" in found[0]["detail"]


def test_large_text_uses_lower_threshold(browser, tmp_path):
    # #949494 on white is about 3.03:1: enough for
    # large text, not for normal text.
    found = color_contrast_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<p style="color:#949494;font-size:24px">Big</p>'
        '<p style="color:#949494;font-size:19px;'
        'font-weight:700">Bold and big</p>'
        '<p style="color:#949494">Small</p></main>')
    assert len(found) == 1
    assert "Small" in found[0]["detail"]


def test_good_and_unjudged_contrast_not_flagged(
        browser, tmp_path):
    # Strong contrast, a translucent dark layer over
    # white behind white text, text over a gradient,
    # disabled, hidden and aria-hidden text all pass
    # or are not judged.
    assert color_contrast_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<p style="color:#767676">Just enough</p>'
        '<div style="background:rgba(0,0,0,0.85)">'
        '<p style="color:#ffffff">White on dark</p></div>'
        '<p style="color:#999999;'
        'background:linear-gradient(#fff,#eee)">'
        'Over a gradient</p>'
        '<button disabled style="color:#999999">'
        'Disabled</button>'
        '<p style="color:#999999;display:none">Hidden</p>'
        '<div aria-hidden="true">'
        '<p style="color:#999999">Decorative</p></div>'
        '</main>') == []


def layout_table_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Layout table page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}
</style></head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "layout-table"]


def test_layout_table_with_data_markup_flagged(
        browser, tmp_path):
    # Header cells, a caption, and a summary on
    # presentation/none tables are each flagged, and
    # one table using all three gets one finding
    # naming all three.
    found = layout_table_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<table role="presentation">'
        '<tr><th>Menu</th><td>Content</td></tr></table>'
        '<table role="none"><caption>News</caption>'
        '<tr><td>Story</td></tr></table>'
        '<table role="presentation" summary="Layout">'
        '<tr><td>Side</td></tr></table>'
        '<table role="presentation" summary="Prices">'
        '<caption>Costs</caption>'
        '<tr><th>Item</th><td>10</td></tr></table>'
        '</main>')
    assert len(found) == 4
    assert all(f["severity"] == "major" for f in found)
    assert "1 <th> header cell" in found[0]["detail"]
    assert '"News"' in found[1]["detail"]
    assert "summary attribute" in found[2]["detail"]
    assert "caption" in found[3]["detail"]
    assert "summary" in found[3]["detail"]


def test_plain_and_data_tables_not_flagged(
        browser, tmp_path):
    # A data table with headers and caption, a
    # presentation table with only td cells and an
    # empty summary, a nested data table inside a
    # layout cell, and hidden layout tables pass.
    assert layout_table_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<table><caption>Prices</caption>'
        '<tr><th>Item</th><td>10</td></tr></table>'
        '<table role="presentation" summary="">'
        '<tr><td>Menu</td><td>Content</td></tr></table>'
        '<table role="presentation"><tr><td>'
        '<table><caption>Inner</caption>'
        '<tr><th>A</th><td>1</td></tr></table>'
        '</td></tr></table>'
        '<table role="presentation" hidden>'
        '<tr><th>Hidden</th></tr></table>'
        '<div aria-hidden="true">'
        '<table role="none"><caption>Decor</caption>'
        '<tr><td>x</td></tr></table></div>'
        '</main>') == []

def frame_focusable_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Frame page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}
iframe{{width:300px;height:120px}}</style>
</head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "frame-focusable-content"]


def test_frame_with_focusable_content_and_negative_tabindex_flagged(
        browser, tmp_path):
    # A booking button and a form field inside srcdoc
    # frames taken out of the Tab order.
    found = frame_focusable_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<iframe title="Booking" tabindex="-1" '
        'srcdoc="<button>Book now</button>"></iframe>'
        '<iframe title="Payment" tabindex="-2" '
        'srcdoc="<input aria-label=Card>"></iframe>'
        '</main>')
    assert len(found) == 2
    assert all(f["severity"] == "major" for f in found)
    assert "Booking" in found[0]["detail"]
    assert 'tabindex="-1"' in found[0]["detail"]


def test_reachable_and_static_frames_not_flagged(
        browser, tmp_path):
    # Tabindex 0, no tabindex, static content, only
    # disabled or tabindex="-1" controls inside, and a
    # hidden frame all pass.
    assert frame_focusable_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<iframe title="A" tabindex="0" '
        'srcdoc="<button>Book</button>"></iframe>'
        '<iframe title="B" '
        'srcdoc="<a href=/pay>Pay</a>"></iframe>'
        '<iframe title="C" tabindex="-1" '
        'srcdoc="<p>Opening hours</p>"></iframe>'
        '<iframe title="D" tabindex="-1" '
        'srcdoc="<button disabled>Off</button>'
        '<span tabindex=-1>Script only</span>"></iframe>'
        '<iframe title="E" tabindex="-1" hidden '
        'srcdoc="<button>Hidden</button>"></iframe>'
        '</main>') == []

def aria_conditional_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Conditional page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}
</style></head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "aria-conditional-attr"]


def test_conditional_attr_misuse_flagged(browser, tmp_path):
    # aria-checked contradicting a native checkbox and
    # radio, and tree attributes on plain table and
    # grid rows, are each flagged.
    found = aria_conditional_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<label><input type="checkbox" '
        'aria-checked="true"> Terms</label>'
        '<label><input type="radio" name="p" checked '
        'aria-checked="false"> Card</label>'
        '<table><tr aria-expanded="false">'
        '<td>Order</td></tr>'
        '<tr aria-level="2" aria-posinset="1" '
        'aria-setsize="3"><td>Item</td></tr></table>'
        '<div role="grid"><div role="row" '
        'aria-expanded="true">'
        '<span role="gridcell">Cell</span></div></div>'
        '</main>')
    assert len(found) == 5
    assert all(f["severity"] == "major" for f in found)
    assert 'aria-checked="true"' in found[0]["detail"]
    assert "not checked" in found[0]["detail"]
    assert "aria-level" in found[3]["detail"]
    assert "aria-setsize" in found[3]["detail"]


def test_conditional_attr_correct_use_not_flagged(
        browser, tmp_path):
    # Matching aria-checked, a treegrid row with tree
    # attributes, a plain row, and hidden misuse pass.
    assert aria_conditional_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<label><input type="checkbox" checked '
        'aria-checked="true"> Terms</label>'
        '<label><input type="radio" name="p" '
        'aria-checked="false"> Card</label>'
        '<table role="treegrid">'
        '<tr aria-expanded="true" aria-level="1" '
        'aria-posinset="1" aria-setsize="2">'
        '<td>Order</td></tr></table>'
        '<table><tr><td>Plain</td></tr></table>'
        '<div hidden><label>'
        '<input type="checkbox" aria-checked="true">'
        ' Hidden</label></div>'
        '</main>') == []

def aria_deprecated_attr_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Deprecated attr page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}
</style></head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "aria-deprecated-attr"]


def test_deprecated_drag_attrs_flagged(browser, tmp_path):
    # aria-grabbed true and false, aria-dropeffect on a
    # drop target, and both together are each flagged.
    found = aria_deprecated_attr_findings(
        browser, tmp_path,
        '<main><h1>Board</h1><ul>'
        '<li aria-grabbed="true">Card one</li>'
        '<li aria-grabbed="false">Card two</li></ul>'
        '<div aria-dropeffect="move">Drop here</div>'
        '<div aria-grabbed="false" '
        'aria-dropeffect="none">Both</div>'
        '</main>')
    assert len(found) == 4
    assert all(f["severity"] == "minor" for f in found)
    assert 'aria-grabbed="true"' in found[0]["detail"]
    assert "Card one" in found[0]["detail"]
    assert 'aria-dropeffect="move"' in found[2]["detail"]
    assert "aria-grabbed" in found[3]["detail"]
    assert "aria-dropeffect" in found[3]["detail"]


def test_no_deprecated_drag_attrs_not_flagged(
        browser, tmp_path):
    # A pressed handle button, a plain list, and hidden
    # or aria-hidden deprecated attributes pass.
    assert aria_deprecated_attr_findings(
        browser, tmp_path,
        '<main><h1>Board</h1><ul>'
        '<li><button aria-pressed="true">'
        'Picked up: Card one</button></li>'
        '<li>Card two</li></ul>'
        '<div hidden aria-grabbed="true">Hidden</div>'
        '<div aria-hidden="true">'
        '<span aria-dropeffect="copy">Decor</span></div>'
        '<div style="display:none" '
        'aria-grabbed="false">Gone</div>'
        '</main>') == []


def aria_text_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Aria text page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}
</style></head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "aria-text"]


def test_focusable_inside_role_text_flagged(browser, tmp_path):
    # A link, a button with a field, and a tabindex stop
    # inside role="text" are each flagged, once per
    # role="text" element.
    found = aria_text_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<p role="text">Read <a href="/more">more</a> now</p>'
        '<div role="text">Join <button>Subscribe</button>'
        '<label>Email <input type="email"></label></div>'
        '<span role="text">Tap '
        '<span tabindex="0">here</span></span>'
        '</main>')
    assert len(found) == 3
    assert all(f["severity"] == "major" for f in found)
    assert '<a> "more"' in found[0]["detail"]
    assert '<button> "Subscribe"' in found[1]["detail"]
    assert "<input>" in found[1]["detail"]
    assert "tabindex" not in found[2]["detail"]


def test_static_role_text_not_flagged(browser, tmp_path):
    # Static text, a disabled button, a tabindex="-1"
    # span, and hidden or aria-hidden role="text" pass.
    assert aria_text_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<p role="text">Price: <span>$10</span></p>'
        '<p role="text">Soon '
        '<button disabled>Subscribe</button></p>'
        '<p role="text">Note '
        '<span tabindex="-1">here</span></p>'
        '<div hidden><p role="text">'
        '<a href="/x">Hidden</a></p></div>'
        '<div aria-hidden="true"><p role="text">'
        '<a href="/y">Decor</a></p></div>'
        '<p>Plain <a href="/z">link</a></p>'
        '</main>') == []


def aria_braille_equivalent_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Braille page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}
button,input,img{{min-width:44px;min-height:44px}}
</style></head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "aria-braille-equivalent"]


def test_braille_without_equivalent_flagged(browser, tmp_path):
    # A braille label on an unnamed button, a braille
    # role description with no role description, both
    # together, and braille text inside a plain div
    # (whose text does not name it) are each flagged.
    found = aria_braille_equivalent_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<button aria-braillelabel="dl report"></button>'
        '<div role="note" '
        'aria-brailleroledescription="note">Heads up</div>'
        '<button aria-braillelabel="save" '
        'aria-brailleroledescription="btn"></button>'
        '<div aria-braillelabel="hello">Hello</div>'
        '</main>')
    assert len(found) == 4
    assert all(f["severity"] == "major" for f in found)
    assert 'aria-braillelabel="dl report"' in found[0]["detail"]
    assert "no accessible name" in found[0]["detail"]
    assert "aria-roledescription" in found[1]["detail"]
    assert "aria-braillelabel" in found[2]["detail"]
    assert "aria-brailleroledescription" in found[2]["detail"]


def test_braille_with_equivalent_not_flagged(browser, tmp_path):
    # A standard name from aria-label, content, a label,
    # alt or value, a paired role description, empty
    # braille values, and hidden braille attributes pass.
    assert aria_braille_equivalent_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<button aria-label="Download the annual report" '
        'aria-braillelabel="dl report"></button>'
        '<button aria-braillelabel="save">Save changes</button>'
        '<span id="cap">Office map</span>'
        '<img src="map.png" alt="Map of the office" '
        'aria-braillelabel="map">'
        '<label for="q">Search the site</label>'
        '<input id="q" type="search" aria-braillelabel="search">'
        '<div role="note" aria-roledescription="note" '
        'aria-brailleroledescription="note">Heads up</div>'
        '<button aria-braillelabel="">Plain</button>'
        '<div hidden aria-braillelabel="gone"></div>'
        '<div aria-hidden="true">'
        '<span aria-braillelabel="decor"></span></div>'
        '</main>') == []


def avoid_inline_spacing_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Spacing page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}
</style></head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "avoid-inline-spacing"]


def test_locked_inline_spacing_flagged(browser, tmp_path):
    # Inline !important spacing below the WCAG 1.4.12
    # amounts: tight letter spacing, normal word spacing,
    # and a cramped line height on wrapping text.
    found = avoid_inline_spacing_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<p style="letter-spacing: 0.02em !important">'
        'Tight letters here</p>'
        '<p style="word-spacing: normal !important">'
        'Normal words here</p>'
        '<p style="width: 120px; '
        'line-height: 1.1 !important">'
        'This paragraph wraps onto several lines so the '
        'locked line height really matters</p>'
        '</main>')
    assert len(found) == 3
    assert all(f["severity"] == "major" for f in found)
    assert "letter-spacing" in found[0]["detail"]
    assert "word-spacing" in found[1]["detail"]
    assert "line-height" in found[2]["detail"]


def test_overridable_spacing_not_flagged(browser, tmp_path):
    # Spacing at or above the WCAG amounts, plain inline
    # styles a reader stylesheet can beat, a single-line
    # line height, and hidden locked spacing all pass.
    assert avoid_inline_spacing_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<p style="letter-spacing: 0.12em !important">'
        'Wide enough letters</p>'
        '<p style="word-spacing: 0.2em !important">'
        'Wide enough words</p>'
        '<p style="width: 120px; '
        'line-height: 1.5 !important">'
        'This paragraph wraps onto several lines at a '
        'generous locked height</p>'
        '<p style="letter-spacing: 0.01em">'
        'Plain inline style</p>'
        '<p style="line-height: 1.1 !important">One line</p>'
        '<p hidden style="letter-spacing: 0 !important">'
        'Hidden text</p>'
        '</main>') == []


def focus_order_semantics_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Focus page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}
button,a{{display:inline-block;min-width:44px;min-height:44px}}</style>
</head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "focus-order-semantics"]


def test_tab_stop_without_role_flagged(browser, tmp_path):
    # A clickable card, a paragraph and a heading in the
    # Tab order with no interactive role, plus a generic
    # role that says nothing, are each flagged.
    found = focus_order_semantics_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<div tabindex="0">Open the report</div>'
        '<p tabindex="0">Read me first</p>'
        '<h2 tabindex="0">Section title</h2>'
        '<span tabindex="0" role="generic">Mystery stop</span>'
        '</main>')
    assert len(found) == 4
    assert all(f["severity"] == "minor" for f in found)
    assert "no role" in found[0]["detail"]
    assert "Open the report" in found[0]["detail"]
    assert 'role="generic"' in found[3]["detail"]


def test_named_tab_stops_not_flagged(browser, tmp_path):
    # Widget and region roles, native controls,
    # contenteditable, script-only focus, and hidden or
    # aria-hidden stops pass. Presentation and invalid
    # roles belong to their own checks, not this one.
    assert focus_order_semantics_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<div tabindex="0" role="button">Open</div>'
        '<div tabindex="0" role="region" '
        'aria-label="Long code sample">code</div>'
        '<button tabindex="0">Save</button>'
        '<a href="#x" tabindex="0">Link</a>'
        '<div contenteditable tabindex="0">Edit me</div>'
        '<div tabindex="-1">Script focus only</div>'
        '<div tabindex="0" hidden>Gone</div>'
        '<div aria-hidden="true">'
        '<div tabindex="0">Not announced</div></div>'
        '<div tabindex="0" role="presentation">Decor</div>'
        '<div tabindex="0" role="buton">Typo role</div>'
        '</main>') == []


def aria_treeitem_name_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Tree page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}
button,a{{display:inline-block;min-width:44px;min-height:44px}}</style>
</head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "aria-treeitem-name"]


def test_unnamed_treeitems_flagged(browser, tmp_path):
    # An empty treeitem, an icon-only one, one with an
    # empty aria-label, one labelled by a missing id, and
    # a parent holding only a named child are each
    # flagged; the named child itself is not.
    found = aria_treeitem_name_findings(
        browser, tmp_path,
        '<main><h1>Site</h1><div role="tree">'
        '<div role="treeitem"></div>'
        '<div role="treeitem"><img src="f.png" alt=""></div>'
        '<div role="treeitem" aria-label="  "></div>'
        '<div role="treeitem" aria-labelledby="missing"></div>'
        '<div role="treeitem"><div role="group">'
        '<div role="treeitem">Child file</div>'
        '</div></div>'
        '</div></main>')
    assert len(found) == 5
    assert all(f["severity"] == "major" for f in found)
    assert "no accessible name" in found[0]["detail"]


def test_named_treeitems_not_flagged(browser, tmp_path):
    # Text content, aria-label, aria-labelledby, a title,
    # an image alt, and hidden or aria-hidden treeitems
    # all pass.
    assert aria_treeitem_name_findings(
        browser, tmp_path,
        '<main><h1>Site</h1><span id="lbl">Reports</span>'
        '<div role="tree">'
        '<div role="treeitem">Documents</div>'
        '<div role="treeitem" aria-label="Pictures"></div>'
        '<div role="treeitem" aria-labelledby="lbl"></div>'
        '<div role="treeitem" title="Downloads"></div>'
        '<div role="treeitem">'
        '<img src="f.png" alt="Music"></div>'
        '<div role="treeitem" hidden></div>'
        '<div aria-hidden="true">'
        '<div role="treeitem"></div></div>'
        '<div role="treeitem" style="display:none"></div>'
        '</div></main>') == []


def aria_tab_name_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Tabs page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}
button,a{{display:inline-block;min-width:44px;min-height:44px}}</style>
</head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "aria-tab-name"]


def test_unnamed_tabs_flagged(browser, tmp_path):
    # An empty tab, an icon-only one, one with an empty
    # aria-label, and one labelled by a missing id are
    # each flagged.
    found = aria_tab_name_findings(
        browser, tmp_path,
        '<main><h1>Site</h1><div role="tablist">'
        '<div role="tab"></div>'
        '<div role="tab"><img src="f.png" alt=""></div>'
        '<div role="tab" aria-label="  "></div>'
        '<div role="tab" aria-labelledby="missing"></div>'
        '</div></main>')
    assert len(found) == 4
    assert all(f["severity"] == "major" for f in found)
    assert "no accessible name" in found[0]["detail"]


def test_named_tabs_not_flagged(browser, tmp_path):
    # Text content, aria-label, aria-labelledby, a title,
    # an image alt, a native button tab (left to
    # control-name), and hidden or aria-hidden tabs pass.
    assert aria_tab_name_findings(
        browser, tmp_path,
        '<main><h1>Site</h1><span id="lbl">Reports</span>'
        '<div role="tablist">'
        '<div role="tab">Documents</div>'
        '<div role="tab" aria-label="Pictures"></div>'
        '<div role="tab" aria-labelledby="lbl"></div>'
        '<div role="tab" title="Downloads"></div>'
        '<div role="tab"><img src="f.png" alt="Music"></div>'
        '<button role="tab"></button>'
        '<div role="tab" hidden></div>'
        '<div aria-hidden="true"><div role="tab"></div></div>'
        '<div role="tab" style="display:none"></div>'
        '</div></main>') == []


def td_has_header_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Table page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px}}
button,a{{display:inline-block;min-width:44px;min-height:44px}}</style>
</head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "td-has-header"]


def _grid(rows):
    return "<table>" + "".join(
        "<tr>" + "".join(cells) + "</tr>"
        for cells in rows) + "</table>"


def test_headerless_large_table_flagged(browser, tmp_path):
    # A 4 by 4 table of plain data cells: every non-empty
    # cell is flagged. A scope="col" header row above only
    # heads its own column, so the other columns in a
    # second table are still flagged.
    plain = _grid([[f"<td>r{r}c{c}</td>" for c in range(4)]
                   for r in range(4)])
    found = td_has_header_findings(
        browser, tmp_path, f"<main><h1>Site</h1>{plain}</main>")
    assert len(found) == 16
    assert all(f["severity"] == "major" for f in found)
    assert "no <th> header" in found[0]["detail"]
    one_col = _grid(
        [["<th scope=\"col\">Name</th>"] +
         [f"<td>head{c}</td>" for c in range(3)]] +
        [[f"<td>r{r}c{c}</td>" for c in range(4)]
         for r in range(3)])
    found = td_has_header_findings(
        browser, tmp_path,
        f"<main><h1>Site</h1>{one_col}</main>")
    # The 3 header-row data cells plus the 9 data cells
    # outside the headed first column.
    assert len(found) == 12


def test_headed_and_small_tables_not_flagged(browser, tmp_path):
    # A column header row, a row header column, a headers
    # attribute, a 3 by 3 table, empty cells, and hidden,
    # aria-hidden and layout tables all pass.
    col_headed = _grid(
        [[f"<th scope=\"col\">H{c}</th>" for c in range(4)]] +
        [[f"<td>r{r}c{c}</td>" for c in range(4)]
         for r in range(3)])
    row_headed = _grid(
        [[f"<th scope=\"row\">R{r}</th>"] +
         [f"<td>r{r}c{c}</td>" for c in range(3)]
         for r in range(4)])
    small = _grid([[f"<td>r{r}c{c}</td>" for c in range(3)]
                   for r in range(3)])
    empties = _grid([["<td></td>"] * 4 for _ in range(4)])
    hidden = ("<div hidden>" + _grid(
        [[f"<td>r{r}c{c}</td>" for c in range(4)]
         for r in range(4)]) + "</div>")
    layout = _grid(
        [[f"<td>r{r}c{c}</td>" for c in range(4)]
         for r in range(4)]).replace(
             "<table>", "<table role=\"presentation\">", 1)
    assert td_has_header_findings(
        browser, tmp_path,
        "<main><h1>Site</h1>" + col_headed + row_headed +
        small + empties + hidden + layout + "</main>") == []


def link_in_text_block_findings(browser, tmp_path, body):
    html = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<title>Link page</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{margin:0;font-family:system-ui;font-size:16px;color:#111}}
button,a{{display:inline-block;min-width:44px;min-height:44px}}
.plain{{color:#144a8a;text-decoration:none}}</style>
</head><body>{body}</body></html>"""
    page_path = tmp_path / "page.html"
    page_path.write_text(html, encoding="utf-8")
    result = tester.run_persona(browser, page_path.as_uri(),
                                persona("jonas"), tmp_path)
    return [f for f in result["findings"]
            if f["type"] == "link-in-text-block"]


def test_colour_only_links_in_text_flagged(browser, tmp_path):
    # A colour-only link in a paragraph and one in a list
    # item are each flagged; the colour contrasts with
    # the white background but not enough with the
    # surrounding near-black text.
    found = link_in_text_block_findings(
        browser, tmp_path,
        '<main><h1>Site</h1>'
        '<p>Read the <a class="plain" href="/guide">guide</a> '
        'before you start the setup today.</p>'
        '<ul><li>See the <a class="plain" href="/faq">'
        'answers</a> for the common questions.</li></ul>'
        '</main>')
    assert len(found) == 2
    assert all(f["severity"] == "major" for f in found)
    assert "only by colour" in found[0]["detail"]


def test_distinguishable_and_standalone_links_not_flagged(
        browser, tmp_path):
    # Underlined, bold, bordered and strongly contrasting
    # links in text pass, as do a standalone navigation
    # link, a list item that is only a link, and hidden
    # or aria-hidden colour-only links.
    assert link_in_text_block_findings(
        browser, tmp_path,
        '<main><h1>Site</h1><nav><ul>'
        '<li><a class="plain" href="/">Home</a></li>'
        '</ul></nav>'
        '<p>Read the <a href="/guide" '
        'style="color:#144a8a">underlined guide</a> first.</p>'
        '<p>Read the <a class="plain" href="/guide" '
        'style="font-weight:700">bold guide</a> first.</p>'
        '<p>Read the <a class="plain" href="/guide" '
        'style="border-bottom:2px solid #144a8a">'
        'bordered guide</a> first.</p>'
        '<p style="color:#999999">Read the '
        '<a href="/guide" style="color:#0000cc;'
        'text-decoration:none">bright guide</a> first.</p>'
        '<p hidden>Read the <a class="plain" href="/guide">'
        'hidden guide</a> first.</p>'
        '<p aria-hidden="true">Read the '
        '<a class="plain" href="/guide">muted guide</a> '
        'first.</p>'
        '</main>') == []
