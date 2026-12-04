"""Every HTML page, as plain `str` templates, in Splattr's look: the dark capture-stage style of
voxelis.in, with one sticky header, big tight headings, bordered tiles and one blue signal colour.

A value enters a page only through `esc`, in text and in attributes alike, so titles, credits, file
names, Account names, listing details and messages can't add markup. No page has an inline script
or style; the brand mark is drawn inline with classes, which the stylesheet colours.
"""

from __future__ import annotations

import html
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import quote

from app.listings import (AMENITIES, FURNISHING, KINDS, PROPERTY_TYPES, TENANTS, Details, Enquiry,
                          Listing, free_from, layout_label, rupees, rupees_short,
                          shown_phone)
from app.statuses import DONE, FINAL, JobView, status_text

if TYPE_CHECKING:
    from app.config import WebsiteConfig
    from app.showcase import ShowcaseEntry

_SECONDS_PER_MINUTE = 60
_ID_TIME = "%Y%m%d-%H%M%S"           # a Job ID starts with its UTC start time
BRAND = "Splattr"
_NAV = (("/listings", "Listings"), ("/jobs", "Scenes"), ("/start", "New scene"),
        ("/enquiries", "Enquiries"), ("/showcase", "Showcase"))
# The brand mark: a cube of three faces with a splat on top, coloured by the stylesheet.
MARK = ('<svg class="brand-mark" viewBox="0 0 32 32" aria-hidden="true" focusable="false">'
        '<path class="mark-top" d="M16 3 28 10 16 17 4 10Z"/>'
        '<path class="mark-left" d="M4 10 16 17 16 30 4 23Z"/>'
        '<path class="mark-right" d="M28 10 16 17 16 30 28 23Z"/>'
        '<circle class="mark-dot" cx="16" cy="10" r="2.6"/>'
        '<circle class="mark-dot" cx="10" cy="19" r="1.4"/>'
        '<circle class="mark-dot" cx="22" cy="21" r="1.8"/></svg>')
# Wisp, the game's ghost, kept for the viewer's Halloween extras. The viewer loads the same
# drawing from app/viewer/wisp.svg.
_WISP_FILE = Path(__file__).parent / "viewer" / "wisp.svg"
WISP_SVG = _WISP_FILE.read_text(encoding="utf-8").strip() if _WISP_FILE.is_file() else ""


def esc(value: object) -> str:
    return html.escape(str(value), quote=True)


@dataclass(frozen=True)
class Viewer:
    """The Viewer_Slot's two links, where its files are served from, the viewer's settings as
    JSON text, the owner's "Use this view" address, a listing's rooms and room address, and a
    showcase owner's tour stop address."""

    splat_url: str
    cameras_url: str | None
    base: str = "/viewer"
    settings: str | None = None
    use_view_url: str | None = None
    rooms: str | None = None
    rooms_url: str | None = None
    stops_url: str | None = None


@dataclass(frozen=True)
class ShareState:
    """The owner's share controls on a Result_Page."""

    on: bool
    new_link: str | None = None


# The frame around every page

def layout(title: str, body: str, *, csrf: str | None, signed_in: bool,
           data: Mapping[str, object] | None = None, viewer_base: str | None = None,
           page_script: bool = True, page: str = "page", heading: bool = True,
           header: bool = True, current: str | None = None, public: bool = False,
           head: Sequence[str] = (), footer: bool = True, scripts: Sequence[str] = (),
           top: str | None = None) -> str:
    """The page around `body`. `page` names the body's class (page-<page>); `heading` adds the
    title as the page's h1 (pages that place their own h1 pass False); `current` marks a nav link;
    `public` gives a signed-out page the public header; `head` adds meta lines; `scripts` adds
    deferred scripts from the website itself; `top` replaces the header."""
    lines = ['<meta charset="utf-8">',
             '<meta name="viewport" content="width=device-width, initial-scale=1">',
             '<meta name="color-scheme" content="dark">',
             '<meta name="theme-color" content="#070a12">',
             f"<title>{esc(title)} · {BRAND}</title>",
             '<link rel="icon" href="/favicon.ico" sizes="32x32">',
             '<link rel="icon" href="/splattr.svg" type="image/svg+xml">',
             '<link rel="stylesheet" href="/static/style.css">', *head]
    if viewer_base:
        lines.append(f'<link rel="stylesheet" href="{esc(viewer_base)}/viewer.css">')
    if signed_in and csrf is not None:
        lines.append(f'<meta name="csrf-token" content="{esc(csrf)}">')
    if signed_in and page_script:
        lines.append('<script src="/static/app.js" defer></script>')
    lines.extend(f'<script src="{esc(src)}" defer></script>' for src in scripts)
    if viewer_base:
        lines.append(f'<script type="module" src="{esc(viewer_base)}/embed.js"></script>')
    if top is None:
        top = _header(csrf if signed_in else None, current, public=public) if header else ""
    attributes = "".join(f' data-{esc(name)}="{esc(value)}"' for name, value in (data or {}).items())
    h1 = f'<h1 class="page-title">{esc(title)}</h1>\n' if heading else ""
    bottom = _footer() if footer else ""
    return ("<!doctype html>\n<html lang=\"en\">\n<head>\n" + "\n".join(lines) + "\n</head>\n"
            f'<body class="page-{esc(page)}">\n{top}'
            f'<main id="top"{attributes}>\n{h1}{body}\n</main>\n{bottom}</body>\n</html>\n')


def _brand(href: str = "/") -> str:
    return f'<a class="brand" href="{esc(href)}">{MARK}<span>{BRAND}</span></a>'


def _header(csrf: str | None, current: str | None, *, public: bool = False) -> str:
    if csrf is not None:
        mark = ' aria-current="page"'
        links = "".join(f'<a href="{href}"{mark if href == current else ""}>{label}</a>'
                        for href, label in _NAV)
        nav = f'<nav id="site-nav" class="nav" aria-label="Main">{links}</nav>'
        acct = ('<div class="acct"><form method="post" action="/signout" class="inline">'
                f'<input type="hidden" name="csrf" value="{esc(csrf)}">'
                '<button type="submit" class="btn btn-quiet">Sign out</button></form></div>')
    elif public:
        mark = ' aria-current="page"'
        links = "".join(f'<a href="{href}"{mark if href == current else ""}>{label}</a>'
                        for href, label in (("/#how", "How it works"), ("/#uses", "What it's for"),
                                            ("/#homes", "For homes"), ("/showcase", "Showcase")))
        nav = f'<nav class="nav" aria-label="Main">{links}</nav>'
        acct = ('<div class="acct"><a class="signin" href="/signin">Sign in</a>'
                '<a class="btn" href="/signin">Get started</a></div>')
    else:
        nav, acct = "", ""
    return (f'<header class="top"><div class="wrap top-row">{_brand()}{nav}{acct}</div>'
            '</header>\n')


def _footer() -> str:
    return ('<footer class="foot"><div class="wrap foot-row">'
            f'<span>© 2026 Voxelis. {BRAND} is a Voxelis product.</span>'
            '<nav class="foot-links" aria-label="More">'
            '<a href="https://voxelis.in/">Voxelis</a><a href="/showcase">Showcase</a></nav>'
            '<span>Scenes are generated estimates of a place, not measurements.</span>'
            '</div></footer>\n')


def message(text: str | None, *, kind: str = "error") -> str:
    if not text:
        return '<p id="message" role="status"></p>'
    return f'<p id="message" role="status" class="{esc(kind)}">{esc(text)}</p>'


def _eyebrow(text: str) -> str:
    return f'<p class="eyebrow"><span class="dot" aria-hidden="true"></span>{esc(text)}</p>'


def _head(title: str, lede: str | None = None, actions: str = "") -> str:
    """A page's heading row: the h1, a line under it and buttons on the right."""
    under = f'<p class="lede">{esc(lede)}</p>' if lede else ""
    right = f'<div class="head-actions">{actions}</div>' if actions else ""
    return (f'<div class="page-head"><div><h1 class="page-title">{esc(title)}</h1>{under}</div>'
            f'{right}</div>')


# The landing page and sign-in

REPO = "https://github.com/Voxelis-Org/Voxelis-Kiroween"


@dataclass(frozen=True)
class RoomFacts:
    """One scene's own numbers, as its job recorded them."""

    job_id: str
    video_minutes: int       # the video's length, to the nearest minute
    frames: int              # the frames the camera solve placed
    splats: int              # the splats in the clean splat
    minutes: int             # the job's whole run, on one GPU machine


# The showcase room, the IMG_0653 room. Its numbers are in docs/devlog.md's entries of 3 December
# 2026 for this job and in the job's own record and reports. tests/test_site_redesign.py checks
# every number on the landing page against docs/devlog.md and docs/pipeline.md.
SHOWCASE_ROOM = RoomFacts(job_id="20261203-050448-1f2fc7", video_minutes=2, frames=207,
                          splats=937_848, minutes=31)

_STEPS = (("Film", "Walk through the place with your phone, slowly and steadily. One or two "
                   "minutes per room is enough."),
          ("Upload", "Splattr builds a 3D scene from the video on one cloud GPU."),
          ("Share", "Send one link. Anyone can walk through the scene, with no app and no "
                    "sign-in."))
# What a scene is for today: a name, one line about what works, and where its link goes.
_USES = (("Show a home", "A listing is one link with the 3D tour, named rooms, the rent and "
                         "details, and a form for enquiries.", "#homes", "For homes"),
         ("Look over a place from anywhere", "Walk every corner at your own pace before a visit, "
                                             "or send the link to someone who can't come. A scene "
                                             "is an estimate of a place, not a measurement.",
          "explore", "Open a real room"),
         ("Play inside it", "The game builds its walls and floor from the scan, so you walk with "
                            "gravity, bump into furniture, and throws arc and land. Pumpkin smash "
                            "runs in the showcase room.", "play", "Play Pumpkin smash"))
