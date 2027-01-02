# agent-app-tester

Test a web app like different people on different phones, from your own machine.

Each persona is one kind of user: a viewport, a language, a text size, a
device scale factor. The tool loads your URL in a real headless Chromium
once per persona, takes a screenshot, and runs deterministic layout checks:
horizontal overflow, elements sticking out of the viewport, clipped text,
tap targets smaller than 44px, a fixed/sticky header covering content,
form fields under 16px (which make iOS Safari zoom in on focus),
viewport tags that block pinch zoom, images with no alt text,
form fields with no label, and buttons or links with no
accessible name.
It writes a screenshot per persona, a
`findings.json`, and a `SUMMARY.md` with blockers first.

No model calls, no cloud phones, nothing leaves your machine. The checks
are plain JavaScript measurements, so the same run gives the same result
every time.

## Quick start

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
playwright install chromium
python tester.py personas
python tester.py test https://example.com
python tester.py test file:///path/to/demo-app/index.html
python tester.py report runs/20261210-120000
python tester.py compare runs/20261210-120000 runs/20261210-130000
python tester.py export runs/20261210-120000
```

## Personas

Six starters in `personas.json`, each with a viewport, locale, text scale
and device scale factor:

| Persona | What it is |
| --- | --- |
| anna | iPhone SE, Swedish, largest text (2x) |
| malik | Pixel 7, 200% text |
| clara | iPad, German |
| priya | Small Android, Hindi, 150% text |
| layla | Android, Arabic, right to left |
| jonas | Large Android, English |

Run a subset with `--personas anna,malik`. Add your own by editing
`personas.json`: a name, a viewport width and height, a locale, a text
scale, and optionally `device_scale_factor`, `is_mobile`, and `rtl`.

## What it finds

| Finding | Severity |
| --- | --- |
| Page wider than the viewport | blocker (40px or more), else major |
| An element sticking out of the viewport | blocker (40px or more), else major |
| Text clipped inside a fixed-height box | major |
| A button or link smaller than 44px | minor |
| A fixed/sticky header covering content, or at least 30% of the viewport height | blocker |
| A form field with font-size under 16px (iOS Safari zooms in on focus) | major |
| A viewport tag blocking pinch zoom (`user-scalable=no` or `maximum-scale` under 2) | major |
| An image with no `alt`, `aria-label` or `aria-labelledby` | major |
| A form field with no `<label>`, `aria-label` or `aria-labelledby` | major |
| A button, link or ARIA command with no accessible name | major |
| A missing, empty or malformed `lang` on `<html>` | major |
| A missing, empty or whitespace-only `<title>` | major |
| An `<iframe>` or `<frame>` with no accessible name | major |
| An element with a positive `tabindex` | major |
| A timed `<meta http-equiv="refresh">` (over 0, up to 20 hours) | major |
| A heading that skips a level (`h1` then `h3`) | minor |
| A page with no level-one heading | minor |
| A page with no main landmark | minor |
| More than one main landmark | minor |
| More than one banner landmark | minor |
| More than one contentinfo landmark | minor |
| Repeated nav/aside/region/search/form landmarks with no distinct name | minor |
| A banner landmark nested inside another landmark | minor |

The header check only fires when a pinned top bar actually sits on top of
readable or interactive content (the classic fixed header with no padding
to compensate), or is tall enough to cover the page while scrolling. A
sticky header in normal flow, or a fixed header the page pads for, is not
flagged, and full-screen overlays such as modals are skipped.

The input-zoom check judges the computed font-size of text-like inputs,
`select`, `textarea` and `contenteditable` fields, so a `0.875rem` field
(14px) is flagged and a `1rem` field is not. Non-text input types,
disabled, read-only and hidden fields are skipped. The fix is a 16px
field, not `maximum-scale=1` in the viewport tag, which stops the zoom
by blocking pinch zoom for everyone.

The viewport-zoom check flags that blocking directly: `user-scalable=no`
(or `0`) and `maximum-scale` under 2 stop people enlarging the page to
read it, which WCAG 1.4.4 (Resize Text) requires allowing up to 200%.
It reports one finding per page naming every offending directive, so
duplicate viewport tags do not hide a second restriction. A plain
`width=device-width, initial-scale=1` tag is not flagged.

The image-alt check flags a visible `<img>` or `<input type="image">`
with no `alt` attribute, `aria-label` or `aria-labelledby` — the axe /
Lighthouse `image-alt` rule — because a screen reader then has nothing
to announce for it. An empty `alt=""` (the deliberate decorative
marker), `role="presentation"`/`"none"`, `aria-hidden` and hidden
images are not flagged.

The form-label check flags a visible `input`, `select` or `textarea`
with no associated `<label>` (by `for`/`id` or wrapping), `aria-label`
or `aria-labelledby` pointing at real text — the axe / Lighthouse
`label` rule. A `placeholder` or `title` alone does not count: the
placeholder vanishes once typing starts, and a title only shows on
hover. Button-like inputs (`submit`, `button`, `reset`) name
themselves from their value, image inputs are covered by the
image-alt check, and hidden or `aria-hidden` fields are skipped.

The control-name check flags a visible `<button>`, `<a href>` or
`role="button"`/`"link"`/`"menuitem"` element with no accessible name
— the axe `button-name`, `link-name` and `aria-command-name` rules,
WCAG 4.1.2 — because a screen reader then announces just "button",
and voice-control users have no words to say to activate it.
Icon-only controls are the usual case. Visible text, `aria-label`,
`aria-labelledby` pointing at real text, a descendant image's `alt`
and a visually hidden span all name it; a `title` alone does not,
since it only shows on hover and never on touch. Hidden and
`aria-hidden` controls are skipped.

The html-lang check flags a missing, empty or malformed `lang` on
`<html>` — the axe `html-has-lang` and `html-lang-valid` rules,
WCAG 3.1.1 — because a screen reader then cannot pick the right
voice or pronunciation rules and falls back to the user's system
language. Values such as `english` or `en_GB` are not BCP 47 tags
and are flagged; `en`, `en-GB` and `zh-Hans-CN` pass. Whether a
well-formed tag matches the actual content language cannot be
judged automatically, so that is left alone.

The document-title check flags a missing, empty or whitespace-only
`<title>` — the axe `document-title` rule, WCAG 2.4.2 — because a
screen reader then has nothing to announce when the page loads or
when switching tabs, and history, bookmarks and search results fall
back to the URL. Whether a present title actually describes the page
cannot be judged automatically, so that is left alone.

The frame-title check flags a visible `<iframe>` or `<frame>` with
no accessible name — the axe `frame-title` rule, WCAG 4.1.2 —
because a screen reader then announces just "frame", and the user
must enter the embed and explore it before knowing whether the
video, map or form inside is relevant. Unlike other controls, a
`title` attribute does name a frame; `aria-label` and
`aria-labelledby` pointing at real text count too, while an empty
or whitespace-only title does not. Hidden, `aria-hidden`,
`role="presentation"`/`"none"` and 1px tracking frames are skipped.
Whether a present name actually describes the embed cannot be
judged automatically, so that is left alone.

The positive-tabindex check flags a visible, enabled element with
`tabindex` above zero — the axe `tabindex` rule, supporting WCAG
2.4.3 (Focus Order) — because it pulls that element to the front of
the keyboard tab sequence, ahead of everything in natural DOM
order, so focus jumps around the page instead of following the
reading order. Only `tabindex="0"` (in natural order) and
`tabindex="-1"` (focusable by script, skipped by Tab) are safe;
when the order feels wrong, fix the DOM order instead. Disabled
and hidden elements are not in the tab sequence, so they are
skipped.

The meta-refresh check flags a `<meta http-equiv="refresh">` with a
delay over 0 seconds and up to 20 hours (72000 seconds) — the axe
`meta-refresh` rule, WCAG 2.2.1 (Timing Adjustable) — because the
page then reloads or redirects itself on a timer the visitor cannot
stop or extend, so screen reader users lose their place and slow
readers may not finish in time. A delay of 0 is an immediate
redirect and a delay over 20 hours is exempt under WCAG 2.2.1, so
both pass; a server redirect or a normal link is the fix.

The aria-hidden-focus check flags a link, button, field or other
Tab-reachable element inside `aria-hidden="true"` — the axe
`aria-hidden-focus` rule, WCAG 4.1.2 — because `aria-hidden`
removes the subtree from the accessibility tree but not from the
keyboard tab order, so the control gets focus without being
announced. Closed drawers and off-screen carousel slides are the
usual cause. A negative `tabindex`, a disabled or unrendered
control, and anything inside an `inert` subtree pass, as does an
`aria-hidden` icon with nothing focusable in it; the fix is
`inert` on the hidden container, or dropping `aria-hidden` if the
content is meant to be used.

The duplicate-id check flags an `id` value used more than once when
a `<label for>` or an ARIA id-reference attribute
(`aria-labelledby`, `aria-describedby`, `aria-controls`,
`aria-owns`, `aria-activedescendant`, `aria-flowto`,
`aria-details`, `aria-errormessage`) points at it — the axe
`duplicate-id-aria` rule, WCAG 4.1.2 — because references resolve
to the first match in document order, so a later field loses its
label or is announced with another component's description.
Repeated components with a hardcoded `id` are the usual cause;
generate a unique id per instance. Unreferenced duplicates pass:
they are invalid HTML but break no relationship, and WCAG 2.2
retired the parsing criterion that used to cover them.

The autocomplete-valid check flags a field whose `autocomplete`
value is not a valid autofill token sequence — the axe
`autocomplete-valid` rule, WCAG 1.3.5 (Identify Input Purpose) —
because the browser and assistive technology then cannot tell what
the field collects, so autofill silently fails; a misspelling such
as `email-address` or `given name` is the usual cause. The grammar
is an optional `section-*`, then `shipping` or `billing`, then a
contact type (`home`, `work`, `mobile`, `fax`, `pager`, only
before `email`, `impp` or `tel*`), then the field name, then an
optional `webauthn`. A missing `autocomplete` is not flagged:
whether a field collects information about the user cannot be
judged automatically. `on` and `off` alone, disabled fields, and
hidden or fixed-value input types are skipped.

The nested-interactive check flags a focusable control inside a
link, button or ARIA command (`role="button"`, `"link"`, `"tab"`,
`"checkbox"` and similar) — the axe `nested-interactive` rule,
WCAG 4.1.2 — because the inner control is flattened into the
outer control's accessible name and is not announced separately,
yet it still takes keyboard focus. A close button inside a tab
and a button inside a clickable card link are the usual causes;
make the two controls siblings. Disabled, hidden, negative-
`tabindex` and unrendered inner controls pass, as does a plain
`<label>` wrapping its field.

The empty-heading check flags an `h1` to `h6` or `role="heading"`
with no accessible text — the axe `empty-heading` rule, supporting
WCAG 2.4.6 (Headings and Labels) — because screen reader users
navigating by headings land on a blank stop announced as just
"heading level 2". Leftover CMS heading blocks, headings used only
for spacing, and a logo heading whose image has empty `alt` are the
usual causes; add text, give the logo image alt text, or remove the
heading and use CSS spacing. Visible or visually hidden text,
`aria-label`, `aria-labelledby` pointing at real text, a `title`,
and a descendant image's alt all name it, and headings removed from
the accessibility tree (`aria-hidden`, `display:none`) pass. Text
inside an `aria-hidden` descendant does not count.

The heading-order check flags a heading whose level jumps down by
more than one from the heading before it, such as an `h1` followed
by an `h3` — the axe `heading-order` rule. Headings are the page
outline screen reader users navigate by, so a skipped level looks
like a missing section; it is a best practice rather than a WCAG
failure on its own, hence minor. The first heading may be any
level, and going back up the outline (an `h4` then an `h2` for a
new section) passes however far it drops. Only announced headings
count: `aria-hidden`, `display:none` and `visibility:hidden`
headings are skipped, while a visually hidden heading still
counts. A `role="heading"` element takes its level from
`aria-level`, defaulting to 2. Pick the level for the outline and
set the size with CSS, not the other way round.

The page-has-heading-one check flags a page with no announced
level-one heading — the axe `page-has-heading-one` rule, also a
best practice rather than a WCAG failure on its own, hence minor.
Screen reader users often jump straight to the first `h1` to skip
the header and menu and hear what the page is about; with none,
they must listen through the page to orient. A styled `<div>` or
an `h2` doing the title's job is the usual cause. An `h1` or a
`role="heading"` element with `aria-level="1"` counts, including
a visually hidden one when the design has no room for a visible
title; a `display:none` or `aria-hidden` heading does not,
because it is never announced. An empty `h1` counts here and is
flagged by the empty-heading check instead. Headings inside
iframes are not seen, since the checks run in the main document
only.

The landmark-one-main check flags a page with no announced main
landmark — the axe `landmark-one-main` rule, a best practice
supporting WCAG 2.4.1 (Bypass Blocks), hence minor. Screen reader
users jump straight to the main landmark to skip the header and
menu repeated on every page; with none, they must listen through
that furniture to reach the content. A `<main>` element or
`role="main"` counts, while a `display:none` or `aria-hidden` main
does not, because it is never announced. An open modal dialog
skips the check, since the content behind it is meant to be
unreachable. Wrap the page's own content in one `<main>`, keeping
header, menu and footer outside.

The landmark-no-duplicate-main check flags each extra announced
main landmark beyond the first — the axe
`landmark-no-duplicate-main` rule, also a best practice rather
than a WCAG failure on its own, hence minor. With two mains the
screen reader landmark list reads "main, main", and jumping to
main can land on a sidebar or a nested template region instead of
the page content; nested layout and page templates each adding a
`<main>` is the usual cause, and HTML allows only one visible
`<main>`. Hidden inactive views (`hidden`, `display:none` or
`aria-hidden`) do not count, so a single-page app showing one
view at a time passes. Keep one `<main>` and change the extras
to a `<div>`, `<section>` or `<article>`.

The landmark-no-duplicate-banner check flags each extra announced
banner landmark beyond the first — the axe
`landmark-no-duplicate-banner` rule, also a best practice rather
than a WCAG failure on its own, hence minor. The banner is the
site-wide header a screen reader user jumps to for the site name
and menu; with two, the landmark list reads "banner, banner" and
the jump can land on a promo strip, which is the usual cause (a
sale or cookie bar marked up as a second top-level `<header>`).
A top-level `<header>` or any `role="banner"` counts, while a
`<header>` inside an `<article>`, `<aside>`, `<main>`, `<nav>`
or `<section>` is just that section's header and does not, and
neither does a hidden mobile/desktop variant (`hidden`,
`display:none` or `aria-hidden`). Keep one top-level `<header>`
and change the extras to a `<div>`, or move them inside the
section they belong to.

The landmark-no-duplicate-contentinfo check flags each extra
announced contentinfo landmark beyond the first, the axe
`landmark-no-duplicate-contentinfo` rule, also a best practice
rather than a WCAG failure on its own, hence minor. The
contentinfo is the site-wide footer a screen reader user jumps
to for contact details, privacy and copyright links; with two,
the landmark list shows the footer twice and the jump can land
on a cookie bar, which is the usual cause (a cookie or promo
bar marked up as a second top-level `<footer>`). A top-level
`<footer>` or any `role="contentinfo"` counts, while a
`<footer>` inside an `<article>`, `<aside>`, `<main>`, `<nav>`
or `<section>` is just that section's footer and does not, and
neither does a hidden footer variant (`hidden`, `display:none`
or `aria-hidden`). Keep one top-level `<footer>` and change
the extras to a `<div>`, or move them inside the section they
belong to.

The landmark-unique check flags repeated navigation, complementary,
region, search or form landmarks that share an accessible name, or
have none, the axe `landmark-unique` rule, also a best practice
rather than a WCAG failure on its own, hence minor. Two unlabelled
`<nav>` elements, the main menu and the footer links, are the usual
cause: in the screen reader landmark list both stops read just
"navigation", so there is no way to jump to the right one. Give each
a distinct `aria-label`, such as "Primary" and "Footer". A
`<section>` or `<form>` only becomes a landmark when it has a name,
so unnamed ones pass and same-named ones flag; an `<aside>` inside
an article or section is that section's aside, not a complementary
landmark, and hidden variants do not count. Main, banner and
contentinfo duplicates are covered by the checks above, which flag
extras even when they are labelled.

The landmark-banner-is-top-level check flags a banner landmark
nested inside another landmark, the axe
`landmark-banner-is-top-level` rule, also a best practice rather
than a WCAG failure on its own, hence minor. The banner is the
site-wide header, so it should sit beside main and contentinfo,
not inside them; a page template wrapping everything in `<main>`,
header included, is the usual cause, and a screen reader then
presents the site header as part of the main region. Move the
site header out of the other landmark, or drop `role="banner"`
if it is only a section header. A plain `<header>` inside an
`<article>`, `<main>` or `<section>` is that section's header,
not a banner, and passes, as do a top-level header in a plain
`<div>` wrapper and a hidden banner variant.

The landmark-contentinfo-is-top-level check flags a contentinfo
landmark nested inside another landmark, the axe
`landmark-contentinfo-is-top-level` rule, also a best practice
rather than a WCAG failure on its own, hence minor. The
contentinfo is the site-wide footer, so it should sit beside
main and banner, not inside them; a template wrapping the whole
page, footer included, in `<main>` is the usual cause, and a
screen reader then presents the contact, privacy and copyright
links as part of the main region. Move the site footer out of
the other landmark, or drop `role="contentinfo"` if it is only
a section footer. A plain `<footer>` inside an `<article>`,
`<main>` or `<section>` is that section's footer, not a
contentinfo, and passes, as do a top-level footer in a plain
`<div>` wrapper and a hidden contentinfo variant.

The landmark-main-is-top-level check flags a main landmark
nested inside another landmark, the axe
`landmark-main-is-top-level` rule, also a best practice rather
than a WCAG failure on its own, hence minor. Main holds the
page's primary content and is the landmark screen reader users
jump to most, so it should sit beside banner and contentinfo,
not inside them; a named `<section>` wrapping the whole page,
or a `<main>` placed inside a `<nav>` or `<aside>`, is the
usual cause, and the landmark list then reads as a tree with
the content inside that region. Move `<main>` out of the other
landmark, or remove the landmark role or name from the wrapper
around it. A main in a plain `<div>` wrapper passes, as do an
unnamed `<section>` or `<form>` ancestor, which is not a
landmark, and a hidden inactive view.

The landmark-complementary-is-top-level check flags a
complementary landmark nested inside another landmark, the axe
`landmark-complementary-is-top-level` rule, also a best practice
rather than a WCAG failure on its own, hence minor. A
complementary landmark holds supporting content, a sidebar or
related links, that a screen reader user can jump to or skip as
its own top-level area; `role="complementary"` left inside
`<main>`, or a plain `<aside>` inside the site header or footer,
reads as part of that region instead. Move the `<aside>` out of
the other landmark, or drop `role="complementary"` if it is only
a section aside. A plain `<aside>` inside an `<article>`,
`<main>`, `<nav>` or `<section>` is that section's aside, not a
complementary landmark, and passes, as do a top-level aside in a
plain `<div>` wrapper and a hidden variant.

The listitem check flags an `<li>` whose parent is not a `<ul>`,
`<ol>` or `<menu>`, or an element with `role="list"`, the axe
`listitem` rule (WCAG 1.3.1). Items dropped straight into a
`<div>` or `<nav>`, or wrapped in a `<div>` inside the list, are
not announced as a list, so a screen reader user gets no item
count and cannot jump between items; wrap the items in a list
element, or use a paragraph if it is not a list. A list parent
whose own role overrides its list semantics, such as
`role="navigation"` on a `<ul>`, flags too. Hidden and
aria-hidden items pass, as does an `<li>` whose role overrides
its list-item semantics.

The list check flags a `<ul>` or `<ol>` with a direct child that
is not an `<li>`, `<script>` or `<template>`, or an element with
`role="listitem"`, the axe `list` rule (WCAG 1.3.1). A wrapper
`<div>`, a link, a heading or a nested list dropped straight
inside, an `<li>` whose role overrides its list-item semantics,
or loose text between items breaks the parent-child
relationship, so a screen reader may not announce the list or
may give the wrong item count; move the stray child inside an
`<li>`, turn it into one, or move a nested list inside the
`<li>` that owns it. A list whose own role overrides its list
semantics passes, as do hidden and aria-hidden lists and
children.

The dlitem check flags a `<dt>` term or `<dd>` description that
is not inside a `<dl>`, either directly or in the one `<div>`
wrapper HTML allows around each group, the axe `dlitem` rule
(WCAG 1.3.1). Terms dropped into a plain `<div>` or `<section>`
for their bold or indented look lose the pairing, so a screen
reader hears ordinary text with no list and no
term-to-description link; wrap the terms and descriptions in a
`<dl>`, or use a heading and paragraph if it is not a
definition list. A `<dl>` whose own role overrides its list
semantics flags too. Hidden and aria-hidden items pass, as does
an item whose role overrides its term or definition semantics.

The definition-list check flags a `<dl>` that does not only
directly contain properly ordered `<dt>` and `<dd>` groups,
`<script>`, `<template>`, or a `<div>` wrapping one group, the
axe `definition-list` rule (WCAG 1.3.1). A heading, paragraph or
link dropped straight inside, loose text between groups, a
`<dd>` before any `<dt>`, or a term group with no description
after it breaks the pairing, so a screen reader may not
announce the list or may pair a description with the wrong
term; move the stray child outside the `<dl>`, or turn it into
a term or description. The same rules apply inside the allowed
`<div>` wrapper. A `<dl>` whose own role overrides its list
semantics passes, as do hidden and aria-hidden lists and
children.

The scope-attr-valid check flags a `scope` attribute that is not
on a `<th>`, or whose value is not `row`, `col`, `rowgroup` or
`colgroup`, the axe `scope-attr-valid` rule (a best practice
supporting WCAG 1.3.1). `scope="column"` on a header, or `scope`
on a `<td>`, is ignored, so a screen reader may announce data
cells with no header or the wrong one; put `scope="col"` or
`scope="row"` on the header cell itself. Hidden and aria-hidden
elements pass, as does a `<th>` with no `scope` at all.

The td-headers-attr check flags a cell whose `headers`
attribute names an id that is not a `<th>` in the same table,
the axe `td-headers-attr` rule (WCAG 1.3.1). In a complex
table `headers` lists the header cells that describe a cell,
and a screen reader reads them aloud; an id that is missing,
mistyped, on a `<td>`, on the cell itself, or in another table
leaves it with nothing, or the wrong thing, to read. Point
`headers` at the id of each `<th>` in the table, or use
`scope` on the header cells for a simple table. Hidden and
aria-hidden cells pass, as do cells with no `headers` at all.

The th-has-data-cells check flags a `<th>` with no `<td>` in
the row or column it heads, the axe `th-has-data-cells` rule
(WCAG 1.3.1). Marking every cell `<th>` to make a table bold,
or leaving a header for a column that was emptied, leaves a
screen reader announcing a header that describes nothing; add
the data cells, change the header to a `<td>` if it is really
data, or remove it. `scope` narrows the direction looked in,
`colspan` and `rowspan` widen it, and a cell naming the header
in its `headers` attribute counts wherever it sits. Hidden
and aria-hidden headers and layout tables
(`role="presentation"`) pass.

The valid-lang check flags a malformed `lang` or `xml:lang` on an
element inside the page, the axe `valid-lang` rule (WCAG 3.1.2).
That attribute marks a passage as a different language so a screen
reader switches voice and pronunciation for it; a value such as
`english` or `fr_FR` is not a BCP 47 tag, so the passage is read
in the page language instead. Use a code such as `fr` or `fr-FR`.
The `<html>` element itself is covered by the html-lang check
above. An empty `lang=""` means the language is unknown, which is
a deliberate marker, and hidden or `aria-hidden` elements pass.
Whether a well-formed tag matches the actual passage language
cannot be judged automatically, so that is left alone.

The svg-img-alt check flags an `<svg>` with `role="img"`,
`graphics-document` or `graphics-symbol` and no accessible
name, the axe `svg-img-alt` rule (WCAG 1.1.1). That role
announces the drawing as one picture, so a chart, logo or
meaningful icon with no name is read as just "image" or
skipped. Unlike `<img>` there is no `alt` attribute: the name
comes from `aria-label`, `aria-labelledby` pointing at real
text, or a `<title>` element that is a direct child of the
`<svg>` (one nested in a `<g>` is not read as the name). An
svg with no such role is decorative by default and passes, as
do hidden and `aria-hidden` svgs; a decorative svg next to
text that already says it should drop the role and take
`aria-hidden="true"` instead.

The scrollable-region-focusable check flags a box with
`overflow: auto` or `overflow: scroll` whose content is taller or
wider than the box, when neither the box nor anything inside it can
be reached with the Tab key, the axe `scrollable-region-focusable`
rule (WCAG 2.1.1). A mouse, touch or scrollbar can scroll it, but a
keyboard user cannot, so everything past the visible edge is
unreachable; a code block, wide table wrapper or chat log with
plain text inside is the usual case. Add `tabindex="0"` to the
region, with a role and name if its purpose is not obvious. A
region that does not actually overflow, one that is itself
tabbable, and one containing a tabbable control pass, as do hidden
and `aria-hidden` regions.

The object-alt check flags an `<object data="...">` embed with
no accessible name, the axe `object-alt` rule (WCAG 1.1.1). The
embed is announced as one thing, so a PDF timetable, SVG chart
or map with no name is read as just "object" or skipped. The
name comes from `aria-label`, `aria-labelledby` pointing at
real text, or a `title` attribute. Fallback text between the
tags alone does not name it: it only renders when the embed
fails to load, so keep it as the loading-failure message and
add a name as well. An object with no `data` renders its
fallback as ordinary page content and passes, as do
`role="presentation"`/`"none"`, hidden and `aria-hidden`
objects. For a plain image, `<img>` with `alt` is simpler.

The area-alt check flags a clickable `<area href="...">` in an
image map with no alternative text, the axe `area-alt` rule
(WCAG 1.1.1 and 2.4.4). Each area is a link whose only label is
that text, so a campus map, floor plan or product diagram with
unnamed hotspots leaves a screen reader user guessing where each
part of the picture leads. The name comes from a non-empty
`alt` (the preferred fix, written as link text naming the
destination, not the shape), `aria-label`, `aria-labelledby`
pointing at real text, or a `title`. An empty `alt` does not
pass here, unlike a decorative `<img>`: the area is still a
focusable link, so a region that is not meant to be one should
lose its `href` instead. An area with no `href` is not active
and passes, as does one outside a `<map>`, where it renders
nothing, and hidden or `aria-hidden` maps. The `<img>` using
the map still needs its own `alt` describing the whole picture.

The input-button-name check flags an `<input type="button">`,
`type="submit"` or `type="reset"` with no accessible name, the
axe `input-button-name` rule (WCAG 4.1.2). The button's name is
its `value`, which is also its visible text, so set the value to
what pressing it does; `aria-label`, `aria-labelledby` pointing
at real text, or a `title` also name it, which suits an
icon-only button styled with a background image. A submit or
reset with no `value` attribute at all passes, because the
browser supplies its default "Submit" or "Reset" text, but an
empty `value=""` overrides that default and flags, as does a
`type="button"` with no value, which has no default. The
form-label and control-name checks skip these inputs, so this is
the only check that names them. `role="presentation"`/`"none"`,
hidden and `aria-hidden` inputs pass.

The role-img-alt check flags an element with `role="img"` and no
accessible name, the axe `role-img-alt` rule (WCAG 1.1.1). Icon
fonts, emoji, star ratings and background-image divs are the usual
case: the role makes assistive technology treat the element as one
picture and its children as presentational, so the text inside
does not name it, and neither does an `alt` attribute on a `div` or
`span`, where `alt` is not valid. The name comes from `aria-label`,
`aria-labelledby` pointing at real text, or a `title`. Native
`<img>` and `<svg>` are covered by the image-alt and svg-img-alt
checks and `<object>` by object-alt, so they are not reported
twice. Hidden and `aria-hidden` elements pass; a decorative icon
should drop the role and use `aria-hidden="true"` instead.

The accesskeys check flags a keyboard shortcut shared by two
or more visible elements, the axe `accesskeys` rule (a best
practice supporting WCAG 2.1.1). An `accesskey` is meant to
take a keyboard user straight to one link or button, so when
the header Search link and the footer Subscribe button both
use `s`, browsers disagree about what the shortcut does:
some activate the first match, some the last, some only move
focus between them, and the element the user wanted may be
unreachable by that key. Keys compare case-insensitively, so
`s` and `S` clash, and an element listing fallback keys such
as `accesskey="t h"` must keep every one of them unique
across the page; a repeat within the same element is
harmless. Hidden elements are skipped, as in axe, though
their keys can still fire, so removing a stale shortcut is
safer than hiding its element. An `aria-hidden` element still
counts, because its shortcut works even though assistive
technology does not announce it. The fix is one key per
element, chosen to avoid browser and screen reader shortcuts,
or dropping `accesskey` altogether in favour of headings,
landmarks and a skip link. One finding per duplicated key,
naming every element that shares it.

The aria-valid-attr check flags an `aria-*` attribute name that
does not exist in WAI-ARIA, the axe `aria-valid-attr` rule
(WCAG 4.1.2). Browsers silently ignore unknown attributes, so
`aria-labeledby` or `aria-lable` looks right in the code while
the label, state or relationship it was meant to set never
reaches assistive technology. The valid list covers the
WAI-ARIA 1.2 states and properties, the 1.3 additions already
in use (`aria-description`, `aria-braillelabel` and similar),
and the deprecated but real `aria-dropeffect` and
`aria-grabbed`, which are not misspellings. A close match is
suggested when one exists, since a typo is the usual cause; an
invented attribute with no close match is named without a
suggestion. Hidden and `aria-hidden` elements are skipped, as
in the other checks. One finding per element, naming every
unknown attribute on it.

The aria-valid-attr-value check flags a correctly named
`aria-*` attribute whose value is not one its type accepts,
the axe `aria-valid-attr-value` rule (WCAG 4.1.2).
`aria-expanded="yes"`, `aria-current="active"` or
`aria-level="two"` looks right in the code, but assistive
technology ignores the value, so the state it was meant to
announce never reaches the user. Booleans, booleans that
also accept `undefined`, tristates (`true`, `false`,
`mixed`), single tokens such as `aria-live`, token lists
such as `aria-relevant`, integers and numbers are each
checked against their WAI-ARIA value type; values are
matched case-insensitively, as browsers do. Free-text
attributes and ID references such as `aria-labelledby` are
not value-checked, because a referenced element may be
rendered after the scan. Hidden and `aria-hidden` elements
are skipped, though an invalid `aria-hidden` value itself
is caught, since it hides nothing. One finding per element,
naming every bad attribute, the value found and what was
expected.

The aria-roles check flags a `role` value that is not a real
WAI-ARIA role, the axe `aria-roles` rule (WCAG 4.1.2). Browsers
silently ignore an unknown role, so `role="buton"` or an invented
`role="carousel"` looks right in the code while the element keeps
its native, often generic, semantics and is never announced as
intended. Abstract roles such as `widget` and `landmark`, which
exist for the spec's own class hierarchy, flag too. The valid list
covers the concrete WAI-ARIA 1.2 roles, the 1.3 additions already
in use (`comment`, `mark`, `suggestion`), the graphics roles, and
the Digital Publishing `doc-*` roles; a fallback list such as
`role="switch checkbox"` passes only when every token is valid.
A close match is suggested when one exists, since a typo is the
usual cause. Hidden and `aria-hidden` elements are skipped. One
finding per element, naming every unknown role on it.

The aria-required-attr check flags a widget role missing the
state or value WAI-ARIA requires for it, the axe
`aria-required-attr` rule (WCAG 4.1.2): `checkbox`, `radio`,
`switch`, `menuitemcheckbox` and `menuitemradio` need
`aria-checked`; `slider`, `scrollbar` and a focusable
`separator` need `aria-valuenow`; `scrollbar` also needs
`aria-controls`; `combobox` needs `aria-expanded`, plus
`aria-controls` while it is expanded; `heading` needs
`aria-level`. Without that attribute assistive technology
announces a control with no state or value. A native element
that supplies the state itself passes without it (a real
checkbox, radio or range input, an `h1`-`h6`, a `select`, an
input with a datalist), as does a slider with a meaningful
`aria-valuetext`. An empty value counts as missing. Hidden
and `aria-hidden` elements are skipped. One finding per
element, naming every missing attribute.

The aria-required-parent check flags an item role with no
container that role requires, the axe
`aria-required-parent` rule (WCAG 1.3.1): `listitem` needs
a `list`, `option` a `listbox`, `tab` a `tablist`,
`menuitem` and its checkbox/radio variants a `menu` or
`menubar`, `treeitem` a `tree`, `row` and `rowgroup` a
`grid`, `table` or `treegrid`, and `cell`, `gridcell`,
`columnheader` and `rowheader` a `row`, with a `group`
wrapper counting where axe allows one. Without that
parent assistive technology cannot announce the item's
position in its set or move between its peers, so a tab
strip built from bare `role="tab"` divs reads as loose
buttons. Only explicit roles are checked: a plain `<li>`
outside a list is the listitem check's job. A native
parent counts (a `ul` is a list, a `select` a listbox, a
`tr` a row) unless an explicit role on it overrides its
native semantics, and an item named in a suitable
container's `aria-owns` counts as owned by it even when
it lives elsewhere in the DOM. Hidden and `aria-hidden`
elements are skipped. One finding per orphaned element,
naming the parent it needs.

The aria-required-children check is the mirror image: it
flags a container role holding none of the child roles it
requires, the axe `aria-required-children` rule (WCAG
1.3.1): `list` needs a `listitem`, `listbox` an `option`,
`menu` and `menubar` a `menuitem` or its checkbox/radio
variants, `tablist` a `tab`, `tree` a `treeitem`, `grid`,
`table`, `treegrid` and `rowgroup` a `row`, `row` a
`cell`, `gridcell`, `columnheader` or `rowheader`, `feed`
an `article`, and `radiogroup` a `radio`. Without those
children assistive technology announces a widget with no
items in it, so a tab strip of plain buttons inside
`role="tablist"` reads as an empty tab list. Only explicit
container roles are checked: a plain `<ul>` with no `<li>`
is the list check's job. A child counts by explicit role
or by native element (an `li`, `option`, `tr`, `td`/`th`,
`article` or radio input) unless an explicit role on it
overrides its native semantics, descendants at any depth
count so a `group` or `rowgroup` wrapper passes, and
elements named in the container's `aria-owns` count with
their descendants. An empty container is skipped, since
it may be filled later; hidden and `aria-hidden`
containers are skipped too. One finding per container,
naming the child role it needs.

The aria-allowed-attr check flags a state attribute on a
role that does not support it, the axe `aria-allowed-attr`
rule (WCAG 4.1.2): `aria-checked` belongs on `checkbox`,
`radio`, `switch` and the menuitem checkbox/radio roles,
`aria-selected` on `option`, `tab`, `row` and grid cells,
`aria-pressed` on `button`, the `aria-value*` attributes
on `slider`, `spinbutton`, `progressbar`, `meter`,
`scrollbar` and `separator`, `aria-level` on `heading`,
`listitem`, `row` and `treeitem`, `aria-posinset` and
`aria-setsize` on item roles, `aria-sort` on column and
row headers, `aria-multiselectable` on `grid`, `listbox`,
`tablist`, `tree` and `treegrid`, `aria-modal` on
`dialog` and `alertdialog`, `aria-autocomplete` on
`combobox`, `textbox` and `searchbox`, `aria-multiline`
on `textbox`, and `aria-activedescendant` on composite
widgets. Put one anywhere else, such as `aria-checked` on
a plain button or `aria-selected` on a link, and
assistive technology may drop the state it was meant to
announce, so the control looks right on screen but is
announced wrong. The role judged is the explicit `role`
when present, else the native element's implicit role (a
`button`, a link, a checkbox input, a heading); an
element with neither, such as a bare `div`, has no role
that supports a state attribute. Global attributes such
as `aria-label` and `aria-hidden` are allowed almost
everywhere and are not checked, and neither are broadly
supported ones such as `aria-expanded`, to avoid false
positives. Hidden and `aria-hidden` elements are
skipped. One finding per unsupported attribute, naming
the roles it belongs on.

The aria-prohibited-attr check is the naming counterpart:
some roles cannot be named at all, so `aria-label` or
`aria-labelledby` on them is dropped and the name never
reaches assistive technology, the axe
`aria-prohibited-attr` rule (WCAG 4.1.2). The usual case
is a label on a plain `div` or `span`, whose implicit
`generic` role prohibits naming, or on a paragraph,
`strong`, `em`, `code`, `del`, `ins`, `sub`, `sup` or
`caption`; explicit `generic`, `paragraph`,
`presentation`, `none` and the same text roles flag too.
Only known generic and text elements are judged by their
tag, so a `section` a label turns into a named region, a
`figure`, a control, a landmark and nameable explicit
roles such as `img`, `group` or `button` all pass, as
does a focusable element, which can carry a name as a
keyboard stop. An empty label names nothing and passes.
Hidden and `aria-hidden` elements are skipped. One
finding per prohibited attribute, naming the role that
forbids it.

The label-content-name-mismatch check flags a control named
from its content (a button, link, tab, menu item or similar
widget) whose `aria-label` or `aria-labelledby` replaces the
visible text with different words, the axe
`label-content-name-mismatch` rule (WCAG 2.5.3 Label in
Name). A speech-input user activates a control by saying the
words on screen, so a button showing "Read more" but named
"Pricing details" cannot be reached by voice. The accessible
name may add context, but the visible words must appear in
it, in order, as whole words, ignoring case and punctuation:
`aria-label="Read more about pricing"` passes. Start the
label with the visible text, remove it so the text names the
control, or move the extra context to `aria-describedby`.
Icon-only controls, a single letter such as "x" for close,
controls with no aria naming attribute, and hidden or
`aria-hidden` controls pass.

The aria-hidden-body check flags `aria-hidden="true"` on the
`<body>` element, the axe `aria-hidden-body` rule (WCAG
1.3.1 and 4.1.2, critical in axe, a blocker here). It removes
the whole page from the accessibility tree while the page
stays visible and keyboard focus still moves through it, so
a screen reader announces nothing. It is nearly always left
behind by a dialog or menu script that hid the page and
forgot to unhide it on some close path. There is no valid
use: remove it from the body, hide only a background wrapper
behind a dialog, or use the native `dialog` element, which
makes the rest of the page inert. `aria-hidden="false"`, no
attribute, and `aria-hidden` on a decorative wrapper inside
the page all pass.

The aria-meter-name check flags a `role="meter"` element or a
native `<meter>` with no accessible name, the axe
`aria-meter-name` rule (WCAG 1.1.1). A meter shows a value in
a known range (password strength, storage used, battery), so
without a name a screen reader announces the number with
nothing saying what it measures. The name comes from
`aria-label`, `aria-labelledby` pointing at real text, or a
`title`; a native `<meter>` also takes an associated
`<label>`. Text inside the meter, visible text beside it, and
a `<label>` pointed at a `<div role="meter">` (which has no
label association) do not name it. Hidden and `aria-hidden`
meters pass.

The aria-progressbar-name check flags a
`role="progressbar"` element or a native `<progress>`
with no accessible name, the axe `aria-progressbar-name`
rule (WCAG 1.1.1). A progressbar shows how far a task
has got (an upload, an install, a checkout step), so
without a name a screen reader announces the percentage
with nothing saying what is progressing. The name comes
from `aria-label`, `aria-labelledby` pointing at real
text, or a `title`; a native `<progress>` also takes an
associated `<label>`. Text inside the bar, visible text
beside it, and a `<label>` pointed at a
`<div role="progressbar">` (which has no label
association) do not name it. Hidden and `aria-hidden`
bars pass.

The aria-dialog-name check flags a `role="dialog"` or
`role="alertdialog"` element, or a native open
`<dialog>`, with no accessible name, the axe
`aria-dialog-name` rule. A dialog takes over the page
(a cookie notice, a login form, a delete confirmation),
so without a name a screen reader announces only
"dialog" when it opens. The name comes from
`aria-label`, `aria-labelledby` pointing at real text
(usually the visible heading), or a `title`. A heading
inside the dialog does not name it by itself, and
`aria-describedby` describes it rather than naming it,
so neither counts. Hidden, `aria-hidden` and closed
dialogs pass.

The aria-toggle-field-name check flags a custom toggle
built with ARIA roles (`role="checkbox"`, `role="switch"`,
`role="radio"`, `role="menuitemcheckbox"`,
`role="menuitemradio"` or `role="radiogroup"`) with no
accessible name, the axe `aria-toggle-field-name` rule
(WCAG 4.1.2). Without a name a screen reader announces
only "switch, off" or "checkbox, not checked", with
nothing saying what it controls. The name comes from
`aria-label`, `aria-labelledby` pointing at real text, a
`title`, or text inside the element; text beside it and a
`<label>` pointed at a `<div>` do not name it, and the
radios inside a `radiogroup` do not name the group.
Native checkbox and radio inputs are covered by the
form-label check instead, so they are not reported twice.
Hidden and `aria-hidden` toggles pass.

The aria-input-field-name check flags a custom input
field built with ARIA roles (`role="textbox"`,
`role="combobox"`, `role="listbox"`, `role="searchbox"`,
`role="slider"` or `role="spinbutton"`) with no
accessible name, the axe `aria-input-field-name` rule
(WCAG 4.1.2). Without a name a screen reader announces
only "textbox" or "slider", with nothing saying what to
enter or choose. The name comes from `aria-label`,
`aria-labelledby` pointing at real text, or a `title`;
the text inside the field is its current value or its
options, not its name, and text beside it, a `<label>`
pointed at a `<div>`, a placeholder and
`aria-describedby` do not name it. Native `input`,
`select` and `textarea` elements are covered by the
form-label check instead, so they are not reported
twice. Hidden and `aria-hidden` fields pass.

The summary-name check flags the `<summary>` of a
`<details>` disclosure with no accessible name, the axe
`summary-name` rule (WCAG 4.1.2). The summary is the
control that opens the section, so without a name a
screen reader announces only that it is collapsed or
expanded, with nothing saying what will open; an
icon-only summary is the usual case. The name comes
from the text inside it, `aria-label`,
`aria-labelledby` pointing at real text, a `title`, or
a descendant image's `alt`; text inside an
`aria-hidden` descendant and text beside the summary
do not name it. Only the first `<summary>` child of a
`<details>` is its control, so extra summaries, a
summary outside `<details>` and one with an explicit
role (covered by the control-name check) pass, as do
hidden and `aria-hidden` summaries.

The aria-tooltip-name check flags an element with
`role="tooltip"` and no accessible name, the axe
`aria-tooltip-name` rule (WCAG 4.1.2). A tooltip is the
hint that explains a button, icon or field, so without
a name a screen reader announces a tooltip without the
hint it shows. The name is normally the text inside
it; `aria-label`, `aria-labelledby` pointing at real
text, a `title`, or a descendant image's `alt` also
count. Text inside an `aria-hidden` descendant, text
beside the tooltip and a data attribute a script
copies in later do not name it. Hidden and
`aria-hidden` tooltips pass.

The presentation-role-conflict check flags an element
with `role="presentation"` or `role="none"` that can
take keyboard focus or carries a global ARIA attribute
such as `aria-label` or `aria-live`, the axe
`presentation-role-conflict` rule (a best practice
supporting WCAG 1.3.1 and 4.1.2). The presentational
role tells assistive technology to ignore the element's
own semantics, as for a layout table or decorative
wrapper, but browsers ignore that instruction when the
element is focusable or globally labelled, so it is
announced anyway; a decorative image given
`tabindex="0"`, a layout table given an `aria-label`
and a real `<button>` given `role="none"` are the usual
cases. Remove the focus or the attribute, or drop the
presentational role if the element really is a control.
A plain decorative element, an empty `aria-label=""`, a
disabled control and hidden elements pass, and
`aria-hidden="true"` is left to the aria-hidden checks.

The aria-deprecated-role check flags `role="directory"`,
`role="doc-endnote"` and `role="doc-biblioentry"`, the
axe `aria-deprecated-role` rule (WCAG 4.1.2). Those
roles are retired in the ARIA and DPUB-ARIA
specifications, so newer browsers and screen readers
may give them no special meaning and the author's
intent is silently lost. A table of contents marked
`role="directory"` is the usual case: use a plain list,
usually inside a labelled `nav`, or `role="list"`.
Footnotes and references belong in `doc-endnotes` and
`doc-bibliography` sections with no role on each item.
The first role token is the one the browser uses, so
`role="directory list"` is still flagged, while a
deprecated token after a modern first role passes, as
do hidden and `aria-hidden` elements.

The empty-table-header check flags a `<th>` or
`role="columnheader"` / `role="rowheader"` cell with no
discernible text, the axe `empty-table-header` rule (a
best practice supporting WCAG 1.3.1). The header labels
its row or column, so an empty one, often a corner or
spacer cell marked up as `<th>` or an icon-only
header, leaves a screen reader announcing the data
cells with no header context and sighted users with no
label either. Add visible header text, or change a
corner or spacer cell to a `<td>`. An `aria-label` on
the header alone does not count, because there is
still no visible label; visible or visually hidden
text and a descendant image's `alt` pass, as do layout
tables and hidden or `aria-hidden` headers.

The image-redundant-alt check flags an `<img>` whose
`alt` text exactly repeats the text of the link, button,
paragraph, list item or table cell around it, the axe
`image-redundant-alt` rule (a minor best practice). A
product photo with `alt="Red shoes"` inside a link that
also says "Red shoes" is announced twice by a screen
reader, once as the image and once as the text. Use
`alt=""` if the image adds nothing beyond that text, or
write alt text about something the visible text does not
say. The match is exact apart from case and extra
whitespace, so alt text that adds detail passes, as do
an image that is the only content of its link (its alt
is the link name), an empty alt, a presentational image,
and hidden or `aria-hidden` images.

The identical-links-same-purpose check flags links that
share one accessible name but go to different places,
the axe `identical-links-same-purpose` rule (a minor
best practice supporting WCAG 2.4.9). Repeated "Read
more" links to different articles cannot be told apart
in a screen reader's links list, or by a voice control
user saying the name. Make each name specific to its
destination, in the visible text or an `aria-label`
starting with it. The name comes from `aria-label`,
`aria-labelledby`, the link text plus a descendant
image's `alt`, or a `title`, and names compare apart
from case, extra whitespace and surrounding
punctuation. The same name to the same place, as in a
nav and footer "Home" link, passes, as do empty-name,
hidden and `aria-hidden` links. One finding per
duplicated name, naming every destination.

The form-field-multiple-labels check flags a visible
field tied to more than one `<label>` with real text,
the axe `form-field-multiple-labels` rule (a minor
best practice supporting WCAG 3.3.2). The field's name
is stitched together from every label, so a screen
reader announces the lot, repeated or conflicting, and
clicking any label focuses the field. A wrapping label
plus a `for`/`id` label is the usual accident. Keep one
label per field and put extra guidance in
`aria-describedby` text instead. An empty or
`aria-hidden` extra label adds nothing to the name and
passes, as do hidden and `aria-hidden` fields, and an
`aria-label` beside a single `<label>` is left to other
checks.

The frame-title-unique check flags frames that share
one accessible name but embed different content, the
axe `frame-title-unique` rule (WCAG 4.1.2). Three
embeds all called "Video" cannot be told apart in a
screen reader's frames list, so the user has to enter
each one to find the right content. Make each title
specific to what that frame contains. The name comes
from `aria-label`, `aria-labelledby`, or the `title`
attribute, and names compare apart from case and
extra whitespace. The same embed repeated under one
name passes, as do empty names (left to the
frame-title check), hidden, `aria-hidden` and
presentational frames, and 1px tracking frames. One
finding per duplicated name, naming every embed.

The video-caption check flags a visible `<video>`
with a source but no captions track, the axe
`video-caption` rule (WCAG 1.2.2). Viewers who cannot
hear it, or who watch with the sound off, miss the
speech and meaningful sounds. Add a WebVTT file with
`<track kind="captions" src="captions.vtt">` inside
the video; a subtitles track alone does not count,
because subtitles carry dialogue only, and a captions
track with no `src` loads nothing. Whether a video
actually has speech cannot be judged from the markup,
so a muted autoplay loop with no controls (the usual
silent background video) passes, as do hidden,
`aria-hidden` and presentational videos and a video
with no source. One finding per video.

The no-autoplay-audio check flags an `<audio>` or
`<video>` that autoplays sound with no controls, the
axe `no-autoplay-audio` rule (WCAG 1.4.2). It talks
over a screen reader and the visitor has no way to
stop or mute it. Remove `autoplay` and let the
visitor press play, mute a background video, keep
unavoidable autoplay sound to 3 seconds or less
without looping, or add `controls`. A muted or
zero-volume element, one with controls, one with no
source, and a known clip of 3 seconds or less that
does not loop pass. A loop plays forever, so it is
flagged however short the clip is, and an unknown
duration is flagged because the markup alone cannot
show the sound stops in time. Hidden media still
makes sound, so it is not skipped. One finding per
element.

The marquee check flags a visible `<marquee>`, the
axe `marquee` rule (WCAG 2.2.2). It scrolls its
content on its own and gives the visitor no way to
pause, stop or hide it, so slow readers and screen
magnifier users never see the whole line at once.
None of its attributes (`scrollamount`,
`scrolldelay`, `behavior`, `direction`) add user
control. Show the content as static text, or use a
CSS animation with a visible pause control that
respects `prefers-reduced-motion`. Hidden,
`aria-hidden` and `display:none` marquees pass,
since nothing scrolls in front of the visitor. One
finding per marquee, quoting its text when it has
any.

The blink check flags a visible `<blink>`, the axe
`blink` rule (WCAG 2.2.2). It is deprecated markup
whose only job was flashing text on and off with no
way to pause, stop or hide it. Modern browsers show
it as static text, but the tag still signals an
intent to flash, and any environment that honours
it makes the line hard to read and pulls focus from
everything beside it. Show the emphasis statically
instead, with bold text, a border or a badge, and
say any urgency in words. Hidden, `aria-hidden` and
`display:none` blinks pass, since nothing flashes
in front of the visitor. One finding per blink,
quoting its text when it has any.

The server-side-image-map check flags a visible
`<img ismap>` inside a link, the axe
`server-side-image-map` rule (WCAG 2.1.1). Clicking
it sends the x and y coordinates to the server,
which decides where to go, so a keyboard cannot
pick a spot on the picture and no region has a name
a screen reader or voice control can target.
Replace it with plain links, or a client-side map:
`usemap` on the image plus a `<map>` whose `<area>`
elements each carry `href` and `alt`. An `ismap`
image with no enclosing link is inert, and hidden,
`aria-hidden` and `display:none` maps pass. One
finding per image, quoting its `alt` when it has
any.

The html-xml-lang-mismatch check flags an `<html>`
carrying both `lang` and `xml:lang` with different
base languages, the axe `html-xml-lang-mismatch`
rule (WCAG 3.1.1). It is usually a fossil from an
XHTML template where one attribute was updated and
the other was not, and which one wins depends on
how the page was parsed, so a screen reader may
pick the wrong voice and pronunciation. Set both
to the page's real language, or drop `xml:lang`
on an HTML5 page, where `lang` alone is enough.
Only the base language must agree: `lang="en-US"`
with `xml:lang="en-GB"` passes, as do a page with
only one of the two attributes and a malformed
value, which the html-lang check already covers.
One finding per page, quoting both values.

The audio-caption check flags an `<audio>` with a
source but no captions track and no transcript on
the page, the axe `audio-caption` rule (WCAG
1.2.1). Sound is the whole content, so listeners
who cannot hear it get nothing. Browsers do not
render captions for audio-only media, so a
transcript on the page or linked from it is the
fix that helps most; a captions track with a `src`
also counts, while a subtitles track alone does
not, as it carries dialogue only. A transcript
link, button or summary, an element whose id or
class names it a transcript with text inside, or
an `aria-describedby` pointing at real text all
pass, as do hidden, `aria-hidden`, `display:none`,
muted and source-less audio. One finding per audio
element.

The table-duplicate-name check flags a `<table>`
whose obsolete `summary` attribute repeats its
`<caption>` word for word, the axe
`table-duplicate-name` rule (a best practice, not
a WCAG requirement). The caption is the visible
title and the summary was meant to add how the
table is laid out, so a screen reader announcing
both says the same title twice. Drop the repeated
`summary`, or put any real extra help in visible
text linked with `aria-describedby`. Letter case
and extra whitespace do not make the two
different. A caption or summary on its own,
different texts, and hidden, `aria-hidden` and
`display:none` tables pass. One finding per table,
quoting the repeated title.

The table-fake-caption check flags a data table
with no `<caption>` whose first row is one cell
spanning every column, the axe
`table-fake-caption` rule (WCAG 1.3.1). The merged
cell looks like a title, but a screen reader reads
it as part of the first row and never announces it
as the table's name. Move the text into a
`<caption>` as the first child of the table and
delete the row. A real caption, a cell spanning
only some columns, a one-column or one-row table,
a layout table (`role="presentation"` or `"none"`),
an empty spanning cell, and hidden, `aria-hidden`
and `display:none` tables pass. One finding per
table, quoting the faked title.

The skip-link check flags an off-screen skip link
whose fragment target does not exist, the axe
`skip-link` rule (a best practice supporting WCAG
2.4.1). A skip link sits before the navigation,
hidden until it receives keyboard focus, and
jumps past the menu to the main content. If no
element carries the id (or name) its `href` points
at, pressing Enter does nothing and keyboard users
must tab through the whole navigation anyway. Give
the main content that id, ideally with
`tabindex="-1"` so focus really moves there. A
visible fragment link is ordinary in-page
navigation and is not judged, nor is a fragment
link after the first link to another page, an
empty `#` href, or a link removed with
`display:none`, `visibility:hidden`, `hidden` or
`aria-hidden`. A target that exists passes, even a
hidden one, which needs a person to judge. One
finding per broken skip link, quoting its `href`.

