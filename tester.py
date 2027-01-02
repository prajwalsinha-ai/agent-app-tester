#!/usr/bin/env python3
"""agent-app-tester: test a web app like different people on different phones.

Each persona in personas.json is one kind of user: a viewport, a language,
a text size, a device scale factor. The tool loads your URL in a real
headless Chromium once per persona, takes a screenshot, and runs
deterministic in-page layout checks: horizontal overflow, elements sticking
out of the viewport, clipped text, tap targets smaller than 44px, a
fixed/sticky header covering page content, form fields under 16px
(which make iOS Safari zoom the page in on focus), viewport tags
that block pinch zoom, images with no alt text, form fields
with no label, buttons or links with no accessible name, a missing
or malformed lang on the html element, a missing or empty page
title, frames with no title, positive tabindex, timed meta
refresh, focusable elements inside aria-hidden, duplicate ids
that a label or ARIA attribute points at, autocomplete values
that are not valid autofill tokens, interactive controls
nested inside other interactive controls, empty headings,
headings that skip a level, pages with no level-one heading,
missing or duplicate main/banner/contentinfo landmarks, main,
banner, contentinfo or complementary landmarks nested inside
another landmark,
repeated navigation/complementary/region/search/form
landmarks with no distinct accessible name, list items
outside a list, table scope attributes used incorrectly, and
scrollable regions with no keyboard focus stop, embedded
objects with no accessible name, image-map areas with
no alternative text, duplicate accesskey shortcuts,
unknown ARIA attribute names, ARIA attributes with
values their type does not accept, role values that
are not valid WAI-ARIA roles, widget roles missing
the state or property WAI-ARIA requires for them, item
roles outside the container they require, container
roles holding none of the child roles they require, and
ARIA state attributes on roles that do not support them,
naming attributes on roles that prohibit being named, and
controls whose accessible name does not contain their
visible text, disclosure summaries with no
accessible name, tables whose title is faked
with a first-row cell spanning every column
instead of a caption element, off-screen
skip links whose fragment target does not exist,
text whose colour does not contrast enough
with its solid background, layout tables
that still use header cells, a caption, or a
summary, deprecated aria-grabbed and
aria-dropeffect drag-and-drop attributes, and
focusable elements inside role="text", which
flattens them to plain text, and braille label or
role-description attributes with no standard name
or role description for them to shorten, and inline
text-spacing styles locked with !important below the
amounts WCAG 1.4.12 lets readers set for themselves,
non-native elements put in the Tab order with no role
that says what they do, and links inside a block of
text that only colour sets apart from the words around
them.

No model calls, no cloud phones, nothing leaves your machine. The checks
are plain JavaScript measurements, so results are reproducible.

Usage:
    python tester.py test <url> [--personas anna,malik] [--out runs/<id>]
                         [--only-blockers] [--timeout SECONDS]
    python tester.py report <run-dir>
    python tester.py compare <run1> <run2>
    python tester.py export <run-dir> [--format csv] [--out findings.csv]
    python tester.py personas [--file personas.json]

Exit codes for `test`: 0 = run finished, no blocker found.
1 = at least one blocker found. 2 = error (bad URL, unknown persona,
browser failed to start, page did not load within the timeout).

Exit codes for `compare`: 0 = comparison printed. 2 = a run directory
is missing or has no findings.json.
"""