# The pipeline's five steps, one plain line each. The numbers are the showcase room's own and the
# default settings', from docs/devlog.md and docs/pipeline.md.
_PIPELINE = (("Frames", "Picks the sharpest frame for every 0.6 s of video."),
             ("Cameras", "Places every frame with COLMAP, solving twice so a wrong first guess of "
                         "the lens can't split the room. The showcase room: 207 of 207 frames in "
                         "one piece."),
             ("Depth", "MoGe-2 estimates each frame's depth, fitted to the camera solve's points. "
                       "The showcase room: 195 of 207 frames fitted."),
             ("Training", "gsplat trains 1,000,000 splats in 15,000 steps on one GPU."),
             ("Cleanup", "Removes faint, isolated and unseen splats, and writes a 6.6 MB file for "
                         "the browser."))
_FEATURES = (("Walk through it", "A 3D tour from your own video. Drag to look around, or press "
                                 "Tour and it walks from room to room."),
             ("Named rooms", "Stand in the kitchen, call it Kitchen. Visitors jump straight to "
                             "every room you name."),
             ("The details that matter", "Rent, deposit, BHK, square feet, floor, furnishing, "
                                         "amenities and when it's free, on the same page."),
             ("Enquiries in one place", "Visitors send their name, number and a visit time. "
                                        "You see every message in your enquiries."),
             ("WhatsApp and call", "Turn on the WhatsApp and call buttons, or keep your number "
                                   "private and take messages only."),
             ("Pause any time", "Let the home, pause the link. Old links show the listing is no "
                                "longer available."))
_FAQ = (("How long does a scene take?",
         "The showcase room took 31 minutes on one GPU, from a 2-minute video. The page you "
         "start a scene from gives the time for each quality."),
        ("What should I film?", None),      # the filming advice, FILMING_LINE, as the start page gives it
        ("Who can see a scene?",
         "Only you, until you make its share link or a listing of it. Listing pages aren't in "
         "search engines, and you can pause a listing or turn a share link off at any time."),
        ("What happens to enquiries?",
         "They go only to the account that made the listing. Each listing's message form says "
         "how long they're kept."))


def _hero(featured: tuple[str, str] | None, poster: str | None) -> str:
    """The hero: what Splattr makes, for any place, and the featured room to prove it. The poster
    is a frame of that room's own scene and opens its tour."""
    if featured is None:
        ctas = ('<a class="btn btn-primary" href="/showcase">See the showcase</a>'
                '<a class="btn" href="/signin">Scan your own place</a>')
    else:
        ctas = ('<a class="btn btn-primary" href="/showcase/featured?mode=tour">Walk through a '
                'real room</a><a class="btn" href="/showcase/featured?mode=play">Play in it</a>'
                '<a class="btn btn-quiet" href="/signin">Scan your own place</a>')
    art = ""
    if featured is not None and poster:
        title = featured[1]
        art = ('<a class="hero-poster" href="/showcase/featured?mode=tour" '
               f'aria-label="Walk through {esc(title)} in 3D">'
               f'<img src="{esc(poster)}" width="1200" height="900" '
               f'alt="{esc(title)}: a real room, filmed on a phone and shown in 3D">'
               '<span class="hero-play" aria-hidden="true"></span>'
               f'<span class="hero-cap"><strong>{esc(title)}</strong>'
               '<span>Filmed on a phone. Open its tour.</span></span></a>')
    return (f'<section class="hero"><div class="wrap hero-row{" has-art" if art else ""}">'
            '<div class="hero-copy">' + _eyebrow("3D scenes from one phone video") +
            '<h1><span class="line">Any place,</span><span class="line">in 3D.</span></h1>'
            '<p class="sub">Splattr turns one phone video into a 3D scene. Walk through it, share '
            'it with a link, or play a game inside it.</p>'
            f'<div class="hero-ctas">{ctas}</div></div>{art}</div></section>')


def _use_href(where: str, featured: tuple[str, str] | None) -> str:
    """Where a use's link goes: a section of this page, or the featured room in a mode, or the
    showcase when nothing is featured."""
    if where.startswith("#"):
        return where
    return f"/showcase/featured?mode={where}" if featured is not None else "/showcase"


def _room_line(featured: tuple[str, str] | None) -> str:
    """The showcase room's own numbers, under the hero, while that room is the featured one."""
    room = SHOWCASE_ROOM
    if featured is None or featured[0] != room.job_id:
        return ""
    return ('<section class="room-line" aria-label="This room in numbers"><div class="wrap"><p>'
            f'This room: a <b>{room.video_minutes}-minute</b> phone video, <b>{room.frames}</b> '
            f'frames placed, <b>{room.splats:,}</b> splats, <b>{room.minutes} minutes</b> on one '
            'GPU.</p></div></section>')


def landing_page(entries: Sequence[tuple[str, str]],
                 featured: tuple[str, str] | None = None, poster: str | None = None) -> str:
    """The signed-out home page: what the pipeline makes, with the featured room as the proof,
    what a scene is for, how the pipeline works, listings for homes, a few real rooms and the
    questions. `poster` is the address of the featured room's poster, when the app has one."""
    uses = "".join(
        f'<article class="use"><h3>{esc(name)}</h3><p>{esc(line)}</p>'
        f'<a class="use-link" href="{esc(_use_href(where, featured))}">'
        f'{esc(label)}</a></article>'
        for name, line, where, label in _USES)
    for_ = ('<section id="uses" class="band"><div class="wrap"><div class="sec-head">'
            '<h2>What it\'s for.</h2><p>One scene, three uses that work today.</p></div>'
            f'<div class="uses">{uses}</div></div></section>')
    steps = "".join(f'<li class="step-tile"><span class="step-number">{n:02d}</span>'
                    f'<h3>{esc(name)}</h3><p>{esc(line)}</p></li>'
                    for n, (name, line) in enumerate(_PIPELINE, start=1))
    how = ('<section id="how" class="band"><div class="wrap"><div class="sec-head">'
           '<h2>How the pipeline works.</h2><p>Five steps turn the video into the scene, on one '
           f'cloud GPU.</p></div><ol class="steps-grid five">{steps}</ol>'
           f'<p class="pipe-links"><a href="{REPO}">The code on GitHub</a>'
           f'<a href="{REPO}/blob/main/docs/pipeline.md">Every step in docs/pipeline.md</a></p>'
           '</div></section>')
    features = "".join(f'<article class="feature"><h3>{esc(name)}</h3><p>{esc(line)}</p></article>'
                       for name, line in _FEATURES)
    homes = ('<section id="homes" class="band"><div class="wrap"><div class="sec-head">'
             '<h2>Made for rentals.</h2><p>For owners and brokers: list a flat once, send one link '
             'and let people walk through it before they visit.</p></div>'
             f'<div class="features">{features}</div>'
             '<p class="band-cta"><a class="btn" href="/signin">Make a listing</a></p>'
             '</div></section>')
    real = ""
    if entries:
        tiles = "".join(_showcase_tile(job_id, title, None) for job_id, title in entries)
        real = ('<section class="band"><div class="wrap"><div class="sec-head"><h2>Real rooms.</h2>'
                '<a class="pill-link" href="/showcase"><span class="dot" aria-hidden="true"></span>'
                f'See the showcase</a></div><ul class="tiles">{tiles}</ul></div></section>')
    faq = "".join(f'<details><summary>{esc(q)}</summary><p>{esc(a or FILMING_LINE)}</p></details>'
                  for q, a in _FAQ)
    questions = ('<section class="band"><div class="wrap"><div class="sec-head"><h2>Questions.</h2>'
                 f'<p>The short answers.</p></div><div class="faq">{faq}</div></div></section>')
    body = _hero(featured, poster) + _room_line(featured) + for_ + how + homes + real + questions
    return layout("Any place, in 3D", body, csrf=None, signed_in=False, page="landing",
                  heading=False, public=True,
                  head=['<meta name="description" content="Splattr turns one phone video into a '
                        '3D scene you can walk through, share with a link, or play a game '
                        'inside.">'])


def signin_page(token: str, error: str | None = None) -> str:
    steps = "".join(f'<li><span class="step-number" aria-hidden="true">{n:02d}</span>'
                    f'<span><strong>{name}</strong> {text}</span></li>'
                    for n, (name, text) in enumerate(_STEPS, start=1))
    story = ('<section class="auth-hero" aria-label="About Splattr">'
             + _eyebrow("3D scenes from one phone video") +
             '<p class="auth-tagline">Film a place on your phone. Send one link to its 3D scene.'
             f'</p><ol class="auth-steps">{steps}</ol></section>')
    card = ('<section class="auth-card"><h1>Sign in</h1>'
            '<p class="muted">Use the account name and password you were given.</p>'
            + message(error) +
            '<form method="post" action="/signin" class="stack">'
            f'<input type="hidden" name="csrf" value="{esc(token)}">'
            '<label for="name">Account name</label>'
            '<input id="name" name="name" autocomplete="username" autocapitalize="none" required>'
            '<label for="password">Password</label>'
            '<input id="password" name="password" type="password" '
            'autocomplete="current-password" required>'
            '<button type="submit" class="btn btn-primary btn-wide">Sign in</button></form>'
            '<p class="muted small">No account yet? Ask the team for one.</p></section>')
    return layout("Sign in", f'<div class="wrap auth">{story}{card}</div>', csrf=None,
                  signed_in=False, page="signin", heading=False, public=True)


# Scenes: the job list, the start page and the result page. A job's result is a scene. "Tour"
# is only the viewer's Tour mode and what a listing shows.

def when(value: datetime | None) -> str:
    return value.strftime("%Y-%m-%d %H:%M UTC") if value else "not yet"


def duration(seconds: float | None) -> str:
    if seconds is None:
        return "not yet"
    minutes, rest = divmod(int(round(seconds)), _SECONDS_PER_MINUTE)
    return f"{minutes} min {rest} s" if minutes else f"{rest} s"