The color-contrast check flags visible text whose colour is too close
to the solid background behind it, the axe `color-contrast` rule
(WCAG 1.4.3). Normal text needs a contrast ratio of at least 4.5:1;
large text (at least 24px, or 18.66px bold) needs 3:1. The background
is resolved by compositing translucent background layers up the
ancestors over the white page canvas, and translucent text is
composited over that background, so `rgba(0,0,0,0.4)` text on white is
judged as the grey it renders as. Text over a background image or
gradient, text with a shadow, transparent text, disabled controls
(exempt under WCAG), and hidden, `aria-hidden` or visually hidden text
are not judged, because no single ratio describes them. One finding
per element with direct text, quoting the ratio found, the ratio
needed, and both colours.

The layout-table check flags a table marked
`role="presentation"` or `"none"` that still uses
`<th>` header cells, a `<caption>`, or a non-empty
`summary` attribute, the axe `layout-table` rule
(WCAG 1.3.1). The role says the table only
positions content and has no data structure, while
headers, a caption and a summary assert exactly
that structure, so assistive technology gets both
stories at once. If it holds data, remove the
presentation role and keep the headers and
caption. If it only lays out the page, use `<td>`
cells with no caption or summary, or lay it out
with CSS. A plain data table, a presentation table
with only `<td>` cells, an empty `summary`, a
nested data table inside a layout cell, and hidden,
`aria-hidden` and `display:none` tables pass. One
finding per layout table, naming what it wrongly
uses.

