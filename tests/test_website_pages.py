"""The pages: every value escaped, the viewport and stylesheet, the start page's presets, the
Viewer_Slot, the static files' sizes, and Splattr's layout in the look of voxelis.in: the landing
page, the split sign-in page, the header whose links scroll sideways on a phone, the cards and
tiles, the result page's bar and folded details, and the shared page."""

from __future__ import annotations

from html.parser import HTMLParser

import pytest

from app import pages
from app.showcase import FOOTAGE_LICENCES, ShowcaseEntry
from app.statuses import JobView, StepTime
from tests.website_helpers import REPO_ROOT, website_config

def entry(title: str, **changes) -> ShowcaseEntry:
    values = dict(job_id="20261201-120000-abcdef", title=title, licence="cc-by", credit=title,
                  added_at=0)
    values.update(changes)
    return ShowcaseEntry(**values)


HOSTILE = ['<script>alert(1)</script>', '"><img src=x onerror=alert(1)>', "' onmouseover='x",
           "</main>&amp;", "ünïcödé\u202e", "a\x00b"]


class Tags(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.tags: list[tuple[str, tuple[str, ...]]] = []

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, tuple(sorted(name for name, _ in attrs))))


def tags(html: str) -> list:
    parser = Tags()
    parser.feed(html)
    return parser.tags


def view(**changes) -> JobView:
    values = dict(job_id="20261201-120000-abcdef", preset="fast", started_at=None, status="done",
                  step=None, steps=5, readable_error=None, warnings=(), run_seconds=61.0,
                  step_times=(), result_file="clean.sog", has_cameras=True)
    values.update(changes)
    return JobView(**values)


@pytest.mark.parametrize("value", HOSTILE)
def test_values_are_escaped_everywhere(value: str) -> None:
    plain = "plain"
    built = [
        lambda v: pages.signin_page(v, v),
        lambda v: pages.public_showcase_page([("20261201-120000-abcdef", v, v)]),
        lambda v: pages.owner_showcase_page([(entry(v), {"fov": 100, "move_speed": 100},
                                              "clean.sog")], csrf=v,
                                            licences=FOOTAGE_LICENCES, wc=website_config()),
        lambda v: pages.stage_page(title=v, credit=v, base="/showcase/x/viewer", splat_url="/s.sog",
                                   cameras_url=None, settings_url="/s.json", note=v),
        lambda v: pages.result_page(view(readable_error=v, warnings=((v, v),), preset=v,
                                         status="failed"),
                                    csrf=v, poll_seconds=20, viewer=pages.Viewer(v, v), download=True,
                                    share=pages.ShareState(on=True, new_link=v), showcase_line=v,
                                    title=v),
        lambda v: pages.message_page(v, v, csrf=v),
        lambda v: pages.start_page([("fast", 30)], "fast", csrf=v, stop_line=None, part_retries=3),
        lambda v: pages.landing_page([("20261201-120000-abcdef", v)], featured=("20261201-120000-abcdef", v)),
    ]
    for page in built:
        hostile, safe = page(value), page(plain)
        assert tags(hostile) == tags(safe)
        assert "<script>alert" not in hostile
        assert "<img" not in hostile


def test_every_page_has_the_viewport_and_the_stylesheet_and_no_inline_script() -> None:
    for html in (pages.signin_page("t"), pages.not_found_page(), pages.error_page(),
                 pages.job_list_page([], csrf="c"), pages.public_showcase_page([]),
                 pages.landing_page([]), pages.listing_gone_page(),
                 pages.owner_showcase_page([], csrf="c", licences=FOOTAGE_LICENCES,
                                           wc=website_config())):
        assert '<meta name="viewport" content="width=device-width, initial-scale=1">' in html
        assert '<link rel="stylesheet" href="/static/style.css">' in html
        assert "<script>" not in html and "style=" not in html and " on" + "click" not in html


def test_the_start_page_offers_the_presets_with_the_default_checked() -> None:
    html = pages.start_page([("fast", 30), ("default", 60), ("quality", 120)], "fast", csrf="c",
                            stop_line=None, part_retries=3)
    assert 'accept=".mp4,.mov,video/mp4,video/quicktime"' in html
    assert ('value="fast" checked><span class="preset-name">fast</span>'
            '<span class="preset-time">about 30 min</span>') in html
    assert ('value="quality"><span class="preset-name">quality</span>'
            '<span class="preset-time">about 120 min</span>') in html
    assert html.count(" checked") == 1 and html.count('class="preset-card"') == 3
    assert 'data-part-retries="3"' in html and "<progress" in html


def test_a_job_without_a_splat_says_so_and_has_an_empty_viewer_slot() -> None:
    html = pages.result_page(view(result_file=None), csrf="c", poll_seconds=20, viewer=None,
                             download=True, share=None)
    assert "no splat to download" in html and "/download" not in html
    assert ('<section id="viewer-slot" aria-labelledby="viewer-label">'
            '<h2 id="viewer-label">3D viewer</h2></section>') in html