def job_date(job_id: str, started_at: datetime | None = None) -> str:
    """A short date for a card: the start time, else the time a Job ID starts with, else ""."""
    value = started_at
    if value is None:
        try:
            value = datetime.strptime(job_id[:15], _ID_TIME).replace(tzinfo=timezone.utc)
        except ValueError:
            return ""
    return f"{value.day} {value:%b %Y, %H:%M} UTC"


def _pill(status: str, text: str, *, element_id: str | None = None) -> str:
    ident = f' id="{esc(element_id)}"' if element_id else ""
    return f'<span{ident} class="pill status-{esc(status)}">{esc(text)}</span>'


def _empty(words: str, actions: str = "") -> str:
    """A list with nothing in it yet: what's missing, in markup of our own, and what to do next."""
    buttons = f'<div class="empty-actions">{actions}</div>' if actions else ""
    return ('<div class="empty"><span class="empty-mark" aria-hidden="true"></span>'
            f'<p>{words}</p>{buttons}</div>')


def _card(job_id: str, title: str, date_text: str, pill: str, extra: str, action: str) -> str:
    return ('<li class="card"><div class="card-thumb" aria-hidden="true">'
            '<span class="card-cube"></span></div><div class="card-body">'
            f'<div class="card-top">{pill}</div>'
            f'<h2 class="card-title">{esc(title)}</h2>'
            f'<p class="card-date">{esc(date_text) if date_text else "&nbsp;"}</p>{extra}'
            f'<a class="btn card-action" href="/jobs/{esc(job_id)}">{action}</a></div></li>')


def job_list_page(views: Sequence[JobView], *, csrf: str, owner: bool = False) -> str:
    if not views:
        body = _empty("<strong>No scenes yet.</strong> Film a place and turn it into a 3D scene.",
                      '<a class="btn btn-primary" href="/start">New scene</a>')
    else:
        cards = "".join(
            _card(v.job_id, v.job_id, job_date(v.job_id, v.started_at),
                  _pill(v.status, status_text(v)),
                  f'<p class="card-meta">{esc(v.preset)} preset</p>' if v.preset else "",
                  "Open scene" if v.status in DONE else "View job")
            for v in views)
        body = f'<ul class="cards jobs">{cards}</ul>'
    manage = ('<a class="btn" href="/owner/showcase">Manage the showcase</a>' if owner else "")
    # The page's one primary button: New scene, or the empty state's own when there's no job.
    start = '<a class="btn btn-primary" href="/start">New scene</a>' if views else ""
    actions = f'{manage}{start}'
    head = _head("Your scenes", "Every job you have started, newest first. Open a finished one "
                 "to walk through its scene, share it or make a listing of it.", actions)
    return layout("Your scenes", f'<div class="wrap">{head}{body}</div>', csrf=csrf,
                  signed_in=True, current="/jobs", heading=False)


# How to film, with the three rules nobody should miss first: the wide lens, walking, and objects
# in every frame. Each tip agrees with docs/pipeline.md and the steps' own words: every frame
# shares one lens, the train step fails when the camera never moved, the camera solve asks for
# texture and warns when a video never looks up, the clean step drops what fewer than two frames
# see, and the frames step asks for slow, steady movement in good light. The ceiling tip keeps
# the top of the walls in view, so nobody films a blank ceiling to follow it.
_TIPS = ("Use your phone's wide lens (0.5x) if it has one, keep that one lens for the whole "
         "video, and hold the phone sideways.",
         "Walk through the place. Don't stand in one spot and turn: the camera has to move for "
         "depth to be worked out.",
         "Keep a few objects in every frame: furniture, a door, a window or a corner of the room. "
         "Never fill the frame with a blank wall, floor or ceiling, even for a second.",
         "Film each thing from two or three sides, and avoid close-ups.",
         "To show the ceiling, tilt up a little while the top of the walls stays in view.",
         "Move slowly and steadily at chest height, turn gently, and end where you started. One "
         "or two minutes per room is enough.",
         "Keep the lights on and people out of the frame, and cover screens and logos you don't "
         "want in the scene.")
# The three rules nobody should miss, in one line above the start page's two choices.
FILM_RULES = ("Wide lens (0.5x). Walk, don't spin. Keep objects in every frame, never a blank "
              "wall.")
# The same advice in two sentences, for the start page's intro and the landing page's FAQ.
FILMING_LINE = ("Use your phone's wide lens (0.5x) if it has one, and keep a few objects in every "
                "frame, never a blank wall, floor or ceiling. Walk through the place slowly and "
                "steadily, one or two minutes per room, and don't stand in one spot and turn.")
def _drop_zone() -> str:
    return ('<div class="dropzone" id="dropzone">'
            '<input id="video" name="video" type="file" '
            'accept=".mp4,.mov,video/mp4,video/quicktime" required>'
            '<span class="dropzone-icon" aria-hidden="true"></span>'
            '<label for="video" class="dropzone-title">Drop your video here</label>'
            '<span class="dropzone-hint">or tap to choose a file. MP4 or MOV.</span>'
            '<span class="dropzone-file" id="video-name" aria-live="polite"></span></div>')


def _sources(sample: bool) -> str:
    """The video to use: an upload, and beside it our sample for someone with no video of their
    own. The website copies the sample inside storage, so nothing uploads from the device."""
    if not sample:
        return ('<div class="sources"><div class="source source-upload">'
                f'<p class="source-title">Upload your video</p>{_drop_zone()}</div></div>')
    return ('<div class="sources two" role="radiogroup" aria-label="The video to use">'
            '<div class="source source-upload"><label class="source-pick">'
            '<input type="radio" name="source" value="upload" checked>'
            f'<span class="source-title">Upload your video</span></label>{_drop_zone()}</div>'
            '<div class="source source-sample" id="sample">'
            '<span class="source-badge">No video? Start here</span>'
            '<label class="source-pick"><input type="radio" name="source" value="sample">'
            '<span class="source-title">Use our sample video</span></label>'
            '<p class="source-words">Our sample: a 2-minute walk round one room, filmed on a '
            'phone.</p><a class="source-link" id="download-sample" href="/start/sample">'
            'Download it</a></div></div>')


def start_page(presets: Sequence[tuple[str, float]], default: str, *, csrf: str,
               stop_line: str | None, part_retries: int, sample: bool = False) -> str:
    lede = (FILMING_LINE + (" No video? Use our sample." if sample else "")
            + " An upload goes straight to storage, never through this page.")
    head = _head("New scene", lede)
    if stop_line is not None:
        body = f'<p class="stopped notice">{esc(stop_line)}</p>'
        return layout("New scene", f'<div class="wrap narrow">{head}{body}</div>', csrf=csrf,
                      signed_in=True, current="/start", heading=False)
    choices = "".join(
        f'<label class="preset-card"><input type="radio" name="preset" value="{esc(name)}"'
        f'{" checked" if name == default else ""}>'
        f'<span class="preset-name">{esc(name)}</span>'
        f'<span class="preset-time">about {minutes:g} min</span></label>'
        for name, minutes in presets)
    form = ('<form id="start-form" class="start-form panel">'
            f'<p class="film-rules">{esc(FILM_RULES)}</p>{_sources(sample)}'
            '<fieldset class="presets"><legend>Quality</legend>'
            f'<div class="preset-grid">{choices}</div></fieldset>'
            '<div class="upload-progress" id="upload-progress" hidden>'
            '<div class="upload-progress-row"><span>Uploading</span>'
            '<span id="progress-percent">0%</span></div>'
            '<progress id="progress" max="1" value="0"></progress></div>'
            f'{message(None)}'
            '<button id="start" type="submit" class="btn btn-primary btn-wide">Start</button></form>')
    tips = "".join(f"<li>{esc(tip)}</li>" for tip in _TIPS)
    aside = ('<aside class="tips panel"><h2>How to film</h2>'
             f'<ol class="tip-list">{tips}</ol><p class="muted small">Once it starts, make a '
             "listing from the job's page and fill in the details while it runs.</p></aside>")
    body = f'<div class="wrap">{head}<div class="split">{form}{aside}</div></div>'
    return layout("New scene", body, csrf=csrf, signed_in=True, page="start",
                  data={"part-retries": part_retries}, current="/start", heading=False)