The frame-focusable-content check flags an `<iframe>` or `<frame>`
with a negative `tabindex` whose readable content holds
Tab-reachable controls, the axe `frame-focusable-content` rule
(WCAG 2.1.1). The negative tabindex removes the whole embed from
the Tab order, so a booking form, payment field, map or player
inside it can never be reached by keyboard, however reachable its
controls look inside the frame; remove the `tabindex` so focus can
enter. Same-origin and `srcdoc` frames are inspected for links,
buttons, fields, summaries, media controls, nested frames,
`tabindex` 0 or above and `contenteditable` elements. A
cross-origin frame cannot be read from the host page, so it is not
judged and needs a person to check. Static content, only disabled
or `tabindex="-1"` controls inside, `tabindex="0"` or no tabindex,
and hidden, `aria-hidden`, `inert` or 1px tracking frames pass.
One finding per unreachable frame, naming its title where it has
one.

The aria-conditional-attr check flags ARIA attributes used
outside the situation their role allows, the axe
`aria-conditional-attr` rule (WCAG 4.1.2). A native
checkbox or radio already reports its checked state, so an
`aria-checked` that disagrees with the real state gives
assistive technology two stories about one control; remove
`aria-checked` and let the native state speak. Likewise
`aria-expanded`, `aria-level`, `aria-posinset` and
`aria-setsize` on a row only make sense inside a treegrid,
where rows nest and expand; on a plain table or grid row
they promise a tree that is not there, so move
`aria-expanded` to a button in the row or build a real
treegrid. Matching `aria-checked`, treegrid rows, plain
rows, and hidden or `aria-hidden` elements pass. One
finding per element, naming the offending attributes.