def test_the_copy_button_comes_with_the_share_links_field() -> None:
    new_link = "https://example.test/shared/new"
    for share in (None, pages.ShareState(on=False), pages.ShareState(on=True),
                  pages.ShareState(on=True, new_link=new_link)):
        html = pages.result_page(view(), csrf="c", poll_seconds=20, viewer=None, download=True,
                                 share=share)
        if share is None or (share.on and share.new_link is None):
            assert 'id="copy-share-link"' not in html      # no link this page could show
            continue
        # A new link fills the field. With no link yet, the field waits empty in the hidden
        # panel for the Share button's script to fill.
        assert ('<label for="share-link">Share link</label><div class="share-link-row">'
                f'<input id="share-link" readonly value="{share.new_link or ""}">'
                '<button id="copy-share-link" type="button" class="btn">Copy link</button>'
                '</div>') in html
        assert ('<section id="share" hidden>' in html) is (share.new_link is None)
        assert '<p id="share-copy-status" role="status"></p>' in html
        assert '<script src="/static/app.js" defer></script>' in html
        assert "<script>" not in html and "onclick=" not in html
def test_the_static_files_are_small_and_the_favicon_is_an_icon() -> None:
    icon = (REPO_ROOT / "app" / "static" / "favicon.ico").read_bytes()
    assert icon[:4] == b"\x00\x00\x01\x00" and len(icon) < 1024
    script = (REPO_ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    assert "X-CSRF-Token" in script and "eval(" not in script and "innerHTML" not in script


RUNNING = dict(status="running", step=2, result_file=None, run_seconds=None)


def test_the_signin_page_is_split_into_the_story_and_the_card() -> None:
    html = pages.signin_page("tok", "Wrong name or password.")
    hero, card = html.index('class="auth-hero"'), html.index('class="auth-card"')
    assert hero < card
    assert "Film a place on your phone. Send one link to its 3D scene." in html
    assert [name for name in ("<strong>Film</strong>", "<strong>Upload</strong>",
                              "<strong>Share</strong>") if name in html] == [
        "<strong>Film</strong>", "<strong>Upload</strong>", "<strong>Share</strong>"]
    assert '<input type="hidden" name="csrf" value="tok">' in html
    assert 'action="/signin"' in html and "Wrong name or password." in html
    assert "site-nav" not in html and "/signout" not in html and "app.js" not in html


def test_the_header_has_the_nav_and_marks_the_current_page() -> None:
    html = pages.job_list_page([], csrf="c")
    assert '<header class="top">' in html and 'class="brand"' in html
    assert '<nav id="site-nav" class="nav" aria-label="Main">' in html
    assert '<a href="/jobs" aria-current="page">Scenes</a>' in html
    for link in ('<a href="/listings">Listings</a>', '<a href="/start">New scene</a>',
                 '<a href="/enquiries">Enquiries</a>', '<a href="/showcase">Showcase</a>'):
        assert link in html, link
    assert '<input type="hidden" name="csrf" value="c">' in html and 'action="/signout"' in html
    assert html.count('aria-current="page"') == 1
    assert '<a href="/showcase" aria-current="page">' in pages.public_showcase_page([])
    assert "site-nav" not in pages.not_found_page()        # signed out: the brand only
    assert "Sign out" not in pages.not_found_page()


def test_the_job_list_is_cards_with_a_date_a_coloured_pill_and_a_button() -> None:
    html = pages.job_list_page([view(), view(job_id="20261202-080000-fedcba", **RUNNING)], csrf="c")
    assert html.count('<li class="card">') == 2
    assert '<span class="pill status-done">Done</span>' in html
    assert '<span class="pill status-running">Running (step 2 of 5)</span>' in html
    assert "1 Dec 2026, 12:00 UTC" in html and "2 Dec 2026, 08:00 UTC" in html
    assert 'href="/jobs/20261201-120000-abcdef">Open scene</a>' in html
    assert 'href="/jobs/20261202-080000-fedcba">View job</a>' in html
    assert "Your scenes" in html and 'href="/start"' in html


def test_the_public_showcase_is_cards_that_open_each_room() -> None:
    html = pages.public_showcase_page([("20261201-120000-abcdef", "Old library",
                                        "Footage: CC BY, A. Person"),
                                       ("20261203-093000-aaaaaa", "Kitchen", None)])
    assert html.count('<li class="tile">') == 2 and 'class="tiles showcase"' in html
    assert '<h2 class="tile-title">Old library</h2>' in html
    assert '<p class="credit">Footage: CC BY, A. Person</p>' in html
    assert '<a class="tile-link" href="/showcase/20261201-120000-abcdef">' in html
    assert '<a class="tile-link" href="/showcase/20261203-093000-aaaaaa">' in html
    assert "/jobs/" not in html and "csrf" not in html and "app.js" not in html
    assert "started as a phone video" in html and 'class="wisp-art"' in html


def test_an_empty_public_showcase_says_so_and_links_to_the_homepage() -> None:
    html = pages.public_showcase_page([])
    assert "<strong>No rooms are shown yet.</strong>" in html
    assert '<a class="btn btn-primary" href="/">Splattr\'s homepage</a>' in html
    assert '<li class="tile">' not in html and "Lantern Room" not in html


def test_the_stage_page_is_only_the_viewer_with_its_addresses() -> None:
    job = "20261201-120000-abcdef"
    html = pages.stage_page(title="Old library", credit="Footage: Ada, CC BY",
                            base=f"/showcase/{job}/viewer", splat_url=f"/showcase/{job}/clean.sog",
                            cameras_url=f"/showcase/{job}/cameras.json",
                            settings_url=f"/showcase/{job}/settings.json")
    assert f'data-splat-url="/showcase/{job}/clean.sog"' in html
    assert 'data-home="/"' in html                         # the logo goes to Splattr's homepage
    assert f'data-cameras-url="/showcase/{job}/cameras.json"' in html
    assert f'data-settings-url="/showcase/{job}/settings.json"' in html
    assert 'data-title="Old library"' in html and 'data-credit="Footage: Ada, CC BY"' in html
    assert f'<script type="module" src="/showcase/{job}/viewer/stage-page.js"></script>' in html
    assert "viewport-fit=cover" in html and "<script>" not in html and "style=" not in html
    assert "site-header" not in html and "/static/app.js" not in html
    assert "data-note" not in html
    noted = pages.stage_page(title="Old library", credit=None, base=f"/showcase/{job}/viewer",
                             splat_url=f"/showcase/{job}/clean.sog", cameras_url=None,
                             settings_url=f"/showcase/{job}/settings.json",
                             note="Laptop logos removed by hand after training")
    assert 'data-note="Laptop logos removed by hand after training"' in noted
    assert '<p class="stage-sr">Laptop logos removed by hand after training</p>' in noted


def test_the_owner_page_has_an_add_form_and_one_form_per_entry() -> None:
    wc = website_config()
    html = pages.owner_showcase_page([], csrf="c", licences=FOOTAGE_LICENCES, wc=wc)
    assert 'action="/owner/showcase"' in html and "Nothing in the showcase yet." in html
    shown = entry("Old library", shown=True, featured=True)
    settings = {"fov": 100, "move_speed": 100, "fullscreen": True, "tour": True, "haunted": False,
                "smash": True, "start_view": None}
    html = pages.owner_showcase_page([(shown, settings, "clean.sog")], csrf="c",
                                     licences=FOOTAGE_LICENCES, wc=wc)
    assert "Splat: out/clean.sog, as the pipeline made it." in html
    assert f'action="/owner/showcase/{shown.job_id}"' in html
    assert f'action="/owner/showcase/{shown.job_id}/remove"' in html
    assert html.count('name="csrf" value="c"') == 4        # sign out, add, save and remove
    for name in ("shown", "featured", "fullscreen", "tour", "smash"):
        assert f'name="{name}" checked>' in html, name
    assert 'name="haunted">' in html
    assert 'name="fov" type="number" min="60" max="120" value="100"' in html
    assert '<option value="cc-by" selected>CC BY</option>' in html
    edited = pages.owner_showcase_page([(shown, settings, "showcase.sog")], csrf="c",
                                       licences=FOOTAGE_LICENCES, wc=wc)
    assert "Splat: out/showcase.sog, edited by hand." in edited
    unfinished = pages.owner_showcase_page([(shown, settings, None)], csrf="c",
                                           licences=FOOTAGE_LICENCES, wc=wc)
    assert "Not public yet" in unfinished


def test_a_card_date_comes_from_the_start_time_or_the_job_id() -> None:
    from datetime import datetime, timezone
    started = datetime(2026, 7, 4, 9, 5, tzinfo=timezone.utc)
    assert pages.job_date("20261201-120000-abcdef", started) == "4 Jul 2026, 09:05 UTC"
    assert pages.job_date("20261201-120000-abcdef") == "1 Dec 2026, 12:00 UTC"
    assert pages.job_date("not-a-job-id") == ""


def test_the_result_page_puts_the_bar_above_the_viewer_and_folds_the_details() -> None:
    html = pages.result_page(view(step_times=(StepTime("frames", "done", 12.0),)), csrf="c",
                             poll_seconds=20, viewer=pages.Viewer("https://s/x.sog", None),
                             download=True, share=pages.ShareState(on=False))
    bar, viewer = html.index('class="result-bar"'), html.index('id="viewer-slot"')
    details = html.index('<details class="details"><summary>Details</summary>')
    assert bar < html.index('<span id="status" class="pill status-done">Done</span>') < viewer
    assert bar < html.index('id="share"') < viewer
    assert bar < html.index('href="/jobs/20261201-120000-abcdef/download"') < viewer
    assert viewer < details < html.index('<ul class="steps">') and "1 min 1 s" in html[details:]
    assert html.count("<h1") == 1 and 'class="page-result"' in html
    assert '<section id="share" hidden>' in html           # hidden until Share makes a link
    on = pages.result_page(view(), csrf="c", poll_seconds=20, viewer=None, download=True,
                           share=pages.ShareState(on=True))
    assert '<details class="share-menu">' in on            # closed until there's a new link
    fresh = pages.result_page(view(), csrf="c", poll_seconds=20, viewer=None, download=True,
                              share=pages.ShareState(on=True, new_link="https://x/shared/t"))
    assert '<details class="share-menu" open>' in fresh and 'id="copy-share-link"' in fresh
    opened = fresh.index('<details class="share-menu" open>')
    assert opened < fresh.index('id="copy-share-link"') < fresh.index('id="share-copy-status"') \
        < fresh.index("</details>", opened)


def test_a_running_result_page_polls_and_its_pill_can_change() -> None:
    html = pages.result_page(view(**RUNNING), csrf="c", poll_seconds=20, viewer=None,
                             download=True, share=None)
    assert 'data-job-id="20261201-120000-abcdef" data-poll-seconds="20"' in html
    assert '<span id="status" class="pill status-running">Running (step 2 of 5)</span>' in html
    script = (REPO_ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    assert "`pill status-${status.status}`" in script


def test_the_shared_page_is_only_the_viewer_and_a_small_label() -> None:
    html = pages.result_page(view(), csrf=None, poll_seconds=20,
                             viewer=pages.Viewer("https://s/x.sog", None, "/shared/t/viewer"),
                             download=False, share=None, shared=True)
    assert 'class="page-shared"' in html and 'data-splat-url="https://s/x.sog"' in html
    assert '<p class="made-with">' in html and "Made with Splattr</p>" in html
    for absent in ('class="top"', "result-bar", "Details", 'id="status"', "/download", "csrf",
                   "app.js", "data-job-id", "Make a listing"):
        assert absent not in html, absent
    assert "<title>3D scene · Splattr</title>" in html and html.count("<h1") == 1
    assert ('<div class="shared-label"><h1>3D scene</h1><p class="made-with">'
            in html[:html.index('id="viewer-slot"')])


def test_the_look_up_warning_sits_under_the_owners_bar_and_not_on_a_shared_page() -> None:
    warning = "The video never looked up. Film a second loop tilted up."
    owner = pages.result_page(view(capture_warning=warning), csrf="c", poll_seconds=20,
                              viewer=pages.Viewer("https://s/x.sog", None), download=True,
                              share=pages.ShareState(on=False))
    line = owner.index(f'<p class="warning notice">{warning}</p>')
    assert owner.index('class="result-bar"') < line < owner.index('id="viewer-slot"')
    shared = pages.result_page(view(capture_warning=warning), csrf=None, poll_seconds=20,
                               viewer=pages.Viewer("https://s/x.sog", None, "/shared/t/viewer"),
                               download=False, share=None, shared=True)
    assert warning not in shared and "warning" not in shared


def test_the_start_page_has_a_drop_zone_and_a_progress_bar_with_a_percentage() -> None:
    html = pages.start_page([("fast", 30)], "fast", csrf="c", stop_line=None, part_retries=3)
    zone = html.index('<div class="dropzone" id="dropzone">')
    assert zone < html.index('<input id="video" name="video" type="file"') < html.index("</div>", zone)
    assert '<label for="video" class="dropzone-title">' in html and 'id="video-name"' in html
    assert '<div class="upload-progress" id="upload-progress" hidden>' in html
    assert '<span id="progress-percent">0%</span>' in html
    script = (REPO_ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    assert "progress-percent" in script and "upload-progress" in script and "dropzone" in script


def test_the_stylesheet_sets_the_look_and_the_breakpoints() -> None:
    css = (REPO_ROOT / "app" / "static" / "style.css").read_text(encoding="utf-8")
    for wanted in ("--ink: #070a12;", "--signal: #7fa6ff;", "--radius: 16px;", "system-ui",
                   "position: sticky;", "@media (max-width: 759px)", "overflow-x: auto;",
                   "height: min(72dvh, 780px);", "height: 100dvh;", ".phone-bar",
                   "@media (prefers-reduced-motion"):
        assert wanted in css, wanted
    assert "@import" not in css and "url(" not in css      # nothing from outside 'self'