def result_page(view: JobView, *, csrf: str | None, poll_seconds: int, viewer: Viewer | None,
                download: bool, share: ShareState | None, showcase_line: str | None = None,
                title: str | None = None, shared: bool = False,
                listing: bool = False) -> str:
    viewer_base = viewer.base if viewer else None
    if shared:
        body = ('<div class="wrap"><div class="shared-label"><h1>3D scene</h1>'
                f'<p class="made-with">{MARK}Made with {BRAND}</p></div>'
                f'{_viewer_slot(viewer)}</div>')
        return layout("3D scene", body, csrf=None, signed_in=False, viewer_base=viewer_base,
                      page="shared", heading=False, header=False)
    heading = title or f"Job {view.job_id}"
    actions = []
    if listing:
        actions.append(f'<a class="btn" href="/listings/new?job={esc(view.job_id)}">'
                       "Make a listing</a>")
    if download and view.result_file:
        actions.append(f'<a class="btn" href="/jobs/{esc(view.job_id)}/download" '
                       f'title="{esc(view.result_file)}">Download</a>')
    # The one Share button sits beside the title, the first thing after it.
    sharing = _share_controls(view.job_id, share, csrf or "") if share is not None else ""
    bar = ['<div class="result-bar"><div class="result-heading">'
           f'<h1>{esc(heading)}</h1>{_pill(view.status, status_text(view), element_id="status")}'
           f'{sharing}</div>']
    if actions:
        bar.append(f'<div class="result-actions">{"".join(actions)}</div>')
    bar.append("</div>")
    notes = []
    if share is not None:
        notes.append('<p class="private-note">The address in your browser\'s bar is private: it '
                     'opens only for you, signed in. To show this scene to someone else, send the '
                     'share link.</p>')
    if showcase_line:
        notes.append(f'<p class="credit">{esc(showcase_line)}</p>')
    if view.readable_error:
        notes.append(f'<p class="error notice">{esc(view.readable_error)}</p>')
    for step, error in view.warnings:
        notes.append(f'<p class="warning notice">The {esc(step)} step failed: {esc(error)}</p>')
    if view.capture_warning:
        notes.append(f'<p class="warning notice">{esc(view.capture_warning)}</p>')
    if view.status in DONE and view.result_file is None:
        notes.append('<p class="notice">This job has no splat to download.</p>')
    facts = ('<dl class="facts">'
             f"<div><dt>Preset</dt><dd>{esc(view.preset or 'unknown')}</dd></div>"
             f"<div><dt>Started</dt><dd>{esc(when(view.started_at))}</dd></div>"
             f"<div><dt>Run time</dt><dd>{esc(duration(view.run_seconds))}</dd></div>"
             f"<div><dt>Job</dt><dd>{esc(view.job_id)}</dd></div></dl>")
    steps = ""
    if view.step_times:
        rows = "".join(f'<li><span class="step-name">{esc(t.step)}</span>'
                       f'{_pill(t.outcome, t.outcome)}'
                       f'<span class="step-time">{esc(duration(t.seconds))}</span></li>'
                       for t in view.step_times)
        steps = f'<h2>Steps</h2><ul class="steps">{rows}</ul>'
    details = f'<details class="details"><summary>Details</summary>{facts}{steps}</details>'
    slot = _viewer_slot(viewer)
    if viewer is None and view.status not in FINAL:
        # Nothing to show yet: say where the scene will be, and that the page looks after itself.
        slot = ('<section id="viewer-slot" aria-labelledby="viewer-label" class="tour-wait">'
                '<h2 id="viewer-label">3D viewer</h2>'
                '<span class="card-cube" aria-hidden="true"></span>'
                '<p>The scene shows here when the job is done. This page checks on it by itself, '
                'so you can leave it open or come back later.</p></section>')
    parts = ["".join(bar), *notes, slot, details]
    data: dict[str, object] = {}
    if view.status not in FINAL:
        data = {"job-id": view.job_id, "poll-seconds": poll_seconds}
    return layout(heading, '<div class="wrap">' + "\n".join(parts) + "</div>", csrf=csrf,
                  signed_in=True, data=data, viewer_base=viewer_base, page="result",
                  heading=False, current="/jobs")


def _viewer_slot(viewer: Viewer | None, label: str = "3D viewer") -> str:
    inner = ""
    if viewer is not None:
        extra = {"cameras-url": viewer.cameras_url, "settings": viewer.settings,
                 "use-view-url": viewer.use_view_url, "rooms": viewer.rooms,
                 "rooms-url": viewer.rooms_url, "stops-url": viewer.stops_url}
        attributes = "".join(f' data-{name}="{esc(value)}"' for name, value in extra.items() if value)
        inner = f'<div class="splat-viewer" data-splat-url="{esc(viewer.splat_url)}"{attributes}></div>'
    return ('<section id="viewer-slot" aria-labelledby="viewer-label">'
            f'<h2 id="viewer-label">{esc(label)}</h2>{inner}</section>')


def _share_controls(job_id: str, share: ShareState, csrf: str) -> str:
    """The Share button and its panel. With no link yet, the button is a form: one click makes
    the link, and the page's script shows it in the panel and copies it. With a link on, the
    button opens the panel. A link is kept only as a hash, so one that's already on can't be
    shown again: the panel then offers a new link, which turns the old one off."""
    job = esc(job_id)
    hidden = f'<input type="hidden" name="csrf" value="{esc(csrf)}">'
    field = ('<label for="share-link">Share link</label><div class="share-link-row">'
             f'<input id="share-link" readonly value="{esc(share.new_link or "")}">'
             '<button id="copy-share-link" type="button" class="btn">Copy link</button></div>'
             '<p id="share-copy-status" role="status"></p>')
    off = (f'<form method="post" action="/jobs/{job}/share/off">{hidden}'
           '<button type="submit" class="btn btn-wide">Turn the link off</button></form>')
    again = (f'<form method="post" action="/jobs/{job}/share">{hidden}'
             '<button type="submit" class="btn btn-wide">Make a new link</button></form>')
    if not share.on and not share.new_link:
        return (f'<div class="share-menu"><form method="post" action="/jobs/{job}/share" '
                f'id="share-form" data-job="{job}">{hidden}'
                '<button id="share-button" type="submit" class="btn btn-primary">Share</button>'
                '</form><p id="share-status" role="status"></p>'
                '<section id="share" hidden><h2>Share</h2>'
                '<p>Anyone with this link can open this scene without signing in. Copy it now: '
                f'it\'s shown only once.</p>{field}'
                '<p>Making a new link turns this one off.</p>'
                f'{off}</section></div>')
    opened = " open" if share.new_link else ""
    parts = [f'<details class="share-menu"{opened}><summary class="btn btn-primary" '
             'id="share-button">Share</summary><section id="share"><h2>Share</h2>']
    if share.new_link:
        parts.append('<p>Anyone with this link can open this scene without signing in. Copy it '
                     f'now: it\'s shown only once.</p>{field}'
                     '<p>Making a new link turns this one off.</p>')
    else:
        parts.append('<p>A share link is on. It was shown once, when it was made, and can\'t be '
                     'shown again. Making a new link turns the old one off.</p>')
    parts.append(f"{again}{off}</section></details>")
    return "".join(parts)


# The showcase

def public_showcase_page(entries: Sequence[tuple[str, str, str | None]]) -> str:
    """The public showcase: rooms made from phone videos, or, with none shown yet, a line that
    says so and the way back to the homepage."""
    intro = ('<div class="showcase-hero">'
             f'<span class="wisp-mascot" aria-hidden="true">{WISP_SVG}</span>'
             '<div>' + _eyebrow("Showcase") + '<h1 class="page-title">Real rooms, filmed on a '
             'phone.</h1><p class="lede">Every scene here started as a phone video and came back '
             'as a 3D Gaussian splat. Open one and walk around.</p></div></div>')
    if not entries:
        body = ('<div class="empty showcase-empty"><span class="empty-mark" aria-hidden="true">'
                '</span><p><strong>No rooms are shown yet.</strong> A room appears here once its '
                'owner shows it.</p><div class="empty-actions">'
                f'<a class="btn btn-primary" href="/">{BRAND}\'s homepage</a></div></div>')
    else:
        tiles = "".join(_showcase_tile(job_id, title, line) for job_id, title, line in entries)
        body = f'<ul class="tiles showcase">{tiles}</ul>'
    return layout("Showcase", f'<div class="wrap">{intro}{body}</div>', csrf=None,
                  signed_in=False, page="showcase-public", heading=False, public=True,
                  current="/showcase")


def _showcase_tile(job_id: str, title: str, line: str | None) -> str:
    credit = f'<p class="credit">{esc(line)}</p>' if line else ""
    return ('<li class="tile"><a class="tile-link" href="/showcase/' + esc(job_id) + '">'
            '<div class="tile-vis" aria-hidden="true"><span class="card-cube"></span>'
            '<span class="tile-hint">Walk through</span></div>'
            f'<div class="tile-cap"><h2 class="tile-title">{esc(title)}</h2>{credit}'
            '<span class="tile-go">Explore</span></div></a></li>')


def stage_page(*, title: str, credit: str | None, base: str, splat_url: str,
               cameras_url: str | None, settings_url: str, note: str | None = None) -> str:
    """A public showcase entry's page, which is only the viewer, filling the window. `note` is a
    line about the splat, shown under the title, like what was edited by hand. Its logo goes home,
    to the website's own front page."""
    data = {"splat-url": splat_url, "cameras-url": cameras_url, "settings-url": settings_url,
            "title": title, "credit": credit, "note": note, "home": "/", "logo": "/voxelis.svg"}
    attributes = "".join(f' data-{name}="{esc(value)}"' for name, value in data.items() if value)
    head = ['<meta charset="utf-8">',
            '<meta name="viewport" content="width=device-width, initial-scale=1, '
            'viewport-fit=cover">',
            '<meta name="color-scheme" content="dark">',
            '<meta name="theme-color" content="#070a12">',
            f"<title>{esc(title)} · {BRAND} showcase</title>",
            '<link rel="icon" href="/favicon.ico" sizes="32x32">',
            '<link rel="icon" href="/splattr.svg" type="image/svg+xml">',
            f'<link rel="stylesheet" href="{esc(base)}/viewer.css">',
            f'<link rel="stylesheet" href="{esc(base)}/stage.css">',
            f'<script type="module" src="{esc(base)}/stage-page.js"></script>']
    return ("<!doctype html>\n<html lang=\"en\">\n<head>\n" + "\n".join(head) + "\n</head>\n"
            '<body class="page-stage">\n'
            f'<main class="stage" id="stage"{attributes}>'
            f'<h1 class="stage-sr">{esc(title)}</h1>'
            + (f'<p class="stage-sr">{esc(note)}</p>' if note else "") +
            '<noscript><p class="stage-noscript">Turn JavaScript on to explore this room in 3D.'
            "</p></noscript></main>\n</body>\n</html>\n")