The aria-deprecated-attr check flags `aria-grabbed` and
`aria-dropeffect`, ARIA 1.0's drag-and-drop states, deprecated
in ARIA 1.1 because assistive technology never announced them
reliably (WCAG 4.1.2). Markup still carrying them looks
accessible while a screen reader user hears nothing about what
is picked up or where it can drop. Remove both attributes and
say it with supported means instead: a handle button whose
pressed state means picked up, move up/down buttons or arrow
keys, and a live region announcing the new position. Any value
counts, including `aria-grabbed="false"` and
`aria-dropeffect="none"`, because both still promise the
retired behaviour. Hidden, `aria-hidden` and `display:none`
elements pass. One finding per element, naming the attributes
it uses.

The aria-text check flags focusable elements inside
`role="text"`, the axe `aria-text` rule. That role asks
assistive technology to treat the whole subtree as one flat
string of plain text, a VoiceOver workaround for split text
nodes, so a link, button or field inside stays in the tab
order while a screen reader announces it as mere words with
no name, role or way to activate it. Move focusable elements
outside the `role="text"` element, or drop the role. Static
text, disabled controls, `tabindex="-1"` elements and hidden
or `aria-hidden` content pass. One finding per `role="text"`
element, naming the focusable descendants it contains.

The aria-braille-equivalent check flags a non-empty
`aria-braillelabel` with no accessible name, or a non-empty
`aria-brailleroledescription` with no non-empty
`aria-roledescription`, the axe `aria-braille-equivalent` rule
(WCAG 4.1.2). The braille attributes only shorten a standard
name or role description for a braille display, where long
text is slow to read cell by cell; without the standard
equivalent there is nothing to shorten, speech users get no
name or role description at all, and browsers may ignore the
braille value. Write the full name first, from `aria-label`,
`aria-labelledby`, an associated `<label>`, `alt`, a button
input's `value`, or text content on an element named from its
content, then add the braille short form only if it helps.
Text inside a plain `<div>` does not name it, and neither
does a `title`. Empty braille values and hidden or
`aria-hidden` elements pass. One finding per element, naming
every braille attribute left without its equivalent.