import argparse
import csv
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
  // Sticky/fixed header: a top bar pinned to the viewport that sits on
  // top of readable or interactive content (the classic fixed header
  // with no body padding to compensate), or one so tall it covers a
  // large share of the screen while scrolling, hides the page under it.
  // A sticky header in normal flow, or a fixed header the page pads
  // for, overlaps nothing and is not flagged. Full-screen overlays
  // (modals) are not headers and are skipped.
  const vh = window.innerHeight;
  const headers = [];
  document.querySelectorAll('body *').forEach(el => {
    const pos = getComputedStyle(el).position;
    if (pos !== 'fixed' && pos !== 'sticky') return;
    const r = el.getBoundingClientRect();
    if (r.width < vw * 0.5 || r.height === 0 || r.top > 2 ||
        r.bottom <= 0 || r.height >= vh * 0.5) return;
    if (headers.some(h => h.contains(el))) return;
    headers.push(el);
  });
  headers.forEach(header => {
    const hr = header.getBoundingClientRect();
    let covered = null;
    document.querySelectorAll('body *').forEach(el => {
      if (covered || el === header || header.contains(el) ||
          el.contains(header)) return;
      const r = el.getBoundingClientRect();
      if (r.width === 0 || r.height === 0) return;
      const overlapY = Math.min(r.bottom, hr.bottom) -
        Math.max(r.top, hr.top);
      const overlapX = Math.min(r.right, hr.right) -
        Math.max(r.left, hr.left);
      if (overlapY < 8 || overlapX <= 0) return;
      const directText = Array.from(el.childNodes).some(
        n => n.nodeType === 3 && n.textContent.trim());
      if (!directText &&
          !el.matches('a, button, input, select, img, [role="button"]')) {
        return;
      }
      covered = {el: el, overlapY: overlapY};
    });
    const tall = hr.height >= vh * 0.3;
    if (!covered && !tall) return;
    const tag = header.tagName.toLowerCase();
    const pos = getComputedStyle(header).position;
    let detail = '<' + tag + '> ' + pos + ' header is ' +
      Math.round(hr.height) + 'px tall (' +
      Math.round(hr.height / vh * 100) + '% of the viewport height)';
    if (covered) {
      const text = (covered.el.textContent || '').trim()
        .replace(/\\s+/g, ' ').slice(0, 60);
      detail += ' and covers ' + Math.round(covered.overlapY) +
        'px of <' + covered.el.tagName.toLowerCase() + '>' +
        (text ? ': "' + text + '"' : '');
    } else {
      detail += ' and covers page content while scrolling';
    }
    findings.push({type: 'sticky-header', severity: 'blocker',
      detail: detail, element: tag, px: Math.round(hr.height)});
  });
  // Input zoom: iOS Safari zooms the whole page in when a focused form
  // field's computed font-size is under 16px, shifting the layout and
  // often pushing the submit button off screen. The size that counts is
  // the computed one, so rem/em fields are judged after scaling. Only
  // fields that open a keyboard or picker count: non-text input types
  // (checkbox, radio, file, submit, ...), disabled, read-only and
  // hidden fields are skipped. Fix is a 16px field, not maximum-scale=1
  // in the viewport tag, which blocks pinch zoom for everyone.
  const textTypes = new Set(['text', 'email', 'password', 'search',
    'tel', 'url', 'number', 'date', 'time', 'datetime-local', 'month',
    'week', '']);
  document.querySelectorAll(
      'input, select, textarea, [contenteditable]').forEach(el => {
    if (el.disabled || el.readOnly) return;
    if (el.tagName === 'INPUT' &&
        !textTypes.has((el.type || '').toLowerCase())) return;
    if (el.getAttribute('contenteditable') === 'false') return;
    const r = el.getBoundingClientRect();
    const cs = getComputedStyle(el);
    if (r.width === 0 || r.height === 0 || cs.display === 'none' ||
        cs.visibility === 'hidden') return;
    const fontPx = parseFloat(cs.fontSize);
    if (!(fontPx < 16)) return;
    const tag = el.tagName.toLowerCase();
    const label = (el.getAttribute('aria-label') || el.placeholder ||
      el.name || el.id || '').trim().slice(0, 40);
    findings.push({type: 'input-zoom', severity: 'major',
      detail: '<' + tag + '> font-size is ' +
        (Math.round(fontPx * 10) / 10) + 'px, under 16px, so iOS ' +
        'Safari zooms the page in when it is focused' +
        (label ? ': "' + label + '"' : ''),
      element: tag, px: Math.round(fontPx)});
  });
  // Viewport zoom: user-scalable=no (or 0) and maximum-scale under 2
  // stop people pinch-zooming to read small text, which WCAG 1.4.4
  // (Resize Text, 200%) requires allowing; axe's meta-viewport rule and
  // Lighthouse flag the same directives. Pages often add them to hide
  // the input-zoom jump above instead of sizing fields at 16px. One
  // finding per page, naming every offending directive, since duplicate
  // viewport tags are common and fixing one still leaves the other.
  const zoomBlocks = [];
  document.querySelectorAll('meta[name="viewport" i]').forEach(meta => {
    (meta.getAttribute('content') || '').split(',').forEach(part => {
      const eq = part.indexOf('=');
      if (eq < 0) return;
      const key = part.slice(0, eq).trim().toLowerCase();
      const value = part.slice(eq + 1).trim().toLowerCase();
      if (key === 'user-scalable' &&
          (value === 'no' || value === '0' || value === 'false')) {
        zoomBlocks.push('user-scalable=' + value);
      } else if (key === 'maximum-scale' &&
          parseFloat(value) >= 0 && parseFloat(value) < 2) {
        zoomBlocks.push('maximum-scale=' + value);
      }
    });
  });
  if (zoomBlocks.length) {
    findings.push({type: 'viewport-zoom', severity: 'major',
      detail: 'Viewport tag blocks pinch zoom (' +
        zoomBlocks.join(', ') + '), so people cannot enlarge ' +
        'the page to read it; remove the restriction instead of ' +
        'capping zoom under 200%',
      element: 'meta', px: 0});
  }
  // Image alt: a screen reader has nothing to announce for an image
  // with no alt attribute, aria-label or aria-labelledby (the axe /
  // Lighthouse image-alt rule), so it may read the file name aloud or
  // skip the image entirely. An empty alt="" is the deliberate
  // decorative marker and passes, as do role=presentation/none,
  // aria-hidden and hidden images, which are removed from the
  // accessibility tree on purpose. Image submit buttons count too:
  // without alt they are an unlabelled control, not just a picture.
  document.querySelectorAll('img, input[type="image"]').forEach(el => {
    if (el.hasAttribute('alt')) return;
    if ((el.getAttribute('aria-label') || '').trim()) return;
    if ((el.getAttribute('aria-labelledby') || '').trim()) return;
    const role = (el.getAttribute('role') || '').trim().toLowerCase();
    if (role === 'presentation' || role === 'none') return;
    if (el.getAttribute('aria-hidden') === 'true') return;
    const r = el.getBoundingClientRect();
    const cs = getComputedStyle(el);
    if (r.width === 0 || r.height === 0 || cs.display === 'none' ||
        cs.visibility === 'hidden') return;
    const tag = el.tagName.toLowerCase();
    const src = (el.getAttribute('src') || '').split(/[?#]/)[0]
      .split('/').pop().slice(0, 60);
    findings.push({type: 'image-alt', severity: 'major',
      detail: '<' + tag + '> has no alt text, so a screen reader ' +
        'cannot describe it; add alt, or alt="" if it is decorative' +
        (src ? ': "' + src + '"' : ''),
      element: tag, px: 0});
  });
  // Form label: a field with no associated <label>, aria-label or
  // aria-labelledby has no accessible name (the axe / Lighthouse
  // label rule, WCAG 4.1.2), so a screen reader announces just
  // "edit text" and clicking nearby text does not focus it. A
  // placeholder or title alone does not count here: the placeholder
  // vanishes once typing starts, and a title only shows on hover.
  // Button-like inputs name themselves from their value (image
  // inputs are covered by the image-alt check above), and hidden or
  // aria-hidden fields are out of the accessibility tree on purpose.
  document.querySelectorAll('input, select, textarea').forEach(el => {
    const type = (el.type || '').toLowerCase();
    if (['hidden', 'submit', 'button', 'reset', 'image']
        .includes(type)) return;
    if (el.getAttribute('aria-hidden') === 'true') return;
    const r = el.getBoundingClientRect();
    const cs = getComputedStyle(el);
    if (r.width === 0 || r.height === 0 || cs.display === 'none' ||
        cs.visibility === 'hidden') return;
    if (el.labels && Array.from(el.labels).some(
        l => (l.textContent || '').trim())) return;
    if ((el.getAttribute('aria-label') || '').trim()) return;
    const labelledby = (el.getAttribute('aria-labelledby') || '')
      .trim().split(/\\s+/).filter(Boolean);
    if (labelledby.some(id => {
      const ref = document.getElementById(id);
      return ref && (ref.textContent || '').trim();
    })) return;
    const tag = el.tagName.toLowerCase();
    const hint = (el.placeholder || el.name || el.id || '')
      .trim().slice(0, 40);
    findings.push({type: 'form-label', severity: 'major',
      detail: '<' + tag + (type && tag === 'input' ?
        ' type="' + type + '"' : '') + '> has no label, so a ' +
        'screen reader cannot name it; add a <label> or aria-label' +
        (hint ? ': "' + hint + '"' : ''),
      element: tag, px: 0});
  });
  // Control name: a button, link or ARIA command with no accessible
  // name (the axe button-name / link-name / aria-command-name rules,
  // WCAG 4.1.2) is announced as just "button" or "link", and voice
  // control users have no words to say to activate it. Icon-only
  // controls are the usual case. Visible text, aria-label,
  // aria-labelledby pointing at real text, a descendant image's alt
  // and a visually hidden span (still in textContent) all name it;
  // a title alone does not, since it only shows on hover and never
  // on touch. Hidden and aria-hidden controls are skipped.
  document.querySelectorAll(
      'button, a[href], [role="button"], [role="link"], ' +
      '[role="menuitem"]').forEach(el => {
    if (el.getAttribute('aria-hidden') === 'true') return;
    const r = el.getBoundingClientRect();
    const cs = getComputedStyle(el);
    if (r.width === 0 || r.height === 0 || cs.display === 'none' ||
        cs.visibility === 'hidden') return;
    if ((el.getAttribute('aria-label') || '').trim()) return;
    const labelledby = (el.getAttribute('aria-labelledby') || '')
      .trim().split(/\\s+/).filter(Boolean);
    if (labelledby.some(id => {
      const ref = document.getElementById(id);
      return ref && (ref.textContent || '').trim();
    })) return;
    if ((el.textContent || '').trim()) return;
    if (el.value && String(el.value).trim()) return;
    const imgAlt = Array.from(el.querySelectorAll('img, input[type="image"]'))
      .some(img => (img.getAttribute('alt') || '').trim() ||
        (img.getAttribute('aria-label') || '').trim());
    if (imgAlt) return;
    const tag = el.tagName.toLowerCase();
    const role = (el.getAttribute('role') || '').trim().toLowerCase();
    const hint = (el.id || (typeof el.className === 'string' ?
        el.className.split(' ')[0] : '') ||
      el.getAttribute('href') || '').trim().slice(0, 40);
    findings.push({type: 'control-name', severity: 'major',
      detail: '<' + tag + (role ? ' role="' + role + '"' : '') +
        '> has no accessible name, so a screen reader cannot say ' +
        'what it does; add text or aria-label' +
        (hint ? ': "' + hint + '"' : ''),
      element: tag, px: 0});
  });
  // Page language: without a valid lang on <html> (the axe
  // html-has-lang / html-lang-valid rules, WCAG 3.1.1) a screen
  // reader cannot pick the right voice or pronunciation rules and
  // falls back to the user's system language, which can make the
  // page unintelligible; hyphenation, spell-check and translation
  // need it too. Empty counts as missing, and malformed values
  // such as "english" or "en_GB" (underscore, not a BCP 47 tag)
  // are flagged. Whether a well-formed tag matches the actual
  // content language cannot be judged automatically, so that is
  // left alone. One finding per page.
  const lang = (doc.getAttribute('lang') || '').trim();
  if (!lang) {
    findings.push({type: 'html-lang', severity: 'major',
      detail: '<html> has no lang attribute, so a screen reader ' +
        'cannot tell what language the page is in; add one, ' +
        'for example lang="en"',
      element: 'html', px: 0});
  } else if (!/^[a-zA-Z]{2,3}(-[a-zA-Z0-9]{2,8})*$/.test(lang)) {
    findings.push({type: 'html-lang', severity: 'major',
      detail: '<html lang="' + lang.slice(0, 40) + '"> is not a ' +
        'valid BCP 47 language tag, so a screen reader cannot ' +
        'use it; use a code such as "en" or "en-GB"',
      element: 'html', px: 0});
  }
  // Page title: with no <title>, or an empty one (the axe
  // document-title rule, WCAG 2.4.2), a screen reader has nothing
  // to announce when the page loads or when the user switches
  // tabs or windows, and browser history, bookmarks and search
  // results fall back to the URL. Whitespace-only counts as
  // empty. Whether a present title actually describes the page
  // cannot be judged automatically, so that is left alone.
  // One finding per page.
  if (!(document.title || '').trim()) {
    findings.push({type: 'document-title', severity: 'major',
      detail: 'Page has no <title> (or it is empty), so a screen ' +
        'reader cannot announce what page this is and tabs, ' +
        'history and bookmarks fall back to the URL; add a ' +
        'descriptive <title>',
      element: 'title', px: 0});
  }
  // Frame title: an iframe or frame with no accessible name (the
  // axe frame-title rule, WCAG 4.1.2) is announced as just "frame",
  // so a screen reader user must enter it and explore before knowing
  // whether the embedded video, map or form is relevant. Unlike the
  // controls above, a title attribute does name a frame; aria-label
  // and aria-labelledby pointing at real text count too, while an
  // empty or whitespace-only title does not. Hidden, aria-hidden and
  // role=presentation/none frames are out of the accessibility tree
  // on purpose, and 1px tracking frames are skipped. Whether a
  // present name actually describes the embed cannot be judged
  // automatically, so that is left alone.
  document.querySelectorAll('iframe, frame').forEach(el => {
    if ((el.getAttribute('title') || '').trim()) return;
    if ((el.getAttribute('aria-label') || '').trim()) return;
    const labelledby = (el.getAttribute('aria-labelledby') || '')
      .trim().split(/\\s+/).filter(Boolean);
    if (labelledby.some(id => {
      const ref = document.getElementById(id);
      return ref && (ref.textContent || '').trim();
    })) return;
    const role = (el.getAttribute('role') || '').trim().toLowerCase();
    if (role === 'presentation' || role === 'none') return;
    if (el.getAttribute('aria-hidden') === 'true') return;
    const r = el.getBoundingClientRect();
    const cs = getComputedStyle(el);
    if (r.width <= 1 || r.height <= 1 || cs.display === 'none' ||
        cs.visibility === 'hidden') return;
    const tag = el.tagName.toLowerCase();
    const src = (el.getAttribute('src') || '').split(/[?#]/)[0]
      .slice(0, 60);
    findings.push({type: 'frame-title', severity: 'major',
      detail: '<' + tag + '> has no title, so a screen reader ' +
        'cannot say what the embedded content is; add a ' +
        'descriptive title attribute' +
        (src ? ': "' + src + '"' : ''),
      element: tag, px: 0});
  });
  // Positive tabindex: a tabindex above zero (the axe tabindex
  // rule, supporting WCAG 2.4.3 Focus Order) pulls that element to
  // the front of the keyboard tab sequence, ahead of everything in
  // natural DOM order, so focus jumps around the page instead of
  // following the reading order, and the order breaks again the
  // next time an element is added. Only 0 (in natural order) and
  // -1 (focusable by script, skipped by Tab) are safe; fix the
  // DOM order instead. Disabled and hidden elements are not in
  // the tab sequence, so they are skipped.
  document.querySelectorAll('[tabindex]').forEach(el => {
    const raw = (el.getAttribute('tabindex') || '').trim();
    if (!/^[+-]?\\d+$/.test(raw)) return;
    const value = parseInt(raw, 10);
    if (value <= 0) return;
    if (el.disabled) return;
    if ((el.getAttribute('type') || '').toLowerCase() === 'hidden')
      return;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden') return;
    const tag = el.tagName.toLowerCase();
    findings.push({type: 'positive-tabindex', severity: 'major',
      detail: '<' + tag + '> has tabindex="' + value + '", which ' +
        'pulls it to the front of the keyboard tab order ahead of ' +
        'the natural reading order; use tabindex="0" or "-1" and ' +
        'fix the DOM order instead',
      element: tag, px: 0});
  });
  // Meta refresh: a timed <meta http-equiv="refresh"> (the axe
  // meta-refresh rule, WCAG 2.2.1 Timing Adjustable) reloads or
  // redirects the page on a timer the visitor cannot stop, extend
  // or turn off, so screen reader users lose their place and slow
  // readers may not finish before the page changes. A delay of 0
  // is an immediate redirect (a server redirect is still better)
  // and a delay over 20 hours (72000 seconds) is exempt under
  // WCAG 2.2.1, so both pass; anything in between is flagged.
  // A JavaScript timer causes the same harm but is not visible
  // in the markup, so it is left alone.
  document.querySelectorAll('meta[http-equiv]').forEach(el => {
    if ((el.getAttribute('http-equiv') || '').trim().toLowerCase()
        !== 'refresh') return;
    const content = (el.getAttribute('content') || '').trim();
    const match = content.match(/^(\\d+(?:\\.\\d+)?)/);
    if (!match) return;
    const delay = parseFloat(match[1]);
    if (delay <= 0 || delay > 72000) return;
    findings.push({type: 'meta-refresh', severity: 'major',
      detail: 'Page refreshes or redirects itself after ' + delay +
        ' second(s) via <meta http-equiv="refresh">, which the ' +
        'visitor cannot stop or extend; use a server redirect, ' +
        'a normal link, or let the visitor trigger the update',
      element: 'meta', px: 0});
  });
  // Aria-hidden focus: aria-hidden="true" removes a subtree from
  // the accessibility tree but not from the keyboard tab order
  // (the axe aria-hidden-focus rule, WCAG 4.1.2), so a keyboard
  // or screen reader user can tab onto a link, button or field
  // that is announced as nothing. Closed drawers and off-screen
  // carousel slides are the usual cause. A control taken out of
  // the tab order with a negative tabindex, a disabled or hidden
  // control, and anything inside an inert subtree are fine, as
  // is an aria-hidden icon with nothing focusable in it. One
  // finding per focusable element, even under nested aria-hidden
  // containers. The fix is inert on the container, hiding it
  // from everyone, or dropping aria-hidden if it is usable.
  document.querySelectorAll(
      'a[href], button, input, select, textarea, summary, iframe, ' +
      'audio[controls], video[controls], [contenteditable], ' +
      '[tabindex]').forEach(el => {
    if (!el.closest('[aria-hidden="true"]')) return;
    if (el.closest('[inert]')) return;
    if (el.disabled) return;
    if ((el.getAttribute('type') || '').toLowerCase() === 'hidden')
      return;
    if (el.getAttribute('contenteditable') === 'false' &&
        !el.hasAttribute('tabindex')) return;
    const tab = (el.getAttribute('tabindex') || '').trim();
    if (/^[+-]?\\d+$/.test(tab) && parseInt(tab, 10) < 0) return;
    const nativeFocusable = el.matches(
      'a[href], button, input, select, textarea, summary, iframe, ' +
      'audio[controls], video[controls]') ||
      (el.hasAttribute('contenteditable') &&
       el.getAttribute('contenteditable') !== 'false');
    if (!nativeFocusable && !/^[+-]?\\d+$/.test(tab)) return;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' ||
        cs.visibility === 'collapse') return;
    if (el.checkVisibility &&
        !el.checkVisibility({checkVisibilityCSS: true})) return;
    const tag = el.tagName.toLowerCase();
    const text = (el.textContent || el.value ||
      el.getAttribute('aria-label') || '').trim()
      .replace(/\\s+/g, ' ').slice(0, 40);
    findings.push({type: 'aria-hidden-focus', severity: 'major',
      detail: '<' + tag + '> is inside aria-hidden="true" but ' +
        'still reachable with the Tab key, so it is focused ' +
        'without being announced; add inert to the hidden ' +
        'container, tabindex="-1" to the control, or remove ' +
        'aria-hidden' + (text ? ': "' + text + '"' : ''),
      element: tag, px: 0});
  });
  // Duplicate id: when two elements share an id and something points
  // at that id, the reference resolves to the first match in document
  // order (the axe duplicate-id-aria rule, WCAG 4.1.2), so a label
  // can bind to the wrong field and aria-labelledby or
  // aria-describedby can announce another component's text. Repeated
  // components with a hardcoded id are the usual cause. Only
  // referenced duplicates are flagged: an unreferenced duplicate is
  // invalid HTML but breaks no relationship, and WCAG 2.2 retired
  // the parsing criterion that used to cover it. One finding per
  // duplicated id, naming what references it.
  const idCounts = new Map();
  document.querySelectorAll('[id]').forEach(el => {
    const id = el.getAttribute('id');
    if (id) idCounts.set(id, (idCounts.get(id) || 0) + 1);
  });
  const idRefs = new Map();
  const noteRef = (id, via) => {
    if (!id || !(idCounts.get(id) > 1)) return;
    if (!idRefs.has(id)) idRefs.set(id, new Set());
    idRefs.get(id).add(via);
  };
  document.querySelectorAll('label[for]').forEach(el =>
    noteRef(el.getAttribute('for'), 'label for'));
  ['aria-labelledby', 'aria-describedby', 'aria-controls',
   'aria-owns', 'aria-flowto', 'aria-details', 'aria-errormessage']
    .forEach(attr => {
      document.querySelectorAll('[' + attr + ']').forEach(el =>
        (el.getAttribute(attr) || '').trim().split(/\\s+/)
          .forEach(id => noteRef(id, attr)));
    });
  document.querySelectorAll('[aria-activedescendant]').forEach(el =>
    noteRef((el.getAttribute('aria-activedescendant') || '').trim(),
      'aria-activedescendant'));
  idRefs.forEach((vias, id) => {
    findings.push({type: 'duplicate-id', severity: 'major',
      detail: 'id="' + id.slice(0, 40) + '" is used ' +
        idCounts.get(id) + ' times and referenced by ' +
        Array.from(vias).join(', ') + ', but references resolve ' +
        'to the first match, so the later elements lose their ' +
        'label or get the wrong description; make each id unique',
      element: 'id', px: 0});
  });
  // Autocomplete value: a present autocomplete attribute that is not
  // a valid autofill token sequence (the axe autocomplete-valid
  // rule, WCAG 1.3.5 Identify Input Purpose) tells the browser and
  // assistive technology nothing about what the field collects, so
  // autofill and personalisation silently fail; a misspelling such
  // as "email-address" or "given name" is the usual cause. The
  // grammar is an optional section-*, then shipping or billing,
  // then a contact type (home, work, mobile, fax, pager, only
  // before email, impp or tel*), then the field name, then an
  // optional webauthn. A missing autocomplete is not flagged:
  // whether a field collects information about the user cannot be
  // judged automatically. on and off alone, disabled fields, and
  // hidden or fixed-value input types are skipped.
  const autofillFields = new Set(['name', 'honorific-prefix',
    'given-name', 'additional-name', 'family-name',
    'honorific-suffix', 'nickname', 'email', 'username',
    'new-password', 'current-password', 'one-time-code',
    'organization-title', 'organization', 'street-address',
    'address-line1', 'address-line2', 'address-line3',
    'address-level4', 'address-level3', 'address-level2',
    'address-level1', 'country', 'country-name', 'postal-code',
    'cc-name', 'cc-given-name', 'cc-additional-name',
    'cc-family-name', 'cc-number', 'cc-exp', 'cc-exp-month',
    'cc-exp-year', 'cc-csc', 'cc-type', 'transaction-currency',
    'transaction-amount', 'language', 'bday', 'bday-day',
    'bday-month', 'bday-year', 'sex', 'url', 'photo', 'tel',
    'tel-country-code', 'tel-national', 'tel-area-code',
    'tel-local', 'tel-local-prefix', 'tel-local-suffix',
    'tel-extension', 'impp']);
  document.querySelectorAll(
      'input[autocomplete], select[autocomplete], ' +
      'textarea[autocomplete]').forEach(el => {
    const raw = (el.getAttribute('autocomplete') || '').trim();
    if (!raw || el.disabled) return;
    const type = (el.type || '').toLowerCase();
    if (['hidden', 'button', 'submit', 'reset', 'image',
        'checkbox', 'radio', 'file'].includes(type)) return;
    if (el.getAttribute('aria-hidden') === 'true') return;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden') return;
    const tokens = raw.toLowerCase().split(/\\s+/);
    if (tokens.length === 1 &&
        (tokens[0] === 'on' || tokens[0] === 'off')) return;
    let i = 0;
    if (tokens[i] && tokens[i].startsWith('section-') &&
        tokens[i].length > 'section-'.length) i++;
    if (tokens[i] === 'shipping' || tokens[i] === 'billing') i++;
    let contact = null;
    if (['home', 'work', 'mobile', 'fax', 'pager']
        .includes(tokens[i])) contact = tokens[i++];
    const field = tokens[i++];
    let valid = autofillFields.has(field);
    if (valid && contact &&
        !(field === 'email' || field === 'impp' ||
          field === 'tel' || field.startsWith('tel-'))) {
      valid = false;
    }
    if (valid && tokens[i] === 'webauthn') i++;
    if (i !== tokens.length) valid = false;
    if (valid) return;
    const tag = el.tagName.toLowerCase();
    const hint = (el.name || el.id || '').trim().slice(0, 40);
    findings.push({type: 'autocomplete-valid', severity: 'major',
      detail: '<' + tag + '> autocomplete="' + raw.slice(0, 40) +
        '" is not a valid autofill token, so the browser cannot ' +
        'tell what the field collects and autofill fails; use a ' +
        'standard value such as "email", "given-name" or ' +
        '"street-address"' + (hint ? ': "' + hint + '"' : ''),
      element: tag, px: 0});
  });
  // Nested interactive: a focusable control inside a link, button
  // or ARIA command whose content is flattened into its accessible
  // name (the axe nested-interactive rule, WCAG 4.1.2) is not
  // announced as a separate control, yet it still takes keyboard
  // focus, so people land on something with no name or role and
  // activation is unpredictable. A close button inside a tab and
  // a button inside a clickable card link are the usual causes.
  // Only a reachable inner control counts: disabled, hidden-type,
  // negative-tabindex and unrendered inners pass, as do siblings
  // and a plain label wrapping its field (a label is not itself
  // a command). One finding per inner control, naming its closest
  // interactive ancestor; the fix is making the controls siblings.
  const outerSel = 'a[href], button, [role="button"], ' +
    '[role="link"], [role="checkbox"], [role="radio"], ' +
    '[role="switch"], [role="tab"], [role="menuitem"], ' +
    '[role="menuitemcheckbox"], [role="menuitemradio"], ' +
    '[role="option"]';
  const innerSel = 'a[href], button, input, select, textarea, ' +
    'summary, [contenteditable], [tabindex], [role="button"], ' +
    '[role="link"], [role="checkbox"], [role="radio"], ' +
    '[role="switch"], [role="tab"], [role="menuitem"], ' +
    '[role="menuitemcheckbox"], [role="menuitemradio"], ' +
    '[role="option"]';
  const rendered = el => {
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' ||
        cs.visibility === 'collapse') return false;
    return !(el.checkVisibility &&
      !el.checkVisibility({checkVisibilityCSS: true}));
  };
  document.querySelectorAll(innerSel).forEach(el => {
    if (el.disabled) return;
    if ((el.getAttribute('type') || '').toLowerCase() === 'hidden')
      return;
    if (['presentation', 'none'].includes(
        (el.getAttribute('role') || '').toLowerCase())) return;
    const tab = (el.getAttribute('tabindex') || '').trim();
    if (/^[+-]?\\d+$/.test(tab) && parseInt(tab, 10) < 0) return;
    if (el.getAttribute('contenteditable') === 'false' &&
        !el.hasAttribute('tabindex') &&
        !el.matches('a[href], button, input, select, textarea, ' +
          'summary')) return;
    if (!rendered(el)) return;
    let outer = el.parentElement;
    while (outer && !outer.matches(outerSel)) {
      outer = outer.parentElement;
    }
    if (!outer || !rendered(outer)) return;
    if (['presentation', 'none'].includes(
        (outer.getAttribute('role') || '').toLowerCase())) return;
    const tag = el.tagName.toLowerCase();
    const outerTag = outer.tagName.toLowerCase();
    const outerRole = (outer.getAttribute('role') || '').trim();
    const text = (el.textContent || el.value ||
      el.getAttribute('aria-label') || '').trim()
      .replace(/\\s+/g, ' ').slice(0, 40);
    findings.push({type: 'nested-interactive', severity: 'major',
      detail: '<' + tag + '> is nested inside <' + outerTag +
        (outerRole ? ' role="' + outerRole + '"' : '') +
        '>, so it is flattened into that control\\'s name and ' +
        'not announced separately, yet it still takes keyboard ' +
        'focus; make the two controls siblings' +
        (text ? ': "' + text + '"' : ''),
      element: tag, px: 0});
  });
  // Empty heading: an h1-h6 or role="heading" with no accessible
  // text (the axe empty-heading rule, supporting WCAG 2.4.6
  // Headings and Labels) is a blank stop for screen reader users
  // navigating by headings, announced as just "heading level 2".
  // Leftover CMS heading blocks, headings used only for spacing,
  // and a logo heading whose image has empty alt are the usual
  // causes. Visible or visually hidden text, aria-label,
  // aria-labelledby pointing at real text, a title, and a
  // descendant image alt all name it. Headings removed from the
  // accessibility tree (aria-hidden, role presentation/none,
  // display:none, visibility:hidden) pass, since they are not
  // announced at all. Text inside an aria-hidden descendant does
  // not count, because that subtree is not announced either.
  document.querySelectorAll(
      'h1, h2, h3, h4, h5, h6, [role="heading"]').forEach(el => {
    const role = (el.getAttribute('role') || '').trim().toLowerCase();
    if (role === 'presentation' || role === 'none') return;
    if (el.closest('[aria-hidden="true"]')) return;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' ||
        cs.visibility === 'collapse') return;
    if ((el.getAttribute('aria-label') || '').trim()) return;
    if ((el.getAttribute('title') || '').trim()) return;
    const labelledby = (el.getAttribute('aria-labelledby') || '')
      .trim().split(/\\s+/).filter(Boolean);
    if (labelledby.some(id => {
      const ref = document.getElementById(id);
      return ref && (ref.textContent || '').trim();
    })) return;
    const clone = el.cloneNode(true);
    clone.querySelectorAll('[aria-hidden="true"]')
      .forEach(n => n.remove());
    if ((clone.textContent || '').trim()) return;
    const imgAlt = Array.from(clone.querySelectorAll('img'))
      .some(img => (img.getAttribute('alt') || '').trim() ||
        (img.getAttribute('aria-label') || '').trim());
    if (imgAlt) return;
    const tag = el.tagName.toLowerCase();
    const level = /^h[1-6]$/.test(tag) ? tag.slice(1) :
      (el.getAttribute('aria-level') || '2');
    findings.push({type: 'empty-heading', severity: 'major',
      detail: '<' + tag + '> heading level ' + level + ' has no ' +
        'text, so a screen reader announces a blank heading; ' +
        'add heading text, give a logo image alt text, or ' +
        'remove the empty heading and use CSS spacing instead',
      element: tag, px: 0});
  });
  // Heading order: a heading whose level jumps down by more than
  // one from the heading before it (h1 then h3, h2 then h4) breaks
  // the page outline screen reader users navigate by, so they
  // think a section is missing. This is the axe heading-order
  // rule; it is a best practice rather than a WCAG failure on its
  // own, hence minor. The first heading may be any level, and
  // going back up the outline (h4 then h2, a new section) passes
  // however far it drops. Only headings a screen reader announces
  // count: aria-hidden, role presentation/none, display:none and
  // visibility:hidden headings are skipped, while a visually
  // hidden heading still counts. A role="heading" element takes
  // its level from aria-level, defaulting to 2; a valid aria-level
  // also overrides the level of an h1-h6.
  let prevLevel = null;
  document.querySelectorAll(
      'h1, h2, h3, h4, h5, h6, [role="heading"]').forEach(el => {
    const role = (el.getAttribute('role') || '').trim().toLowerCase();
    if (role === 'presentation' || role === 'none') return;
    if (el.closest('[aria-hidden="true"]')) return;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' ||
        cs.visibility === 'collapse') return;
    const tag = el.tagName.toLowerCase();
    const ariaLevel = parseInt(el.getAttribute('aria-level'), 10);
    const level = Number.isInteger(ariaLevel) && ariaLevel >= 1 ?
      ariaLevel : (/^h[1-6]$/.test(tag) ? Number(tag.slice(1)) : 2);
    if (prevLevel !== null && level > prevLevel + 1) {
      const text = (el.textContent || '').trim().slice(0, 60);
      findings.push({type: 'heading-order', severity: 'minor',
        detail: '<' + tag + '> heading level ' + level +
          ' follows a level ' + prevLevel + ' heading, skipping ' +
          'a level in the page outline; use level ' +
          (prevLevel + 1) + ' here and set the size with CSS' +
          (text ? ': "' + text + '"' : ''),
        element: tag, px: 0});
    }
    prevLevel = level;
  });
  // Page has heading one: with no level-one heading, screen
  // reader users cannot jump straight to the start of the main
  // content or hear what the page is about. This is the axe
  // page-has-heading-one rule; like heading-order it is a best
  // practice rather than a WCAG failure on its own, hence minor.
  // An announced h1 counts, as does role="heading" with
  // aria-level="1" (a valid aria-level also overrides an h1-h6,
  // as in heading-order above). A heading removed from the
  // accessibility tree (aria-hidden, role presentation/none,
  // display:none, visibility:hidden) does not count, while a
  // visually hidden h1 does. An empty h1 still counts here; the
  // empty-heading check flags it separately. One finding per
  // page. Headings inside iframes are not seen, since the checks
  // run in the main document only.
  const hasHeadingOne = Array.from(document.querySelectorAll(
      'h1, h2, h3, h4, h5, h6, [role="heading"]')).some(el => {
    const role = (el.getAttribute('role') || '').trim().toLowerCase();
    if (role === 'presentation' || role === 'none') return false;
    if (el.closest('[aria-hidden="true"]')) return false;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' ||
        cs.visibility === 'collapse') return false;
    const tag = el.tagName.toLowerCase();
    const ariaLevel = parseInt(el.getAttribute('aria-level'), 10);
    const level = Number.isInteger(ariaLevel) && ariaLevel >= 1 ?
      ariaLevel : (/^h[1-6]$/.test(tag) ? Number(tag.slice(1)) : 2);
    return level === 1;
  });
  if (!hasHeadingOne) {
    findings.push({type: 'page-has-heading-one', severity: 'minor',
      detail: 'page has no level-one heading, so a screen reader ' +
        'user cannot jump straight to the main content; make ' +
        'the page title an <h1> (visually hidden if the design ' +
        'has no room for it) and set its size with CSS',
      element: 'html', px: 0});
  }
  // Landmark one main: with no main landmark, screen reader users
  // cannot jump straight past the header and menu to the page's own
  // content. This is the axe landmark-one-main rule; like
  // page-has-heading-one it is a best practice rather than a WCAG
  // failure on its own (it supports WCAG 2.4.1 Bypass Blocks),
  // hence minor. A <main> element counts, as does role="main" on
  // another element. A main removed from the accessibility tree
  // (aria-hidden, role presentation/none, display:none,
  // visibility:hidden) does not count, because it is never
  // announced. More than one main is flagged separately below.
  // An open modal dialog also skips the check: the main content
  // behind it is meant to be unreachable until the dialog closes.
  // One finding per page. Landmarks inside iframes are not seen,
  // since the checks run in the main document only.
  const modalOpen = Array.from(document.querySelectorAll(
      '[role="dialog"][aria-modal="true"], dialog[open]')).some(el => {
    if (el.closest('[aria-hidden="true"]')) return false;
    const cs = getComputedStyle(el);
    return cs.display !== 'none' && cs.visibility !== 'hidden' &&
      cs.visibility !== 'collapse';
  });
  const mains = Array.from(document.querySelectorAll(
      'main, [role="main"]')).filter(el => {
    const role = (el.getAttribute('role') || '').trim().toLowerCase();
    if (role === 'presentation' || role === 'none') return false;
    if (el.closest('[aria-hidden="true"]')) return false;
    const cs = getComputedStyle(el);
    return cs.display !== 'none' && cs.visibility !== 'hidden' &&
      cs.visibility !== 'collapse';
  });
  if (!mains.length && !modalOpen) {
    findings.push({type: 'landmark-one-main', severity: 'minor',
      detail: 'page has no main landmark, so a screen reader ' +
        'user cannot jump straight to the main content; wrap ' +
        'the page content in one <main> element, keeping the ' +
        'header, menu and footer outside it',
      element: 'html', px: 0});
  }
  // Landmark no duplicate main: with two or more main landmarks,
  // the screen reader landmark list shows "main, main" and jumping
  // to main can land on a sidebar or a nested template region
  // instead of the page content. This is the axe
  // landmark-no-duplicate-main rule, a best practice rather than
  // a WCAG failure on its own, hence minor; HTML also allows only
  // one visible <main>. Nested layout and page templates each
  // adding a <main> is the usual cause. Only announced mains
  // count, using the same filter as landmark-one-main above, so
  // a hidden inactive view in a single-page app (hidden,
  // display:none or aria-hidden) passes. One finding per extra
  // main beyond the first, naming its tag.
  mains.slice(1).forEach(el => {
    const tag = el.tagName.toLowerCase();
    findings.push({type: 'landmark-no-duplicate-main',
      severity: 'minor',
      detail: 'page has ' + mains.length + ' main landmarks, so ' +
        'a screen reader user cannot tell which one holds the ' +
        'page content; keep one <main> and change this extra <' +
        tag + '> to a <div>, <section> or <article>, or hide ' +
        'inactive views until they are shown',
      element: tag, px: 0});
  });
  // Landmark no duplicate banner: the banner is the site-wide
  // header a screen reader user jumps to for the site name and
  // menu. With two or more, the landmark list shows "banner,
  // banner" and the jump can land on a promo strip instead. This
  // is the axe landmark-no-duplicate-banner rule, a best practice
  // rather than a WCAG failure on its own, hence minor. A
  // top-level <header> is a banner, as is any element with
  // role="banner"; a <header> nested in an <article>, <aside>,
  // <main>, <nav> or <section> (or the matching ARIA roles) is
  // just that section's header and does not count, and neither
  // does a banner removed from the accessibility tree
  // (aria-hidden, display:none, visibility:hidden), so a hidden
  // mobile/desktop header variant passes. One finding per extra
  // banner beyond the first, naming its tag.
  const banners = Array.from(document.querySelectorAll(
      'header, [role="banner"]')).filter(el => {
    const role = (el.getAttribute('role') || '').trim().toLowerCase();
    if (role !== 'banner') {
      if (el.tagName.toLowerCase() !== 'header' || role) return false;
      const sectioning = 'article, aside, main, nav, section, ' +
        '[role="article"], [role="complementary"], [role="main"], ' +
        '[role="navigation"], [role="region"]';
      if (el.parentElement && el.parentElement.closest(sectioning)) {
        return false;
      }
    }
    if (el.closest('[aria-hidden="true"]')) return false;
    const cs = getComputedStyle(el);
    return cs.display !== 'none' && cs.visibility !== 'hidden' &&
      cs.visibility !== 'collapse';
  });
  banners.slice(1).forEach(el => {
    const tag = el.tagName.toLowerCase();
    findings.push({type: 'landmark-no-duplicate-banner',
      severity: 'minor',
      detail: 'page has ' + banners.length + ' banner landmarks, ' +
        'so a screen reader user cannot tell which one is the ' +
        'site header; keep one top-level <header> for the site ' +
        'name and menu and change this extra <' + tag + '> to a ' +
        '<div>, or move it inside the <article> or <section> ' +
        'it belongs to',
      element: tag, px: 0});
  });
  // Landmark no duplicate contentinfo: the contentinfo is the
  // site-wide footer a screen reader user jumps to for contact
  // details, privacy and copyright links. With two or more, the
  // landmark list shows the footer twice and the jump can land
  // on a cookie bar instead. This is the axe
  // landmark-no-duplicate-contentinfo rule, a best practice
  // rather than a WCAG failure on its own, hence minor. A
  // top-level <footer> is a contentinfo, as is any element with
  // role="contentinfo"; a <footer> nested in an <article>,
  // <aside>, <main>, <nav> or <section> (or the matching ARIA
  // roles) is just that section's footer and does not count,
  // and neither does a contentinfo removed from the
  // accessibility tree (aria-hidden, display:none,
  // visibility:hidden), so a hidden footer variant passes.
  // One finding per extra contentinfo beyond the first, naming
  // its tag.
  const contentinfos = Array.from(document.querySelectorAll(
      'footer, [role="contentinfo"]')).filter(el => {
    const role = (el.getAttribute('role') || '').trim().toLowerCase();
    if (role !== 'contentinfo') {
      if (el.tagName.toLowerCase() !== 'footer' || role) return false;
      const sectioning = 'article, aside, main, nav, section, ' +
        '[role="article"], [role="complementary"], [role="main"], ' +
        '[role="navigation"], [role="region"]';
      if (el.parentElement && el.parentElement.closest(sectioning)) {
        return false;
      }
    }
    if (el.closest('[aria-hidden="true"]')) return false;
    const cs = getComputedStyle(el);
    return cs.display !== 'none' && cs.visibility !== 'hidden' &&
      cs.visibility !== 'collapse';
  });
  contentinfos.slice(1).forEach(el => {
    const tag = el.tagName.toLowerCase();
    findings.push({type: 'landmark-no-duplicate-contentinfo',
      severity: 'minor',
      detail: 'page has ' + contentinfos.length + ' contentinfo ' +
        'landmarks, so a screen reader user cannot tell which ' +
        'one is the site footer; keep one top-level <footer> ' +
        'for the contact, privacy and copyright links and ' +
        'change this extra <' + tag + '> to a <div>, or move ' +
        'it inside the <article> or <section> it belongs to',
      element: tag, px: 0});
  });
  // Landmark unique: two landmarks of the same kind with no
  // accessible name, or the same name, are identical stops in the
  // screen reader landmark list (the axe landmark-unique rule, a
  // best practice rather than a WCAG failure on its own, hence
  // minor). Two unlabelled <nav> elements, main menu and footer
  // links, are the usual cause; give each a distinct aria-label.
  // Main, banner and contentinfo are left to the duplicate checks
  // above, which flag extras even when labelled. A <section> or
  // <form> is only a landmark (region/form) when it has an
  // accessible name, so unnamed ones pass and same-named ones
  // flag. An <aside> inside an article, main, nav or section is
  // that section's aside, not a complementary landmark. Landmarks
  // removed from the accessibility tree (aria-hidden,
  // display:none, visibility:hidden) do not count. One finding
  // per extra landmark in each role-plus-name group.
  const landmarkName = el => {
    const labelledby = (el.getAttribute('aria-labelledby') || '')
      .trim().split(/\\s+/).filter(Boolean)
      .map(id => {
        const ref = document.getElementById(id);
        return ref ? (ref.textContent || '') : '';
      }).join(' ').trim();
    const name = labelledby ||
      (el.getAttribute('aria-label') || '').trim() ||
      (el.getAttribute('title') || '').trim();
    return name.replace(/\\s+/g, ' ').toLowerCase();
  };
  const landmarks = [];
  document.querySelectorAll(
      'nav, aside, section, form, search, [role="navigation"], ' +
      '[role="complementary"], [role="region"], [role="search"], ' +
      '[role="form"]').forEach(el => {
    const explicit = (el.getAttribute('role') || '')
      .trim().toLowerCase();
    if (explicit === 'presentation' || explicit === 'none') return;
    const tag = el.tagName.toLowerCase();
    let role = explicit;
    if (!role) {
      if (tag === 'nav') role = 'navigation';
      else if (tag === 'search') role = 'search';
      else if (tag === 'aside') {
        const sectioning = 'article, aside, main, nav, section';
        if (el.parentElement &&
            el.parentElement.closest(sectioning)) return;
        role = 'complementary';
      } else if (tag === 'section') role = 'region';
      else if (tag === 'form') role = 'form';
      else return;
    }
    if (!['navigation', 'complementary', 'region', 'search',
        'form'].includes(role)) return;
    if (el.closest('[aria-hidden="true"]')) return;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' ||
        cs.visibility === 'collapse') return;
    const name = landmarkName(el);
    if ((role === 'region' || role === 'form') && !name) return;
    landmarks.push({el: el, role: role, name: name});
  });
  const landmarkGroups = new Map();
  landmarks.forEach(item => {
    const key = item.role + '|' + item.name;
    if (!landmarkGroups.has(key)) landmarkGroups.set(key, []);
    landmarkGroups.get(key).push(item);
  });
  landmarkGroups.forEach(group => {
    if (group.length < 2) return;
    group.slice(1).forEach(item => {
      const tag = item.el.tagName.toLowerCase();
      findings.push({type: 'landmark-unique', severity: 'minor',
        detail: 'page has ' + group.length + ' ' + item.role +
          ' landmarks' + (item.name ?
            ' named "' + item.name.slice(0, 40) + '"' :
            ' with no accessible name') +
          ', so a screen reader user cannot tell them apart in ' +
          'the landmark list; give each <' + tag + '> a distinct ' +
          'aria-label, such as "Primary" and "Footer" for two ' +
          'navigation landmarks',
        element: tag, px: 0});
    });
  });
  // Landmark banner is top level: the banner is the site-wide
  // header, so it should sit beside main and contentinfo, not
  // inside another landmark. A role="banner" nested in a <main>
  // or <nav> (a page template wrapping everything in <main> is
  // the usual cause) makes the landmark list read as if the site
  // header were part of that region. This is the axe
  // landmark-banner-is-top-level rule, a best practice rather
  // than a WCAG failure on its own, hence minor. Only announced
  // banners count, using the same list as the duplicate check
  // above, so a plain <header> inside an <article>, <main> or
  // <section> passes: it is that section's header, not a banner.
  // A <section> or <form> ancestor only counts as a landmark
  // when it has an accessible name, matching landmark-unique.
  // One finding per nested banner, naming the ancestor landmark.
  const ancestorLandmark = el => {
    let node = el.parentElement;
    while (node && node !== document.body) {
      const explicit = (node.getAttribute('role') || '')
        .trim().toLowerCase();
      if (explicit !== 'presentation' && explicit !== 'none') {
        const tag = node.tagName.toLowerCase();
        let role = explicit;
        if (!role) {
          if (tag === 'main') role = 'main';
          else if (tag === 'nav') role = 'navigation';
          else if (tag === 'aside') {
            const sectioning = 'article, aside, main, nav, section';
            if (!(node.parentElement &&
                node.parentElement.closest(sectioning))) {
              role = 'complementary';
            }
          }
          else if (tag === 'search') role = 'search';
          else if (tag === 'section') role = 'region';
          else if (tag === 'form') role = 'form';
          else if (tag === 'header' || tag === 'footer') {
            // A header/footer inside sectioning content is that
            // section's header/footer, not a landmark.
            const sectioning = 'article, aside, main, nav, ' +
              'section, [role="article"], ' +
              '[role="complementary"], [role="main"], ' +
              '[role="navigation"], [role="region"]';
            if (!(node.parentElement &&
                node.parentElement.closest(sectioning))) {
              role = tag === 'header' ? 'banner' : 'contentinfo';
            }
          }
        }
        if (['banner', 'complementary', 'contentinfo', 'form',
            'main', 'navigation', 'region', 'search']
            .includes(role)) {
          if ((role !== 'region' && role !== 'form') ||
              landmarkName(node)) {
            return role;
          }
        }
      }
      node = node.parentElement;
    }
    return '';
  };
  banners.forEach(el => {
    const ancestor = ancestorLandmark(el);
    if (!ancestor) return;
    const tag = el.tagName.toLowerCase();
    findings.push({type: 'landmark-banner-is-top-level',
      severity: 'minor',
      detail: 'banner landmark <' + tag + '> is nested inside ' +
        'the ' + ancestor + ' landmark, so a screen reader user ' +
        'hears the site header as part of that region instead of ' +
        'a top-level area beside main; move the site header out ' +
        'of the ' + ancestor + ' landmark, or drop role="banner" ' +
        'if this is only a section header',
      element: tag, px: 0});
  });
  // Landmark contentinfo is top level: the same idea for the
  // site-wide footer. A role="contentinfo" nested in a <main>
  // or <nav> (a template wrapping the whole page, footer
  // included, in <main> is the usual cause) makes the landmark
  // list read as if the contact, privacy and copyright links
  // were part of that region. This is the axe
  // landmark-contentinfo-is-top-level rule, a best practice
  // rather than a WCAG failure on its own, hence minor. Only
  // announced contentinfos count, using the same list as the
  // duplicate check above, so a plain <footer> inside an
  // <article>, <main> or <section> passes: it is that section's
  // footer, not a contentinfo. One finding per nested
  // contentinfo, naming the ancestor landmark.
  contentinfos.forEach(el => {
    const ancestor = ancestorLandmark(el);
    if (!ancestor) return;
    const tag = el.tagName.toLowerCase();
    findings.push({type: 'landmark-contentinfo-is-top-level',
      severity: 'minor',
      detail: 'contentinfo landmark <' + tag + '> is nested ' +
        'inside the ' + ancestor + ' landmark, so a screen ' +
        'reader user hears the site footer as part of that ' +
        'region instead of a top-level area beside main; move ' +
        'the site footer out of the ' + ancestor + ' landmark, ' +
        'or drop role="contentinfo" if this is only a section ' +
        'footer',
      element: tag, px: 0});
  });
  // Landmark main is top level: main holds the page's primary
  // content and is the landmark screen reader users jump to
  // most, so it should sit beside banner and contentinfo, not
  // inside another landmark. A <main> nested in a <nav>, an
  // <aside> or a named <section> wrapping the whole page (a
  // page builder adding aria-label to its wrapper section is
  // the usual cause) makes the landmark list read as a tree
  // with the content inside that region. This is the axe
  // landmark-main-is-top-level rule, a best practice rather
  // than a WCAG failure on its own, hence minor. Only
  // announced mains count, using the same list as the
  // duplicate check above, so a hidden inactive view passes,
  // and an unnamed <section> or <form> ancestor is not a
  // landmark, so main inside one passes too. One finding per
  // nested main, naming the ancestor landmark.
  mains.forEach(el => {
    const ancestor = ancestorLandmark(el);
    if (!ancestor) return;
    const tag = el.tagName.toLowerCase();
    findings.push({type: 'landmark-main-is-top-level',
      severity: 'minor',
      detail: 'main landmark <' + tag + '> is nested inside ' +
        'the ' + ancestor + ' landmark, so a screen reader ' +
        'user hears the page content as part of that region ' +
        'instead of a top-level area beside the header and ' +
        'footer; move <main> out of the ' + ancestor +
        ' landmark, or remove the landmark role or name from ' +
        'the wrapper around it',
      element: tag, px: 0});
  });
  // Landmark complementary is top level: a complementary
  // landmark holds supporting content, a sidebar or related
  // links, that a screen reader user can jump to or skip as
  // its own top-level area. One announced inside another
  // landmark, usually role="complementary" left inside <main>
  // or a plain <aside> inside the site header or footer,
  // reads as part of that region instead. This is the axe
  // landmark-complementary-is-top-level rule, a best practice
  // rather than a WCAG failure on its own, hence minor. Only
  // announced complementary landmarks count, from the same
  // list as landmark-unique above, so a plain <aside> inside
  // an <article>, <main>, <nav> or <section> passes: it is
  // that section's aside, not a complementary landmark, and
  // a hidden variant passes too. One finding per nested
  // complementary landmark, naming the ancestor landmark.
  landmarks.filter(item => item.role === 'complementary')
      .forEach(item => {
    const ancestor = ancestorLandmark(item.el);
    if (!ancestor) return;
    const tag = item.el.tagName.toLowerCase();
    findings.push({
      type: 'landmark-complementary-is-top-level',
      severity: 'minor',
      detail: 'complementary landmark <' + tag + '> is nested ' +
        'inside the ' + ancestor + ' landmark, so a screen ' +
        'reader user hears the supporting content as part of ' +
        'that region instead of a top-level area they can jump ' +
        'to or skip; move the <aside> out of the ' + ancestor +
        ' landmark, or drop role="complementary" if it is ' +
        'only a section aside',
      element: tag, px: 0});
  });
  // List item: an <li> only works as part of a list when its
  // parent is a <ul>, <ol> or <menu>, or an element with
  // role="list" (the axe listitem rule, WCAG 1.3.1). Items
  // dropped straight into a <div> or <nav>, or wrapped in a
  // <div> inside the list, are not announced as a list, so a
  // screen reader user gets no item count and cannot jump
  // between items. A list parent whose own role overrides its
  // list semantics (role="navigation" on a <ul>) fails too.
  // An <li> with a role that overrides its list-item semantics
  // is out of scope here, as are hidden and aria-hidden items.
  // One finding per stray item.
  document.querySelectorAll('li').forEach(el => {
    const role = (el.getAttribute('role') || '').trim()
      .toLowerCase().split(/\\s+/)[0];
    if (role && role !== 'listitem') return;
    if (el.closest('[aria-hidden="true"]')) return;
    const r = el.getBoundingClientRect();
    const cs = getComputedStyle(el);
    if (r.width === 0 || r.height === 0 || cs.display === 'none' ||
        cs.visibility === 'hidden') return;
    const parent = el.parentElement;
    const parentTag = parent ? parent.tagName.toLowerCase() : '';
    const parentRole = parent ?
      (parent.getAttribute('role') || '').trim().toLowerCase()
        .split(/\\s+/)[0] : '';
    if (parentRole === 'list') return;
    if (['ul', 'ol', 'menu'].includes(parentTag) &&
        !parentRole) return;
    const text = (el.textContent || '').trim().slice(0, 40);
    findings.push({type: 'listitem', severity: 'major',
      detail: '<li> is inside <' + (parentTag || 'body') +
        '> instead of a <ul>, <ol> or <menu>, so a screen ' +
        'reader does not announce it as part of a list or say ' +
        'how many items there are; wrap the items in a list ' +
        'element, or use a paragraph if it is not a list' +
        (text ? ': "' + text + '"' : ''),
      element: 'li', px: 0});
  });
  // List: the mirror image of the check above. A <ul> or <ol>
  // may only directly contain <li>, <script> or <template>
  // elements, or an element with role="listitem" (the axe list
  // rule, WCAG 1.3.1). A wrapper <div>, a link, a heading or a
  // nested list dropped straight inside, an <li> whose role
  // overrides its list-item semantics, or loose text between
  // items breaks the parent-child relationship, so a screen
  // reader may not announce the list or may give the wrong
  // item count. A list whose own role overrides its list
  // semantics is out of scope here, as are hidden and
  // aria-hidden lists and children. One finding per stray
  // child.
  document.querySelectorAll('ul, ol').forEach(el => {
    if (el.hasAttribute('role')) return;
    if (el.closest('[aria-hidden="true"]')) return;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' ||
        cs.visibility === 'collapse') return;
    const listTag = el.tagName.toLowerCase();
    el.childNodes.forEach(node => {
      if (node.nodeType === 3) {
        const text = (node.textContent || '').trim();
        if (!text) return;
        findings.push({type: 'list', severity: 'major',
          detail: 'loose text sits directly inside <' + listTag +
            '> instead of inside an <li>, so a screen reader ' +
            'may not announce the list or may give the wrong ' +
            'item count; wrap the text in an <li>, or move it ' +
            'outside the list: "' + text.slice(0, 40) + '"',
          element: listTag, px: 0});
        return;
      }
      if (node.nodeType !== 1) return;
      const tag = node.tagName.toLowerCase();
      if (tag === 'script' || tag === 'template') return;
      const role = (node.getAttribute('role') || '').trim()
        .toLowerCase().split(/\s+/)[0];
      if (role === 'listitem') return;
      if (tag === 'li' && !role) return;
      if (node.closest('[aria-hidden="true"]')) return;
      const childCs = getComputedStyle(node);
      if (childCs.display === 'none' ||
          childCs.visibility === 'hidden' ||
          childCs.visibility === 'collapse') return;
      const text = (node.textContent || '').trim().slice(0, 40);
      findings.push({type: 'list', severity: 'major',
        detail: '<' + tag + '> sits directly inside <' + listTag +
          '> instead of an <li>, so a screen reader may not ' +
          'announce the list or may give the wrong item count; ' +
          'move the <' + tag + '> inside an <li>, or turn it ' +
          'into one' + (text ? ': "' + text + '"' : ''),
        element: tag, px: 0});
    });
  });
  // Definition list item: a <dt> term or <dd> description only
  // means anything inside a <dl>, either directly or in the
  // one <div> wrapper HTML allows around each group (the axe
  // dlitem rule, WCAG 1.3.1). Terms dropped into a plain
  // <div> or <section> for their bold or indented look lose
  // the pairing, so a screen reader hears ordinary text with
  // no list and no term-to-description link. A <dl> whose own
  // role overrides its list semantics fails too. A <dt> or
  // <dd> with a role that overrides its term or definition
  // semantics is out of scope, as are hidden and aria-hidden
  // items. One finding per stray item.
  document.querySelectorAll('dt, dd').forEach(el => {
    const tag = el.tagName.toLowerCase();
    const implicit = tag === 'dt' ? 'term' : 'definition';
    const role = (el.getAttribute('role') || '').trim()
      .toLowerCase().split(/\s+/)[0];
    if (role && role !== implicit) return;
    if (el.closest('[aria-hidden="true"]')) return;
    const r = el.getBoundingClientRect();
    const cs = getComputedStyle(el);
    if (r.width === 0 || r.height === 0 || cs.display === 'none' ||
        cs.visibility === 'hidden') return;
    const parent = el.parentElement;
    const parentTag = parent ? parent.tagName.toLowerCase() : '';
    const parentRole = parent ?
      (parent.getAttribute('role') || '').trim().toLowerCase()
        .split(/\s+/)[0] : '';
    const isDl = node => {
      if (!node || node.tagName.toLowerCase() !== 'dl') return false;
      const nodeRole = (node.getAttribute('role') || '').trim()
        .toLowerCase().split(/\s+/)[0];
      return !nodeRole || nodeRole === 'list';
    };
    if (isDl(parent)) return;
    if (parentTag === 'div' &&
        (!parentRole || parentRole === 'presentation' ||
         parentRole === 'none') &&
        isDl(parent.parentElement)) return;
    const text = (el.textContent || '').trim().slice(0, 40);
    findings.push({type: 'dlitem', severity: 'major',
      detail: '<' + tag + '> is inside <' + (parentTag || 'body') +
        '> instead of a <dl>, so a screen reader does not ' +
        'announce it as a ' + (tag === 'dt' ? 'term' : 'description') +
        ' or pair it with its ' +
        (tag === 'dt' ? 'description' : 'term') +
        '; wrap the terms and descriptions in a <dl> (a <div> ' +
        'around each group inside it is fine), or use a heading ' +
        'and paragraph if it is not a definition list' +
        (text ? ': "' + text + '"' : ''),
      element: tag, px: 0});
  });
  // Definition list: the mirror image of the check above. A
  // <dl> may only directly contain properly ordered <dt> and
  // <dd> groups (one or more terms, then one or more
  // descriptions), <script>, <template>, or a <div> wrapping
  // one such group (the axe definition-list rule, WCAG
  // 1.3.1). A heading, paragraph or link dropped straight
  // inside, loose text between groups, a <dd> before any
  // <dt>, or a term group with no description after it breaks
  // the pairing, so a screen reader may not announce the list
  // or may pair a description with the wrong term. The same
  // rules apply inside the allowed <div> wrapper. A <dl>
  // whose own role overrides its list semantics is out of
  // scope here (dlitem flags its items), as are hidden and
  // aria-hidden lists and children. One finding per stray
  // child or broken group.
  document.querySelectorAll('dl').forEach(el => {
    const dlRole = (el.getAttribute('role') || '').trim()
      .toLowerCase().split(/\\s+/)[0];
    if (dlRole && dlRole !== 'list') return;
    if (el.closest('[aria-hidden="true"]')) return;
    const dlCs = getComputedStyle(el);
    if (dlCs.display === 'none' || dlCs.visibility === 'hidden' ||
        dlCs.visibility === 'collapse') return;
    const stray = (node, where) => {
      const tag = node.tagName.toLowerCase();
      const text = (node.textContent || '').trim().slice(0, 40);
      findings.push({type: 'definition-list', severity: 'major',
        detail: '<' + tag + '> sits directly inside <' + where +
          '> instead of a <dt> or <dd>, so a screen reader may ' +
          'not announce the definition list or may pair a ' +
          'description with the wrong term; move the <' + tag +
          '> outside the <dl>, or turn it into a term or ' +
          'description' + (text ? ': "' + text + '"' : ''),
        element: tag, px: 0});
    };
    const checkGroup = (container, where) => {
      let seenDt = false;
      let seenDd = false;
      let lastDt = null;
      let counted = 0;
      container.childNodes.forEach(node => {
        if (node.nodeType === 3) {
          const text = (node.textContent || '').trim();
          if (!text) return;
          counted++;
          findings.push({type: 'definition-list',
            severity: 'major',
            detail: 'loose text sits directly inside <' + where +
              '> instead of inside a <dt> or <dd>, so a screen ' +
              'reader may not announce the definition list or ' +
              'may pair a description with the wrong term; wrap ' +
              'the text in a term or description, or move it ' +
              'outside the list: "' + text.slice(0, 40) + '"',
            element: where, px: 0});
          return;
        }
        if (node.nodeType !== 1) return;
        const tag = node.tagName.toLowerCase();
        if (tag === 'script' || tag === 'template') return;
        if (node.closest('[aria-hidden="true"]')) return;
        const childCs = getComputedStyle(node);
        if (childCs.display === 'none' ||
            childCs.visibility === 'hidden' ||
            childCs.visibility === 'collapse') return;
        counted++;
        const role = (node.getAttribute('role') || '').trim()
          .toLowerCase().split(/\\s+/)[0];
        if (container === el && tag === 'div') {
          if (role && role !== 'presentation' && role !== 'none') {
            stray(node, where);
            return;
          }
          checkGroup(node, 'div');
          return;
        }
        if (tag === 'dt' || tag === 'dd') {
          const implicit = tag === 'dt' ? 'term' : 'definition';
          if (role && role !== implicit) {
            stray(node, where);
            return;
          }
          if (tag === 'dt') {
            if (seenDd) seenDd = false;
            seenDt = true;
            lastDt = node;
          } else if (!seenDt) {
            const text = (node.textContent || '').trim()
              .slice(0, 40);
            findings.push({type: 'definition-list',
              severity: 'major',
              detail: '<dd> comes before any <dt> inside <' +
                where + '>, so a screen reader has no term to ' +
                'pair this description with; put the term ' +
                'first, or move the description outside the ' +
                '<dl>' + (text ? ': "' + text + '"' : ''),
              element: 'dd', px: 0});
          } else {
            seenDd = true;
          }
          return;
        }
        stray(node, where);
      });
      if (seenDt && !seenDd && lastDt) {
        const text = (lastDt.textContent || '').trim()
          .slice(0, 40);
        findings.push({type: 'definition-list',
          severity: 'major',
          detail: '<dt> inside <' + where + '> has no <dd> ' +
            'description after it, so a screen reader announces ' +
            'a term with nothing paired to it; add its ' +
            'description, or move the term outside the <dl>' +
            (text ? ': "' + text + '"' : ''),
          element: 'dt', px: 0});
      } else if (container !== el && counted === 0) {
        findings.push({type: 'definition-list',
          severity: 'major',
          detail: 'empty <div> sits inside <dl> where a <dt> ' +
            'and <dd> group belongs, so a screen reader may ' +
            'announce a group with no term or description; ' +
            'put the group inside it, or remove the wrapper',
          element: 'div', px: 0});
      }
    };
    checkGroup(el, 'dl');
  });
  // Scope attribute: scope tells a screen reader which row or
  // column a header cell labels, but only on a <th> and only
  // with the values row, col, rowgroup or colgroup (the axe
  // scope-attr-valid rule, a best practice supporting WCAG
  // 1.3.1). scope="column" on a <th>, or scope on a <td> or
  // any other element, is ignored, so data cells may be
  // announced with no header or the wrong one. Hidden and
  // aria-hidden elements are out of scope. One finding per
  // misused scope attribute.
  document.querySelectorAll('[scope]').forEach(el => {
    if (el.closest('[aria-hidden="true"]')) return;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' ||
        cs.visibility === 'collapse') return;
    const tag = el.tagName.toLowerCase();
    const value = (el.getAttribute('scope') || '').trim()
      .toLowerCase();
    const text = (el.textContent || '').trim().slice(0, 40);
    if (tag !== 'th') {
      findings.push({type: 'scope-attr-valid', severity: 'minor',
        detail: 'scope="' + value + '" sits on a <' + tag +
          '> instead of a <th>, so a screen reader ignores it ' +
          'and may announce table cells with no header; move ' +
          'scope to the header cell, or remove it' +
          (text ? ': "' + text + '"' : ''),
        element: tag, px: 0});
    } else if (!['row', 'col', 'rowgroup', 'colgroup']
        .includes(value)) {
      findings.push({type: 'scope-attr-valid', severity: 'minor',
        detail: '<th> has scope="' + value + '", which is not ' +
          'row, col, rowgroup or colgroup, so a screen reader ' +
          'ignores it and may announce data cells with no ' +
          'header; use scope="col" for a column header or ' +
          'scope="row" for a row header' +
          (text ? ': "' + text + '"' : ''),
        element: tag, px: 0});
    }
  });
  // Headers attribute: in a complex table a cell's headers
  // attribute lists the ids of the header cells that describe
  // it, and a screen reader reads those headers aloud (the axe
  // td-headers-attr rule, WCAG 1.3.1). Every id must belong to
  // a <th> in the same table: an id that is missing, mistyped,
  // on a <td>, on the cell itself, or in another table gives
  // the screen reader nothing, or the wrong thing, to read.
  // Hidden and aria-hidden cells are out of scope. One finding
  // per cell, naming the ids that do not resolve.
  document.querySelectorAll('td[headers], th[headers]')
      .forEach(el => {
    if (el.closest('[aria-hidden="true"]')) return;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' ||
        cs.visibility === 'collapse') return;
    const table = el.closest('table');
    const headerIds = new Set();
    if (table) {
      table.querySelectorAll('th[id]').forEach(th => {
        if (th !== el && th.closest('table') === table) {
          headerIds.add(th.id);
        }
      });
    }
    const ids = (el.getAttribute('headers') || '')
      .split(/\s+/).filter(Boolean);
    const bad = ids.filter(id => !headerIds.has(id));
    if (!ids.length || bad.length) {
      const tag = el.tagName.toLowerCase();
      const text = (el.textContent || '').trim().slice(0, 40);
      findings.push({type: 'td-headers-attr', severity: 'major',
        detail: '<' + tag + '> has headers="' +
          ids.join(' ') + '", but ' +
          (!ids.length ? 'it names no header cell'
            : bad.map(id => '"' + id + '"').join(', ') +
              (bad.length === 1 ? ' is' : ' are') +
              ' not the id of a <th> in the same table') +
          ', so a screen reader cannot announce the right ' +
          'headers for this cell; point headers at the id of ' +
          'each <th> in this table, or use scope on the ' +
          'header cells instead' +
          (text ? ': "' + text + '"' : ''),
        element: tag, px: 0});
    }
  });
  // Header cells with no data: a <th> labels the data cells in
  // its row or column, so a header with no <td> in either
  // direction describes nothing (the axe th-has-data-cells
  // rule, WCAG 1.3.1). Marking every cell <th> to make a
  // table bold, or leaving a header for a column that was
  // emptied, is the usual cause. scope narrows the direction
  // (col/colgroup look down the column, row/rowgroup across
  // the row), colspan and rowspan widen it, and a cell naming
  // the header in its headers attribute counts wherever it
  // sits. Hidden and aria-hidden headers, headers whose role
  // overrides their header semantics, and layout tables
  // (role="presentation"/"none") are out of scope. One
  // finding per orphaned header.
  const cellVisible = el => {
    if (el.closest('[aria-hidden="true"]')) return false;
    const cs = getComputedStyle(el);
    return cs.display !== 'none' &&
      cs.visibility !== 'hidden' &&
      cs.visibility !== 'collapse';
  };
  document.querySelectorAll('table').forEach(table => {
    const tableRole = (table.getAttribute('role') || '')
      .trim().toLowerCase();
    if (tableRole === 'presentation' || tableRole === 'none') {
      return;
    }
    if (!cellVisible(table)) return;
    const rows = [...table.querySelectorAll('tr')]
      .filter(tr => tr.closest('table') === table);
    const cells = [];
    const occupied = new Set();
    rows.forEach((tr, r) => {
      let c = 0;
      [...tr.children]
        .filter(el => ['th', 'td']
          .includes(el.tagName.toLowerCase()))
        .forEach(el => {
          while (occupied.has(r + ',' + c)) c++;
          const span = (name, max) => {
            const n = parseInt(el.getAttribute(name), 10);
            return Number.isFinite(n) && n > 0
              ? Math.min(n, max) : 1;
          };
          const cell = {el, tag: el.tagName.toLowerCase(),
            r, c, rowspan: span('rowspan', 65534),
            colspan: span('colspan', 1000)};
          for (let dr = 0; dr < cell.rowspan; dr++) {
            for (let dc = 0; dc < cell.colspan; dc++) {
              occupied.add((r + dr) + ',' + (c + dc));
            }
          }
          cells.push(cell);
          c += cell.colspan;
        });
    });
    const dataCells = cells.filter(cell => {
      if (cell.tag !== 'td' || !cellVisible(cell.el)) {
        return false;
      }
      const role = (cell.el.getAttribute('role') || '')
        .trim().toLowerCase();
      return role !== 'presentation' && role !== 'none';
    });
    cells.filter(cell => cell.tag === 'th').forEach(head => {
      const role = (head.el.getAttribute('role') || '')
        .trim().toLowerCase();
      if (role && role !== 'columnheader' &&
          role !== 'rowheader') return;
      if (!cellVisible(head.el)) return;
      const scope = (head.el.getAttribute('scope') || '')
        .trim().toLowerCase();
      const lookDown = scope !== 'row' && scope !== 'rowgroup';
      const lookAcross = scope !== 'col' &&
        scope !== 'colgroup';
      const overlaps = (a, aSpan, b, bSpan) =>
        a < b + bSpan && b < a + aSpan;
      const hasData = dataCells.some(cell =>
        (lookDown && overlaps(head.c, head.colspan,
            cell.c, cell.colspan)) ||
        (lookAcross && overlaps(head.r, head.rowspan,
            cell.r, cell.rowspan)) ||
        (head.el.id && (cell.el.getAttribute('headers') || '')
          .split(/\s+/).includes(head.el.id)));
      if (!hasData) {
        const text = (head.el.textContent || '').trim()
          .slice(0, 40);
        findings.push({type: 'th-has-data-cells',
          severity: 'major',
          detail: '<th> has no <td> data cell in the ' +
            (scope === 'col' || scope === 'colgroup'
              ? 'column'
              : scope === 'row' || scope === 'rowgroup'
                ? 'row' : 'row or column') +
            ' it heads, so a screen reader announces a ' +
            'header that describes nothing; add the data ' +
            'cells, change the header to a <td> if it is ' +
            'really data, or remove it' +
            (text ? ': "' + text + '"' : ''),
          element: 'th', px: 0});
      }
    });
  });
  // Language of parts: a lang attribute on an element inside
  // the page marks that passage as a different language, so a
  // screen reader switches voice and pronunciation for it; a
  // malformed value such as "english" or "fr_FR" (the axe
  // valid-lang rule, WCAG 3.1.2) cannot be used, and the
  // passage is read with the page language instead. The
  // <html> element itself is covered by the html-lang check
  // above. An empty lang="" means the language is unknown,
  // which is a deliberate marker, so it passes, as do hidden
  // and aria-hidden elements, which are never announced.
  // Whether a well-formed tag matches the actual passage
  // language cannot be judged automatically, so that is left
  // alone. One finding per element.
  document.querySelectorAll('*').forEach(el => {
    if (!el.hasAttribute('lang') &&
        !el.hasAttribute('xml:lang')) return;
    if (el === doc) return;
    const value = ([el.getAttribute('lang'),
      el.getAttribute('xml:lang')]
      .find(v => v && v.trim()) || '').trim();
    if (!value) return;
    if (/^[a-zA-Z]{2,3}(-[a-zA-Z0-9]{2,8})*$/.test(value)) return;
    if (el.closest('[aria-hidden="true"]')) return;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' ||
        cs.visibility === 'collapse') return;
    const tag = el.tagName.toLowerCase();
    const text = (el.textContent || '').trim().slice(0, 40);
    findings.push({type: 'valid-lang', severity: 'major',
      detail: '<' + tag + ' lang="' + value.slice(0, 40) +
        '"> is not a valid BCP 47 language tag, so a screen ' +
        'reader cannot switch voice for this passage and ' +
        'reads it in the page language; use a code such as ' +
        '"fr" or "fr-FR"' + (text ? ': "' + text + '"' : ''),
      element: tag, px: 0});
  });
  // SVG image alt: an <svg> given role="img" (or the graphics
  // roles) is announced as one picture, so with no accessible
  // name a screen reader says just "image" or skips a chart,
  // logo or meaningful icon entirely (the axe svg-img-alt
  // rule, WCAG 1.1.1). Unlike <img> there is no alt attribute:
  // the name comes from aria-label, aria-labelledby pointing
  // at real text, or a <title> element that is a direct child
  // of the <svg> (one nested in a <g> is not read as the
  // name). An svg with no such role is decorative by default
  // and passes, as do hidden and aria-hidden svgs. One
  // finding per element.
  document.querySelectorAll('svg').forEach(el => {
    const role = (el.getAttribute('role') || '').trim()
      .toLowerCase().split(/\s+/)[0];
    if (!['img', 'graphics-document', 'graphics-symbol']
        .includes(role)) return;
    if ((el.getAttribute('aria-label') || '').trim()) return;
    const labelledby = (el.getAttribute('aria-labelledby') || '')
      .trim().split(/\s+/).filter(Boolean);
    if (labelledby.some(id => {
      const target = document.getElementById(id);
      return target && (target.textContent || '').trim();
    })) return;
    const title = [...el.children].find(child =>
      child.tagName.toLowerCase() === 'title' &&
      (child.textContent || '').trim());
    if (title) return;
    if (el.closest('[hidden]')) return;
    if (el.closest('[aria-hidden="true"]')) return;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' ||
        cs.visibility === 'collapse') return;
    const r = el.getBoundingClientRect();
    if (r.width === 0 || r.height === 0) return;
    findings.push({type: 'svg-img-alt', severity: 'major',
      detail: '<svg role="' + role + '"> has no accessible ' +
        'name, so a screen reader announces just "image" ' +
        'or skips it; add an aria-label, an aria-labelledby ' +
        'pointing at text, or a <title> child inside the ' +
        '<svg>, or drop the role and add aria-hidden="true" ' +
        'if it is decorative',
      element: 'svg', px: 0});
  });
  // Scrollable region focusable: a box with overflow auto or
  // scroll whose content is taller or wider than the box can be
  // scrolled with a mouse wheel, touch or scrollbar, but a
  // keyboard user can only scroll it once it (or something in
  // it) has focus (the axe scrollable-region-focusable rule,
  // WCAG 2.1.1). A code block, wide table wrapper or chat log
  // with plain text inside and no tabindex is the usual case:
  // everything past the visible edge is unreachable by Tab and
  // arrow keys, notably in Safari, which does not put scrollable
  // divs in the tab order by itself. The fix is tabindex="0" on
  // the region (with a role and name if its purpose is not
  // obvious). A region that does not actually overflow, one
  // that is itself tabbable, and one containing a tabbable
  // control pass, as do hidden and aria-hidden regions. The
  // page itself is not a region here. One finding per region.
  const tabbable = el => {
    if (el.disabled) return false;
    if ((el.getAttribute('type') || '').toLowerCase() === 'hidden')
      return false;
    const tab = (el.getAttribute('tabindex') || '').trim();
    if (/^[+-]?\\d+$/.test(tab)) {
      if (parseInt(tab, 10) < 0) return false;
    } else if (!el.matches(
        'a[href], button, input, select, textarea, summary, ' +
        'iframe, audio[controls], video[controls]') &&
        !(el.hasAttribute('contenteditable') &&
          el.getAttribute('contenteditable') !== 'false')) {
      return false;
    }
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' ||
        cs.visibility === 'collapse') return false;
    return !(el.checkVisibility &&
      !el.checkVisibility({checkVisibilityCSS: true}));
  };
  document.querySelectorAll('body *').forEach(el => {
    const cs = getComputedStyle(el);
    const scrollY = (cs.overflowY === 'auto' ||
        cs.overflowY === 'scroll') &&
      el.scrollHeight > el.clientHeight + 1;
    const scrollX = (cs.overflowX === 'auto' ||
        cs.overflowX === 'scroll') &&
      el.scrollWidth > el.clientWidth + 1;
    if (!scrollX && !scrollY) return;
    if (el.closest('[aria-hidden="true"]')) return;
    if (cs.display === 'none' || cs.visibility === 'hidden' ||
        cs.visibility === 'collapse') return;
    const r = el.getBoundingClientRect();
    if (r.width === 0 || r.height === 0) return;
    if (tabbable(el)) return;
    const inner = el.querySelectorAll(
      'a[href], button, input, select, textarea, summary, ' +
      'iframe, audio[controls], video[controls], ' +
      '[contenteditable], [tabindex]');
    if (Array.from(inner).some(tabbable)) return;
    const tag = el.tagName.toLowerCase();
    const cls = (typeof el.className === 'string' ?
      el.className.split(' ')[0] : '');
    const text = (el.textContent || '').trim()
      .replace(/\\s+/g, ' ').slice(0, 40);
    findings.push({type: 'scrollable-region-focusable',
      severity: 'major',
      detail: '<' + tag + (cls ? '.' + cls : '') + '> scrolls ' +
        (scrollX && scrollY ? 'sideways and down' :
          scrollX ? 'sideways' : 'down') +
        ' but cannot be reached with the Tab key, so a ' +
        'keyboard user cannot scroll to the hidden content; ' +
        'add tabindex="0" to the scrollable region' +
        (text ? ': "' + text + '"' : ''),
      element: tag, px: 0});
  });
  // Object alt: an <object data="..."> embeds a PDF, SVG or
  // other file as one thing, so with no accessible name a
  // screen reader announces just "object" or skips it (the
  // axe object-alt rule, WCAG 1.1.1). The name comes from
  // aria-label, aria-labelledby pointing at real text, or a
  // title attribute. Fallback text between the tags alone
  // does not name it: it only renders when the embed fails
  // to load, and assistive technology does not read it as
  // the name while the embed is showing, so keep it as the
  // loading-failure message and add a name as well. An
  // object with no data renders its fallback as ordinary
  // page content and passes, as do role="presentation" or
  // "none", hidden and aria-hidden objects. One finding per
  // element.
  document.querySelectorAll('object').forEach(el => {
    const data = (el.getAttribute('data') || '').trim();
    if (!data) return;
    const role = (el.getAttribute('role') || '').trim()
      .toLowerCase().split(/\s+/)[0];
    if (role === 'presentation' || role === 'none') return;
    if ((el.getAttribute('aria-label') || '').trim()) return;
    const labelledby = (el.getAttribute('aria-labelledby') || '')
      .trim().split(/\s+/).filter(Boolean);
    if (labelledby.some(id => {
      const target = document.getElementById(id);
      return target && (target.textContent || '').trim();
    })) return;
    if ((el.getAttribute('title') || '').trim()) return;
    if (el.closest('[hidden]')) return;
    if (el.closest('[aria-hidden="true"]')) return;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' ||
        cs.visibility === 'collapse') return;
    const r = el.getBoundingClientRect();
    if (r.width === 0 || r.height === 0) return;
    findings.push({type: 'object-alt', severity: 'major',
      detail: '<object data="' + data.slice(0, 60) +
        '"> has no accessible name, so a screen reader ' +
        'announces just "object" or skips the embed; add ' +
        'an aria-label, an aria-labelledby pointing at ' +
        'text, or a title naming what is embedded ' +
        '(fallback text alone does not name it)',
      element: 'object', px: 0});
  });
  // Area alt: each clickable <area href> in an image map is
  // a link whose only label is its text alternative, so with
  // none a screen reader announces the href or nothing and
  // the destination is a guess (the axe area-alt rule, WCAG
  // 1.1.1 and 2.4.4). The name comes from a non-empty alt
  // (the preferred fix, written as link text naming the
  // destination, not the shape), aria-label, aria-labelledby
  // pointing at real text, or a title. An empty alt does not
  // pass here, unlike a decorative <img>: the area is still
  // a focusable link, so a region that is not meant to be a
  // link should lose its href instead. An area with no href
  // is not active and passes, as does one outside a <map>,
  // where it renders nothing, and hidden or aria-hidden
  // maps. The <area> itself has no layout box, so there is
  // no size or display check on it. One finding per area.
  document.querySelectorAll('map area[href]').forEach(el => {
    if ((el.getAttribute('alt') || '').trim()) return;
    if ((el.getAttribute('aria-label') || '').trim()) return;
    const labelledby = (el.getAttribute('aria-labelledby') || '')
      .trim().split(/\s+/).filter(Boolean);
    if (labelledby.some(id => {
      const target = document.getElementById(id);
      return target && (target.textContent || '').trim();
    })) return;
    if ((el.getAttribute('title') || '').trim()) return;
    if (el.closest('[hidden]')) return;
    if (el.closest('[aria-hidden="true"]')) return;
    const href = (el.getAttribute('href') || '').trim();
    findings.push({type: 'area-alt', severity: 'major',
      detail: '<area href="' + href.slice(0, 60) +
        '"> in an image map has no alternative text, so a ' +
        'screen reader cannot name where this part of the ' +
        'picture leads; add an alt naming the destination ' +
        '(an empty alt does not pass while the area is ' +
        'still a link), or remove the href if the region ' +
        'is not meant to be one',
      element: 'area', px: 0});
  });
  // Input button name: an <input type="button">, submit or
  // reset is a button whose name is its value, so with no
  // name a screen reader announces just "button" and a
  // voice-control user cannot say what to press (the axe
  // input-button-name rule, WCAG 4.1.2). The name comes from
  // a non-empty value (the preferred fix, since it is also
  // the visible text), aria-label, aria-labelledby pointing
  // at real text, or a title. A submit or reset with no
  // value attribute at all passes: the browser supplies its
  // default "Submit" or "Reset" text. An empty value
  // overrides that default and flags, as does a type=button
  // with no value, which has no default. The form-label and
  // control-name checks skip these inputs, so this is the
  // only check that names them. role="presentation"/"none",
  // hidden and aria-hidden inputs pass. One finding per
  // element.
  document.querySelectorAll(
      'input[type="button"], input[type="submit"], ' +
      'input[type="reset"]').forEach(el => {
    const type = (el.getAttribute('type') || '').toLowerCase();
    const role = (el.getAttribute('role') || '').trim()
      .toLowerCase().split(/\s+/)[0];
    if (role === 'presentation' || role === 'none') return;
    if ((el.getAttribute('value') || '').trim()) return;
    if (type !== 'button' && !el.hasAttribute('value')) return;
    if ((el.getAttribute('aria-label') || '').trim()) return;
    const labelledby = (el.getAttribute('aria-labelledby') || '')
      .trim().split(/\s+/).filter(Boolean);
    if (labelledby.some(id => {
      const target = document.getElementById(id);
      return target && (target.textContent || '').trim();
    })) return;
    if ((el.getAttribute('title') || '').trim()) return;
    if (el.closest('[hidden]')) return;
    if (el.closest('[aria-hidden="true"]')) return;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' ||
        cs.visibility === 'collapse') return;
    const r = el.getBoundingClientRect();
    if (r.width === 0 || r.height === 0) return;
    findings.push({type: 'input-button-name', severity: 'major',
      detail: '<input type="' + type + '"> has no accessible ' +
        'name, so a screen reader announces just "button"; ' +
        'set its value to what pressing it does (an empty ' +
        'value overrides the browser default on submit and ' +
        'reset), or add an aria-label for an icon-only button',
      element: 'input', px: 0});
  });
  // Role img alt: an element given role="img" (an icon font,
  // emoji, star rating or background-image div) is announced
  // as one picture and its children are presentational, so
  // with no accessible name a screen reader says just
  // "image" or skips it (the axe role-img-alt rule, WCAG
  // 1.1.1). The name comes from aria-label, aria-labelledby
  // pointing at real text, or a title. Text inside does not
  // name it, and neither does an alt attribute on a div or
  // span, where alt is not valid. Native <img> and <svg>
  // are covered by the image-alt and svg-img-alt checks,
  // and <object> by object-alt, so they pass here to avoid
  // double reporting. Hidden and aria-hidden elements pass;
  // a decorative icon should drop the role and use
  // aria-hidden="true" instead. One finding per element.
  document.querySelectorAll('[role]').forEach(el => {
    const role = (el.getAttribute('role') || '').trim()
      .toLowerCase().split(/\s+/)[0];
    if (role !== 'img') return;
    const tag = el.tagName.toLowerCase();
    if (['img', 'svg', 'object', 'area', 'input']
        .includes(tag)) return;
    if ((el.getAttribute('aria-label') || '').trim()) return;
    const labelledby = (el.getAttribute('aria-labelledby') || '')
      .trim().split(/\s+/).filter(Boolean);
    if (labelledby.some(id => {
      const target = document.getElementById(id);
      return target && (target.textContent || '').trim();
    })) return;
    if ((el.getAttribute('title') || '').trim()) return;
    if (el.closest('[hidden]')) return;
    if (el.closest('[aria-hidden="true"]')) return;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' ||
        cs.visibility === 'collapse') return;
    const r = el.getBoundingClientRect();
    if (r.width === 0 || r.height === 0) return;
    findings.push({type: 'role-img-alt', severity: 'major',
      detail: '<' + tag + ' role="img"> has no accessible ' +
        'name, so a screen reader announces just "image" ' +
        'or skips it (text inside and an alt attribute on ' +
        'a non-image element do not name it); add an ' +
        'aria-label naming what it shows, or drop the role ' +
        'and add aria-hidden="true" if it is decorative',
      element: tag, px: 0});
  });
  // Accesskeys: an accesskey is a keyboard shortcut to one
  // element, so two visible elements sharing a key make the
  // shortcut unpredictable: browsers variously activate the
  // first, the last, or only move focus between them, and a
  // keyboard user may never reach the one they wanted (the
  // axe accesskeys rule, a best practice supporting WCAG
  // 2.1.1). Keys compare case-insensitively, so "s" and "S"
  // clash, and the attribute may list several fallback keys
  // separated by spaces, each of which must be unique across
  // the page; repeats within one element are harmless. A
  // hidden element is skipped, as in axe, though its key can
  // still fire, so removing stale shortcuts is safer. An
  // aria-hidden element still counts: the shortcut works
  // even though assistive technology does not announce it.
  // One finding per duplicated key.
  const accesskeyOwners = new Map();
  document.querySelectorAll('[accesskey]').forEach(el => {
    if (el.closest('[hidden]')) return;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' ||
        cs.visibility === 'collapse') return;
    if (el.getClientRects().length === 0) return;
    const keys = new Set((el.getAttribute('accesskey') || '')
      .trim().split(/\s+/).filter(Boolean)
      .map(key => key.toUpperCase()));
    keys.forEach(key => {
      if (!accesskeyOwners.has(key)) accesskeyOwners.set(key, []);
      accesskeyOwners.get(key).push(el);
    });
  });
  accesskeyOwners.forEach((owners, key) => {
    if (owners.length < 2) return;
    const names = owners.map(el => {
      const text = (el.textContent || el.value ||
        el.getAttribute('aria-label') || '').trim()
        .replace(/\s+/g, ' ').slice(0, 30);
      return '<' + el.tagName.toLowerCase() + '>' +
        (text ? ' "' + text + '"' : '');
    });
    findings.push({type: 'accesskeys', severity: 'major',
      detail: 'accesskey "' + key + '" is shared by ' +
        owners.length + ' elements (' + names.join(', ') +
        '), so the keyboard shortcut is unpredictable and ' +
        'may never reach the one a keyboard user wants; ' +
        'give each element its own key, or remove the ' +
        'accesskey attributes',
      element: owners[0].tagName.toLowerCase(), px: 0});
  });
  // Aria valid attr: browsers only act on aria-* names that
  // exist in WAI-ARIA, so a misspelling such as
  // aria-labeledby or aria-lable is silently ignored and the
  // label, state or relationship it was meant to set never
  // reaches assistive technology (the axe aria-valid-attr
  // rule, WCAG 4.1.2). The valid list is the WAI-ARIA 1.2
  // states and properties plus the 1.3 additions already in
  // use (braillelabel, brailleroledescription, colindextext,
  // description, rowindextext) and the deprecated but real
  // dropeffect and grabbed, which are not misspellings. A
  // close match within two edits is suggested, since a typo
  // is the usual cause; an invented attribute with no close
  // match is named without a suggestion. Hidden and
  // aria-hidden elements are skipped, as in the other
  // checks. One finding per element, naming every unknown
  // attribute on it.
  const validAriaAttrs = new Set([
    'aria-activedescendant', 'aria-atomic',
    'aria-autocomplete', 'aria-braillelabel',
    'aria-brailleroledescription', 'aria-busy',
    'aria-checked', 'aria-colcount', 'aria-colindex',
    'aria-colindextext', 'aria-colspan', 'aria-controls',
    'aria-current', 'aria-describedby', 'aria-description',
    'aria-details', 'aria-disabled', 'aria-dropeffect',
    'aria-errormessage', 'aria-expanded', 'aria-flowto',
    'aria-grabbed', 'aria-haspopup', 'aria-hidden',
    'aria-invalid', 'aria-keyshortcuts', 'aria-label',
    'aria-labelledby', 'aria-level', 'aria-live',
    'aria-modal', 'aria-multiline', 'aria-multiselectable',
    'aria-orientation', 'aria-owns', 'aria-placeholder',
    'aria-posinset', 'aria-pressed', 'aria-readonly',
    'aria-relevant', 'aria-required', 'aria-roledescription',
    'aria-rowcount', 'aria-rowindex', 'aria-rowindextext',
    'aria-rowspan', 'aria-selected', 'aria-setsize',
    'aria-sort', 'aria-valuemax', 'aria-valuemin',
    'aria-valuenow', 'aria-valuetext']);
  const editDistance = (a, b) => {
    const row = Array.from({length: b.length + 1},
      (_, i) => i);
    for (let i = 1; i <= a.length; i++) {
      let prev = row[0];
      row[0] = i;
      for (let j = 1; j <= b.length; j++) {
        const cur = row[j];
        row[j] = Math.min(row[j] + 1, row[j - 1] + 1,
          prev + (a[i - 1] === b[j - 1] ? 0 : 1));
        prev = cur;
      }
    }
    return row[b.length];
  };
  document.querySelectorAll('*').forEach(el => {
    const unknown = [...el.attributes]
      .map(attr => attr.name.toLowerCase())
      .filter(name => name.startsWith('aria-') &&
        !validAriaAttrs.has(name));
    if (!unknown.length) return;
    if (el.closest('[hidden]')) return;
    if (el.closest('[aria-hidden="true"]')) return;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' ||
        cs.visibility === 'collapse') return;
    if (el.getClientRects().length === 0) return;
    const tag = el.tagName.toLowerCase();
    const named = unknown.map(name => {
      let best = null;
      let bestDistance = 3;
      validAriaAttrs.forEach(valid => {
        const distance = editDistance(name, valid);
        if (distance < bestDistance) {
          bestDistance = distance;
          best = valid;
        }
      });
      return name + (best ? ' (did you mean ' + best + '?)'
        : '');
    });
    findings.push({type: 'aria-valid-attr', severity: 'major',
      detail: '<' + tag + '> uses unknown ARIA attribute' +
        (unknown.length > 1 ? 's ' : ' ') + named.join(', ') +
        ', which browsers ignore, so the label, state or ' +
        'relationship it was meant to set never reaches ' +
        'assistive technology; correct the spelling to a ' +
        'real WAI-ARIA attribute, or remove it',
      element: tag, px: 0});
  });
  // Aria valid attr value: a correctly named aria-* attribute
  // still does nothing when its value is not one its type
  // accepts, so aria-expanded="yes" or aria-current="active"
  // silently loses the state it was meant to announce (the
  // axe aria-valid-attr-value rule, WCAG 4.1.2). Each typed
  // attribute is checked against its WAI-ARIA value type:
  // booleans, booleans that also accept undefined, tristates,
  // single tokens, token lists, integers and numbers. Values
  // are trimmed and lowercased first, as browsers match these
  // tokens case-insensitively. Free-text attributes (label,
  // valuetext, ...) and ID references (labelledby, controls,
  // ...) are not checked here: a referenced element may be
  // rendered after this scan, so a missing id is not proof
  // of a mistake. Hidden and aria-hidden elements are
  // skipped, as in the other checks, but an invalid
  // aria-hidden value itself is still caught, since it does
  // not hide anything. One finding per element, naming every
  // bad attribute, the value found and what was expected.
  const ariaValueTypes = {
    'aria-atomic': ['true', 'false'],
    'aria-busy': ['true', 'false'],
    'aria-disabled': ['true', 'false'],
    'aria-modal': ['true', 'false'],
    'aria-multiline': ['true', 'false'],
    'aria-multiselectable': ['true', 'false'],
    'aria-readonly': ['true', 'false'],
    'aria-required': ['true', 'false'],
    'aria-expanded': ['true', 'false', 'undefined', ''],
    'aria-grabbed': ['true', 'false', 'undefined', ''],
    'aria-hidden': ['true', 'false', 'undefined', ''],
    'aria-selected': ['true', 'false', 'undefined', ''],
    'aria-checked': ['true', 'false', 'mixed', 'undefined'],
    'aria-pressed': ['true', 'false', 'mixed', 'undefined'],
    'aria-autocomplete': ['inline', 'list', 'both', 'none'],
    'aria-current': ['page', 'step', 'location', 'date',
      'time', 'true', 'false'],
    'aria-haspopup': ['false', 'true', 'menu', 'listbox',
      'tree', 'grid', 'dialog'],
    'aria-invalid': ['grammar', 'false', 'spelling', 'true'],
    'aria-live': ['assertive', 'off', 'polite'],
    'aria-orientation': ['horizontal', 'undefined',
      'vertical'],
    'aria-sort': ['ascending', 'descending', 'none',
      'other']};
  const ariaTokenLists = {
    'aria-dropeffect': ['copy', 'execute', 'link', 'move',
      'none', 'popup'],
    'aria-relevant': ['additions', 'all', 'removals',
      'text']};
  const ariaIntegers = {
    'aria-colcount': -1, 'aria-colindex': 1,
    'aria-colspan': 1, 'aria-level': 1, 'aria-posinset': 1,
    'aria-rowcount': -1, 'aria-rowindex': 1,
    'aria-rowspan': 1, 'aria-setsize': -1};
  const ariaNumbers = new Set(['aria-valuemax',
    'aria-valuemin', 'aria-valuenow']);
  document.querySelectorAll('*').forEach(el => {
    const bad = [];
    [...el.attributes].forEach(attr => {
      const name = attr.name.toLowerCase();
      const value = attr.value.trim().toLowerCase();
      if (ariaValueTypes[name]) {
        const allowed = ariaValueTypes[name];
        if (!allowed.includes(value)) {
          bad.push(name + '="' + attr.value + '" (expected ' +
            allowed.filter(v => v).join(', ') + ')');
        }
      } else if (ariaTokenLists[name]) {
        const allowed = ariaTokenLists[name];
        const tokens = value.split(/\\s+/).filter(Boolean);
        if (!tokens.length ||
            tokens.some(t => !allowed.includes(t))) {
          bad.push(name + '="' + attr.value + '" (expected ' +
            'one or more of ' + allowed.join(', ') + ')');
        }
      } else if (name in ariaIntegers) {
        const min = ariaIntegers[name];
        const num = /^-?\\d+$/.test(value) ?
          parseInt(value, 10) : NaN;
        if (!(num >= min) || num === 0) {
          bad.push(name + '="' + attr.value + '" (expected ' +
            'a whole number' +
            (min === 1 ? ' of 1 or more' :
              ', -1 or 1 or more') + ')');
        }
      } else if (ariaNumbers.has(name)) {
        if (value !== '' &&
            !/^-?(\\d+\\.?\\d*|\\.\\d+)$/.test(value)) {
          bad.push(name + '="' + attr.value +
            '" (expected a number)');
        }
      }
    });
    if (!bad.length) return;
    if (el.closest('[hidden]')) return;
    if (el.closest('[aria-hidden="true"]')) return;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' ||
        cs.visibility === 'collapse') return;
    if (el.getClientRects().length === 0) return;
    const tag = el.tagName.toLowerCase();
    findings.push({type: 'aria-valid-attr-value',
      severity: 'major',
      detail: '<' + tag + '> has invalid ARIA attribute ' +
        'value' + (bad.length > 1 ? 's ' : ' ') +
        bad.join(', ') + ', which assistive technology ' +
        'ignores, so the state it was meant to announce ' +
        'never reaches the user; use one of the values ' +
        'the attribute accepts',
      element: tag, px: 0});
  });
  // Aria roles: the role attribute only changes how assistive
  // technology announces an element when its value is a real
  // WAI-ARIA role, so a misspelling such as role="buton" or
  // an invented role="card" is silently ignored and the
  // element keeps its native (often generic) semantics (the
  // axe aria-roles rule, WCAG 4.1.2). Abstract roles such as
  // "widget" or "landmark" are for the spec's own class
  // hierarchy and must not be used by authors, so they flag
  // too. The valid list is the concrete WAI-ARIA 1.2 roles,
  // the 1.3 additions already in use (comment, mark,
  // suggestion), the graphics roles, and the Digital
  // Publishing doc-* roles. A role list may name fallbacks
  // (role="switch checkbox"); every token must be valid.
  // A close match within two edits is suggested, since a
  // typo is the usual cause. Hidden and aria-hidden
  // elements are skipped, as in the other checks. One
  // finding per element, naming every unknown role on it.
  const validRoles = new Set([
    'alert', 'alertdialog', 'application', 'article',
    'banner', 'button', 'cell', 'checkbox', 'code',
    'columnheader', 'combobox', 'comment', 'complementary',
    'contentinfo', 'definition', 'deletion', 'dialog',
    'directory', 'document', 'emphasis', 'feed', 'figure',
    'form', 'generic', 'graphics-document',
    'graphics-object', 'graphics-symbol', 'grid',
    'gridcell', 'group', 'heading', 'img', 'insertion',
    'link', 'list', 'listbox', 'listitem', 'log', 'main',
    'mark', 'marquee', 'math', 'menu', 'menubar',
    'menuitem', 'menuitemcheckbox', 'menuitemradio',
    'navigation', 'none', 'note', 'option', 'paragraph',
    'presentation', 'progressbar', 'radio', 'radiogroup',
    'region', 'row', 'rowgroup', 'rowheader', 'scrollbar',
    'search', 'searchbox', 'separator', 'slider',
    'spinbutton', 'status', 'strong', 'subscript',
    'suggestion', 'superscript', 'switch', 'tab', 'table',
    'tablist', 'tabpanel', 'term', 'textbox', 'time',
    'timer', 'toolbar', 'tooltip', 'tree', 'treegrid',
    'treeitem',
    'doc-abstract', 'doc-acknowledgments', 'doc-afterword',
    'doc-appendix', 'doc-backlink', 'doc-biblioentry',
    'doc-bibliography', 'doc-biblioref', 'doc-chapter',
    'doc-colophon', 'doc-conclusion', 'doc-cover',
    'doc-credit', 'doc-credits', 'doc-dedication',
    'doc-endnote', 'doc-endnotes', 'doc-epigraph',
    'doc-epilogue', 'doc-errata', 'doc-example',
    'doc-footnote', 'doc-foreword', 'doc-glossary',
    'doc-glossref', 'doc-index', 'doc-introduction',
    'doc-noteref', 'doc-notice', 'doc-pagebreak',
    'doc-pagefooter', 'doc-pageheader', 'doc-pagelist',
    'doc-part', 'doc-preface', 'doc-prologue',
    'doc-pullquote', 'doc-qna', 'doc-subtitle', 'doc-tip',
    'doc-toc']);
  const abstractRoles = new Set(['command', 'composite',
    'input', 'landmark', 'range', 'roletype', 'section',
    'sectionhead', 'select', 'structure', 'widget',
    'window']);
  document.querySelectorAll('[role]').forEach(el => {
    const tokens = (el.getAttribute('role') || '')
      .trim().toLowerCase().split(/\\s+/).filter(Boolean);
    const unknown = tokens.filter(t => !validRoles.has(t));
    if (!unknown.length) return;
    if (el.closest('[hidden]')) return;
    if (el.closest('[aria-hidden="true"]')) return;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' ||
        cs.visibility === 'collapse') return;
    if (el.getClientRects().length === 0) return;
    const tag = el.tagName.toLowerCase();
    const named = unknown.map(name => {
      if (abstractRoles.has(name)) {
        return name + ' (an abstract role, not for authors)';
      }
      let best = null;
      let bestDistance = 3;
      validRoles.forEach(valid => {
        const distance = editDistance(name, valid);
        if (distance < bestDistance) {
          bestDistance = distance;
          best = valid;
        }
      });
      return name + (best ? ' (did you mean ' + best + '?)'
        : '');
    });
    findings.push({type: 'aria-roles', severity: 'major',
      detail: '<' + tag + '> uses unknown ARIA role' +
        (unknown.length > 1 ? 's ' : ' ') + named.join(', ') +
        ', which browsers ignore, so the element keeps its ' +
        'native semantics and is not announced as intended; ' +
        'use a real WAI-ARIA role, or remove the attribute ' +
        'and use the native element instead',
      element: tag, px: 0});
  });
  // Aria required attr: some widget roles only mean
  // anything with their state or value attached, so a
  // role="checkbox" with no aria-checked, a slider with no
  // aria-valuenow or a combobox with no aria-expanded is
  // announced as a control with no state (the axe
  // aria-required-attr rule, WCAG 4.1.2). Only the
  // context-independent requirements are checked: checked
  // for checkbox, radio, switch, menuitemcheckbox and
  // menuitemradio; valuenow for slider, scrollbar and a
  // focusable separator; controls for scrollbar, and for a
  // combobox only while it is expanded; expanded for
  // combobox; level for heading. A native element that
  // supplies the state itself passes without the attribute
  // (a real checkbox, radio or range input, an h1-h6, a
  // select or an input with a datalist), and a slider with
  // a meaningful aria-valuetext passes without valuenow,
  // as in axe. An empty value provides no state, so it
  // counts as missing. Hidden and aria-hidden elements
  // are skipped, as in the other checks. One finding per
  // element, naming every missing attribute.
  const requiredAttrs = {
    'checkbox': ['aria-checked'],
    'radio': ['aria-checked'],
    'switch': ['aria-checked'],
    'menuitemcheckbox': ['aria-checked'],
    'menuitemradio': ['aria-checked'],
    'slider': ['aria-valuenow'],
    'scrollbar': ['aria-controls', 'aria-valuenow'],
    'combobox': ['aria-expanded'],
    'heading': ['aria-level']};
  document.querySelectorAll('[role]').forEach(el => {
    const tokens = (el.getAttribute('role') || '')
      .trim().toLowerCase().split(/\s+/).filter(Boolean);
    const role = tokens.find(t => requiredAttrs[t] ||
      t === 'separator');
    if (!role) return;
    const tag = el.tagName.toLowerCase();
    const type = (el.getAttribute('type') || '').toLowerCase();
    if (role === 'checkbox' && tag === 'input' &&
        type === 'checkbox') return;
    if (role === 'radio' && tag === 'input' &&
        type === 'radio') return;
    if (role === 'switch' && tag === 'input' &&
        type === 'checkbox') return;
    if (role === 'slider' && tag === 'input' &&
        type === 'range') return;
    if (role === 'heading' && /^h[1-6]$/.test(tag)) return;
    if (role === 'combobox' && (tag === 'select' ||
        (tag === 'input' && el.hasAttribute('list')))) return;
    let required = requiredAttrs[role] || [];
    if (role === 'separator') {
      const tab = el.getAttribute('tabindex');
      if (tab === null || parseInt(tab, 10) < 0) return;
      required = ['aria-valuenow'];
    }
    if (role === 'combobox' &&
        (el.getAttribute('aria-expanded') || '')
          .trim().toLowerCase() === 'true') {
      required = [...required, 'aria-controls'];
    }
    const missing = required.filter(name => {
      const value = el.getAttribute(name);
      if (value !== null && value.trim() !== '') return false;
      if (name === 'aria-valuenow' && role === 'slider' &&
          (el.getAttribute('aria-valuetext') || '')
            .trim() !== '') return false;
      return true;
    });
    if (!missing.length) return;
    if (el.closest('[hidden]')) return;
    if (el.closest('[aria-hidden="true"]')) return;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' ||
        cs.visibility === 'collapse') return;
    if (el.getClientRects().length === 0) return;
    findings.push({type: 'aria-required-attr',
      severity: 'major',
      detail: '<' + tag + '> has role="' + role + '" but ' +
        'no ' + missing.join(' or ') + ', which that role ' +
        'requires, so assistive technology announces a ' +
        'control with no state or value; add ' +
        missing.join(' and ') + ' and keep it updated as ' +
        'the control changes, or use the native element ' +
        'that supplies the state itself',
      element: tag, px: 0});
  });
  // Aria required parent: some roles only mean anything
  // inside a particular container, so a role="tab" with no
  // tablist around it, an option outside a listbox or a
  // menuitem outside a menu is announced with no set size,
  // position or way to move between its peers (the axe
  // aria-required-parent rule, WCAG 1.3.1). Only explicit
  // roles are checked: a plain <li> outside a list is the
  // listitem check's job, and a plain <td> outside a row is
  // left to the browser's table fix-up. A parent counts by
  // explicit role or by native element (ul/ol/menu as list,
  // select as listbox, optgroup and fieldset as group,
  // table, thead/tbody/tfoot as rowgroup, tr as row),
  // unless an explicit role on that ancestor overrides its
  // native semantics. A group ancestor counts for the item
  // roles axe allows in one. An element named in a suitable
  // container's aria-owns counts as owned by it even when
  // it lives elsewhere in the DOM. Hidden and aria-hidden
  // elements are skipped, as in the other checks. One
  // finding per orphaned element.
  const requiredParents = {
    'listitem': ['list', 'group'],
    'option': ['listbox', 'group'],
    'tab': ['tablist'],
    'menuitem': ['menu', 'menubar', 'group'],
    'menuitemcheckbox': ['menu', 'menubar', 'group'],
    'menuitemradio': ['menu', 'menubar', 'group'],
    'treeitem': ['tree', 'group'],
    'row': ['grid', 'table', 'treegrid', 'rowgroup'],
    'rowgroup': ['grid', 'table', 'treegrid'],
    'cell': ['row'],
    'gridcell': ['row'],
    'columnheader': ['row'],
    'rowheader': ['row']};
  const nativeParentRoles = {
    'ul': 'list', 'ol': 'list', 'menu': 'list',
    'select': 'listbox', 'optgroup': 'group',
    'fieldset': 'group', 'table': 'table',
    'thead': 'rowgroup', 'tbody': 'rowgroup',
    'tfoot': 'rowgroup', 'tr': 'row'};
  const effectiveRoles = el => {
    const explicit = (el.getAttribute('role') || '')
      .trim().toLowerCase().split(/\s+/).filter(Boolean);
    if (explicit.length) return explicit;
    const native = nativeParentRoles[el.tagName.toLowerCase()];
    return native ? [native] : [];
  };
  document.querySelectorAll('[role]').forEach(el => {
    const tokens = (el.getAttribute('role') || '')
      .trim().toLowerCase().split(/\s+/).filter(Boolean);
    const role = tokens.find(t => requiredParents[t]);
    if (!role) return;
    const wanted = requiredParents[role];
    let owned = false;
    for (let node = el.parentElement; node && !owned;
         node = node.parentElement) {
      if (effectiveRoles(node).some(r => wanted.includes(r))) {
        owned = true;
      }
    }
    if (!owned && el.id) {
      document.querySelectorAll('[aria-owns]').forEach(owner => {
        if (owned || owner === el) return;
        const ids = (owner.getAttribute('aria-owns') || '')
          .trim().split(/\s+/);
        if (ids.includes(el.id) &&
            effectiveRoles(owner).some(r => wanted.includes(r))) {
          owned = true;
        }
      });
    }
    if (owned) return;
    if (el.closest('[hidden]')) return;
    if (el.closest('[aria-hidden="true"]')) return;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' ||
        cs.visibility === 'collapse') return;
    if (el.getClientRects().length === 0) return;
    const tag = el.tagName.toLowerCase();
    findings.push({type: 'aria-required-parent',
      severity: 'major',
      detail: '<' + tag + '> has role="' + role + '" but ' +
        'is not inside a ' + wanted.join(' or ') + ', which ' +
        'that role requires, so assistive technology cannot ' +
        'announce its position in the set or move between ' +
        'its peers; wrap the items in a ' + wanted[0] +
        ' container, point one at it with aria-owns, or ' +
        'drop the role if it is not part of such a widget',
      element: tag, px: 0});
  });
  // Aria required children: the mirror of the check above.
  // A container role only means anything with the right
  // items inside it, so a role="tablist" holding plain
  // buttons, a menu with no menuitems or a grid with no
  // rows is announced as a widget with nothing in it (the
  // axe aria-required-children rule, WCAG 1.3.1). Only
  // explicit container roles are checked: a plain <ul>
  // with no <li> is the list check's job. A child counts
  // by explicit role or by native element (li, option, tr,
  // td/th, article, a radio input), unless an explicit
  // role on it overrides its native semantics, and
  // descendants at any depth count, so a group or rowgroup
  // wrapper around the items passes. Elements named in
  // the container's aria-owns count too, with their
  // descendants. An empty container is skipped, since it
  // may be filled later; one with content but none of the
  // required children is flagged. Hidden and aria-hidden
  // containers are skipped, as in the other checks. One
  // finding per container.
  const requiredChildren = {
    'list': ['listitem'],
    'listbox': ['option'],
    'menu': ['menuitem', 'menuitemcheckbox', 'menuitemradio'],
    'menubar': ['menuitem', 'menuitemcheckbox', 'menuitemradio'],
    'tablist': ['tab'],
    'tree': ['treeitem'],
    'grid': ['row'],
    'table': ['row'],
    'treegrid': ['row'],
    'rowgroup': ['row'],
    'row': ['cell', 'gridcell', 'columnheader', 'rowheader'],
    'feed': ['article'],
    'radiogroup': ['radio']};
  const nativeChildRoles = {
    'li': 'listitem', 'option': 'option', 'tr': 'row',
    'td': 'cell', 'th': 'columnheader', 'article': 'article'};
  const childRoles = el => {
    const explicit = (el.getAttribute('role') || '')
      .trim().toLowerCase().split(/\\s+/).filter(Boolean);
    if (explicit.length) return explicit;
    if (el.tagName.toLowerCase() === 'input' &&
        (el.getAttribute('type') || '').toLowerCase() === 'radio') {
      return ['radio'];
    }
    const native = nativeChildRoles[el.tagName.toLowerCase()];
    return native ? [native] : [];
  };
  document.querySelectorAll('[role]').forEach(el => {
    const tokens = (el.getAttribute('role') || '')
      .trim().toLowerCase().split(/\\s+/).filter(Boolean);
    const role = tokens.find(t => requiredChildren[t]);
    if (!role) return;
    if (el.closest('[hidden]')) return;
    if (el.closest('[aria-hidden="true"]')) return;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' ||
        cs.visibility === 'collapse') return;
    if (el.getClientRects().length === 0) return;
    const wanted = requiredChildren[role];
    const owned = (el.getAttribute('aria-owns') || '')
      .trim().split(/\\s+/).filter(Boolean)
      .map(id => document.getElementById(id)).filter(Boolean);
    const hasContent = el.children.length > 0 ||
      (el.textContent || '').trim() !== '' || owned.length > 0;
    if (!hasContent) return;
    const candidates = [];
    el.querySelectorAll('*').forEach(node => candidates.push(node));
    owned.forEach(node => {
      candidates.push(node);
      node.querySelectorAll('*').forEach(kid => candidates.push(kid));
    });
    const satisfied = candidates.some(node =>
      !node.closest('[hidden]') &&
      !node.closest('[aria-hidden="true"]') &&
      childRoles(node).some(r => wanted.includes(r)));
    if (satisfied) return;
    const tag = el.tagName.toLowerCase();
    findings.push({type: 'aria-required-children',
      severity: 'major',
      detail: '<' + tag + '> has role="' + role + '" but ' +
        'contains no ' + wanted.join(' or ') + ', which ' +
        'that role requires, so assistive technology ' +
        'announces a widget with no items in it; give the ' +
        'items inside it the ' + wanted[0] + ' role, point ' +
        'it at them with aria-owns, or drop the role if ' +
        'it is not really such a widget',
      element: tag, px: 0});
  });
  // Aria allowed attr: each role supports a fixed set of
  // state attributes, so aria-checked on a plain button,
  // aria-selected on a link or aria-valuenow on a checkbox
  // is dropped or misread by assistive technology and the
  // state it was meant to announce never arrives (the axe
  // aria-allowed-attr rule, WCAG 4.1.2). Only the
  // restricted state attributes below are checked; global
  // attributes such as aria-label and aria-hidden are
  // allowed almost everywhere, and broadly supported ones
  // such as aria-expanded are left alone to avoid false
  // positives. The role judged is the explicit role when
  // present, else the native element's implicit role
  // (button, link, checkbox, heading and so on); an
  // element with neither has no role that supports a
  // state attribute. Hidden and aria-hidden elements are
  // skipped, as in the other checks. One finding per
  // unsupported attribute.
  const allowedAttrRoles = {
    'aria-checked': ['checkbox', 'menuitemcheckbox',
      'menuitemradio', 'radio', 'switch'],
    'aria-selected': ['columnheader', 'gridcell', 'option',
      'row', 'rowheader', 'tab'],
    'aria-pressed': ['button'],
    'aria-valuenow': ['meter', 'progressbar', 'scrollbar',
      'separator', 'slider', 'spinbutton'],
    'aria-valuemin': ['meter', 'progressbar', 'scrollbar',
      'separator', 'slider', 'spinbutton'],
    'aria-valuemax': ['meter', 'progressbar', 'scrollbar',
      'separator', 'slider', 'spinbutton'],
    'aria-valuetext': ['meter', 'progressbar', 'scrollbar',
      'separator', 'slider', 'spinbutton'],
    'aria-level': ['heading', 'listitem', 'row', 'treeitem'],
    'aria-posinset': ['article', 'listitem', 'menuitem',
      'menuitemcheckbox', 'menuitemradio', 'option',
      'radio', 'tab', 'treeitem'],
    'aria-setsize': ['article', 'listitem', 'menuitem',
      'menuitemcheckbox', 'menuitemradio', 'option',
      'radio', 'tab', 'treeitem'],
    'aria-sort': ['columnheader', 'rowheader'],
    'aria-multiselectable': ['grid', 'listbox', 'tablist',
      'tree', 'treegrid'],
    'aria-modal': ['alertdialog', 'dialog'],
    'aria-autocomplete': ['combobox', 'searchbox',
      'textbox'],
    'aria-multiline': ['textbox'],
    'aria-activedescendant': ['application', 'combobox',
      'composite', 'grid', 'group', 'listbox', 'menu',
      'menubar', 'radiogroup', 'tablist', 'toolbar',
      'tree', 'treegrid']};
  const implicitRole = el => {
    const tag = el.tagName.toLowerCase();
    if (tag === 'a' || tag === 'area') {
      return el.hasAttribute('href') ? 'link' : 'generic';
    }
    if (tag === 'input') {
      const type = (el.getAttribute('type') || 'text')
        .toLowerCase();
      const byType = {checkbox: 'checkbox', radio: 'radio',
        range: 'slider', number: 'spinbutton',
        search: 'searchbox', button: 'button',
        submit: 'button', reset: 'button', image: 'button',
        hidden: 'none'};
      return byType[type] || 'textbox';
    }
    if (/^h[1-6]$/.test(tag)) return 'heading';
    const byTag = {button: 'button', summary: 'button',
      select: el.hasAttribute('multiple') ? 'listbox'
        : 'combobox',
      textarea: 'textbox', option: 'option', li: 'listitem',
      ul: 'list', ol: 'list', menu: 'list', table: 'table',
      tr: 'row', td: 'cell', th: 'columnheader',
      img: 'img', nav: 'navigation', main: 'main',
      header: 'banner', footer: 'contentinfo',
      aside: 'complementary', form: 'form',
      article: 'article', fieldset: 'group',
      details: 'group', dialog: 'dialog',
      progress: 'progressbar', meter: 'meter',
      hr: 'separator', output: 'status'};
    return byTag[tag] || 'generic';
  };
  const restrictedSelector = Object.keys(allowedAttrRoles)
    .map(name => '[' + name + ']').join(',');
  document.querySelectorAll(restrictedSelector).forEach(el => {
    if (el.closest('[hidden]')) return;
    if (el.closest('[aria-hidden="true"]')) return;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' ||
        cs.visibility === 'collapse') return;
    if (el.getClientRects().length === 0) return;
    const explicit = (el.getAttribute('role') || '')
      .trim().toLowerCase().split(/\\s+/).filter(Boolean)[0];
    const role = explicit || implicitRole(el);
    if (role === 'none' || role === 'presentation') return;
    const tag = el.tagName.toLowerCase();
    Object.keys(allowedAttrRoles).forEach(name => {
      if (!el.hasAttribute(name)) return;
      const allowed = allowedAttrRoles[name];
      if (allowed.includes(role)) return;
      findings.push({type: 'aria-allowed-attr',
        severity: 'major',
        detail: '<' + tag + '> has ' + name + ' but its ' +
          (explicit ? 'role="' + role + '"'
            : 'implicit ' + role + ' role') +
          ' does not support it, so assistive technology ' +
          'may drop the state it was meant to announce; ' +
          name + ' belongs on ' + allowed.join(', ') +
          ' - use the attribute that role supports (a ' +
          'toggle button takes aria-pressed, not ' +
          'aria-checked), give the element the role it ' +
          'really has, or remove ' + name,
        element: tag, px: 0});
    });
  });
  // Aria prohibited attr: some roles cannot be named at
  // all, so aria-label or aria-labelledby on them is
  // dropped and the name never reaches assistive
  // technology (the axe aria-prohibited-attr rule, WCAG
  // 4.1.2). The usual case is a label on a plain div or
  // span (implicit generic role) or on a paragraph, strong,
  // emphasis, code, deletion, insertion, subscript,
  // superscript or caption element; explicit generic,
  // paragraph, presentation, none and the same text roles
  // are flagged too. Only a known generic or text element
  // is judged by its tag, so a section or figure, which a
  // label turns into a named region or figure, passes, as
  // does any element with a nameable explicit role such as
  // img, group or button. A focusable element is skipped,
  // since a keyboard stop can carry a name, and empty
  // naming attributes name nothing anyway. Hidden and
  // aria-hidden elements are skipped. One finding per
  // prohibited attribute.
  const prohibitedNameRoles = new Set(['caption', 'code',
    'deletion', 'emphasis', 'generic', 'insertion', 'none',
    'paragraph', 'presentation', 'strong', 'subscript',
    'superscript']);
  const prohibitedNameTags = {div: 'generic', span: 'generic',
    b: 'generic', i: 'generic', small: 'generic',
    u: 'generic', p: 'paragraph', caption: 'caption',
    code: 'code', strong: 'strong', em: 'emphasis',
    del: 'deletion', s: 'deletion', ins: 'insertion',
    sub: 'subscript', sup: 'superscript'};
  document.querySelectorAll(
      '[aria-label], [aria-labelledby]').forEach(el => {
    if (el.closest('[hidden]')) return;
    if (el.closest('[aria-hidden="true"]')) return;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' ||
        cs.visibility === 'collapse') return;
    if (el.getClientRects().length === 0) return;
    const tabIndex = el.getAttribute('tabindex');
    if (tabIndex !== null && parseInt(tabIndex, 10) >= 0) return;
    if (el.isContentEditable) return;
    const tag = el.tagName.toLowerCase();
    const explicit = (el.getAttribute('role') || '')
      .trim().toLowerCase().split(/\\s+/).filter(Boolean)[0];
    const role = explicit || prohibitedNameTags[tag];
    if (!role || !prohibitedNameRoles.has(role)) return;
    ['aria-label', 'aria-labelledby'].forEach(name => {
      if (!(el.getAttribute(name) || '').trim()) return;
      findings.push({type: 'aria-prohibited-attr',
        severity: 'major',
        detail: '<' + tag + '> has ' + name + ' but its ' +
          (explicit ? 'role="' + role + '"'
            : 'implicit ' + role + ' role') +
          ' prohibits naming, so assistive technology ' +
          'drops the name and it is never announced; move ' +
          'the label onto the control, landmark or image ' +
          'it describes, give the element a role that can ' +
          'be named such as group or img, or remove ' + name +
          ' and put the words in the page text',
        element: tag, px: 0});
    });
  });
  // Label in name: a control named from its content (button,
  // link, tab, menu item and similar widgets) whose
  // aria-label or aria-labelledby replaces the visible text
  // with different words (the axe
  // label-content-name-mismatch rule, WCAG 2.5.3 Label in
  // Name) cannot be activated by speech input: the user says
  // the words on screen, "Read more", and nothing matches a
  // control named "Pricing details". The accessible name may
  // add context, but the visible words must appear in it, in
  // order, as whole words; case and punctuation are ignored.
  // No aria naming attribute means the visible text is the
  // name, so it passes, as do icon-only controls with no
  // visible words. Hidden and aria-hidden controls are
  // skipped. One finding per mismatched control.
  const nameWords = s => (s || '').normalize('NFKC')
    .toLowerCase().replace(/[^\p{L}\p{N}]+/gu, ' ')
    .trim().split(' ').filter(Boolean);
  document.querySelectorAll(
      'button, a[href], input[type="button"], ' +
      'input[type="submit"], input[type="reset"], summary, ' +
      '[role="button"], [role="link"], [role="checkbox"], ' +
      '[role="radio"], [role="switch"], [role="tab"], ' +
      '[role="menuitem"], [role="menuitemcheckbox"], ' +
      '[role="menuitemradio"], [role="option"], ' +
      '[role="treeitem"], [role="gridcell"]').forEach(el => {
    if (el.closest('[hidden]')) return;
    if (el.closest('[aria-hidden="true"]')) return;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' ||
        cs.visibility === 'collapse') return;
    if (el.getClientRects().length === 0) return;
    const labelledby = (el.getAttribute('aria-labelledby') || '')
      .trim().split(/\s+/).filter(Boolean)
      .map(id => document.getElementById(id))
      .filter(Boolean)
      .map(ref => ref.textContent || '').join(' ').trim();
    const accName = labelledby ||
      (el.getAttribute('aria-label') || '').trim();
    if (!accName) return;
    const visible = el.tagName === 'INPUT' ?
      (el.value || '') : (el.innerText || '');
    const visibleWords = nameWords(visible);
    if (!visibleWords.length) return;
    // A single letter or symbol ("x" for close) is not a
    // spoken label, so it needs no match in the name.
    if (visibleWords.length === 1 &&
        visibleWords[0].length === 1) return;
    const nameWordList = nameWords(accName);
    let contained = false;
    for (let i = 0;
        i + visibleWords.length <= nameWordList.length; i++) {
      if (visibleWords.every(
          (w, j) => nameWordList[i + j] === w)) {
        contained = true;
        break;
      }
    }
    if (contained) return;
    const tag = el.tagName.toLowerCase();
    findings.push({type: 'label-content-name-mismatch',
      severity: 'major',
      detail: '<' + tag + '> shows "' +
        visible.trim().replace(/\s+/g, ' ').slice(0, 40) +
        '" but its accessible name is "' +
        accName.replace(/\s+/g, ' ').slice(0, 60) +
        '", which does not contain the visible text, so a ' +
        'speech-input user saying the words on screen cannot ' +
        'activate it; start the aria-label with the visible ' +
        'text, remove it so the text names the control, or ' +
        'move the extra context to aria-describedby',
      element: tag, px: 0});
  });
  // aria-hidden="true" on the <body> removes the whole
  // page from the accessibility tree (the axe
  // aria-hidden-body rule, WCAG 1.3.1 and 4.1.2): the page
  // looks normal, keyboard focus still moves through it,
  // but a screen reader announces nothing. It is nearly
  // always left behind by a dialog or menu script that hid
  // the page and forgot to unhide it. There is no valid
  // use: hide a background wrapper instead, or use the
  // native dialog element, which makes the rest inert.
  // Only the exact value "true" (case and surrounding
  // space aside) hides; "false" and no attribute pass, as
  // does aria-hidden on a decorative wrapper inside the
  // page. One blocker finding.
  if (document.body &&
      (document.body.getAttribute('aria-hidden') || '')
        .trim().toLowerCase() === 'true') {
    findings.push({type: 'aria-hidden-body',
      severity: 'blocker',
      detail: '<body> has aria-hidden="true", which hides ' +
        'the whole page from assistive technology while it ' +
        'stays visible and focusable, so a screen reader ' +
        'announces nothing; remove it from the body, hide ' +
        'only a background wrapper behind a dialog, or use ' +
        'the native dialog element, and make any script ' +
        'that sets it remove it on every close path',
      element: 'body', px: 0});
  }
  // Aria meter name: a meter shows a value in a known
  // range (password strength, storage used, battery), so
  // with no accessible name a screen reader announces the
  // number with nothing saying what it measures (the axe
  // aria-meter-name rule, WCAG 1.1.1). The name comes from
  // aria-label, aria-labelledby pointing at real text, or
  // a title; a native <meter> also takes an associated
  // <label>. Text inside the meter and visible text beside
  // it do not name it, and neither does a <label> pointed
  // at a <div role="meter">, which has no label association.
  // A native meter whose role is overridden away from
  // meter, and hidden and aria-hidden meters, pass. One
  // finding per unnamed meter.
  document.querySelectorAll('meter, [role]').forEach(el => {
    const tag = el.tagName.toLowerCase();
    const role = (el.getAttribute('role') || '').trim()
      .toLowerCase().split(/\s+/)[0];
    const isMeter = role ? role === 'meter' : tag === 'meter';
    if (!isMeter) return;
    if ((el.getAttribute('aria-label') || '').trim()) return;
    const labelledby = (el.getAttribute('aria-labelledby') || '')
      .trim().split(/\s+/).filter(Boolean);
    if (labelledby.some(id => {
      const target = document.getElementById(id);
      return target && (target.textContent || '').trim();
    })) return;
    if ((el.getAttribute('title') || '').trim()) return;
    if (tag === 'meter' && el.labels &&
        Array.from(el.labels).some(
          label => (label.textContent || '').trim())) return;
    if (el.closest('[hidden]')) return;
    if (el.closest('[aria-hidden="true"]')) return;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' ||
        cs.visibility === 'collapse') return;
    const what = tag === 'meter' ? '<meter>' :
      '<' + tag + ' role="meter">';
    findings.push({type: 'aria-meter-name', severity: 'major',
      detail: what + ' has no accessible name, so a screen ' +
        'reader announces its value without saying what it ' +
        'measures (text inside or beside it does not name ' +
        'it); add an aria-label naming the measurement, ' +
        'point aria-labelledby at the visible label, or ' +
        'use a native <meter> with an associated <label>',
      element: tag, px: 0});
  });
  // Aria progressbar name: a progressbar shows how far a
  // task has got (an upload, an install, a checkout
  // step), so with no accessible name a screen reader
  // announces the percentage with nothing saying what is
  // progressing (the axe aria-progressbar-name rule,
  // WCAG 1.1.1). The name comes from aria-label,
  // aria-labelledby pointing at real text, or a title; a
  // native <progress> also takes an associated <label>.
  // Text inside the bar and visible text beside it do
  // not name it, and neither does a <label> pointed at a
  // <div role="progressbar">, which has no label
  // association. A native progress element whose role is
  // overridden away from progressbar, and hidden and
  // aria-hidden bars, pass. One finding per unnamed bar.
  document.querySelectorAll('progress, [role]').forEach(el => {
    const tag = el.tagName.toLowerCase();
    const role = (el.getAttribute('role') || '').trim()
      .toLowerCase().split(/\s+/)[0];
    const isBar = role ? role === 'progressbar' :
      tag === 'progress';
    if (!isBar) return;
    if ((el.getAttribute('aria-label') || '').trim()) return;
    const labelledby = (el.getAttribute('aria-labelledby') || '')
      .trim().split(/\s+/).filter(Boolean);
    if (labelledby.some(id => {
      const target = document.getElementById(id);
      return target && (target.textContent || '').trim();
    })) return;
    if ((el.getAttribute('title') || '').trim()) return;
    if (tag === 'progress' && el.labels &&
        Array.from(el.labels).some(
          label => (label.textContent || '').trim())) return;
    if (el.closest('[hidden]')) return;
    if (el.closest('[aria-hidden="true"]')) return;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' ||
        cs.visibility === 'collapse') return;
    const what = tag === 'progress' ? '<progress>' :
      '<' + tag + ' role="progressbar">';
    findings.push({type: 'aria-progressbar-name',
      severity: 'major',
      detail: what + ' has no accessible name, so a screen ' +
        'reader announces its progress without saying ' +
        'what is progressing (text inside or beside it ' +
        'does not name it); add an aria-label naming the ' +
        'task, point aria-labelledby at the visible ' +
        'label, or use a native <progress> with an ' +
        'associated <label>',
      element: tag, px: 0});
  });
  // Aria dialog name: a dialog or alertdialog takes over
  // the page (a cookie notice, a login form, a delete
  // confirmation), so with no accessible name a screen
  // reader announces only "dialog" and the user has to
  // read through it to learn what opened (the axe
  // aria-dialog-name rule). The name comes from
  // aria-label, aria-labelledby pointing at real text
  // (usually the visible heading), or a title. A heading
  // inside the dialog does not name it by itself, and
  // aria-describedby describes it rather than naming it,
  // so neither counts. A native <dialog> counts when it
  // is open, unless its role is overridden away from
  // dialog/alertdialog. Hidden and aria-hidden dialogs
  // pass, since a closed popup is not announced. One
  // finding per unnamed dialog.
  document.querySelectorAll('dialog, [role]').forEach(el => {
    const tag = el.tagName.toLowerCase();
    const role = (el.getAttribute('role') || '').trim()
      .toLowerCase().split(/\s+/)[0];
    const isDialog = role ?
      (role === 'dialog' || role === 'alertdialog') :
      (tag === 'dialog' && el.hasAttribute('open'));
    if (!isDialog) return;
    if ((el.getAttribute('aria-label') || '').trim()) return;
    const labelledby = (el.getAttribute('aria-labelledby') || '')
      .trim().split(/\s+/).filter(Boolean);
    if (labelledby.some(id => {
      const target = document.getElementById(id);
      return target && (target.textContent || '').trim();
    })) return;
    if ((el.getAttribute('title') || '').trim()) return;
    if (el.closest('[hidden]')) return;
    if (el.closest('[aria-hidden="true"]')) return;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' ||
        cs.visibility === 'collapse') return;
    const what = tag === 'dialog' && !role ? '<dialog>' :
      '<' + tag + ' role="' + role + '">';
    findings.push({type: 'aria-dialog-name',
      severity: 'major',
      detail: what + ' has no accessible name, so a screen ' +
        'reader announces only "dialog" when it opens (a ' +
        'heading inside it and aria-describedby do not ' +
        'name it); add an aria-label naming its purpose, ' +
        'or point aria-labelledby at its visible heading',
      element: tag, px: 0});
  });
  // Aria toggle field name: a custom checkbox, switch,
  // radio, checkable menu item or radio group built with
  // ARIA roles and no accessible name is announced as just
  // "switch, off" or "checkbox, not checked", with nothing
  // saying what it controls (the axe
  // aria-toggle-field-name rule, WCAG 4.1.2). The name
  // comes from aria-label, aria-labelledby pointing at
  // real text, a title, or text inside the element (a
  // descendant image's alt counts too); text beside it
  // and a <label> pointed at a <div> do not name it, since
  // a div has no label association. A radiogroup is named
  // by its author only, so the text of the radios inside
  // it does not name the group. Native checkbox and radio
  // inputs are left to the form-label check above, so
  // they are not reported twice. Hidden and aria-hidden
  // toggles pass. One finding per unnamed toggle.
  document.querySelectorAll('[role]').forEach(el => {
    const tag = el.tagName.toLowerCase();
    const role = (el.getAttribute('role') || '').trim()
      .toLowerCase().split(/\s+/)[0];
    if (!['checkbox', 'switch', 'radio',
          'menuitemcheckbox', 'menuitemradio',
          'radiogroup'].includes(role)) return;
    if (tag === 'input') return;
    if ((el.getAttribute('aria-label') || '').trim()) return;
    const labelledby = (el.getAttribute('aria-labelledby') || '')
      .trim().split(/\s+/).filter(Boolean);
    if (labelledby.some(id => {
      const target = document.getElementById(id);
      return target && (target.textContent || '').trim();
    })) return;
    if ((el.getAttribute('title') || '').trim()) return;
    if (role !== 'radiogroup') {
      const clone = el.cloneNode(true);
      clone.querySelectorAll('[aria-hidden="true"]')
        .forEach(node => node.remove());
      if ((clone.textContent || '').trim()) return;
      const imgAlt = Array.from(clone.querySelectorAll('img'))
        .some(img => (img.getAttribute('alt') || '').trim() ||
          (img.getAttribute('aria-label') || '').trim());
      if (imgAlt) return;
    }
    if (el.closest('[hidden]')) return;
    if (el.closest('[aria-hidden="true"]')) return;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' ||
        cs.visibility === 'collapse') return;
    findings.push({type: 'aria-toggle-field-name',
      severity: 'major',
      detail: '<' + tag + ' role="' + role + '"> has no ' +
        'accessible name, so a screen reader announces ' +
        'only its role and state without saying what it ' +
        'controls (text beside it does not name it); add ' +
        'text inside it, an aria-label, or point ' +
        'aria-labelledby at the visible label',
      element: tag, px: 0});
  });
  // Aria input field name: a custom textbox, combobox,
  // listbox, searchbox, slider or spinbutton built with
  // ARIA roles and no accessible name is announced as
  // just "textbox" or "slider", with nothing saying what
  // to enter or choose (the axe aria-input-field-name
  // rule, WCAG 4.1.2). The name comes from aria-label,
  // aria-labelledby pointing at real text, or a title.
  // Text inside the element is its current value or its
  // options, not its name, and text beside it, a <label>
  // pointed at a <div>, a placeholder and
  // aria-describedby do not name it either. Native
  // input, select and textarea elements are left to the
  // form-label check above, so they are not reported
  // twice. Hidden and aria-hidden fields pass. One
  // finding per unnamed field.
  document.querySelectorAll('[role]').forEach(el => {
    const tag = el.tagName.toLowerCase();
    const role = (el.getAttribute('role') || '').trim()
      .toLowerCase().split(/\s+/)[0];
    if (!['textbox', 'combobox', 'listbox', 'searchbox',
          'slider', 'spinbutton'].includes(role)) return;
    if (['input', 'select', 'textarea'].includes(tag)) return;
    if ((el.getAttribute('aria-label') || '').trim()) return;
    const labelledby = (el.getAttribute('aria-labelledby') || '')
      .trim().split(/\s+/).filter(Boolean);
    if (labelledby.some(id => {
      const target = document.getElementById(id);
      return target && (target.textContent || '').trim();
    })) return;
    if ((el.getAttribute('title') || '').trim()) return;
    if (el.closest('[hidden]')) return;
    if (el.closest('[aria-hidden="true"]')) return;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' ||
        cs.visibility === 'collapse') return;
    findings.push({type: 'aria-input-field-name',
      severity: 'major',
      detail: '<' + tag + ' role="' + role + '"> has no ' +
        'accessible name, so a screen reader announces ' +
        'only its role without saying what to enter or ' +
        'choose (the text inside it is its value, not ' +
        'its name); add an aria-label, or point ' +
        'aria-labelledby at the visible label',
      element: tag, px: 0});
  });
  // Summary name: the <summary> of a <details> is the
  // disclosure control that opens it, so with no
  // accessible name a screen reader announces only the
  // collapsed or expanded state, with nothing saying
  // what will open (the axe summary-name rule, WCAG
  // 4.1.2); an icon-only summary is the usual case. The
  // name comes from its text, aria-label,
  // aria-labelledby pointing at real text, a title, or
  // a descendant image's alt. Text inside an
  // aria-hidden descendant is out of the accessibility
  // tree, so it does not name it, and neither does
  // text beside the summary. Only the first summary
  // child of a details is its control: extra summaries,
  // a summary outside details, and one with an explicit
  // role (left to the control-name check) pass, as do
  // hidden and aria-hidden summaries. One finding per
  // unnamed summary.
  document.querySelectorAll('details > summary').forEach(el => {
    const first = Array.from(el.parentElement.children)
      .find(child => child.tagName === 'SUMMARY');
    if (first !== el) return;
    if ((el.getAttribute('role') || '').trim()) return;
    if ((el.getAttribute('aria-label') || '').trim()) return;
    const labelledby = (el.getAttribute('aria-labelledby') || '')
      .trim().split(/\s+/).filter(Boolean);
    if (labelledby.some(id => {
      const target = document.getElementById(id);
      return target && (target.textContent || '').trim();
    })) return;
    if ((el.getAttribute('title') || '').trim()) return;
    const named = Array.from(el.childNodes).some(function walk(node) {
      if (node.nodeType === 3) return node.textContent.trim();
      if (node.nodeType !== 1) return false;
      if (node.getAttribute('aria-hidden') === 'true') return false;
      if ((node.getAttribute('aria-label') || '').trim()) return true;
      if (node.tagName === 'IMG' &&
          (node.getAttribute('alt') || '').trim()) return true;
      return Array.from(node.childNodes).some(walk);
    });
    if (named) return;
    if (el.closest('[hidden]')) return;
    if (el.closest('[aria-hidden="true"]')) return;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' ||
        cs.visibility === 'collapse') return;
    findings.push({type: 'summary-name', severity: 'major',
      detail: '<summary> has no accessible name, so a ' +
        'screen reader announces only that it is collapsed ' +
        'or expanded, without saying what it opens; put ' +
        'descriptive text inside it, or add an aria-label',
      element: 'summary', px: 0});
  });
  // Aria tooltip name: a tooltip is the hint that
  // explains a button, icon or field, so with no
  // accessible name a screen reader announces that a
  // tooltip exists without saying what it says (the axe
  // aria-tooltip-name rule, WCAG 4.1.2). The name is
  // normally the text inside it; aria-label,
  // aria-labelledby pointing at real text, a title, or
  // a descendant image's alt also count. Text inside an
  // aria-hidden descendant is out of the accessibility
  // tree, so it does not name it, and neither does text
  // beside the tooltip or a data attribute a script
  // copies in later. Hidden and aria-hidden tooltips
  // pass, since a tooltip that is not shown yet is not
  // announced. One finding per unnamed tooltip.
  document.querySelectorAll('[role]').forEach(el => {
    const tag = el.tagName.toLowerCase();
    const role = (el.getAttribute('role') || '').trim()
      .toLowerCase().split(/\s+/)[0];
    if (role !== 'tooltip') return;
    if ((el.getAttribute('aria-label') || '').trim()) return;
    const labelledby = (el.getAttribute('aria-labelledby') || '')
      .trim().split(/\s+/).filter(Boolean);
    if (labelledby.some(id => {
      const target = document.getElementById(id);
      return target && (target.textContent || '').trim();
    })) return;
    if ((el.getAttribute('title') || '').trim()) return;
    const named = Array.from(el.childNodes).some(function walk(node) {
      if (node.nodeType === 3) return node.textContent.trim();
      if (node.nodeType !== 1) return false;
      if (node.getAttribute('aria-hidden') === 'true') return false;
      if ((node.getAttribute('aria-label') || '').trim()) return true;
      if (node.tagName === 'IMG' &&
          (node.getAttribute('alt') || '').trim()) return true;
      return Array.from(node.childNodes).some(walk);
    });
    if (named) return;
    if (el.closest('[hidden]')) return;
    if (el.closest('[aria-hidden="true"]')) return;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' ||
        cs.visibility === 'collapse') return;
    findings.push({type: 'aria-tooltip-name',
      severity: 'major',
      detail: '<' + tag + ' role="tooltip"> has no ' +
        'accessible name, so a screen reader announces ' +
        'a tooltip without the hint it shows; put the ' +
        'hint as text inside it, or add an aria-label ' +
        'with the same meaning',
      element: tag, px: 0});
  });
  // Presentation role conflict: role="presentation" or
  // role="none" tells assistive technology to ignore an
  // element's own semantics and read only its contents,
  // which is right for a layout table or decorative
  // wrapper. Browsers ignore that instruction, though,
  // when the element can take focus or carries a global
  // ARIA attribute such as aria-label or aria-live, so
  // the element the author meant to hide is announced
  // anyway (the axe presentation-role-conflict rule, a
  // best practice supporting WCAG 1.3.1 and 4.1.2). A
  // decorative image given tabindex="0", a layout table
  // given an aria-label and a real <button> given
  // role="none" are the usual cases; remove the focus
  // or the attribute, or drop the presentational role
  // if the element really is a control. An empty
  // aria-label="" sets no name and passes, as do a
  // disabled control (not focusable), a plain decorative
  // element, and hidden elements. aria-hidden="true"
  // removes the element outright, so it is left to the
  // aria-hidden checks rather than counted here. One
  // finding per conflicting element, naming the cause.
  const globalAriaAttrs = [
    'aria-atomic', 'aria-braillelabel',
    'aria-brailleroledescription', 'aria-busy',
    'aria-controls', 'aria-current', 'aria-describedby',
    'aria-description', 'aria-details', 'aria-dropeffect',
    'aria-errormessage', 'aria-flowto', 'aria-grabbed',
    'aria-haspopup', 'aria-invalid', 'aria-keyshortcuts',
    'aria-label', 'aria-labelledby', 'aria-live',
    'aria-owns', 'aria-relevant', 'aria-roledescription'];
  document.querySelectorAll('[role]').forEach(el => {
    const tag = el.tagName.toLowerCase();
    const role = (el.getAttribute('role') || '').trim()
      .toLowerCase().split(/\s+/)[0];
    if (role !== 'presentation' && role !== 'none') return;
    if (el.closest('[hidden]')) return;
    if (el.closest('[aria-hidden="true"]')) return;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' ||
        cs.visibility === 'collapse') return;
    const globals = globalAriaAttrs.filter(attr =>
      (el.getAttribute(attr) || '').trim());
    const disabled = el.disabled === true;
    const nativeFocusable = !disabled && (
      ((tag === 'a' || tag === 'area') &&
        el.hasAttribute('href')) ||
      ['button', 'select', 'textarea', 'summary',
       'iframe'].includes(tag) ||
      (tag === 'input' &&
        (el.getAttribute('type') || 'text').toLowerCase() !==
          'hidden') ||
      ((tag === 'audio' || tag === 'video') &&
        el.hasAttribute('controls')) ||
      el.isContentEditable);
    const focusable = nativeFocusable ||
      (!disabled && el.hasAttribute('tabindex'));
    if (!globals.length && !focusable) return;
    const causes = [];
    if (focusable) causes.push('it can take keyboard focus');
    if (globals.length) {
      causes.push('it carries the global ARIA ' +
        (globals.length === 1 ? 'attribute ' : 'attributes ') +
        globals.join(', '));
    }
    findings.push({type: 'presentation-role-conflict',
      severity: 'minor',
      detail: '<' + tag + ' role="' + role + '"> is marked ' +
        'presentational, so assistive technology should ' +
        'ignore it, but ' + causes.join(' and ') + ', which ' +
        'makes browsers ignore the role and announce it ' +
        'anyway; remove the focus or attribute, or drop ' +
        'role="' + role + '" if it is real content',
      element: tag, px: 0});
  });
  // Aria deprecated role: directory, doc-endnote and
  // doc-biblioentry are roles the ARIA and DPUB-ARIA
  // specifications have retired, so newer browsers and
  // screen readers may give them no special meaning and
  // whatever the author meant is silently lost (the axe
  // aria-deprecated-role rule, WCAG 4.1.2). A table of
  // contents marked role="directory" is the usual case:
  // a plain list, usually in a labelled nav, does the
  // job now, and footnotes and references belong in
  // doc-endnotes and doc-bibliography sections with no
  // role on each item. The first role token is the one
  // the browser uses, so a modern fallback after it,
  // such as role="directory list", does not rescue it,
  // while a deprecated token after a modern one is
  // never used and passes. Hidden and aria-hidden
  // elements pass. One finding per element.
  const deprecatedRoles = {
    'directory': 'use a plain list, usually inside a ' +
      'labelled nav, or role="list"',
    'doc-endnote': 'drop the role and put the notes in ' +
      'a section with role="doc-endnotes"',
    'doc-biblioentry': 'drop the role and put the ' +
      'entries in a section with ' +
      'role="doc-bibliography"'};
  document.querySelectorAll('[role]').forEach(el => {
    const tag = el.tagName.toLowerCase();
    const role = (el.getAttribute('role') || '').trim()
      .toLowerCase().split(/\s+/)[0];
    if (!deprecatedRoles[role]) return;
    if (el.closest('[hidden]')) return;
    if (el.closest('[aria-hidden="true"]')) return;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' ||
        cs.visibility === 'collapse') return;
    findings.push({type: 'aria-deprecated-role',
      severity: 'minor',
      detail: '<' + tag + ' role="' + role + '"> uses a ' +
        'deprecated ARIA role, so newer screen readers ' +
        'may announce it with no special meaning and ' +
        'the intent is lost; ' + deprecatedRoles[role],
      element: tag, px: 0});
  });
  // Empty table header: a <th> or role="columnheader" /
  // role="rowheader" cell with no discernible text (the
  // axe empty-table-header rule, a best practice
  // supporting WCAG 1.3.1) leaves its row or column
  // unlabelled, so a screen reader announces the data
  // cells with no header context and sighted users get
  // no label either. An empty corner or spacer cell
  // marked up as <th>, and an icon-only header, are the
  // usual causes. Visible or visually hidden text and
  // a descendant image's alt count; an aria-label on
  // the header alone does not, because there is still
  // no visible label, and text inside an aria-hidden
  // descendant is not announced. Headers removed from
  // the accessibility tree (role presentation/none,
  // hidden, aria-hidden, display:none), a <th> whose
  // role overrides its header semantics, and layout
  // tables pass. One finding per empty header.
  document.querySelectorAll('th, [role]').forEach(el => {
    const tag = el.tagName.toLowerCase();
    const role = (el.getAttribute('role') || '').trim()
      .toLowerCase().split(/\s+/)[0];
    const isHeader = role === 'columnheader' ||
      role === 'rowheader' ||
      (tag === 'th' && (!role || role === 'columnheader' ||
        role === 'rowheader'));
    if (!isHeader) return;
    if (el.closest('[hidden]')) return;
    if (el.closest('[aria-hidden="true"]')) return;
    const table = el.closest('table');
    const tableRole = table ? (table.getAttribute('role') ||
      '').trim().toLowerCase().split(/\s+/)[0] : '';
    if (tableRole === 'presentation' ||
        tableRole === 'none') return;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' ||
        cs.visibility === 'collapse') return;
    const clone = el.cloneNode(true);
    clone.querySelectorAll('[aria-hidden="true"]')
      .forEach(n => n.remove());
    if ((clone.textContent || '').trim()) return;
    const imgAlt = Array.from(clone.querySelectorAll('img'))
      .some(img => (img.getAttribute('alt') || '').trim());
    if (imgAlt) return;
    findings.push({type: 'empty-table-header',
      severity: 'minor',
      detail: '<' + tag + '> table header has no text, ' +
        'so its row or column is unlabelled and a screen ' +
        'reader announces the data cells with no header ' +
        'context; add visible header text (an aria-label ' +
        'alone is not a visible label), or change a ' +
        'corner or spacer cell to a <td>',
      element: tag, px: 0});
  });
  // Image redundant alt: an <img> whose alt text exactly
  // repeats the text of the link, button, paragraph, list
  // item or table cell around it (the axe
  // image-redundant-alt rule, a minor best practice) is
  // announced twice by a screen reader, once as the
  // image and once as the text. A product photo with
  // alt="Red shoes" inside a link that also says "Red
  // shoes" is the usual case: give the image alt="" so
  // it is skipped, or write alt text about something the
  // visible text does not say. The match is exact apart
  // from case and extra whitespace, so alt text that
  // adds detail passes, as do an image that is the only
  // content of its link (its alt is the link name), an
  // empty alt, a presentational image, and hidden or
  // aria-hidden images. Text inside an aria-hidden
  // descendant is not announced, so it does not count
  // as the repeated text. One finding per image.
  document.querySelectorAll('img[alt]').forEach(el => {
    const norm = s => (s || '').trim().toLowerCase()
      .replace(/\s+/g, ' ');
    const alt = norm(el.getAttribute('alt'));
    if (!alt) return;
    const role = (el.getAttribute('role') || '').trim()
      .toLowerCase().split(/\s+/)[0];
    if (role === 'presentation' || role === 'none') return;
    if (el.closest('[hidden]')) return;
    if (el.closest('[aria-hidden="true"]')) return;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' ||
        cs.visibility === 'collapse') return;
    const box = el.closest('a, button, p, li, td, th');
    if (!box) return;
    const clone = box.cloneNode(true);
    clone.querySelectorAll('[aria-hidden="true"], script, style')
      .forEach(n => n.remove());
    if (norm(clone.textContent) !== alt) return;
    findings.push({type: 'image-redundant-alt',
      severity: 'minor',
      detail: '<img> alt text "' +
        (el.getAttribute('alt') || '').trim() +
        '" repeats the text around it, so a screen reader ' +
        'announces the same words twice; use alt="" if the ' +
        'image adds nothing beyond that text, or describe ' +
        'something the text does not say',
      element: 'img', px: 0});
  });
  // Identical links, same purpose: two links with the
  // same accessible name that go to different places
  // (the axe identical-links-same-purpose rule, a minor
  // best practice supporting WCAG 2.4.9) cannot be told
  // apart in a screen reader's links list or by a voice
  // control user saying the name. Repeated "Read more"
  // links to different articles are the usual case: make
  // each name specific to its destination, in the
  // visible text or an aria-label starting with it. The
  // name comes from aria-label, aria-labelledby pointing
  // at real text, the link text plus descendant image
  // alt, or a title. Names compare apart from case,
  // extra whitespace and surrounding punctuation, and
  // destinations compare as resolved URLs, so the same
  // name to the same place (nav and footer "Home")
  // passes. Empty-name links are left to control-name,
  // and hidden, aria-hidden and presentational links
  // pass. One finding per duplicated name.
  (() => {
    const norm = s => (s || '').trim().toLowerCase()
      .replace(/\s+/g, ' ')
      .replace(/^[^\p{L}\p{N}]+|[^\p{L}\p{N}]+$/gu, '');
    const byName = new Map();
    document.querySelectorAll('a[href], area[href]')
        .forEach(el => {
      const role = (el.getAttribute('role') || '').trim()
        .toLowerCase().split(/\s+/)[0];
      if (role === 'presentation' || role === 'none') return;
      if (el.closest('[hidden]')) return;
      if (el.closest('[aria-hidden="true"]')) return;
      const cs = getComputedStyle(el);
      if (cs.display === 'none' || cs.visibility === 'hidden' ||
          cs.visibility === 'collapse') return;
      let name = (el.getAttribute('aria-label') || '').trim();
      if (!name) {
        const ids = (el.getAttribute('aria-labelledby') || '')
          .trim().split(/\s+/).filter(Boolean);
        name = ids.map(id => {
          const target = document.getElementById(id);
          return target ? (target.textContent || '').trim() : '';
        }).filter(Boolean).join(' ');
      }
      if (!name) {
        const clone = el.cloneNode(true);
        clone.querySelectorAll(
            '[aria-hidden="true"], script, style')
          .forEach(n => n.remove());
        const alt = Array.from(clone.querySelectorAll(
            'img, input[type="image"]'))
          .map(img => (img.getAttribute('alt') || '').trim())
          .filter(Boolean).join(' ');
        name = ((clone.textContent || '').trim() + ' ' + alt)
          .trim();
      }
      if (!name) name = (el.getAttribute('title') || '').trim();
      const key = norm(name);
      if (!key || !el.href) return;
      if (!byName.has(key)) byName.set(key, []);
      byName.get(key).push({name: name.trim(), href: el.href,
        tag: el.tagName.toLowerCase()});
    });
    byName.forEach(links => {
      const hrefs = [...new Set(links.map(l => l.href))];
      if (hrefs.length < 2) return;
      findings.push({type: 'identical-links-same-purpose',
        severity: 'minor',
        detail: links.length + ' links named "' +
          links[0].name + '" go to different places (' +
          hrefs.join(', ') + '), so they cannot be told ' +
          'apart in a links list; make each name specific ' +
          'to its destination, in the visible text or an ' +
          'aria-label starting with it',
        element: links[0].tag, px: 0});
    });
  })();
  // Multiple labels: a field tied to more than one
  // <label> (the axe form-field-multiple-labels rule,
  // supporting WCAG 3.3.2) gets a name stitched together
  // from every label, so a screen reader announces the
  // lot, repeated or conflicting, and clicking any of
  // them focuses the field. A wrapping label plus a
  // for/id label is the usual accident. Keep one label
  // per field and put extra guidance in aria-describedby
  // text instead. Only labels with real text count, so
  // an empty or aria-hidden extra label passes, as do
  // hidden and aria-hidden fields. An aria-label beside
  // one <label> is a different problem and passes here.
  document.querySelectorAll('input, select, textarea')
      .forEach(el => {
    const type = (el.type || '').toLowerCase();
    if (type === 'hidden') return;
    if (el.closest('[aria-hidden="true"]')) return;
    if (el.closest('[hidden]')) return;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' ||
        cs.visibility === 'hidden' ||
        cs.visibility === 'collapse') return;
    const r = el.getBoundingClientRect();
    if (r.width === 0 || r.height === 0) return;
    const texts = Array.from(el.labels || [])
      .filter(l => !l.closest('[aria-hidden="true"]'))
      .map(l => (l.textContent || '').trim()
        .replace(/\s+/g, ' '))
      .filter(Boolean);
    if (texts.length < 2) return;
    const tag = el.tagName.toLowerCase();
    findings.push({type: 'form-field-multiple-labels',
      severity: 'minor',
      detail: '<' + tag + (type && tag === 'input' ?
        ' type="' + type + '"' : '') + '> has ' +
        texts.length + ' labels (' +
        texts.map(t => '"' + t.slice(0, 40) + '"')
          .join(', ') + '), so its name is stitched ' +
        'together from all of them; keep one label and ' +
        'move extra guidance to aria-describedby text',
      element: tag, px: 0});
  });
  // Unique frame titles: two frames with the same
  // accessible name (the axe frame-title-unique rule,
  // WCAG 4.1.2) cannot be told apart in a screen
  // reader's frames list, so a page with three embeds
  // all called "Video" forces the user to enter each
  // one to find the right content. Make each title
  // specific to what that frame contains. The name
  // comes from aria-label, aria-labelledby pointing
  // at real text, or the title attribute, and names
  // compare apart from case and extra whitespace.
  // The same embed repeated under one name passes, as
  // do empty names (left to frame-title), hidden,
  // aria-hidden and presentational frames, and 1px
  // tracking frames. One finding per duplicated name.
  (() => {
    const byName = new Map();
    document.querySelectorAll('iframe, frame').forEach(el => {
      const role = (el.getAttribute('role') || '').trim()
        .toLowerCase().split(/\s+/)[0];
      if (role === 'presentation' || role === 'none') return;
      if (el.closest('[hidden]')) return;
      if (el.closest('[aria-hidden="true"]')) return;
      const cs = getComputedStyle(el);
      if (cs.display === 'none' ||
          cs.visibility === 'hidden' ||
          cs.visibility === 'collapse') return;
      const r = el.getBoundingClientRect();
      if (r.width <= 1 || r.height <= 1) return;
      let name = (el.getAttribute('aria-label') || '').trim();
      if (!name) {
        const ids = (el.getAttribute('aria-labelledby') || '')
          .trim().split(/\s+/).filter(Boolean);
        name = ids.map(id => {
          const target = document.getElementById(id);
          return target ? (target.textContent || '').trim() : '';
        }).filter(Boolean).join(' ');
      }
      if (!name) name = (el.getAttribute('title') || '').trim();
      const key = name.toLowerCase().replace(/\s+/g, ' ');
      if (!key) return;
      const src = el.getAttribute('srcdoc') !== null ?
        'srcdoc:' + el.getAttribute('srcdoc') :
        (el.src || '');
      if (!byName.has(key)) byName.set(key, []);
      byName.get(key).push({name: name.replace(/\s+/g, ' '),
        src: src, tag: el.tagName.toLowerCase()});
    });
    byName.forEach(frames => {
      const srcs = [...new Set(frames.map(f => f.src))];
      if (srcs.length < 2) return;
      findings.push({type: 'frame-title-unique',
        severity: 'major',
        detail: frames.length + ' frames share the title "' +
          frames[0].name + '" but embed different content (' +
          srcs.map(s => s.startsWith('srcdoc:') ?
            'inline srcdoc' : s).join(', ') +
          '), so they cannot be told apart in a frames ' +
          'list; make each title specific to what that ' +
          'frame contains',
        element: frames[0].tag, px: 0});
    });
  })();
  // Video captions: a visible <video> with no captions
  // track (the axe video-caption rule, WCAG 1.2.2)
  // leaves deaf and hard-of-hearing viewers, and anyone
  // watching with the sound off, with no text version
  // of the speech and meaningful sounds. Add a WebVTT
  // file with <track kind="captions" src="..."> inside
  // the video; a subtitles track alone does not count,
  // because subtitles carry dialogue only, and a
  // captions track with no src loads nothing. Whether
  // a video actually has speech cannot be judged from
  // the markup, so a muted autoplay loop with no
  // controls (the usual silent background video),
  // hidden, aria-hidden and presentational videos, and
  // a video with no source at all pass. One finding
  // per video.
  document.querySelectorAll('video').forEach(el => {
    const role = (el.getAttribute('role') || '').trim()
      .toLowerCase().split(/\s+/)[0];
    if (role === 'presentation' || role === 'none') return;
    if (el.closest('[hidden]')) return;
    if (el.closest('[aria-hidden="true"]')) return;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' ||
        cs.visibility === 'hidden' ||
        cs.visibility === 'collapse') return;
    const hasSource = (el.getAttribute('src') || '').trim() ||
      Array.from(el.querySelectorAll('source'))
        .some(s => (s.getAttribute('src') || '').trim());
    if (!hasSource) return;
    if (el.muted && el.autoplay && el.loop &&
        !el.controls) return;
    const hasCaptions = Array.from(
        el.querySelectorAll('track'))
      .some(t => (t.getAttribute('kind') || '').trim()
          .toLowerCase() === 'captions' &&
        (t.getAttribute('src') || '').trim());
    if (hasCaptions) return;
    findings.push({type: 'video-caption',
      severity: 'major',
      detail: '<video> has no captions track, so ' +
        'viewers who cannot hear it (or watch with the ' +
        'sound off) miss the speech and meaningful ' +
        'sounds; add <track kind="captions" ' +
        'src="captions.vtt"> inside the video ' +
        '(subtitles alone do not cover sound cues), ' +
        'or mark a silent background video muted, ' +
        'autoplay and loop with no controls',
      element: 'video', px: 0});
  });
  // Autoplay audio: an <audio> or <video> that starts
  // playing sound on its own with no controls (the axe
  // no-autoplay-audio rule, WCAG 1.4.2) talks over a
  // screen reader and gives the visitor no way to stop
  // or mute it. Let the visitor press play, keep any
  // unavoidable autoplay sound to 3 seconds or less
  // without looping, or add controls. A muted or
  // zero-volume element, one with controls, one with
  // no source, and a known clip of 3 seconds or less
  // that does not loop pass. A loop plays forever, so
  // it is flagged however short the clip is, and an
  // unknown duration is flagged because the markup
  // alone cannot show the sound stops in time. Hidden
  // media still makes sound, so it is not skipped.
  // One finding per element.
  document.querySelectorAll('audio, video').forEach(el => {
    if (!el.autoplay || el.controls) return;
    if (el.muted || el.volume === 0) return;
    const hasSource = (el.getAttribute('src') || '').trim() ||
      Array.from(el.querySelectorAll('source'))
        .some(src => (src.getAttribute('src') || '').trim());
    if (!hasSource) return;
    if (!el.loop && isFinite(el.duration) &&
        el.duration <= 3) return;
    const tag = el.tagName.toLowerCase();
    findings.push({type: 'no-autoplay-audio',
      severity: 'major',
      detail: '<' + tag + '> autoplays sound with no ' +
        'controls, so it talks over a screen reader ' +
        'and the visitor cannot stop or mute it; ' +
        'remove autoplay and let the visitor press ' +
        'play, mute a background video, keep autoplay ' +
        'sound to 3 seconds or less without looping, ' +
        'or add controls',
      element: tag, px: 0});
  });
  // Marquee: a visible <marquee> (the axe marquee
  // rule, WCAG 2.2.2) scrolls its content on its own
  // and gives the visitor no way to pause, stop or
  // hide it, so slow readers and screen magnifier
  // users never see the whole line at once. None of
  // its attributes (scrollamount, scrolldelay,
  // behavior, direction) add user control. Show the
  // content as static text, or use a CSS animation
  // with a visible pause control that respects
  // prefers-reduced-motion. Hidden and aria-hidden
  // marquees pass, since nothing scrolls in front of
  // the visitor. One finding per marquee.
  document.querySelectorAll('marquee').forEach(el => {
    if (el.closest('[hidden]')) return;
    if (el.closest('[aria-hidden="true"]')) return;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' ||
        cs.visibility === 'hidden' ||
        cs.visibility === 'collapse') return;
    const text = (el.textContent || '').trim()
      .replace(/\s+/g, ' ');
    findings.push({type: 'marquee',
      severity: 'major',
      detail: '<marquee>' + (text ?
        ' ("' + text.slice(0, 40) + '")' : '') +
        ' scrolls content with no way to pause, stop ' +
        'or hide it, so slow readers and magnifier ' +
        'users cannot read the whole line; show it as ' +
        'static text, or use an animation with a ' +
        'visible pause control that respects ' +
        'prefers-reduced-motion',
      element: 'marquee', px: 0});
  });
  // Blink: a visible <blink> (the axe blink rule,
  // WCAG 2.2.2) is deprecated markup whose only job
  // was flashing text on and off with no way to
  // pause, stop or hide it. Modern browsers show it
  // as static text, but the tag still signals an
  // intent to flash, and any environment that honours
  // it makes the line hard to read and pulls focus
  // from everything beside it. Show the emphasis
  // statically instead, with bold text, a border or
  // a badge, and say urgency in words. Hidden and
  // aria-hidden blinks pass, since nothing flashes
  // in front of the visitor. One finding per blink.
  document.querySelectorAll('blink').forEach(el => {
    if (el.closest('[hidden]')) return;
    if (el.closest('[aria-hidden="true"]')) return;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' ||
        cs.visibility === 'hidden' ||
        cs.visibility === 'collapse') return;
    const text = (el.textContent || '').trim()
      .replace(/\s+/g, ' ');
    findings.push({type: 'blink',
      severity: 'major',
      detail: '<blink>' + (text ?
        ' ("' + text.slice(0, 40) + '")' : '') +
        ' is deprecated flashing-text markup with no ' +
        'way to pause, stop or hide it; show the ' +
        'emphasis statically with bold text, a border ' +
        'or a badge, and say any urgency in words',
      element: 'blink', px: 0});
  });
  // Server-side image map: a visible <img ismap>
  // inside a link (the axe server-side-image-map
  // rule, WCAG 2.1.1) sends the x and y coordinates
  // of a mouse click to the server, which decides
  // where to go. A keyboard cannot pick a spot on
  // the picture, and no region has a name a screen
  // reader or voice control can target. Replace it
  // with plain links, or a client-side map: usemap
  // on the image plus a <map> whose <area> elements
  // each carry href and alt. An ismap image with no
  // enclosing link is inert, and hidden, aria-hidden
  // and display:none maps pass, since nothing there
  // is reachable. One finding per image.
  document.querySelectorAll('img[ismap]').forEach(el => {
    if (!el.closest('a[href]')) return;
    if (el.closest('[hidden]')) return;
    if (el.closest('[aria-hidden="true"]')) return;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' ||
        cs.visibility === 'hidden' ||
        cs.visibility === 'collapse') return;
    const alt = (el.getAttribute('alt') || '').trim()
      .replace(/\s+/g, ' ');
    findings.push({type: 'server-side-image-map',
      severity: 'minor',
      detail: '<img ismap>' + (alt ?
        ' ("' + alt.slice(0, 40) + '")' : '') +
        ' inside a link sends click coordinates to ' +
        'the server, so keyboard users cannot pick a ' +
        'region and no region has a name; replace it ' +
        'with plain links, or a client-side map using ' +
        'usemap and <area> elements with href and alt',
      element: 'img', px: 0});
  });
  // Language mismatch: an <html> carrying both lang
  // and xml:lang with different base languages (the
  // axe html-xml-lang-mismatch rule, WCAG 3.1.1)
  // gives tools conflicting answers about the page
  // language, usually a fossil from an XHTML template
  // where one attribute was updated and the other
  // was not. Which one wins depends on how the page
  // was parsed, so a screen reader may pick the
  // wrong voice and pronunciation. Set both to the
  // page's real language, or drop xml:lang on an
  // HTML5 page, where lang alone is enough. Only
  // the base language must agree: lang="en-US" with
  // xml:lang="en-GB" passes. A page with only one
  // of the two, and a malformed value, are left to
  // the html-lang check above. One finding per page.
  const xmlLang = (doc.getAttribute('xml:lang') || '')
    .trim();
  const langTag = /^[a-zA-Z]{2,3}(-[a-zA-Z0-9]{2,8})*$/;
  if (lang && xmlLang && langTag.test(lang) &&
      langTag.test(xmlLang) &&
      lang.split('-')[0].toLowerCase() !==
        xmlLang.split('-')[0].toLowerCase()) {
    findings.push({type: 'html-xml-lang-mismatch',
      severity: 'minor',
      detail: '<html lang="' + lang.slice(0, 40) +
        '" xml:lang="' + xmlLang.slice(0, 40) +
        '"> names two different base languages, so ' +
        'tools disagree about the page language and ' +
        'a screen reader may use the wrong voice; ' +
        'set both to the page language, or drop ' +
        'xml:lang on an HTML5 page',
      element: 'html', px: 0});
  }
  // Audio captions: an <audio> with a source but no
  // captions track and no transcript on the page
  // (the axe audio-caption rule, WCAG 1.2.1) gives
  // deaf and hard-of-hearing listeners nothing at
  // all, since sound is the whole content. Browsers
  // do not render captions for audio-only media, so
  // a transcript on the page or linked from it is
  // the fix that helps most; a captions track with
  // a src also counts, while a subtitles track
  // alone does not, as it carries dialogue only.
  // A transcript link, button or summary, an element
  // whose id or class names it a transcript with
  // text inside, or an aria-describedby pointing at
  // real text all pass. Hidden, aria-hidden,
  // display:none, muted and source-less audio pass,
  // since nothing is presented to hear. One finding
  // per audio element.
  const pageTranscript = Array.from(document
      .querySelectorAll('a, button, summary'))
    .some(el => /transcript/i.test(
      el.textContent || '')) ||
    Array.from(document.querySelectorAll(
      '[id*="transcript" i], [class*="transcript" i]'))
    .some(el => (el.textContent || '').trim());
  document.querySelectorAll('audio').forEach(el => {
    const role = (el.getAttribute('role') || '').trim()
      .toLowerCase().split(/\s+/)[0];
    if (role === 'presentation' || role === 'none') return;
    if (el.closest('[hidden]')) return;
    if (el.closest('[aria-hidden="true"]')) return;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' ||
        cs.visibility === 'hidden' ||
        cs.visibility === 'collapse') return;
    if (el.muted) return;
    const hasSource = (el.getAttribute('src') || '').trim() ||
      Array.from(el.querySelectorAll('source'))
        .some(s => (s.getAttribute('src') || '').trim());
    if (!hasSource) return;
    const hasCaptions = Array.from(
        el.querySelectorAll('track'))
      .some(t => (t.getAttribute('kind') || '').trim()
          .toLowerCase() === 'captions' &&
        (t.getAttribute('src') || '').trim());
    if (hasCaptions || pageTranscript) return;
    const describedby = (el.getAttribute(
        'aria-describedby') || '')
      .trim().split(/\s+/).filter(Boolean);
    if (describedby.some(id => {
      const ref = document.getElementById(id);
      return ref && (ref.textContent || '').trim();
    })) return;
    findings.push({type: 'audio-caption',
      severity: 'major',
      detail: '<audio> has no captions track and the ' +
        'page offers no transcript, so listeners who ' +
        'cannot hear it get none of the speech or ' +
        'meaningful sounds; add a transcript on the ' +
        'page or linked from it, or a <track ' +
        'kind="captions" src="captions.vtt"> inside ' +
        'the audio (subtitles alone do not cover ' +
        'sound cues)',
      element: 'audio', px: 0});
  });
  // Table duplicate name: a <table> whose summary
  // attribute repeats its <caption> word for word
  // (the axe table-duplicate-name rule, a best
  // practice) makes a screen reader announce the
  // same title twice. The caption is the visible
  // title; summary, now obsolete in HTML, was meant
  // to add how the table is laid out. Drop the
  // repeated summary, or move any real extra help
  // into visible text linked with aria-describedby.
  // Letter case and extra whitespace do not make
  // the two different. A caption or summary on its
  // own, different texts, and hidden, aria-hidden
  // and display:none tables pass. One finding per
  // table, quoting the repeated title.
  document.querySelectorAll('table[summary]')
      .forEach(el => {
    if (el.closest('[hidden]')) return;
    if (el.closest('[aria-hidden="true"]')) return;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' ||
        cs.visibility === 'hidden' ||
        cs.visibility === 'collapse') return;
    const norm = text => (text || '').trim()
      .replace(/\s+/g, ' ').toLowerCase();
    const summary = norm(el.getAttribute('summary'));
    const captionEl = el.querySelector(
      ':scope > caption');
    const caption = norm(captionEl &&
      captionEl.textContent);
    if (!summary || summary !== caption) return;
    findings.push({type: 'table-duplicate-name',
      severity: 'minor',
      detail: '<table> summary repeats its caption ' +
        '("' + caption.slice(0, 40) + '"), so a ' +
        'screen reader announces the same title ' +
        'twice; drop the obsolete summary attribute, ' +
        'or put real extra help in visible text ' +
        'linked with aria-describedby',
      element: 'table', px: 0});
  });
  // Table fake caption: a data table with no
  // <caption> whose first row is a single cell
  // spanning every column (the axe
  // table-fake-caption rule, WCAG 1.3.1) uses a
  // data or header cell as its title. It looks
  // like a caption, but a screen reader reads it
  // as part of the first row and never announces
  // it as the table's name. Move the text into a
  // <caption> as the first child of the table and
  // delete the row. A real caption, a cell that
  // spans only some columns, a one-column or
  // one-row table, a layout table (role
  // presentation or none), an empty spanning
  // cell, and hidden, aria-hidden and
  // display:none tables pass. One finding per
  // table, quoting the faked title.
  document.querySelectorAll('table').forEach(el => {
    if (el.closest('[hidden]')) return;
    if (el.closest('[aria-hidden="true"]')) return;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' ||
        cs.visibility === 'hidden' ||
        cs.visibility === 'collapse') return;
    const role = (el.getAttribute('role') || '')
      .trim().toLowerCase();
    if (role === 'presentation' || role === 'none') return;
    if (el.querySelector(':scope > caption')) return;
    const rows = Array.from(el.rows || []);
    if (rows.length < 2) return;
    const span = cell => Math.max(1,
      parseInt(cell.getAttribute('colspan'), 10) || 1);
    const columns = Math.max(...rows.map(row =>
      Array.from(row.cells).reduce(
        (total, cell) => total + span(cell), 0)));
    if (columns < 2) return;
    const firstCells = Array.from(rows[0].cells);
    if (firstCells.length !== 1) return;
    if (span(firstCells[0]) < columns) return;
    const title = (firstCells[0].textContent || '')
      .trim().replace(/\s+/g, ' ');
    if (!title) return;
    findings.push({type: 'table-fake-caption',
      severity: 'major',
      detail: '<table> fakes its caption with a ' +
        'first-row cell spanning all ' + columns +
        ' columns ("' + title.slice(0, 40) + '"), ' +
        'so a screen reader reads the title as a ' +
        'data cell instead of announcing it as the ' +
        'table name; move the text into a ' +
        '<caption> as the first child of the table ' +
        'and delete the row',
      element: 'table', px: 0});
  });
  // Skip link: an in-page link placed before the
  // first link to another page and hidden off
  // screen until focused (the axe skip-link rule,
  // a best practice supporting WCAG 2.4.1) is how
  // keyboard users jump past the navigation. If
  // its fragment matches no id or name on the
  // page, pressing Enter does nothing and focus
  // stays at the top, so the whole menu must be
  // tabbed through anyway. Give the main content
  // the id the link uses, ideally with
  // tabindex="-1" so focus really moves there.
  // A visible fragment link is ordinary in-page
  // navigation and is not judged here, nor is a
  // fragment link after the first other-page
  // link, an empty "#" href, or a link removed
  // with display:none, visibility:hidden, hidden
  // or aria-hidden. A target that exists passes,
  // even a hidden one, which needs a person to
  // judge. One finding per broken skip link.
  const skipLinks = [];
  for (const el of document.querySelectorAll('a[href]')) {
    const href = (el.getAttribute('href') || '').trim();
    if (!/^#.+/.test(href) && !/^\/#.+/.test(href)) break;
    skipLinks.push(el);
  }
  skipLinks.forEach(el => {
    if (el.closest('[hidden]')) return;
    if (el.closest('[aria-hidden="true"]')) return;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' ||
        cs.visibility === 'hidden' ||
        cs.visibility === 'collapse') return;
    const r = el.getBoundingClientRect();
    const offScreen = r.right <= 0 || r.bottom <= 0 ||
      r.left >= vw || (r.width <= 1 && r.height <= 1);
    if (!offScreen) return;
    const href = (el.getAttribute('href') || '').trim();
    let fragment = href.replace(/^\/?#/, '');
    try { fragment = decodeURIComponent(fragment); }
    catch (e) { /* keep the raw fragment */ }
    if (document.getElementById(fragment)) return;
    const named = Array.from(
      document.querySelectorAll('[name]'))
      .some(n => n.getAttribute('name') === fragment);
    if (named) return;
    const text = (el.textContent || '').trim()
      .replace(/\s+/g, ' ').slice(0, 40);
    findings.push({type: 'skip-link',
      severity: 'minor',
      detail: 'Skip link "' + (text || href) +
        '" points at ' + href.slice(0, 40) +
        ', but no element on the page has that id ' +
        'or name, so pressing Enter does nothing ' +
        'and keyboard users must tab through the ' +
        'navigation anyway; give the main content ' +
        'that id, ideally with tabindex="-1" so ' +
        'focus moves there',
      element: 'a', px: 0});
  });
  // Colour contrast: visible text whose colour is too
  // close to the solid background behind it (the axe
  // color-contrast rule, WCAG 1.4.3) cannot be read by
  // people with low vision, and washes out further in
  // bright light on a phone. Normal text needs 4.5:1;
  // large text (at least 24px, or 18.66px bold) needs
  // 3:1. The background is resolved by compositing
  // translucent background layers up the ancestors
  // over the white page canvas, and translucent text
  // is composited over that background. Text over a
  // background image or gradient, text with a shadow,
  // transparent text, disabled controls (exempt under
  // WCAG), and hidden, aria-hidden or visually hidden
  // text are not judged, because no single ratio
  // describes them. One finding per element with
  // direct text, quoting the ratio found and needed.
  const parseColour = value => {
    const match = /^rgba?\\(([^)]+)\\)$/.exec(
      (value || '').trim());
    if (!match) return null;
    const parts = match[1].split(/[\\s,/]+/)
      .filter(Boolean).map(Number);
    if (parts.length < 3 || parts.some(isNaN)) return null;
    return {r: parts[0], g: parts[1], b: parts[2],
      a: parts.length > 3 ? parts[3] : 1};
  };
  const over = (top, bottom) => ({
    r: top.r * top.a + bottom.r * (1 - top.a),
    g: top.g * top.a + bottom.g * (1 - top.a),
    b: top.b * top.a + bottom.b * (1 - top.a),
    a: 1});
  const luminance = c => {
    const channel = v => {
      v = v / 255;
      return v <= 0.03928 ? v / 12.92 :
        Math.pow((v + 0.055) / 1.055, 2.4);
    };
    return 0.2126 * channel(c.r) +
      0.7152 * channel(c.g) + 0.0722 * channel(c.b);
  };
  document.querySelectorAll('body *').forEach(el => {
    const tag = el.tagName.toLowerCase();
    if (['script', 'style', 'template', 'option',
        'optgroup', 'noscript'].includes(tag)) return;
    const text = Array.from(el.childNodes)
      .filter(n => n.nodeType === 3)
      .map(n => n.textContent).join(' ')
      .trim().replace(/\\s+/g, ' ');
    if (!text) return;
    if (el.closest('[aria-hidden="true"]')) return;
    if (el.disabled || el.closest('fieldset[disabled]')) return;
    if (el.closest('[aria-disabled="true"]')) return;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' ||
        cs.visibility === 'hidden' ||
        cs.visibility === 'collapse') return;
    if (cs.textShadow && cs.textShadow !== 'none') return;
    const r = el.getBoundingClientRect();
    if (r.width <= 1 || r.height <= 1) return;
    let opacity = 1;
    const layers = [];
    let node = el;
    let judged = true;
    while (node) {
      const ncs = getComputedStyle(node);
      opacity *= parseFloat(ncs.opacity);
      const layer = parseColour(ncs.backgroundColor);
      if (layer && layer.a > 0) {
        if (ncs.backgroundImage &&
            ncs.backgroundImage !== 'none') {
          judged = false;
          break;
        }
        layers.push(layer);
        if (layer.a >= 1) break;
      } else if (ncs.backgroundImage &&
          ncs.backgroundImage !== 'none') {
        judged = false;
        break;
      }
      node = node.parentElement;
    }
    if (!judged || !(opacity > 0)) return;
    let background = {r: 255, g: 255, b: 255, a: 1};
    layers.reverse().forEach(layer => {
      background = over(layer, background);
    });
    const foreground = parseColour(
      cs.webkitTextFillColor || cs.color);
    if (!foreground || foreground.a === 0) return;
    let ink = over(foreground, background);
    if (opacity < 1) {
      ink = over({r: ink.r, g: ink.g, b: ink.b,
        a: opacity}, background);
    }
    const light = Math.max(luminance(ink),
      luminance(background));
    const dark = Math.min(luminance(ink),
      luminance(background));
    const ratio = (light + 0.05) / (dark + 0.05);
    const fontPx = parseFloat(cs.fontSize);
    const weight = parseInt(cs.fontWeight, 10) ||
      (cs.fontWeight === 'bold' ? 700 : 400);
    const large = fontPx >= 24 ||
      (fontPx >= 18.66 && weight >= 700);
    const required = large ? 3 : 4.5;
    if (ratio >= required) return;
    const rgb = c => 'rgb(' + Math.round(c.r) + ', ' +
      Math.round(c.g) + ', ' + Math.round(c.b) + ')';
    findings.push({type: 'color-contrast',
      severity: 'major',
      detail: '<' + tag + '> text ' + rgb(ink) +
        ' on background ' + rgb(background) +
        ' has contrast ' + ratio.toFixed(2) +
        ':1, under the ' + required + ':1 WCAG ' +
        'minimum for ' + (large ? 'large' : 'normal') +
        ' text (' + Math.round(fontPx) + 'px), so ' +
        'people with low vision may not be able to ' +
        'read it; darken the text or lighten the ' +
        'background (or the reverse): "' +
        text.slice(0, 40) + '"',
      element: tag, px: 0});
  });
  // Layout table: a table marked role="presentation"
  // or "none" says it only positions content and has
  // no data structure (the axe layout-table rule,
  // WCAG 1.3.1). Header cells, a caption, or a
  // non-empty summary on that same table assert the
  // opposite, so assistive technology gets a table
  // that is both structureless and structured, and
  // the header or title text may be announced as if
  // it described data. Either it is a data table:
  // drop the presentation role and keep the headers
  // and caption. Or it is layout: use td cells only,
  // with no caption or summary, and prefer CSS. A
  // plain data table, a presentation table with only
  // td cells, an empty summary, and a nested data
  // table inside a layout cell pass, as do hidden,
  // aria-hidden and display:none tables. One finding
  // per layout table, naming what it wrongly uses.
  document.querySelectorAll(
      'table[role="presentation"], table[role="none"]')
      .forEach(el => {
    if (el.closest('[hidden]')) return;
    if (el.closest('[aria-hidden="true"]')) return;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' ||
        cs.visibility === 'hidden' ||
        cs.visibility === 'collapse') return;
    const own = node => node.closest('table') === el;
    const uses = [];
    const headers = Array.from(
      el.querySelectorAll('th')).filter(own);
    if (headers.length) {
      uses.push(headers.length + ' <th> header cell' +
        (headers.length === 1 ? '' : 's'));
    }
    const caption = Array.from(
      el.querySelectorAll('caption')).filter(own)[0];
    if (caption) {
      const title = (caption.textContent || '').trim()
        .replace(/\s+/g, ' ').slice(0, 40);
      uses.push('a <caption>' +
        (title ? ' ("' + title + '")' : ''));
    }
    const summary = (el.getAttribute('summary') || '')
      .trim();
    if (summary) {
      uses.push('a summary attribute ("' +
        summary.slice(0, 40) + '")');
    }
    if (!uses.length) return;
    findings.push({type: 'layout-table',
      severity: 'major',
      detail: 'Layout table (role="' +
        el.getAttribute('role') + '") uses ' +
        uses.join(', ') + ', which tells assistive ' +
        'technology this layout has data structure ' +
        'after all; if it holds data, remove the ' +
        'presentation role and keep the headers and ' +
        'caption, and if it only positions content, ' +
        'use <td> cells with no caption or summary, ' +
        'or lay it out with CSS instead',
      element: 'table', px: 0});
  });
  // Frame focusable content: an iframe or frame with
  // a negative tabindex is removed from the Tab order,
  // and everything inside it goes with it (the axe
  // frame-focusable-content rule, WCAG 2.1.1). If the
  // embed holds a booking form, payment field, map or
  // player controls, keyboard users can never reach
  // them, however reachable those controls look inside
  // the frame. Remove the tabindex and let the browser
  // move focus into the frame. Only content this page
  // can read is judged: same-origin and srcdoc frames
  // are inspected for Tab-reachable controls (links,
  // buttons, fields, summaries, media controls, nested
  // frames, tabindex 0 or above, contenteditable),
  // while a cross-origin frame cannot be read from
  // here and is left for a person to check. A frame
  // with only static text, only disabled or
  // tabindex="-1" controls, tabindex 0 or no tabindex,
  // and hidden, aria-hidden, inert or 1px tracking
  // frames pass. One finding per unreachable frame.
  document.querySelectorAll(
      'iframe[tabindex], frame[tabindex]').forEach(el => {
    const raw = (el.getAttribute('tabindex') || '')
      .trim();
    if (!/^[+-]?\\d+$/.test(raw)) return;
    if (parseInt(raw, 10) >= 0) return;
    if (el.closest('[hidden]')) return;
    if (el.closest('[aria-hidden="true"]')) return;
    if (el.closest('[inert]')) return;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' ||
        cs.visibility === 'hidden' ||
        cs.visibility === 'collapse') return;
    const r = el.getBoundingClientRect();
    if (r.width <= 1 || r.height <= 1) return;
    let inner = null;
    try { inner = el.contentDocument; } catch (e) {
      return;
    }
    if (!inner || !inner.body) return;
    const view = inner.defaultView;
    const reachable = Array.from(inner.querySelectorAll(
      'a[href], area[href], button, input, select, ' +
      'textarea, summary, iframe, frame, ' +
      'audio[controls], video[controls], ' +
      '[tabindex], [contenteditable]')).some(node => {
      if (node.disabled) return false;
      if (node.closest('fieldset[disabled]')) return false;
      if (node.closest('[hidden]')) return false;
      if (node.closest('[aria-hidden="true"]')) return false;
      if (node.closest('[inert]')) return false;
      const type = (node.getAttribute('type') || '')
        .toLowerCase();
      if (type === 'hidden') return false;
      const tab = (node.getAttribute('tabindex') || '')
        .trim();
      if (/^[+-]?\\d+$/.test(tab) &&
          parseInt(tab, 10) < 0) return false;
      const editable = (node.getAttribute(
        'contenteditable') || '').toLowerCase();
      if (editable === 'false' &&
          !/^(a|area|button|input|select|textarea|summary|iframe|frame|audio|video)$/
            .test(node.tagName.toLowerCase()) &&
          !node.hasAttribute('tabindex')) return false;
      if (view) {
        const ncs = view.getComputedStyle(node);
        if (ncs.display === 'none' ||
            ncs.visibility === 'hidden' ||
            ncs.visibility === 'collapse') return false;
      }
      return true;
    });
    if (!reachable) return;
    const tag = el.tagName.toLowerCase();
    const name = (el.getAttribute('title') ||
      el.getAttribute('aria-label') || '').trim()
      .slice(0, 40);
    findings.push({type: 'frame-focusable-content',
      severity: 'major',
      detail: '<' + tag + '> has tabindex="' + raw +
        '" but contains keyboard-focusable content' +
        (name ? ' ("' + name + '")' : '') +
        ', so Tab skips the whole embed and keyboard ' +
        'users can never reach its links, buttons or ' +
        'fields; remove the tabindex so focus can ' +
        'enter the frame',
      element: tag, px: 0});
  });
  // Aria conditional attr: some ARIA attributes are
  // allowed only in a specific situation (the axe
  // aria-conditional-attr rule, WCAG 4.1.2). A native
  // checkbox or radio already reports its checked
  // state, so an aria-checked that disagrees gives
  // assistive technology two stories about one
  // control; remove aria-checked and let the checked
  // property (plus indeterminate for mixed) speak.
  // Likewise aria-expanded, aria-level,
  // aria-posinset and aria-setsize on a row only make
  // sense inside a treegrid, where rows nest and
  // expand; on a row of a plain table or grid they
  // promise a tree that is not there, so move
  // aria-expanded to a button in the row or build a
  // real treegrid. Matching aria-checked, rows in a
  // treegrid, and hidden or aria-hidden elements
  // pass. One finding per element, naming the
  // offending attributes.
  const conditionalVisible = el => {
    if (el.closest('[hidden]')) return false;
    if (el.closest('[aria-hidden="true"]')) return false;
    const cs = getComputedStyle(el);
    return cs.display !== 'none' &&
      cs.visibility !== 'hidden' &&
      cs.visibility !== 'collapse';
  };
  document.querySelectorAll(
      'input[type="checkbox"][aria-checked], ' +
      'input[type="radio"][aria-checked]').forEach(el => {
    const role = (el.getAttribute('role') || '')
      .trim().toLowerCase();
    if (role && role !== 'checkbox' && role !== 'radio')
      return;
    if (!conditionalVisible(el)) return;
    const stated = (el.getAttribute('aria-checked') || '')
      .trim().toLowerCase();
    if (!['true', 'false', 'mixed'].includes(stated))
      return;
    const actual = el.indeterminate ? 'mixed' :
      (el.checked ? 'true' : 'false');
    if (stated === actual) return;
    findings.push({type: 'aria-conditional-attr',
      severity: 'major',
      detail: 'Native <input type="' + el.type +
        '"> has aria-checked="' + stated +
        '" but its real state is ' +
        (actual === 'mixed' ? 'indeterminate' :
          actual === 'true' ? 'checked' : 'not checked') +
        ', so assistive technology gets two stories ' +
        'about one control; remove aria-checked and ' +
        'let the native checked state speak for itself',
      element: 'input', px: 0});
  });
  document.querySelectorAll('tr, [role="row"]')
      .forEach(el => {
    const treeAttrs = ['aria-expanded', 'aria-level',
      'aria-posinset', 'aria-setsize']
      .filter(name => el.hasAttribute(name));
    if (!treeAttrs.length) return;
    if (el.closest('[role="treegrid"]')) return;
    if (!conditionalVisible(el)) return;
    const tag = el.tagName.toLowerCase();
    findings.push({type: 'aria-conditional-attr',
      severity: 'major',
      detail: 'Row <' + tag + '> uses ' +
        treeAttrs.join(', ') +
        ' outside a treegrid, where rows cannot nest ' +
        'or expand, so the tree state it promises is ' +
        'not there; remove those attributes, put ' +
        'aria-expanded on a button inside the row, or ' +
        'make the container a real treegrid',
      element: tag, px: 0});
  });
  // Aria deprecated attr: aria-grabbed and
  // aria-dropeffect were ARIA 1.0's drag-and-drop
  // states, deprecated in ARIA 1.1 because assistive
  // technology never announced them reliably (WCAG
  // 4.1.2). Markup still carrying them looks
  // accessible while a screen reader user hears
  // nothing about what is picked up or where it can
  // drop. Remove both attributes and say it with
  // supported means instead: a handle button whose
  // pressed state means picked up, move up/down
  // buttons or arrow keys, and a live region
  // announcing the new position. Any value counts,
  // including aria-grabbed="false" and
  // aria-dropeffect="none", because both still
  // promise the retired behaviour. Hidden and
  // aria-hidden elements pass. One finding per
  // element, naming the attributes it uses.
  document.querySelectorAll(
      '[aria-grabbed], [aria-dropeffect]')
      .forEach(el => {
    if (!conditionalVisible(el)) return;
    const used = ['aria-grabbed', 'aria-dropeffect']
      .filter(name => el.hasAttribute(name))
      .map(name => name + '="' +
        (el.getAttribute(name) || '').trim() + '"');
    const tag = el.tagName.toLowerCase();
    const text = (el.textContent || '').trim()
      .replace(/\\s+/g, ' ').slice(0, 40);
    findings.push({type: 'aria-deprecated-attr',
      severity: 'minor',
      detail: '<' + tag + '> uses deprecated ' +
        used.join(' and ') +
        (text ? ' ("' + text + '")' : '') +
        ', which screen readers do not announce, so ' +
        'the drag state is lost; remove the ' +
        'attribute and use a pressed handle button, ' +
        'move buttons or arrow keys, and a live ' +
        'region announcing the new position instead',
      element: tag, px: 0});
  });
  // Aria text: role="text" asks assistive technology
  // to treat the whole subtree as one flat string of
  // plain text (the axe aria-text rule). That is a
  // VoiceOver workaround for split text nodes, but it
  // also strips the semantics of everything inside,
  // so a link, button or field in there stays in the
  // tab order while a screen reader announces it as
  // mere words with no name, role or way to activate
  // it. Move focusable elements outside the
  // role="text" element, or drop the role. Static
  // text, disabled controls, tabindex="-1" (not in
  // the tab order) and hidden or aria-hidden content
  // pass. A nested role="text" reports its own
  // focusable descendants, so the outer one does not
  // double-count them. One finding per role="text"
  // element, naming the focusable descendants.
  document.querySelectorAll('[role]').forEach(el => {
    const role = (el.getAttribute('role') || '')
      .trim().toLowerCase().split(/\\s+/)[0];
    if (role !== 'text') return;
    if (!conditionalVisible(el)) return;
    const focusable = Array.from(el.querySelectorAll(
      'a[href], area[href], button, input, select, ' +
      'textarea, iframe, [contenteditable], [tabindex]'))
      .filter(node => {
        for (let up = node.parentElement;
             up && up !== el; up = up.parentElement) {
          const upRole = (up.getAttribute('role') || '')
            .trim().toLowerCase().split(/\\s+/)[0];
          if (upRole === 'text') return false;
        }
        if (node.disabled) return false;
        if (node.tagName === 'INPUT' &&
            (node.type || '').toLowerCase() === 'hidden')
          return false;
        if (node.getAttribute('contenteditable') ===
            'false' && !node.hasAttribute('tabindex') &&
            !['A', 'AREA', 'BUTTON', 'INPUT', 'SELECT',
              'TEXTAREA', 'IFRAME']
              .includes(node.tagName)) return false;
        if (node.hasAttribute('tabindex')) {
          const tab = parseInt(
            node.getAttribute('tabindex'), 10);
          if (!(tab >= 0) &&
              !['A', 'AREA', 'BUTTON', 'INPUT',
                'SELECT', 'TEXTAREA', 'IFRAME']
                .includes(node.tagName) &&
              node.getAttribute('contenteditable') !==
                'true' &&
              node.getAttribute('contenteditable') !==
                '') return false;
          if (tab < 0) return false;
        }
        return conditionalVisible(node);
      });
    if (!focusable.length) return;
    const tag = el.tagName.toLowerCase();
    const names = focusable.map(node => {
      const label = (node.textContent ||
        node.getAttribute('aria-label') ||
        node.value || '').trim()
        .replace(/\\s+/g, ' ').slice(0, 30);
      return '<' + node.tagName.toLowerCase() + '>' +
        (label ? ' "' + label + '"' : '');
    });
    findings.push({type: 'aria-text',
      severity: 'major',
      detail: '<' + tag + ' role="text"> contains ' +
        'focusable ' + names.join(', ') +
        ', but role="text" flattens its subtree to ' +
        'plain text, so a screen reader announces ' +
        'the control as mere words with no way to ' +
        'activate it; move it outside the ' +
        'role="text" element or drop the role',
      element: tag, px: 0});
  });
  // Aria braille equivalent: aria-braillelabel and
  // aria-brailleroledescription only shorten a standard
  // accessible name or role description for a braille
  // display, where long text is slow to read cell by
  // cell (the axe aria-braille-equivalent rule, WCAG
  // 4.1.2). Without the standard equivalent there is
  // nothing to shorten: speech users get no name or
  // role description at all, and browsers may ignore
  // the braille value. A braille label needs a real
  // accessible name (aria-label, aria-labelledby
  // pointing at real text, an associated label, alt
  // text, a button input's value, or text content on
  // an element named from its content); text inside
  // a plain div does not name it, and neither does a
  // title. A braille role description needs a
  // non-empty aria-roledescription. Empty braille
  // values, and hidden or aria-hidden elements,
  // pass. One finding per element, naming every
  // braille attribute left without its equivalent.
  document.querySelectorAll(
      '[aria-braillelabel], ' +
      '[aria-brailleroledescription]').forEach(el => {
    const brailleLabel = (el.getAttribute(
      'aria-braillelabel') || '').trim();
    const brailleRole = (el.getAttribute(
      'aria-brailleroledescription') || '').trim();
    if (!brailleLabel && !brailleRole) return;
    if (!conditionalVisible(el)) return;
    const missing = [];
    if (brailleLabel) {
      let named = (el.getAttribute('aria-label') ||
        '').trim();
      if (!named) {
        const labelledby = (el.getAttribute(
          'aria-labelledby') || '').trim()
          .split(/\\s+/).filter(Boolean);
        named = labelledby.some(id => {
          const ref = document.getElementById(id);
          return ref && (ref.textContent || '').trim();
        });
      }
      if (!named && el.labels) {
        named = Array.from(el.labels).some(
          l => (l.textContent || '').trim());
      }
      if (!named) {
        named = (el.getAttribute('alt') || '').trim();
      }
      const type = (el.getAttribute('type') || '')
        .toLowerCase();
      if (!named && el.tagName === 'INPUT' &&
          ['button', 'submit', 'reset'].includes(type)) {
        named = (el.value || '').trim() ||
          (!el.hasAttribute('value') &&
           type !== 'button');
      }
      if (!named) {
        const role = (el.getAttribute('role') || '')
          .trim().toLowerCase().split(/\\s+/)[0];
        const fromContent = ['BUTTON', 'A', 'SUMMARY',
          'H1', 'H2', 'H3', 'H4', 'H5', 'H6']
          .includes(el.tagName) ||
          ['button', 'link', 'heading', 'tab',
           'menuitem', 'menuitemcheckbox',
           'menuitemradio', 'option', 'checkbox',
           'radio', 'switch', 'treeitem']
            .includes(role);
        if (fromContent) {
          const clone = el.cloneNode(true);
          clone.querySelectorAll(
            '[aria-hidden="true"]')
            .forEach(n => n.remove());
          named = (clone.textContent || '').trim();
        }
      }
      if (!named) missing.push('aria-braillelabel="' +
        brailleLabel.slice(0, 40) + '" has no ' +
        'accessible name to shorten');
    }
    if (brailleRole &&
        !(el.getAttribute('aria-roledescription') ||
          '').trim()) {
      missing.push('aria-brailleroledescription="' +
        brailleRole.slice(0, 40) + '" has no ' +
        'aria-roledescription to shorten');
    }
    if (!missing.length) return;
    const tag = el.tagName.toLowerCase();
    findings.push({type: 'aria-braille-equivalent',
      severity: 'major',
      detail: '<' + tag + '> ' + missing.join(' and ') +
        ', so only a braille display gets the short ' +
        'form while speech users get nothing and the ' +
        'braille value may be ignored; add the ' +
        'standard name or aria-roledescription first, ' +
        'or remove the braille attribute',
      element: tag, px: 0});
  });
  // Avoid inline spacing: WCAG 1.4.12 lets readers widen
  // line height to 1.5, letter spacing to 0.12em and word
  // spacing to 0.16em with their own stylesheet. An inline
  // style marked !important beats that override, so a value
  // below those amounts locks the spacing in (the axe
  // avoid-inline-spacing rule). Values at or above the
  // amounts, plain inline styles a reader stylesheet can
  // still beat, hidden elements and elements with no text
  // pass. Line height only counts when the text wraps onto
  // more than one line. One finding per element.
  document.querySelectorAll('[style]').forEach(el => {
    if (!(el.textContent || '').trim()) return;
    if (!conditionalVisible(el)) return;
    const cs = getComputedStyle(el);
    const fontPx = parseFloat(cs.fontSize) || 16;
    const rootPx = parseFloat(getComputedStyle(
      document.documentElement).fontSize) || 16;
    const locked = [];
    const ratio = (prop) => {
      if (el.style.getPropertyPriority(prop) !==
          'important') return null;
      const raw = el.style.getPropertyValue(prop)
        .trim().toLowerCase();
      if (!raw) return null;
      if (raw === 'normal') return 0;
      const m = raw.match(
        /^(-?[\d.]+)(px|em|rem|%|pt)?$/);
      if (!m) return null;
      const n = parseFloat(m[1]);
      const unit = m[2] || '';
      if (unit === 'px') return n / fontPx;
      if (unit === 'pt') return n * 96 / 72 / fontPx;
      if (unit === 'em') return n;
      if (unit === 'rem') return n * rootPx / fontPx;
      if (unit === '%') return n / 100;
      return n;
    };
    const letter = ratio('letter-spacing');
    if (letter !== null && letter < 0.12) {
      locked.push('letter-spacing: ' +
        el.style.getPropertyValue('letter-spacing')
          .trim() + ' !important');
    }
    const word = ratio('word-spacing');
    if (word !== null && word < 0.16) {
      locked.push('word-spacing: ' +
        el.style.getPropertyValue('word-spacing')
          .trim() + ' !important');
    }
    const line = ratio('line-height');
    if (line !== null && line < 1.5) {
      const linePx = line > 0 ? line * fontPx
        : parseFloat(cs.lineHeight) || fontPx;
      if (el.getBoundingClientRect().height >
          linePx * 1.5) {
        locked.push('line-height: ' +
          el.style.getPropertyValue('line-height')
            .trim() + ' !important');
      }
    }
    if (!locked.length) return;
    const tag = el.tagName.toLowerCase();
    findings.push({type: 'avoid-inline-spacing',
      severity: 'major',
      detail: '<' + tag + '> locks ' +
        locked.join(', ') +
        ' inline, so a reader stylesheet cannot widen ' +
        'the spacing to the WCAG 1.4.12 amounts ' +
        '(line-height 1.5, letter-spacing 0.12em, ' +
        'word-spacing 0.16em); drop the !important or ' +
        'move the spacing into a stylesheet rule',
      element: tag, px: 0});
  });
  // Focus order semantics: a non-native element put in the
  // Tab order with tabindex 0 or above but no role that says
  // what it does (the axe focus-order-semantics rule, an
  // experimental best practice supporting WCAG 1.3.1 and
  // 2.4.3, hence minor). A clickable card built as
  // <div tabindex="0"> is the usual case: a screen reader
  // announces its text and nothing else, so a keyboard user
  // lands on a stop with no idea whether Enter, Space or
  // typing does anything. Use a native button or link, add
  // the widget role the behaviour matches (with its keys),
  // name a scrollable area role="region" with a label, or
  // drop the tabindex if it does nothing. Widget, landmark
  // and tooltip roles pass, as do native controls,
  // contenteditable fields, tabindex="-1" (script focus
  // only) and hidden or aria-hidden elements.
  // role="presentation"/"none" and invalid roles are left
  // to their own checks so nothing is reported twice.
  const focusRoles = new Set(['button', 'link', 'checkbox',
    'radio', 'switch', 'tab', 'menuitem',
    'menuitemcheckbox', 'menuitemradio', 'option',
    'textbox', 'searchbox', 'combobox', 'listbox',
    'slider', 'spinbutton', 'scrollbar', 'menu',
    'menubar', 'tree', 'treeitem', 'treegrid', 'grid',
    'dialog', 'alertdialog', 'region', 'navigation',
    'main', 'banner', 'contentinfo', 'complementary',
    'search', 'form', 'tooltip', 'application',
    'document', 'log', 'status', 'timer']);
  document.querySelectorAll('[tabindex]').forEach(el => {
    const raw = (el.getAttribute('tabindex') || '').trim();
    if (!/^[+-]?\\d+$/.test(raw) || parseInt(raw, 10) < 0) {
      return;
    }
    if (el.matches('a[href], button, input, select, ' +
        'textarea, summary, iframe, audio[controls], ' +
        'video[controls]')) return;
    if (el.hasAttribute('contenteditable') &&
        el.getAttribute('contenteditable') !== 'false') {
      return;
    }
    if (!conditionalVisible(el)) return;
    const role = (el.getAttribute('role') || '').trim()
      .toLowerCase().split(/\\s+/)[0] || '';
    if (focusRoles.has(role)) return;
    if (role === 'presentation' || role === 'none') return;
    // An unknown role is the aria-roles check's finding.
    if (role && typeof validRoles !== 'undefined' &&
        !validRoles.has(role)) return;
    const tag = el.tagName.toLowerCase();
    const text = (el.textContent ||
      el.getAttribute('aria-label') || '').trim()
      .replace(/\\s+/g, ' ').slice(0, 40);
    findings.push({type: 'focus-order-semantics',
      severity: 'minor',
      detail: '<' + tag + '> is in the Tab order ' +
        '(tabindex="' + parseInt(raw, 10) + '") but ' +
        (role ? 'role="' + role + '" does not say what ' +
          'it does' : 'has no role saying what it does') +
        ', so a screen reader announces its text with ' +
        'no hint what pressing a key will do; use a ' +
        'native button or link, add the matching widget ' +
        'role, or remove the tabindex' +
        (text ? ': "' + text + '"' : ''),
      element: tag, px: 0});
  });
  // Aria treeitem name: a treeitem is one node in a tree
  // (a file explorer, a nested menu), so with no
  // accessible name a screen reader announces only its
  // level and position and the user cannot tell one node
  // from another (the axe aria-treeitem-name rule, a
  // best practice supporting WCAG 4.1.2). Unlike a meter,
  // a treeitem is named from its own content: its text,
  // or the alt of an image inside it, counts, as do
  // aria-label, aria-labelledby pointing at real text,
  // and a title. Text inside a nested treeitem or group
  // belongs to those child nodes, not to this one, so a
  // parent holding only named children is still unnamed.
  // Hidden and aria-hidden treeitems pass. One finding
  // per unnamed treeitem.
  document.querySelectorAll('[role]').forEach(el => {
    const role = (el.getAttribute('role') || '').trim()
      .toLowerCase().split(/\s+/)[0];
    if (role !== 'treeitem') return;
    if (!conditionalVisible(el)) return;
    if ((el.getAttribute('aria-label') || '').trim()) return;
    const labelledby = (el.getAttribute('aria-labelledby') || '')
      .trim().split(/\s+/).filter(Boolean);
    if (labelledby.some(id => {
      const target = document.getElementById(id);
      return target && (target.textContent || '').trim();
    })) return;
    if ((el.getAttribute('title') || '').trim()) return;
    const clone = el.cloneNode(true);
    clone.querySelectorAll(
      '[role="treeitem"], [role="group"], ' +
      '[aria-hidden="true"], [hidden], script, style')
      .forEach(node => node.remove());
    const ownText = (clone.textContent || '').trim();
    const imgAlt = Array.from(clone.querySelectorAll('img'))
      .some(img => (img.getAttribute('alt') || '').trim());
    if (ownText || imgAlt) return;
    const tag = el.tagName.toLowerCase();
    findings.push({type: 'aria-treeitem-name',
      severity: 'major',
      detail: '<' + tag + ' role="treeitem"> has no ' +
        'accessible name, so a screen reader announces ' +
        'only its level and position in the tree and the ' +
        'user cannot tell it from the other nodes; put ' +
        'its label text inside it, or add an aria-label ' +
        'or an aria-labelledby pointing at the label ' +
        '(text in nested child treeitems names those ' +
        'children, not this node)',
      element: tag, px: 0});
  });
  // Aria tab name: a tab is how a user picks which panel
  // to see, so with no accessible name a screen reader
  // announces only "tab, selected, 1 of 3" and voice
  // control has no words to say to pick it (the axe
  // aria-tab-name rule, WCAG 4.1.2). Icon-only tabs are
  // the usual case. Its own text, or the alt of an image
  // inside it, names it, as do aria-label,
  // aria-labelledby pointing at real text, and a title.
  // A native button with role="tab" is left to the
  // control-name check so it is not reported twice.
  // Hidden and aria-hidden tabs pass. One finding per
  // unnamed tab.
  document.querySelectorAll('[role]').forEach(el => {
    const role = (el.getAttribute('role') || '').trim()
      .toLowerCase().split(/\s+/)[0];
    if (role !== 'tab') return;
    if (el.tagName.toLowerCase() === 'button') return;
    if (!conditionalVisible(el)) return;
    if ((el.getAttribute('aria-label') || '').trim()) return;
    const labelledby = (el.getAttribute('aria-labelledby') || '')
      .trim().split(/\s+/).filter(Boolean);
    if (labelledby.some(id => {
      const target = document.getElementById(id);
      return target && (target.textContent || '').trim();
    })) return;
    if ((el.getAttribute('title') || '').trim()) return;
    const clone = el.cloneNode(true);
    clone.querySelectorAll(
      '[aria-hidden="true"], [hidden], script, style')
      .forEach(node => node.remove());
    const ownText = (clone.textContent || '').trim();
    const imgAlt = Array.from(clone.querySelectorAll('img'))
      .some(img => (img.getAttribute('alt') || '').trim());
    if (ownText || imgAlt) return;
    const tag = el.tagName.toLowerCase();
    findings.push({type: 'aria-tab-name',
      severity: 'major',
      detail: '<' + tag + ' role="tab"> has no ' +
        'accessible name, so a screen reader announces ' +
        'only its position in the tab list and the user ' +
        'cannot tell which panel it opens; put its label ' +
        'text inside it, or add an aria-label or an ' +
        'aria-labelledby pointing at the label',
      element: tag, px: 0});
  });
  // Data cells with no header: in a larger table a value
  // means little on its own, so a screen reader reads the
  // row and column headers alongside each cell; a non-empty
  // <td> with no <th> in its row or column and no headers
  // attribute is announced as a bare value with no context
  // (the axe td-has-header rule, WCAG 1.3.1). Header cells
  // styled as <td> are the usual cause. Only tables larger
  // than 3 by 3 are checked, since a small table's context
  // is usually clear from its surroundings. scope narrows
  // which cells a header heads (col/colgroup down the
  // column, row/rowgroup across the row), colspan and
  // rowspan widen it, and a headers attribute is left to
  // the td-headers-attr check so a bad one is not reported
  // twice. Empty cells, hidden and aria-hidden cells and
  // tables, cells whose role overrides their semantics,
  // and layout tables (role="presentation"/"none") pass.
  // One finding per headerless data cell.
  document.querySelectorAll('table').forEach(table => {
    const tableRole = (table.getAttribute('role') || '')
      .trim().toLowerCase().split(/\s+/)[0];
    if (tableRole === 'presentation' ||
        tableRole === 'none') return;
    if (!conditionalVisible(table)) return;
    const rows = [...table.querySelectorAll('tr')]
      .filter(tr => tr.closest('table') === table);
    const cells = [];
    const occupied = new Set();
    rows.forEach((tr, r) => {
      let c = 0;
      [...tr.children]
        .filter(el => ['th', 'td']
          .includes(el.tagName.toLowerCase()))
        .forEach(el => {
          while (occupied.has(r + ',' + c)) c++;
          const span = (name, max) => {
            const n = parseInt(el.getAttribute(name), 10);
            return Number.isFinite(n) && n > 0
              ? Math.min(n, max) : 1;
          };
          const cell = {el, tag: el.tagName.toLowerCase(),
            r, c, rowspan: span('rowspan', 65534),
            colspan: span('colspan', 1000)};
          for (let dr = 0; dr < cell.rowspan; dr++) {
            for (let dc = 0; dc < cell.colspan; dc++) {
              occupied.add((r + dr) + ',' + (c + dc));
            }
          }
          cells.push(cell);
          c += cell.colspan;
        });
    });
    const rowCount = cells.reduce(
      (max, cell) => Math.max(max, cell.r + cell.rowspan), 0);
    const colCount = cells.reduce(
      (max, cell) => Math.max(max, cell.c + cell.colspan), 0);
    if (rowCount <= 3 || colCount <= 3) return;
    const headers = cells.filter(cell => {
      if (cell.tag !== 'th' || !conditionalVisible(cell.el)) {
        return false;
      }
      const role = (cell.el.getAttribute('role') || '')
        .trim().toLowerCase().split(/\s+/)[0];
      return !role || role === 'columnheader' ||
        role === 'rowheader';
    });
    const overlaps = (a, aSpan, b, bSpan) =>
      a < b + bSpan && b < a + aSpan;
    cells.filter(cell => cell.tag === 'td').forEach(cell => {
      if (!conditionalVisible(cell.el)) return;
      const role = (cell.el.getAttribute('role') || '')
        .trim().toLowerCase().split(/\s+/)[0];
      if (role === 'presentation' || role === 'none' ||
          role === 'columnheader' ||
          role === 'rowheader') return;
      if ((cell.el.getAttribute('headers') || '').trim()) {
        return;
      }
      const text = (cell.el.textContent || '').trim();
      const imgAlt = Array.from(
        cell.el.querySelectorAll('img'))
        .some(img => (img.getAttribute('alt') || '').trim());
      if (!text && !imgAlt) return;
      const hasHeader = headers.some(head => {
        const scope = (head.el.getAttribute('scope') || '')
          .trim().toLowerCase();
        const lookDown = scope !== 'row' &&
          scope !== 'rowgroup';
        const lookAcross = scope !== 'col' &&
          scope !== 'colgroup';
        return (lookDown && overlaps(head.c, head.colspan,
            cell.c, cell.colspan)) ||
          (lookAcross && overlaps(head.r, head.rowspan,
            cell.r, cell.rowspan));
      });
      if (hasHeader) return;
      findings.push({type: 'td-has-header',
        severity: 'major',
        detail: '<td> in a ' + rowCount + ' by ' + colCount +
          ' table has no <th> header in its row or column, ' +
          'so a screen reader announces its value with no ' +
          'context for what it means; mark the header cells ' +
          'up as <th> with scope="col" or scope="row", or ' +
          'point the cell at its headers with a headers ' +
          'attribute: "' + text.slice(0, 40) + '"',
        element: 'td', px: 0});
    });
  });
  // Link in text block: a link inside a paragraph, list
  // item or table cell that only colour sets apart from
  // the words around it (the axe link-in-text-block
  // rule, WCAG 1.4.1 Use of Color) is invisible as a
  // link to anyone who cannot tell that colour apart,
  // however well it contrasts with the background.
  // Removing the underline with a site-wide
  // text-decoration: none is the usual cause. The link
  // passes with any non-colour cue the surrounding text
  // does not have (an underline or other decoration, a
  // top or bottom border, an outline, a background
  // image, or a different font weight, style, size or
  // family), with a background at least 3:1 against the
  // surrounding background, or with link text at least
  // 3:1 against the surrounding text colour. Standalone
  // links (navigation, buttons, cards, a list item that
  // is only the link), image-only links, block-level
  // links, and hidden or aria-hidden links are not
  // judged. One finding per colour-only link, quoting
  // the contrast against the surrounding text.
  const blockBackground = el => {
    let node = el;
    while (node) {
      const layer = parseColour(
        getComputedStyle(node).backgroundColor);
      if (layer && layer.a >= 1) return layer;
      node = node.parentElement;
    }
    return {r: 255, g: 255, b: 255, a: 1};
  };
  const colourRatio = (one, two) => {
    const light = Math.max(luminance(one), luminance(two));
    const dark = Math.min(luminance(one), luminance(two));
    return (light + 0.05) / (dark + 0.05);
  };
  document.querySelectorAll('a[href], [role="link"]')
      .forEach(el => {
    if (!conditionalVisible(el)) return;
    const cs = getComputedStyle(el);
    if (!['inline', 'inline-block'].includes(cs.display)) {
      return;
    }
    const rect = el.getBoundingClientRect();
    if (rect.width <= 1 || rect.height <= 1) return;
    const text = (el.textContent || '').trim()
      .replace(/\\s+/g, ' ');
    if (!text) return;
    const block = el.closest(
      'p, li, td, th, dd, dt, blockquote, figcaption');
    if (!block || block === el) return;
    const clone = block.cloneNode(true);
    clone.querySelectorAll('a[href], [role="link"], ' +
      'script, style').forEach(node => node.remove());
    const surrounding = (clone.textContent || '').trim()
      .replace(/\\s+/g, ' ');
    if (!/[A-Za-z]/.test(surrounding)) return;
    const bcs = getComputedStyle(block);
    const decorations = style =>
      (style.textDecorationLine || 'none').split(/\\s+/)
        .filter(line => line && line !== 'none');
    const ownDecorations = decorations(cs);
    const blockDecorations = decorations(bcs);
    const innerCue = Array.from(el.querySelectorAll('*'))
      .some(node => {
        if (!(node.textContent || '').trim()) return false;
        const ncs = getComputedStyle(node);
        return decorations(ncs).some(
            line => !blockDecorations.includes(line)) ||
          ncs.fontWeight !== bcs.fontWeight ||
          ncs.fontStyle !== bcs.fontStyle;
      });
    const bordered = ['borderTop', 'borderBottom'].some(
      side => parseFloat(cs[side + 'Width']) > 0 &&
        !['none', 'hidden'].includes(cs[side + 'Style']));
    const outlined = parseFloat(cs.outlineWidth) > 0 &&
      !['none', 'hidden'].includes(cs.outlineStyle);
    if (innerCue || bordered || outlined ||
        (cs.backgroundImage &&
         cs.backgroundImage !== 'none') ||
        ownDecorations.some(
          line => !blockDecorations.includes(line)) ||
        cs.fontWeight !== bcs.fontWeight ||
        cs.fontStyle !== bcs.fontStyle ||
        cs.fontFamily !== bcs.fontFamily ||
        Math.abs(parseFloat(cs.fontSize) -
          parseFloat(bcs.fontSize)) >= 1) return;
    const background = blockBackground(block);
    const linkBackground = parseColour(cs.backgroundColor);
    if (linkBackground && linkBackground.a > 0 &&
        colourRatio(over(linkBackground, background),
          background) >= 3) return;
    const linkColour = parseColour(
      cs.webkitTextFillColor || cs.color);
    const textColour = parseColour(bcs.color);
    if (!linkColour || !textColour ||
        linkColour.a === 0 || textColour.a === 0) return;
    const ratio = colourRatio(over(linkColour, background),
      over(textColour, background));
    if (ratio >= 3) return;
    const tag = el.tagName.toLowerCase();
    findings.push({type: 'link-in-text-block',
      severity: 'major',
      detail: '<' + tag + '> link inside a block of ' +
        'text is set apart from the surrounding words ' +
        'only by colour, and that colour contrasts ' +
        ratio.toFixed(2) + ':1 with the surrounding ' +
        'text, under the 3:1 minimum, so people who ' +
        'cannot tell the colours apart cannot see it ' +
        'is a link; underline links in body text, or ' +
        'give them a border or a different weight: "' +
        text.slice(0, 40) + '"',
      element: tag, px: 0});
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


def run_persona(browser, url, persona, out_dir, timeout=30):
    """Load url as one persona, screenshot it, run the layout checks.

    ``timeout`` is the per-page load timeout in seconds. A page that
    does not load within it raises ValueError with a plain message, so
    the caller can report a clean error instead of a Playwright trace.
    """
    from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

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
        try:
            page.goto(url, wait_until="networkidle",
                      timeout=int(timeout * 1000))
        except PlaywrightTimeoutError:
            raise ValueError(
                f"page did not load within {timeout:g}s: {url}")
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
             only_blockers=False, timeout=30):
    """Run every persona against url. Returns (results, blockers).

    Pass a Playwright browser to reuse it (tests do); otherwise a fresh
    browser is launched. The sync API allows only one Playwright session
    per thread, so callers must not open a second one while one is live.
    ``timeout`` is the per-page load timeout in seconds, passed through
    to each persona run.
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
                    results.append(run_persona(owned, url, persona, out_dir,
                                              timeout=timeout))
            finally:
                owned.close()
    else:
        for persona in personas:
            results.append(run_persona(browser, url, persona, out_dir,
                                      timeout=timeout))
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
    if args.timeout <= 0:
        print(f"error: --timeout must be greater than 0 "
              f"(got {args.timeout:g})", file=sys.stderr)
        return 2
    out_dir = Path(args.out) if args.out else Path("runs") / datetime.now(
        timezone.utc).strftime("%Y%m%d-%H%M%S")
    try:
        results, blockers = run_test(args.url, personas, out_dir,
                                     only_blockers=args.only_blockers,
                                     timeout=args.timeout)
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


def finding_key(finding):
    """Identity of a finding across runs: its type and its detail text.

    The detail carries the element, the measurement and any quoted text,
    so the same bug re-measured at the same size matches, while a changed
    measurement counts as a different finding.
    """
    return (finding["type"], finding["detail"])


def load_run(run_dir):
    """Load a run's findings.json. Raises ValueError when it is missing."""
    path = Path(run_dir) / "findings.json"
    if not path.is_file():
        raise ValueError(f"no findings.json in {run_dir}")
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def compare_runs(old, new):
    """Diff two loaded runs. Returns per-persona added/fixed/unchanged.

    ``old`` is the earlier run, ``new`` the later one. A finding present
    only in ``new`` was added (a regression or a newly exposed bug); one
    present only in ``old`` was fixed. Personas in only one run are
    compared against an empty finding list.
    """
    old_personas = {p["persona"]: p for p in old.get("personas", [])}
    new_personas = {p["persona"]: p for p in new.get("personas", [])}
    per_persona = {}
    for name in sorted(set(old_personas) | set(new_personas)):
        old_keys = {finding_key(f): f
                    for f in old_personas.get(name, {}).get("findings", [])}
        new_keys = {finding_key(f): f
                    for f in new_personas.get(name, {}).get("findings", [])}
        per_persona[name] = {
            "added": [new_keys[k] for k in new_keys if k not in old_keys],
            "fixed": [old_keys[k] for k in old_keys if k not in new_keys],
            "unchanged": [new_keys[k] for k in new_keys if k in old_keys],
        }
    return per_persona


def cmd_report(args):
    run_dir = Path(args.run)
    summary = run_dir / "SUMMARY.md"
    if not summary.is_file():
        print(f"error: no SUMMARY.md in {run_dir}", file=sys.stderr)
        return 2
    print(summary.read_text(encoding="utf-8"))
    return 0


def cmd_compare(args):
    try:
        old = load_run(args.run1)
        new = load_run(args.run2)
    except (OSError, ValueError, json.JSONDecodeError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    diff = compare_runs(old, new)
    print(f"Comparing {args.run1} -> {args.run2}")
    total_added = total_fixed = total_unchanged = 0
    for name, d in diff.items():
        n_old = len(d["fixed"]) + len(d["unchanged"])
        n_new = len(d["added"]) + len(d["unchanged"])
        total_added += len(d["added"])
        total_fixed += len(d["fixed"])
        total_unchanged += len(d["unchanged"])
        print(f"  {name}: {len(d['added'])} added, {len(d['fixed'])} fixed, "
              f"{len(d['unchanged'])} unchanged ({n_old} -> {n_new})")
    print(f"Total: {total_added} added, {total_fixed} fixed, "
          f"{total_unchanged} unchanged")
    for label, key in (("Added", "added"), ("Fixed", "fixed")):
        items = [(name, f) for name, d in diff.items() for f in d[key]]
        if not items:
            continue
        print(f"{label}:")
        for name, f in sorted(items, key=lambda t: (t[0], t[1]["type"])):
            print(f"  [{name}] {f['severity']} [{f['type']}] {f['detail']}")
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


CSV_COLUMNS = ["persona", "severity", "check", "detail", "screenshot"]


def export_findings(run, out_path):
    """Write a run's findings as CSV, one row per finding.

    Columns: persona, severity, check (the finding type), detail, and the
    screenshot file for that persona. The csv module quotes fields, so
    commas and quotes inside a detail survive the round-trip. Returns the
    number of rows written.
    """
    rows = []
    for p in run.get("personas", []):
        for f in p.get("findings", []):
            rows.append({"persona": p["persona"],
                         "severity": f["severity"],
                         "check": f["type"],
                         "detail": f["detail"],
                         "screenshot": p.get("screenshot", "")})
    with open(out_path, "w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=CSV_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    return len(rows)


def cmd_export(args):
    if args.format != "csv":
        print(f"error: unsupported export format {args.format!r} "
              "(only csv)", file=sys.stderr)
        return 2
    try:
        run = load_run(args.run)
    except (OSError, ValueError, json.JSONDecodeError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    out_path = Path(args.out) if args.out else Path(args.run) / "findings.csv"
    count = export_findings(run, out_path)
    print(f"exported {count} finding(s) to {out_path}")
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
    t.add_argument("--timeout", type=float, default=30,
                   help="per-page load timeout in seconds, default 30; "
                        "a page that never loads is an error (exit 2)")
    t.set_defaults(func=cmd_test)

    r = sub.add_parser("report", help="print the summary of a run")
    r.add_argument("run")
    r.set_defaults(func=cmd_report)

    c = sub.add_parser("compare",
                       help="list findings added and fixed between two runs")
    c.add_argument("run1", help="earlier run directory")
    c.add_argument("run2", help="later run directory")
    c.set_defaults(func=cmd_compare)

    p = sub.add_parser("personas", help="list the personas")
    p.add_argument("--file", default=str(DEFAULT_PERSONAS))
    p.set_defaults(func=cmd_personas)

    e = sub.add_parser("export", help="dump a run's findings as CSV")
    e.add_argument("run", help="run directory")
    e.add_argument("--format", default="csv",
                   help="export format, only csv")
    e.add_argument("--out", default=None,
                   help="output file, default <run>/findings.csv")
    e.set_defaults(func=cmd_export)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