def owner_showcase_page(entries: Sequence[tuple[ShowcaseEntry, Mapping[str, object], str | None]],
                        *, csrf: str, licences: Mapping[str, str], wc: WebsiteConfig) -> str:
    """The owners' showcase manager: add a finished job, and for each entry show or hide it, set
    its place, mark it featured, change its words, its viewer and game settings, or remove it.
    Each entry comes with the file in out/ its public page serves, or None when it can't be
    public."""
    hidden = f'<input type="hidden" name="csrf" value="{esc(csrf)}">'
    add = ('<section class="owner-add panel"><h2>Add a finished job</h2>'
           '<p class="muted">It starts hidden. Show it below once its page looks right.</p>'
           f'<form method="post" action="/owner/showcase" class="owner-form">{hidden}'
           '<div class="form-grid"><div class="field field-wide"><label for="add-job">Job ID'
           '</label><input id="add-job" name="job_id" required autocapitalize="none" '
           'placeholder="20261201-120000-abcdef"></div>'
           + _entry_words("add", "", "own", "", licences) +
           '</div><button type="submit" class="btn btn-primary">Add to the showcase</button>'
           '</form></section>')
    if not entries:
        listed = _empty("<strong>Nothing in the showcase yet.</strong> Add a finished job above. "
                        "Until one is shown, the public showcase says no rooms are shown yet.")
    else:
        listed = "".join(_owner_entry(entry, settings, splat, hidden, licences, wc)
                         for entry, settings, splat in entries)
    head = _head("Showcase manager", "What the public showcase shows, in this order. Only shown "
                 "entries are public; the featured one opens from /showcase/featured.")
    return layout("Showcase manager", f'<div class="wrap narrow">{head}{add}{listed}</div>',
                  csrf=csrf, signed_in=True, page="owner", current="/showcase", heading=False)


def _entry_words(prefix: str, title: str, licence: str, credit: str,
                 licences: Mapping[str, str]) -> str:
    options = "".join(f'<option value="{esc(key)}"{" selected" if key == licence else ""}>'
                      f'{esc(name)}</option>' for key, name in licences.items())
    return (f'<div class="field"><label for="{prefix}-title">Title</label>'
            f'<input id="{prefix}-title" name="title" required value="{esc(title)}"></div>'
            f'<div class="field"><label for="{prefix}-licence">Footage licence</label>'
            f'<select id="{prefix}-licence" name="licence">{options}</select></div>'
            f'<div class="field field-wide"><label for="{prefix}-credit">Credit</label>'
            f'<input id="{prefix}-credit" name="credit" value="{esc(credit)}">'
            '<span class="hint">Needed for CC BY and CC BY-SA footage.</span></div>')


def _check(name: str, label: str, on: object, ident: str) -> str:
    checked = " checked" if on is True else ""
    return (f'<label class="check" for="{ident}-{name}"><input type="checkbox" id="{ident}-{name}" '
            f'name="{name}"{checked}> {esc(label)}</label>')


def splat_line(splat: str | None, wc: WebsiteConfig) -> str:
    """What the showcase manager says about the file an entry's public page serves."""
    if splat is None:
        return "Not public yet: its job hasn't finished with a clean.sog."
    if splat == wc.showcase_sog:
        return (f"Splat: out/{splat}, edited by hand. Its page says \u201c{wc.showcase_sog_note}\u201d. "
                "The job's own page keeps the pipeline's files.")
    return (f"Splat: out/{splat}, as the pipeline made it. Put an edited copy at "
            f"out/{wc.showcase_sog} to show that one in its place.")


def _owner_entry(entry: ShowcaseEntry, settings: Mapping[str, object], splat: str | None,
                 hidden: str, licences: Mapping[str, str], wc: WebsiteConfig) -> str:
    ident = f"e{esc(entry.job_id)}"
    state = _pill("done" if entry.shown else "starting", "Shown" if entry.shown else "Hidden")
    star = _pill("done", "Featured") if entry.featured else ""
    view = ("A saved start view." if settings.get("start_view")
            else "Starts at the job's first camera.")
    layout_text = json.dumps(entry.layout, indent=1) if entry.layout else ""
    return (f'<section class="owner-entry panel" id="entry-{esc(entry.job_id)}">'
            f'<h2>{esc(entry.title)} {state} {star}</h2>'
            f'<p class="muted">Job {esc(entry.job_id)} · <a href="/jobs/{esc(entry.job_id)}">'
            'Preview it and set the start view</a> · '
            f'<a href="/showcase/{esc(entry.job_id)}">Its public page</a></p>'
            f'<p class="entry-splat" id="{ident}-splat">{esc(splat_line(splat, wc))}</p>'
            f'<form method="post" action="/owner/showcase/{esc(entry.job_id)}" class="owner-form">'
            f'{hidden}<div class="form-grid">'
            + _entry_words(ident, entry.title, entry.licence, entry.credit or "", licences) +
            '</div><div class="checks">'
            + _check("shown", "Shown in the public showcase", entry.shown, ident)
            + _check("featured", "Featured", entry.featured, ident) + '</div>'
            '<div class="form-grid three">'
            f'<div class="field"><label for="{ident}-order">Place in the order</label>'
            f'<input id="{ident}-order" name="order" type="number" min="0" '
            f'max="{wc.showcase_max_order}" value="{entry.order}">'
            '<span class="hint">0 comes first.</span></div>'
            f'<div class="field"><label for="{ident}-fov">Field of view</label>'
            f'<input id="{ident}-fov" name="fov" type="number" min="{wc.showcase_fov_min}" '
            f'max="{wc.showcase_fov_max}" value="{esc(settings.get("fov"))}">'
            '<span class="hint">Horizontal, in degrees.</span></div>'
            f'<div class="field"><label for="{ident}-speed">Move speed</label>'
            f'<input id="{ident}-speed" name="move_speed" type="number" '
            f'min="{wc.showcase_speed_min_percent}" max="{wc.showcase_speed_max_percent}" '
            f'value="{esc(settings.get("move_speed"))}">'
            '<span class="hint">In percent.</span></div></div>'
            '<div class="checks">'
            + _check("fullscreen", "Open in full screen", settings.get("fullscreen"), ident)
            + _check("tour", "Tour", settings.get("tour"), ident)
            + _check("haunted", "Haunted mode", settings.get("haunted"), ident)
            + _check("smash", "Pumpkin smash", settings.get("smash"), ident)
            + _check("clear_view", "Clear the start view", False, ident) + '</div>'
            f'<p class="muted">{view}</p>'
            f'<div class="field"><label for="{ident}-layout">Game layout</label>'
            f'<textarea id="{ident}-layout" name="layout" rows="6" spellcheck="false">'
            f'{esc(layout_text)}</textarea><span class="hint">JSON, as docs/pumpkin-smash.md '
            'describes. Left empty, the game places pumpkins near the camera path.</span></div>'
            '<button type="submit" class="btn">Save</button></form>'
            + _stops_panel(entry, hidden) +
            f'<form method="post" action="/owner/showcase/{esc(entry.job_id)}/remove">{hidden}'
            '<button type="submit" class="btn">Remove from the showcase</button></form>'
            '</section>')


def _stops_panel(entry: ShowcaseEntry, hidden: str) -> str:
    """An entry's tour stops in the order the tour walks them, each with Up, Down and Remove."""
    job = esc(entry.job_id)
    head = ('<h3>Tour stops</h3><p class="muted">The tour walks these in order and holds 3 s at '
            f'each. Add one on <a href="/jobs/{job}">the job\'s page</a>: walk to a spot, name it '
            'and press Add tour stop.</p>')
    if not entry.tour_stops:
        return (f'<div class="stops-panel">{head}<p class="muted">No tour stops yet, so the tour '
                'picks its own views from the filmed path.</p></div>')
    last = len(entry.tour_stops) - 1
    rows = []
    for n, stop in enumerate(entry.tour_stops):
        buttons = "".join(
            f'<button type="submit" name="action" value="{action}" class="btn btn-small btn-quiet"'
            f'{" disabled" if off else ""}>{label}</button>'
            for action, label, off in (("up", "Up", n == 0), ("down", "Down", n == last),
                                       ("remove", "Remove", False)))
        rows.append(f'<li><span>{n + 1}. {esc(stop["name"])}</span>'
                    f'<form method="post" action="/owner/showcase/{job}/stops">{hidden}'
                    f'<input type="hidden" name="stop" value="{n}">{buttons}</form></li>')
    return f'<div class="stops-panel">{head}<ul class="room-list">{"".join(rows)}</ul></div>'


# Listings: the owner's pages
def price_line(details: Details) -> str:
    """Like ₹35,000 /month for rent, or ₹1.25 Cr for a sale."""
    if details.kind == "rent":
        return f"{rupees(details.price)} /month"
    return rupees_short(details.price)


def facts_line(details: Details) -> str:
    """Like 2 BHK · 1,150 sq ft · Semi-furnished."""
    return " · ".join((layout_label(details), f"{details.area_sqft:,} sq ft",
                       FURNISHING.get(details.furnishing, "")))


def listings_page(listings: Sequence[tuple[Listing, str, int]], *, csrf: str,
                  made: str | None = None) -> str:
    """The Account's listings, each with its link, its state, its counts and its new enquiries."""
    actions = '<a class="btn btn-primary" href="/listings/new">New listing</a>' if listings else ""
    head = _head("Your listings", "Each listing is one link with a home's 3D tour, its details and "
                 "a way to reach you. Send it to anyone.", actions)
    if not listings:
        body = _empty("<strong>No listings yet.</strong> Film the home, start its scene, then make "
                      "a listing of it. You can fill in the details while the scene is being made.",
                      '<a class="btn btn-primary" href="/start">New scene</a>'
                      '<a class="btn" href="/listings/new">Use a scene you have</a>')
    else:
        cards = "".join(_listing_card(listing, link, new, made) for listing, link, new in listings)
        body = f'<ul class="listing-cards">{cards}</ul>'
    return layout("Your listings", f'<div class="wrap">{head}{body}</div>', csrf=csrf,
                  signed_in=True, current="/listings", heading=False,
                  scripts=["/static/public.js"])


def count(number: int, word: str, plural: str | None = None) -> str:
    """Like 1 view or 37 views."""
    return f"{number:,} {word if number == 1 else plural or word + 's'}"