The avoid-inline-spacing check flags inline `letter-spacing`,
`word-spacing` or `line-height` set with `!important` below
the amounts WCAG 1.4.12 lets readers apply with their own
stylesheet (letter spacing 0.12em, word spacing 0.16em, line
height 1.5), the axe `avoid-inline-spacing` rule. An inline
`!important` beats a reader stylesheet, so cramped spacing
locked that way cannot be widened by someone who needs more
room between letters, words or lines to read. Drop the
`!important`, or move the spacing into a stylesheet rule a
reader can override. Values at or above the WCAG amounts,
plain inline styles, a line height on text that fits on one
line, and hidden elements pass. One finding per element,
naming every locked property on it.

The focus-order-semantics check flags a non-native element put in
the Tab order with `tabindex="0"` or above but no role that says
what it does, the axe `focus-order-semantics` rule (an experimental
best practice supporting WCAG 1.3.1 and 2.4.3, hence minor). A
clickable card built as `<div tabindex="0">` is the usual case: a
screen reader announces its text and nothing else, so a keyboard
user lands on a stop with no idea whether Enter, Space or typing
does anything. Use a native `<button>` or `<a href>`, add the
widget role the behaviour matches (with its keyboard support),
name a scrollable area `role="region"` with a label, or drop the
`tabindex` if it does nothing. Widget, landmark and tooltip
roles pass, as do native controls, `contenteditable` fields,
`tabindex="-1"` (script focus only) and hidden or `aria-hidden`
elements. `role="presentation"`/`"none"` and invalid roles are
left to their own checks so nothing is reported twice. One
finding per unnamed Tab stop.