def _state_pill(state: str) -> str:
    return _pill("done" if state == "live" else "starting", "Live" if state == "live" else "Paused")


def _listing_card(listing: Listing, link: str, new: int, made: str | None) -> str:
    d = listing.details
    ident = esc(listing.listing_id)
    fresh = " is-new" if made == listing.listing_id else ""
    unread = f' <span class="badge">{new} new</span>' if new else ""
    return (f'<li class="listing-card{fresh}"><div class="listing-card-top">'
            f'{_state_pill(listing.state)}<span class="muted small">{esc(KINDS[d.kind])}</span></div>'
            f'<h2 class="card-title">{esc(d.title)}</h2>'
            f'<p class="listing-price">{esc(price_line(d))}</p>'
            f'<p class="muted">{esc(facts_line(d))}</p>'
            f'<p class="muted small">{esc(d.locality)}, {esc(d.city)}</p>'
            f'<p class="listing-stats"><span>{count(listing.views, "view")}</span>'
            f'<span>{count(listing.enquiries, "enquiry", "enquiries")}{unread}'
            f'</span><span>{count(len(listing.rooms), "room")}</span></p>'
            f'<div class="copy-row"><input id="link-{ident}" readonly value="{esc(link)}" '
            'aria-label="Listing link">'
            f'<button type="button" class="btn btn-small" data-copy="link-{ident}">Copy</button>'
            '</div><div class="card-actions">'
            f'<a class="btn btn-small" href="/listings/{ident}">Manage</a>'
            f'<a class="btn btn-small" href="{esc(link)}">Open</a></div></li>')


def _option_list(options: Mapping[str, str], chosen: str | None) -> str:
    return "".join(f'<option value="{esc(key)}"{" selected" if key == chosen else ""}>'
                   f'{esc(label)}</option>' for key, label in options.items())


def _field(name: str, label: str, value: object, *, kind: str = "text", hint: str | None = None,
           required: bool = False, extra: str = "", wide: bool = False) -> str:
    shown = "" if value is None else value
    needed = " required" if required else ""
    note = f'<span class="hint">{esc(hint)}</span>' if hint else ""
    span = " field-wide" if wide else ""
    return (f'<div class="field{span}"><label for="f-{name}">{esc(label)}</label>'
            f'<input id="f-{name}" name="{name}" type="{kind}" value="{esc(shown)}"{needed}{extra}>'
            f'{note}</div>')


def _select(name: str, label: str, options: Mapping[str, str], chosen: str | None) -> str:
    return (f'<div class="field"><label for="f-{name}">{esc(label)}</label>'
            f'<select id="f-{name}" name="{name}">{_option_list(options, chosen)}</select></div>')


def _fields_of(details: Details | None, values: Mapping[str, str] | None) -> dict[str, str]:
    """The form's values: what was typed when a save failed, else the listing's own."""
    if values is not None:
        return dict(values)
    if details is None:
        return {"kind": "rent", "property_type": "apartment", "furnishing": "semi",
                "tenants": "any", "bedrooms": "2", "bathrooms": "2", "whatsapp": "on"}
    fields = {name: "" if getattr(details, name) is None else str(getattr(details, name))
              for name in Details.__dataclass_fields__ if name not in ("amenities",)}
    for name in ("show_phone", "whatsapp"):
        fields.pop(name)
        if getattr(details, name):
            fields[name] = "on"
    fields.update({f"amenity-{key}": "on" for key in details.amenities})
    return fields


def listing_form(*, action: str, csrf: str, wc: WebsiteConfig, details: Details | None,
                 values: Mapping[str, str] | None = None,
                 jobs: Sequence[JobView] | None = None, job_id: str | None = None,
                 submit: str = "Save") -> str:
    """The listing's details form, for a new listing (with the scene to use) or an edit."""
    v = _fields_of(details, values)
    hidden = f'<input type="hidden" name="csrf" value="{esc(csrf)}">'
    tour = ""
    if jobs is not None:
        options = "".join(f'<option value="{esc(job.job_id)}"'
                          f'{" selected" if job.job_id == (v.get("job_id") or job_id) else ""}>'
                          f'{esc(job_date(job.job_id, job.started_at) or job.job_id)} · '
                          f'{esc(status_text(job))}</option>' for job in jobs)
        tour = ('<fieldset class="form-section"><legend>The 3D tour</legend>'
                '<div class="field field-wide"><label for="f-job_id">Scene</label>'
                f'<select id="f-job_id" name="job_id" required>{options}</select>'
                '<span class="hint">A scene that\'s still being made is fine: the link shows the '
                'tour once it\'s ready.</span></div></fieldset>')
    kinds = "".join(f'<label class="seg-option"><input type="radio" name="kind" value="{key}"'
                    f'{" checked" if v.get("kind") == key else ""}> {esc(label)}</label>'
                    for key, label in KINDS.items())
    most = wc.listing_max_count
    numbers = f' min="0" max="{most}" inputmode="numeric"'
    amenities = "".join(f'<label class="chip"><input type="checkbox" name="amenity-{key}"'
                        f'{" checked" if f"amenity-{key}" in v else ""}> {esc(label)}</label>'
                        for key, label in AMENITIES.items())
    toggles = "".join(f'<label class="check"><input type="checkbox" name="{name}"'
                      f'{" checked" if name in v else ""}> {esc(label)}</label>'
                      for name, label in (("show_phone", "Show my number with a call button"),
                                          ("whatsapp", "Take WhatsApp messages on my number")))
    return (f'<form method="post" action="{esc(action)}" class="listing-form panel">{hidden}{tour}'
            '<fieldset class="form-section"><legend>The home</legend>'
            f'<div class="seg" role="radiogroup" aria-label="Rent or sale">{kinds}</div>'
            '<div class="form-grid">'
            + _select("property_type", "Kind of home", PROPERTY_TYPES, v.get("property_type"))
            + _select("furnishing", "Furnishing", FURNISHING, v.get("furnishing"))
            + _field("title", "Title", v.get("title"), hint="Leave it empty for one like "
                     "\"2 BHK apartment for rent in Indiranagar\".",
                     extra=f' maxlength="{wc.max_title_chars}"', wide=True)
            + '</div></fieldset>'
            '<fieldset class="form-section"><legend>Price</legend><div class="form-grid">'
            + _field("price", "Rent a month, or the sale price, in rupees", v.get("price"),
                     required=True, extra=' inputmode="numeric" placeholder="35000"')
            + _field("deposit", "Security deposit (rent only)", v.get("deposit"),
                     extra=' inputmode="numeric" placeholder="100000"')
            + _field("maintenance", "Maintenance a month", v.get("maintenance"),
                     extra=' inputmode="numeric" placeholder="2500"')
            + '</div></fieldset>'
            '<fieldset class="form-section"><legend>Size and layout</legend><div class="form-grid">'
            + _field("bedrooms", "Bedrooms (0 for 1 RK)", v.get("bedrooms"), kind="number",
                     required=True, extra=numbers)
            + _field("bathrooms", "Bathrooms", v.get("bathrooms"), kind="number", required=True,
                     extra=numbers)
            + _field("balconies", "Balconies", v.get("balconies"), kind="number", extra=numbers)
            + _field("area_sqft", "Area, square feet", v.get("area_sqft"), required=True,
                     extra=' inputmode="numeric" placeholder="1150"')
            + _field("floor", "Floor (0 for the ground floor)", v.get("floor"), kind="number",
                     extra=f' min="0" max="{wc.listing_max_floor}"')
            + _field("total_floors", "Floors in the building", v.get("total_floors"),
                     kind="number", extra=f' min="1" max="{wc.listing_max_floor}"')
            + '</div></fieldset>'
            '<fieldset class="form-section"><legend>Where and when</legend><div class="form-grid">'
            + _field("locality", "Locality", v.get("locality"), required=True,
                     extra=f' maxlength="{wc.listing_max_text_chars}" placeholder="Indiranagar"')
            + _field("city", "City", v.get("city"), required=True,
                     extra=f' maxlength="{wc.listing_max_text_chars}" placeholder="Bengaluru"')
            + _field("address", "Address", v.get("address"), wide=True,
                     hint="Shown on the listing. Leave it empty to show only the locality.",
                     extra=f' maxlength="{wc.listing_max_text_chars}"')
            + _field("available_from", "Free from", v.get("available_from"), kind="date",
                     hint="Leave it empty if it's free now.")
            + _select("tenants", "Preferred tenants (rent only)", TENANTS, v.get("tenants"))
            + '</div></fieldset>'
            '<fieldset class="form-section"><legend>Amenities</legend>'
            f'<div class="chips">{amenities}</div></fieldset>'
            '<fieldset class="form-section"><legend>About the home</legend>'
            '<div class="field field-wide"><label for="f-description">Description</label>'
            f'<textarea id="f-description" name="description" rows="5" '
            f'maxlength="{wc.listing_max_description_chars}" placeholder="Sunny corner flat, '
            'two minutes from the metro.">' + esc(v.get("description", "")) + '</textarea></div>'
            '</fieldset>'
            '<fieldset class="form-section"><legend>How people reach you</legend>'
            '<div class="form-grid">'
            + _field("contact_name", "Your name", v.get("contact_name"), required=True,
                     extra=f' maxlength="{wc.listing_max_text_chars}" autocomplete="name"')
            + _field("contact_phone", "Phone", v.get("contact_phone"), kind="tel",
                     hint="With the country code. A 10-digit number counts as Indian (+91).",
                     extra=' autocomplete="tel" placeholder="+91 98765 43210"')
            + _field("contact_email", "Email", v.get("contact_email"), kind="email",
                     extra=' autocomplete="email"')
            + f'</div><div class="checks">{toggles}</div>'
            '<p class="muted small">Every listing has a message form. Messages come to your '
            'enquiries, whatever you choose here.</p></fieldset>'
            f'<button type="submit" class="btn btn-primary btn-wide">{esc(submit)}</button></form>')