The aria-treeitem-name check flags a `role="treeitem"` element
with no accessible name, the axe `aria-treeitem-name` rule (a
best practice supporting WCAG 4.1.2). A treeitem is one node in
a tree such as a file explorer or nested menu, so an unnamed
node is announced only by its level and position and cannot be
told from the other nodes. Its own text or the `alt` of an
image inside it names it, as do `aria-label`, `aria-labelledby`
pointing at real text, and a `title`. Text inside a nested
treeitem or group names those child nodes, not the parent, so a
parent holding only named children is still flagged. Hidden and
`aria-hidden` treeitems pass. One finding per unnamed treeitem.

The aria-tab-name check flags a `role="tab"` element with no
accessible name, the axe `aria-tab-name` rule (WCAG 4.1.2). A tab
is how a user picks which panel to see, so an unnamed tab is
announced only by its position in the tab list, such as "tab,
selected, 1 of 3", and voice control has no words to say to pick
it; icon-only tabs are the usual case. Its own text or the `alt`
of an image inside it names it, as do `aria-label`,
`aria-labelledby` pointing at real text, and a `title`. A native
`<button role="tab">` is left to the control-name check so it is
not reported twice. Hidden and `aria-hidden` tabs pass. One
finding per unnamed tab.

The td-has-header check flags a non-empty `<td>` in a table
larger than 3 by 3 with no `<th>` in its row or column and no
`headers` attribute, the axe `td-has-header` rule (WCAG
1.3.1). In a larger table a value means little on its own, so
a screen reader reads the row and column headers alongside
each cell; a headerless cell is announced as a bare value
with no context, and header cells styled as `<td>` are the
usual cause. `scope` narrows which cells a header heads
(`col`/`colgroup` down the column, `row`/`rowgroup` across
the row), `colspan` and `rowspan` widen it, and a `headers`
attribute is left to the td-headers-attr check so a bad one
is not reported twice. Small tables, empty cells, hidden and
`aria-hidden` cells and tables, cells whose role overrides
their semantics, and layout tables pass. One finding per
headerless data cell.

The link-in-text-block check flags an inline link inside a
paragraph, list item or table cell that only colour sets apart
from the words around it, with that colour contrasting under
3:1 against the surrounding text, the axe `link-in-text-block`
rule (WCAG 1.4.1, Use of Color). Removing the underline with a
site-wide `text-decoration: none` is the usual cause: the link
may contrast well with the background and still be invisible as
a link to anyone who cannot tell its colour from the text
colour. An underline or other decoration, a top or bottom
border, an outline, a background image, a different font
weight, style, size or family, a background at least 3:1
against the surrounding background, or link text at least 3:1
against the surrounding text all pass. Standalone links
(navigation, buttons, cards, a list item that is only the
link), image-only links, block-level links, and hidden or
aria-hidden links are not judged. One finding per colour-only
link, quoting the contrast against the surrounding text.

`test` exits 1 when a blocker is found, 0 when the run finished clean,
2 on an error (bad URL, unknown persona, browser failure). Pass
`--timeout N` to set the per-page load timeout in seconds (default 30):
a page that never loads within it is a clean error, not a crash, and
exits 2. Pass
`--only-blockers` to list only blocker findings in `SUMMARY.md`
(`findings.json` still records everything), so a run with only minor
or major findings produces an empty blocker list and exits 0.

## Reading a run