def listing_new_page(jobs: Sequence[JobView], *, csrf: str, wc: WebsiteConfig,
                     job_id: str | None, values: Mapping[str, str] | None = None,
                     error: str | None = None) -> str:
    head = _head("New listing", "Pick the home's scene and fill in what a visitor needs to know.")
    if not jobs:
        body = _empty("<strong>A listing needs a scene of the home first.</strong> Film it and "
                      "start its scene, then come back.",
                      '<a class="btn btn-primary" href="/start">New scene</a>')
    else:
        body = message(error) + listing_form(action="/listings", csrf=csrf, wc=wc, details=None,
                                              values=values, jobs=jobs, job_id=job_id,
                                              submit="Make the listing")
    return layout("New listing", f'<div class="wrap narrow">{head}{body}</div>', csrf=csrf,
                  signed_in=True, current="/listings", heading=False,
                  page="listing-edit")


def listing_manage_page(listing: Listing, *, csrf: str, wc: WebsiteConfig, link: str,
                        view: JobView, viewer: Viewer | None, new_enquiries: int,
                        values: Mapping[str, str] | None = None, error: str | None = None,
                        notice: str | None = None) -> str:
    """The owner's page for one listing: its link, its counts, its tour with the room tools, its
    rooms, its details form, and pausing or removing it."""
    d = listing.details
    ident = esc(listing.listing_id)
    hidden = f'<input type="hidden" name="csrf" value="{esc(csrf)}">'
    share_text = quote(f"{d.title}: {price_line(d)}. Walk through it in 3D: {link}")
    bar = ('<div class="result-bar"><div class="result-heading">'
           f'<h1>{esc(d.title)}</h1>{_state_pill(listing.state)}</div>'
           '<div class="result-actions">'
           f'<a class="btn" href="{esc(link)}">Open the listing</a>'
           f'<a class="btn" href="https://wa.me/?text={esc(share_text)}" rel="noopener" '
           'target="_blank">Send on WhatsApp</a></div></div>')
    copy = ('<div class="panel link-panel"><label for="listing-link">The listing\'s link</label>'
            f'<div class="copy-row"><input id="listing-link" readonly value="{esc(link)}">'
            '<button type="button" class="btn" data-copy="listing-link">Copy link</button>'
            '<button type="button" class="btn" data-share="listing-link" '
            f'data-share-title="{esc(d.title)}" hidden>Share</button></div>'
            '<p class="copy-status muted small" role="status"></p>'
            f'<p class="listing-stats"><span>{count(listing.views, "view")}</span>'
            f'<span>{count(listing.enquiries, "enquiry", "enquiries")}</span>'
            f'<span><a href="/enquiries">{new_enquiries} new</a></span></p></div>')
    notes = []
    if notice:
        notes.append(f'<p class="success notice">{esc(notice)}</p>')
    if listing.state == "paused":
        notes.append('<p class="warning notice">This listing is paused. Its link says it\'s no '
                     'longer available until you publish it again.</p>')
    if view.status not in DONE or view.result_file is None:
        notes.append(f'<p class="notice">The scene is {esc(status_text(view).lower())}. The listing '
                     'shows the details now and the 3D tour once it\'s ready.</p>')
    rooms = "".join(f'<li><span>{esc(room.name)}</span>'
                    f'<form method="post" action="/listings/{ident}/rooms/remove">{hidden}'
                    f'<input type="hidden" name="room" value="{n}">'
                    '<button type="submit" class="btn btn-small btn-quiet">Remove</button></form></li>'
                    for n, room in enumerate(listing.rooms))
    room_list = (f'<ul class="room-list">{rooms}</ul>' if rooms
                 else '<p class="muted">No rooms yet. Walk to a room in the tour above, name it '
                      'and press Save this room.</p>')
    start = ""
    if listing.start_view is not None:
        start = (f'<form method="post" action="/listings/{ident}/start-view/clear">{hidden}'
                 '<button type="submit" class="btn btn-small">Clear the start view</button></form>')
    tour = (_viewer_slot(viewer, "The 3D tour") +
            '<section class="panel rooms-panel"><h2>Rooms</h2><p class="muted">Visitors can '
            'jump straight to each room you name. "Use this view" makes where the camera is the '
            f'tour\'s first view.</p>{room_list}{start}</section>') if viewer else ""
    states = []
    if listing.state == "live":
        states.append(("paused", "Pause the listing", "btn"))
    else:
        states.append(("live", "Publish the listing", "btn"))
    states.append(("removed", "Remove the listing", "btn btn-danger"))
    state_forms = "".join(f'<form method="post" action="/listings/{ident}/state">{hidden}'
                          f'<input type="hidden" name="state" value="{state}">'
                          f'<button type="submit" class="{kind}">{label}</button></form>'
                          for state, label, kind in states)
    body = ("".join((bar, *notes, copy, tour)) + '<h2 class="section-title">Details</h2>'
            + message(error) + listing_form(action=f"/listings/{ident}", csrf=csrf, wc=wc,
                                            details=d, values=values)
            + f'<section class="panel danger-zone"><h2>Pause or remove</h2><p class="muted">A '
            'paused listing can be published again. A removed one is gone for good, and its link '
            f'stops working.</p><div class="row">{state_forms}</div></section>')
    return layout(d.title, f'<div class="wrap">{body}</div>', csrf=csrf, signed_in=True,
                  viewer_base=viewer.base if viewer else None, page="listing-edit",
                  heading=False, current="/listings", scripts=["/static/public.js"])


def _when_epoch(seconds: int) -> str:
    value = datetime.fromtimestamp(seconds, tz=timezone.utc)
    return f"{value.day} {value:%b %Y, %H:%M} UTC"


def _digits(phone: str) -> str:
    return phone.lstrip("+")


def enquiries_page(enquiries: Sequence[Enquiry], titles: Mapping[str, str], *, csrf: str,
                   keep_days: int) -> str:
    """Every message visitors sent to the Account's listings, newest first."""
    head = _head("Enquiries", f"Messages from your listings, newest first. Each is deleted "
                 f"{keep_days} days after it came in.")
    if not enquiries:
        body = _empty("<strong>No enquiries yet.</strong> Send your listing's link to people "
                      "looking for a home, and their messages land here.",
                      '<a class="btn btn-primary" href="/listings">Your listings</a>')
        return layout("Enquiries", f'<div class="wrap narrow">{head}{body}</div>', csrf=csrf,
                      signed_in=True, current="/enquiries", heading=False)
    hidden = f'<input type="hidden" name="csrf" value="{esc(csrf)}">'
    cards = []
    for enquiry in enquiries:
        title = titles.get(enquiry.listing_id, "A removed listing")
        reach = []
        if enquiry.phone:
            reach.append(f'<a class="btn btn-small" href="tel:{esc(enquiry.phone)}">Call '
                         f'{esc(shown_phone(enquiry.phone))}</a>')
            reach.append(f'<a class="btn btn-small" href="https://wa.me/{esc(_digits(enquiry.phone))}" '
                         'rel="noopener" target="_blank">WhatsApp</a>')
        if enquiry.email:
            reach.append(f'<a class="btn btn-small" href="mailto:{esc(enquiry.email)}">'
                         f'{esc(enquiry.email)}</a>')
        visit = ""
        if enquiry.visit:
            visit = (f'<p class="visit">Would like to visit'
                     f'{": " + esc(enquiry.visit_time) if enquiry.visit_time else ""}</p>')
        done = enquiry.state == "done"
        toggle = (f'<form method="post" action="/enquiries/{esc(enquiry.enquiry_id)}">{hidden}'
                  f'<input type="hidden" name="state" value="{"new" if done else "done"}">'
                  f'<button type="submit" class="btn btn-small btn-quiet">'
                  f'{"Mark as new" if done else "Mark as handled"}</button></form>')
        pill = _pill("starting" if done else "done", "Handled" if done else "New")
        cards.append(f'<li class="enquiry{" is-done" if done else ""}"><div class="enquiry-top">'
                     f'{pill}<span class="muted small">{esc(_when_epoch(enquiry.created_at))}</span>'
                     f'</div><h2>{esc(enquiry.name)}</h2><p class="muted small">About '
                     f'<a href="/listings/{esc(enquiry.listing_id)}">{esc(title)}</a></p>'
                     f'<p class="enquiry-message">{esc(enquiry.message) or "No message."}</p>'
                     f'{visit}<div class="row">{"".join(reach)}{toggle}</div></li>')
    body = f'<ul class="enquiries">{"".join(cards)}</ul>'
    return layout("Enquiries", f'<div class="wrap narrow">{head}{body}</div>', csrf=csrf,
                  signed_in=True, current="/enquiries", heading=False)


# Listings: the public page

def _og(listing: Listing, link: str) -> list[str]:
    d = listing.details
    words = f"{price_line(d)} · {facts_line(d)} · {d.locality}, {d.city}. Walk through it in 3D."
    return [f'<meta name="description" content="{esc(words)}">',
            '<meta name="robots" content="noindex, nofollow">',
            '<meta property="og:type" content="website">',
            f'<meta property="og:title" content="{esc(d.title)}">',
            f'<meta property="og:description" content="{esc(words)}">',
            f'<meta property="og:url" content="{esc(link)}">',
            f'<meta property="og:site_name" content="{BRAND}">']


def listing_public_page(listing: Listing, *, link: str, viewer: Viewer | None, tour_state: str,
                        wc: WebsiteConfig, today: date, sent: bool = False,
                        error: str | None = None, values: Mapping[str, str] | None = None) -> str:
    """A listing as a visitor sees it: the 3D tour, the price and the details, and the ways to
    reach whoever listed it. `tour_state` is "ready", "making" or "none"."""
    d = listing.details
    if viewer is not None:
        tour = _viewer_slot(viewer, "3D tour")
    else:
        line = ("The 3D tour is still being made. Check this link again in about an hour."
                if tour_state == "making" else "This listing has no 3D tour yet.")
        tour = ('<section id="viewer-slot" aria-labelledby="viewer-label" class="tour-wait">'
                '<h2 id="viewer-label">3D tour</h2><span class="card-cube" aria-hidden="true"></span>'
                f'<p>{esc(line)}</p></section>')
    kind = f"{KINDS[d.kind]} · {PROPERTY_TYPES.get(d.property_type, '')}"
    where = f"{d.address}, {d.locality}, {d.city}" if d.address else f"{d.locality}, {d.city}"
    money = []
    if d.deposit:
        money.append(f"Deposit {rupees(d.deposit)}")
    if d.maintenance:
        money.append(f"Maintenance {rupees(d.maintenance)} /month")
    if d.kind == "sale" and d.price >= 100_000:
        money.append(f"{rupees(d.price)} in full")
    money_line = f'<p class="muted">{esc(" · ".join(money))}</p>' if money else ""
    keys = [(layout_label(d), "Layout"), (str(d.bathrooms), "Bathrooms"),
            (f"{d.area_sqft:,}", "Square feet"), (FURNISHING.get(d.furnishing, ""), "Furnishing")]
    key_facts = "".join(f'<div class="key-fact"><b>{esc(value)}</b><span>{esc(label)}</span></div>'
                        for value, label in keys)
    rows = [("Free from", free_from(d, today)), ("Kind of home", PROPERTY_TYPES.get(d.property_type, ""))]
    if d.floor is not None:
        floor = "Ground" if d.floor == 0 else str(d.floor)
        rows.append(("Floor", f"{floor} of {d.total_floors}" if d.total_floors else floor))
    if d.balconies is not None:
        rows.append(("Balconies", str(d.balconies)))
    if d.tenants:
        rows.append(("Preferred tenants", TENANTS.get(d.tenants, "")))
    facts = "".join(f"<div><dt>{esc(name)}</dt><dd>{esc(value)}</dd></div>" for name, value in rows)
    amenities = ""
    if d.amenities:
        chips = "".join(f"<li>{esc(AMENITIES[key])}</li>" for key in d.amenities)
        amenities = f'<h2 class="section-title">Amenities</h2><ul class="amenities">{chips}</ul>'
    about = ""
    if d.description:
        paragraphs = "".join(f"<p>{esc(part)}</p>" for part in d.description.split("\n") if part.strip())
        about = f'<h2 class="section-title">About the home</h2><div class="about">{paragraphs}</div>'
    maps = quote(f"{d.locality}, {d.city}")
    map_link = (f'<a class="btn btn-small" href="https://www.google.com/maps/search/?api=1&amp;'
                f'query={esc(maps)}" rel="noopener" target="_blank">Open the area in Google Maps</a>')
    main = ('<div class="listing-main">'
            f'<p class="eyebrow"><span class="dot" aria-hidden="true"></span>{esc(kind)}</p>'
            f'<h1 class="listing-title">{esc(d.title)}</h1>'
            f'<p class="listing-where">{esc(where)}</p>'
            f'<p class="listing-price big">{esc(price_line(d))}</p>{money_line}'
            f'<div class="key-facts">{key_facts}</div>'
            f'<dl class="facts listing-facts">{facts}</dl>{amenities}{about}'
            f'<div class="row">{map_link}</div></div>')
    page = (f'<div class="wrap listing-page">{tour}<div class="listing-grid">{main}'
            f'{_contact_card(listing, link, sent, error, values, wc)}</div></div>'
            + _phone_bar(listing, link))
    top = ('<header class="top"><div class="wrap top-row">' + _brand("/") +
           '<div class="acct"><button type="button" class="btn btn-quiet" data-share="here" '
           f'data-share-title="{esc(d.title)}" hidden>Share</button>'
           '<a class="btn" href="#contact">Contact</a></div></div></header>\n')
    return layout(d.title, page, csrf=None, signed_in=False,
                  viewer_base=viewer.base if viewer else None, page="listing", heading=False,
                  head=_og(listing, link), scripts=["/static/public.js"], top=top)


def _contact_card(listing: Listing, link: str, sent: bool, error: str | None,
                  values: Mapping[str, str] | None, wc: WebsiteConfig) -> str:
    d = listing.details
    v = dict(values or {})
    buttons = []
    if d.whatsapp and d.contact_phone:
        buttons.append(f'<a class="btn btn-wide" '
                       f'href="{esc(_whatsapp_link(listing, link))}" rel="noopener" '
                       'target="_blank">WhatsApp</a>')
    if d.show_phone and d.contact_phone:
        buttons.append(f'<a class="btn btn-wide" href="tel:{esc(d.contact_phone)}">Call '
                       f'{esc(shown_phone(d.contact_phone))}</a>')
    if d.contact_email:
        buttons.append(f'<a class="btn btn-wide" href="mailto:{esc(d.contact_email)}">'
                       'Email</a>')
    if buttons:      # the first way to reach them is the card's one primary button
        buttons[0] = buttons[0].replace('class="btn btn-wide"', 'class="btn btn-primary btn-wide"', 1)
    done = ('<p class="success notice" role="status">Sent. They have your message and will get '
            'back to you.</p>' if sent else "")
    wanted = v.get("message") or "Hi, I'm interested in this home. Is it still available?"
    form = (f'<form method="post" action="/l/{esc(listing.listing_id)}/enquire" class="stack">'
            '<div class="trap" aria-hidden="true"><label for="e-website">Leave this empty</label>'
            '<input id="e-website" name="website" tabindex="-1" autocomplete="off"></div>'
            '<label for="e-name">Your name</label>'
            f'<input id="e-name" name="name" required autocomplete="name" '
            f'maxlength="{wc.listing_max_text_chars}" value="{esc(v.get("name", ""))}">'
            '<label for="e-phone">Phone</label>'
            f'<input id="e-phone" name="phone" type="tel" autocomplete="tel" '
            f'value="{esc(v.get("phone", ""))}" placeholder="+91 98765 43210">'
            '<label for="e-email">Email (or a phone number)</label>'
            f'<input id="e-email" name="email" type="email" autocomplete="email" '
            f'value="{esc(v.get("email", ""))}">'
            '<label for="e-message">Message</label>'
            f'<textarea id="e-message" name="message" rows="4" '
            f'maxlength="{wc.enquiry_max_message_chars}">{esc(wanted)}</textarea>'
            f'<label class="check"><input type="checkbox" name="visit"'
            f'{" checked" if "visit" in v else ""}> I\'d like to visit</label>'
            '<label for="e-visit">When suits you (optional)</label>'
            f'<input id="e-visit" name="visit_time" maxlength="{wc.listing_max_text_chars}" '
            f'value="{esc(v.get("visit_time", ""))}" placeholder="Saturday morning">'
            f'<button type="submit" class="btn{"" if buttons else " btn-primary"} btn-wide">'
            'Send message</button></form>')
    privacy = (f'<p class="muted small">Your name and number go only to whoever listed this home, '
               f'and are deleted after {wc.enquiry_keep_days} days.</p>')
    return (f'<aside class="contact-card panel" id="contact"><p class="muted small">Listed by</p>'
            f'<h2>{esc(d.contact_name)}</h2><div class="stack">{"".join(buttons)}</div>'
            f'{done}{message(error) if error else ""}<h3>Send a message</h3>{form}{privacy}</aside>')


def _whatsapp_link(listing: Listing, link: str) -> str:
    d = listing.details
    hello = quote(f"Hi, I saw your listing \"{d.title}\" on {BRAND}: {link}")
    return f"https://wa.me/{_digits(d.contact_phone or '')}?text={hello}"


def _phone_bar(listing: Listing, link: str) -> str:
    """The bar along the bottom of a phone's screen: the quickest ways to get in touch."""
    d = listing.details
    parts = []
    if d.whatsapp and d.contact_phone:
        parts.append(f'<a class="btn" href="{esc(_whatsapp_link(listing, link))}" '
                     'rel="noopener" target="_blank">WhatsApp</a>')
    if d.show_phone and d.contact_phone:
        parts.append(f'<a class="btn" href="tel:{esc(d.contact_phone)}">Call</a>')
    parts.append('<a class="btn" href="#contact">Message</a>')
    parts[0] = parts[0].replace('class="btn"', 'class="btn btn-primary"', 1)
    return f'<nav class="phone-bar" aria-label="Contact">{"".join(parts)}</nav>'


def listing_gone_page() -> str:
    """A paused listing's link: it answers, but shows nothing of the home."""
    body = ('<div class="wrap narrow"><div class="empty"><span class="empty-mark" '
            'aria-hidden="true"></span><h1 class="page-title">This home is no longer available.'
            '</h1><p>Whoever listed it has paused the listing. They may have let it already.</p>'
            '<a class="btn btn-primary" href="/">Make your own listing</a></div></div>')
    return layout("No longer available", body, csrf=None, signed_in=False, page="message",
                  heading=False, public=True, head=['<meta name="robots" content="noindex">'])


# Errors and messages

def not_found_page() -> str:
    return layout("Not found", '<div class="wrap narrow"><h1 class="page-title">Not found</h1>'
                  "<p>There's nothing here. Check the link.</p></div>", csrf=None,
                  signed_in=False, page="message", heading=False)


def error_page() -> str:
    return layout("Something went wrong", '<div class="wrap narrow"><h1 class="page-title">'
                  "Something went wrong</h1><p>Something went wrong on our side. Try again in a "
                  "minute.</p></div>", csrf=None, signed_in=False, page="message", heading=False)


def message_page(title: str, text: str, *, csrf: str | None) -> str:
    return layout(title, f'<div class="wrap narrow"><h1 class="page-title">{esc(title)}</h1>'
                  f"{message(text)}</div>", csrf=csrf, signed_in=csrf is not None,
                  page="message", heading=False)