Each run lives in `runs/<timestamp>/` (or `--out <dir>`):

- `SUMMARY.md` — one section per persona, blockers first, with the
  screenshot file for each.
- `findings.json` — the same results as structured data.
- `<persona>.png` — the screenshot of what that persona saw.

`compare <run1> <run2>` diffs two recorded runs: per persona it lists
how many findings were added and fixed, with counts, then lists the
added and fixed findings. Use it after a fix to check the bug is gone
and nothing new appeared.

`export <run-dir> [--format csv] [--out findings.csv]` dumps the run's
findings as CSV with one row per finding: persona, severity, check,
detail, screenshot. It writes `findings.csv` in the run directory by
default. Open it in a spreadsheet to sort or filter the findings.

## Demo app

`demo-app/index.html` is a small chat page with six deliberate layout
bugs: a 900px banner, a nav row that never wraps, a fixed-height card
that clips text at 200%, a long unbroken token, a send button in a
420px row that overflows a 375px screen, and a 24px icon button. Run
the tool against it to see real findings:

```bash
python tester.py test demo-app/index.html --out runs/demo
```

Note: pass the page as a `file://` URL, or serve the folder and use
`http://localhost:8000/demo-app/`.

## How this differs from mobile-agent-testers

The idea comes from
[pierridotite/mobile-agent-testers](https://github.com/pierridotite/mobile-agent-testers)
(MIT), which runs 20 Claude Code agents on 20 real iOS and Android
phones in the cloud and has them explore a native app like new users.
This tool is a different, smaller thing, written from scratch:

- Web apps in a local headless browser, not native apps on cloud phones.
- Deterministic layout measurements, not AI agents exploring freely.
- Free and offline: no model key, no cloud minutes, no per-phone cost.
- It checks layout, overflow and tap targets. It does not test flows,
  translations, or whether a feature works end to end.

## License

MIT. See `LICENSE`.
