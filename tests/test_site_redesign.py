"""The site redesign spec (.kiro/specs/site-redesign): the start page's two choices and its filming
tips, checked against the pipeline's own words, that no page of the app shows the old site's
name or links to it, and the landing page, whose every number is checked against the devlog and
docs/pipeline.md."""

from __future__ import annotations

import re

from hypothesis import given, settings
from hypothesis import strategies as st

from app import pages
from app.showcase import FOOTAGE_LICENCES, ShowcaseEntry
from app.statuses import JobView
from tests.website_helpers import REPO_ROOT, website_config, website_mapping

APP_JS = (REPO_ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
STYLE = (REPO_ROOT / "app" / "static" / "style.css").read_text(encoding="utf-8")
PIPELINE_DOC = (REPO_ROOT / "docs" / "pipeline.md").read_text(encoding="utf-8")
PRESETS = [("fast", 30), ("default", 60), ("quality", 120)]
# The ids of the start page that app.js reads (Limit L2).
START_IDS = ("start-form", "dropzone", "video", "video-name", "upload-progress", "progress",
             "progress-percent", "message", "start")


def start(sample: bool = True, presets=PRESETS, default: str = "fast") -> str:
    return pages.start_page(presets, default, csrf="c", stop_line=None, part_retries=3,
                            sample=sample)


def words(html: str) -> str:
    """A page's visible text: its markup without tags, scripts or the head."""
    body = html[html.index("<body"):] if "<body" in html else html
    return re.sub(r"\s+", " ", pages.html.unescape(re.sub(r"<[^>]+>", " ", body)))


# Task 1: the start page

def test_the_two_choices_sit_side_by_side_with_the_sample_marked_for_someone_with_no_video() -> None:
    html = start()
    upload, sample = html.index('class="source source-upload"'), html.index('class="source source-sample"')
    assert html.index('<div class="sources two" role="radiogroup"') < upload < sample
    assert '<input type="radio" name="source" value="upload" checked>' in html
    assert '<span class="source-title">Upload your video</span>' in html
    assert ('<span class="source-badge">No video? Start here</span>'
            '<label class="source-pick"><input type="radio" name="source" value="sample">'
            '<span class="source-title">Use our sample video</span></label>') in html
    # Both come before the quality options and the one Start button, inside the one form.
    form = html.index('<form id="start-form"')
    assert form < upload < sample < html.index('<fieldset class="presets">') < html.index('id="start"')
    assert html.count('type="submit"') == 2            # Start, and the header's Sign out
    assert html.count("btn-primary") == 1 and "start-sample" not in html
    # Side by side from 640 px, and the sample's card keeps its accent border.
    assert "@media (min-width: 640px) { .sources.two { grid-template-columns: repeat(2, minmax(0, 1fr)); } }" in STYLE
    assert ".source-sample { border: 2px solid var(--signal);" in STYLE


def test_the_samples_words_and_download_link_say_nothing_about_sound() -> None:
    html = start()
    assert ('<p class="source-words">Our sample: a 2-minute walk round one room, filmed on a '
            'phone.</p><a class="source-link" id="download-sample" href="/start/sample">'
            'Download it</a>') in html
    for word in ("sound", "audio", "silent", "mute"):
        assert word not in words(html).lower(), word


def test_without_a_sample_only_the_upload_shows() -> None:
    html = start(sample=False)
    assert '<p class="source-title">Upload your video</p>' in html
    assert '<div class="dropzone" id="dropzone">' in html
    for absent in ('name="source"', "/start/sample", "Use our sample", "No video?"):
        assert absent not in html, absent


TIPS = [
    "Walk through the place. Don't stand in one spot and turn: the camera has to move for depth "
    "to be worked out.",
    "Keep objects in view, and film each thing from two or three sides.",
    "Avoid close-ups and frames that are all bare wall, floor or ceiling, but tilt up now and "
    "then, so the ceiling isn't missing.",
    "Move slowly and steadily at chest height, and turn gently.",
    "One or two minutes per room is enough. End where you started.",
    "Keep the lights on, use one lens for the whole video, and hold the phone sideways.",
    "Keep people out of the frame, and cover screens and logos you don't want in the scene.",
]


def test_how_to_film_has_the_seven_tips_in_order() -> None:
    html = start()
    assert "<h2>How to film</h2>" in html and "How to film a home" not in html
    listed = re.findall(r"<li>(.*?)</li>", html[html.index('<ol class="tip-list">'):])
    assert [pages.html.unescape(tip) for tip in listed] == TIPS


def test_the_tips_agree_with_the_pipelines_own_words() -> None:
    """Each tip against what the steps do and say (Req 1.5)."""
    source = {name: (REPO_ROOT / "splatpipe" / name).read_text(encoding="utf-8")
              for name in ("train/scene.py", "frames/__init__.py", "cameras/solve.py", "errors.py")}
    # 1. A camera that never moved can't be trained.
    assert "The camera didn't move" in source["train/scene.py"]
    # 2. The clean step drops what fewer than two frames see.
    assert "fewer than `min_seen_frames` (2) training frames see" in PIPELINE_DOC
    # 3. The camera solve asks for texture, and warns when a video never looks up.
    assert "film surfaces with more texture" in source["cameras/solve.py"]
    assert "The video never looked up, so the ceiling and the top of the walls will be missing" in PIPELINE_DOC
    assert "tilt up now and then" in TIPS[2]
    # 4. The frames step asks for slow, steady movement.
    assert "moves slowly and steadily through the place" in source["frames/__init__.py"]
    # 6. Good light, and one lens that every pick shares.
    assert "in good light" in source["frames/__init__.py"]
    assert "the one lens that every pick shares" in PIPELINE_DOC


def test_the_intro_and_the_faq_say_the_same_as_the_tips() -> None:
    lede = words(start())
    for phrase in ("walk through the place", "slowly and steadily", "one or two minutes per room is enough"):
        assert phrase in lede.lower(), phrase
    assert "No video? Use our sample." in lede and "No video?" not in words(start(sample=False)).split("How to film")[0]
    landing = pages.landing_page([])
    answer = landing[landing.index("What should I film?"):]
    assert pages.esc(pages.FILMING_LINE) in answer[:answer.index("</details>")]
    for phrase in ("slowly and steadily", "two or three sides", "don't stand in one spot and turn",
                   "one lens", "phone sideways", "One or two minutes per room is enough"):
        assert phrase in pages.FILMING_LINE, phrase
    for old in ("Two to four minutes", "doors open"):
        assert old not in start() and old not in answer[:answer.index("</details>")]


def test_one_start_button_serves_both_choices_in_the_script() -> None:
    assert "form.querySelector('input[name=\"source\"]:checked')" in APP_JS
    assert "if (chosenSource(form) === 'sample') {\n      await startSample(button);" in APP_JS
    assert "api('POST', '/api/jobs/sample', { preset: chosen.value })" in APP_JS
    assert "api('POST', '/api/jobs', { upload: upload.upload, preset: chosen.value })" in APP_JS
    assert "video.required = !sample;" in APP_JS and "start-sample" not in APP_JS
    for ident in START_IDS:
        assert f"'{ident}'" in APP_JS or f"#{ident}" in APP_JS, ident


# Feature: site-redesign, Property 1: the start page has one form, one Start button, every id the
# script uses, and the sample choice exactly when the sample is offered

preset_names = st.lists(st.text(alphabet="abcdefghijklmnopqrstuvwxyz", min_size=1, max_size=10),
                        min_size=1, max_size=5, unique=True)


@settings(max_examples=100, deadline=None)
@given(preset_names, st.data(), st.booleans())
def test_property_1_the_start_page_keeps_its_form_its_button_and_its_ids(names, data, sample) -> None:
    presets = [(name, data.draw(st.integers(1, 600))) for name in names]
    default = data.draw(st.sampled_from(names))
    html = start(sample=sample, presets=presets, default=default)
    assert html.count('<form id="start-form"') == 1 and html.count("btn-primary") == 1
    assert html.count('<button id="start" type="submit"') == 1
    for ident in START_IDS:
        assert html.count(f'id="{ident}"') == 1, ident
    assert html.count('name="preset"') == len(presets) and html.count(" checked") == 1 + sample
    assert ('name="source" value="sample"' in html) is sample
    assert ('href="/start/sample"' in html) is sample
    assert html.count('type="file"') == 1


# Task 2: the old site's address

OLD_HOST = "kiroween.voxelis.in"
JOB = "20261201-120000-abcdef"


def job_view(**changes) -> JobView:
    values = dict(job_id=JOB, preset="fast", started_at=None, status="done", step=None, steps=5,
                  readable_error=None, warnings=(), run_seconds=61.0, step_times=(),
                  result_file="clean.sog", has_cameras=True)
    values.update(changes)
    return JobView(**values)


def links(html: str) -> list[str]:
    return re.findall(r'(?:href|src|action)="([^"]*)"', html)


def every_page() -> dict[str, str]:
    """Each page of the app, rendered once with plain values."""
    wc = website_config()
    viewer = pages.Viewer("https://bucket.example/jobs/x/out/clean.sog", None)
    shown = ShowcaseEntry(job_id=JOB, title="Old library", licence="own", credit=None, added_at=0,
                          shown=True, featured=True)
    return {
        "landing": pages.landing_page([(JOB, "Old library")], featured=(JOB, "Old library")),
        "landing, nothing shown": pages.landing_page([]),
        "sign-in": pages.signin_page("t"),
        "showcase": pages.public_showcase_page([(JOB, "Old library", None)]),
        "showcase, empty": pages.public_showcase_page([]),
        "stage": pages.stage_page(title="Old library", credit=None, base=f"/showcase/{JOB}/viewer",
                                  splat_url=f"/showcase/{JOB}/clean.sog", cameras_url=None,
                                  settings_url=f"/showcase/{JOB}/settings.json"),
        "jobs": pages.job_list_page([job_view()], csrf="c", owner=True),
        "jobs, none": pages.job_list_page([], csrf="c"),
        "start": start(),
        "job": pages.result_page(job_view(), csrf="c", poll_seconds=20, viewer=viewer, download=True,
                                 share=pages.ShareState(on=False), listing=True),
        "shared": pages.result_page(job_view(), csrf=None, poll_seconds=20, viewer=viewer,
                                    download=False, share=None, shared=True),
        "showcase manager": pages.owner_showcase_page(
            [(shown, {"fov": 100, "move_speed": 100}, "clean.sog")], csrf="c",
            licences=FOOTAGE_LICENCES, wc=wc),
        "listings, none": pages.listings_page([], csrf="c"),
        "enquiries, none": pages.enquiries_page([], {}, csrf="c", keep_days=wc.enquiry_keep_days),
        "listing gone": pages.listing_gone_page(),
        "not found": pages.not_found_page(),
        "error": pages.error_page(),
        "message": pages.message_page("That didn't work", "Try again.", csrf=None),
    }


def test_the_footer_has_no_link_to_the_old_site() -> None:
    footer = pages.job_list_page([], csrf="c")
    footer = footer[footer.index('<footer class="foot">'):]
    assert links(footer) == ["https://voxelis.in/", "/showcase"]
    assert "Kiroween" not in footer and "demo" not in footer.lower()


def test_no_page_shows_the_old_sites_name_or_links_to_it() -> None:
    for name, html in every_page().items():
        assert "kiroween" not in words(html).lower(), name
        assert not [link for link in links(html) if OLD_HOST in link], name
        assert OLD_HOST not in html, name
        assert "Lantern Room" not in html, name


def test_the_setting_for_the_old_sites_address_is_gone() -> None:
    assert "public_site" not in website_mapping()
    assert not hasattr(website_config(), "public_site")
    for name in ("app/handler.py", "app/pages.py", "app/config.py", "config.toml"):
        text = (REPO_ROOT / name).read_text(encoding="utf-8")
        assert "public_site" not in text and OLD_HOST not in text, name


def test_the_readme_gives_splattr_as_the_live_address() -> None:
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    assert "**[Open Splattr →](https://splattr.voxelis.in)**" in readme
    assert "The live site is Splattr, at https://splattr.voxelis.in." in readme
    assert f"](https://{OLD_HOST}" not in readme


def test_the_old_site_itself_is_left_as_it_is() -> None:
    """site/ and deploy/cloudflare/ still send their buttons to the app's featured room."""
    index = (REPO_ROOT / "site" / "index.html").read_text(encoding="utf-8")
    assert 'href="https://splattr.voxelis.in/showcase/featured?mode=explore">Explore the room</a>' in index
    redirects = (REPO_ROOT / "deploy" / "cloudflare" / "_redirects").read_text(encoding="utf-8")
    assert "/showcase  https://splattr.voxelis.in/showcase  302" in redirects


# Feature: site-redesign, Property 2: for any showcase entries, no public page's visible text
# holds "Kiroween", and no link goes to the old site

titles = st.text(alphabet=st.characters(blacklist_categories=("Cs", "Cc")), min_size=1, max_size=40).filter(
    lambda value: "kiroween" not in value.lower() and value.strip() != "")
job_ids = st.from_regex(r"2026(0[1-9]|1[0-2])(0[1-9]|1[0-9]|2[0-8])-[0-2][0-9][0-5][0-9][0-5][0-9]-[0-9a-f]{6}",
                        fullmatch=True)
entries = st.lists(st.tuples(job_ids, titles), max_size=4, unique_by=lambda entry: entry[0])


@settings(max_examples=100, deadline=None)
@given(entries, st.booleans())
def test_property_2_no_public_page_names_the_old_site_or_links_to_it(shown, featured) -> None:
    first = shown[0] if shown and featured else None
    built = [pages.landing_page(shown[:3], featured=first),
             pages.public_showcase_page([(job, title, f"Footage: {title}") for job, title in shown])]
    built += [pages.stage_page(title=title, credit=title, base=f"/showcase/{job}/viewer",
                               splat_url=f"/showcase/{job}/clean.sog", cameras_url=None,
                               settings_url=f"/showcase/{job}/settings.json", note=title)
              for job, title in shown]
    for html in built:
        assert "kiroween" not in words(html).lower()
        assert not [link for link in links(html) if OLD_HOST in link]
        assert OLD_HOST not in html


# Task 3: the landing page

DEVLOG = (REPO_ROOT / "docs" / "devlog.md").read_text(encoding="utf-8")
SOURCES = DEVLOG + PIPELINE_DOC
ROOM = pages.SHOWCASE_ROOM.job_id
POSTER = f"/showcase/{ROOM}/viewer/posters/{ROOM}.webp"


def landing(featured: bool = True, poster: bool = True, shown=None) -> str:
    entry = (ROOM, "Showcase Room")
    return pages.landing_page([entry] if shown is None else shown, featured=entry if featured else None,
                              poster=POSTER if poster and featured else None)


def test_the_hero_is_for_any_place_and_its_poster_opens_the_featured_rooms_tour() -> None:
    html = landing()
    assert '<h1><span class="line">Any place,</span><span class="line">in 3D.</span></h1>' in html
    assert ("Splattr turns one phone video into a 3D scene. Walk through it, share it with a link, "
            "or play a game inside it.") in words(html)
    assert "<title>Any place, in 3D · Splattr</title>" in html
    assert ('<a class="hero-poster" href="/showcase/featured?mode=tour" '
            'aria-label="Walk through Showcase Room in 3D">'
            f'<img src="{POSTER}" width="1200" height="900" '
            'alt="Showcase Room: a real room, filmed on a phone and shown in 3D">') in html
    hero = html[html.index('<section class="hero">'):html.index("</section>")]
    buttons = re.findall(r'<a class="btn[^"]*" href="([^"]+)">([^<]+)</a>', hero)
    assert buttons == [("/showcase/featured?mode=tour", "Walk through a real room"),
                       ("/showcase/featured?mode=play", "Play in it"),
                       ("/signin", "Scan your own place")]


def test_with_nothing_featured_the_hero_has_no_poster_and_points_at_the_showcase() -> None:
    html = landing(featured=False)
    hero = html[html.index('<section class="hero">'):html.index("</section>")]
    assert "hero-poster" not in html and "<img" not in html and "has-art" not in hero
    assert re.findall(r'href="([^"]+)">([^<]+)</a>', hero) == [
        ("/showcase", "See the showcase"), ("/signin", "Scan your own place")]
    assert "/showcase/featured" not in html and "room-line" not in html
    # A featured room whose job has no poster keeps its buttons and has no picture.
    plain = landing(poster=False)
    assert "hero-poster" not in plain and "Walk through a real room" in plain


def test_no_public_page_carries_invented_listing_data() -> None:
    for html in (landing(), landing(featured=False), pages.signin_page("t"),
                 pages.public_showcase_page([(ROOM, "Showcase Room", None)])):
        for invented in ("₹", "42,000", "Indiranagar", "1,180", "mock-"):
            assert invented not in html, invented
    for gone in (".hero-art", ".mock-card", ".splat {", "@keyframes drift"):
        assert gone not in STYLE, gone


def test_the_rooms_own_numbers_sit_under_the_hero_while_it_is_featured() -> None:
    html = landing()
    line = ("This room: a 2-minute phone video, 207 frames placed, 937,848 splats, 31 minutes on "
            "one GPU.")
    assert line in words(html)
    assert html.index("</section>") < html.index('<section class="room-line"') < html.index('id="uses"')
    other = pages.landing_page([(JOB, "Old library")], featured=(JOB, "Old library"))
    assert "room-line" not in other and "937,848" not in other
    # Each number against the devlog.
    room = pages.SHOWCASE_ROOM
    assert f"one piece of {room.frames} frames" in DEVLOG
    assert f"clean.ply has {room.splats:,} splats" in DEVLOG
    assert f"The job took {room.minutes} minutes on one g5.8xlarge" in DEVLOG
    assert f"a {room.video_minutes}-minute phone video" in DEVLOG and "123.7 s" in DEVLOG


def test_the_sections_come_in_order_pipeline_first_then_uses_with_homes_as_one() -> None:
    html = landing()
    marks = ['<section class="hero">', '<section class="room-line"', '<section id="uses"',
             '<section id="how"', '<section id="homes"', "<h2>Real rooms.</h2>", "<h2>Questions.</h2>"]
    places = [html.index(mark) for mark in marks]
    assert places == sorted(places)
    nav = html[html.index('<nav class="nav"'):html.index("</nav>")]
    assert re.findall(r'<a href="([^"]+)"[^>]*>([^<]+)</a>', nav) == [
        ("/#how", "How it works"), ("/#uses", "What it's for"),
        ("/#homes", "For homes"), ("/showcase", "Showcase")]


def test_what_its_for_has_three_cards_each_with_one_line_about_what_works_today() -> None:
    html = landing()
    section = html[html.index('<section id="uses"'):html.index('<section id="how"')]
    assert re.findall(r"<h3>([^<]+)</h3>", section) == [
        "Show a home", "Look over a place from anywhere", "Play inside it"]
    assert re.findall(r'<a class="use-link" href="([^"]+)">([^<]+)</a>', section) == [
        ("#homes", "For homes"), ("/showcase/featured?mode=explore", "Open a real room"),
        ("/showcase/featured?mode=play", "Play Pumpkin smash")]
    text = words(section)
    assert "A scene is an estimate of a place, not a measurement." in text
    assert ("The game builds its walls and floor from the scan, so you walk with gravity, bump "
            "into furniture, and throws arc and land. Pumpkin smash runs in the showcase room.") in text
    assert "the 3D tour, named rooms, the rent and details, and a form for enquiries" in text
    nothing = landing(featured=False)
    assert re.findall(r'<a class="use-link" href="([^"]+)">', nothing) == ["#homes", "/showcase", "/showcase"]


def test_how_the_pipeline_works_has_the_five_steps_and_links_to_the_code() -> None:
    html = landing()
    section = html[html.index('<section id="how"'):html.index('<section id="homes"')]
    assert re.findall(r"<h3>([^<]+)</h3>", section) == ["Frames", "Cameras", "Depth", "Training", "Cleanup"]
    assert section.count('<li class="step-tile">') == 5 and '<ol class="steps-grid five">' in section
    text = words(section)
    for line in ("Picks the sharpest frame for every 0.6 s of video.",
                 "The showcase room: 207 of 207 frames in one piece.",
                 "MoGe-2 estimates each frame's depth, fitted to the camera solve's points.",
                 "gsplat trains 1,000,000 splats in 15,000 steps on one GPU.",
                 "Removes faint, isolated and unseen splats, and writes a 6.6 MB file for the browser."):
        assert line in text, line
    assert f'<a href="{pages.REPO}">The code on GitHub</a>' in section
    assert f'<a href="{pages.REPO}/blob/main/docs/pipeline.md">Every step in docs/pipeline.md</a>' in section
    # What the steps say, against the Sources.
    for fact in ("pick every 0.6 s", "one piece of 207 frames", "of the 1,000,000 trained",
                 "15,000 steps", "clean.sog is 6.6 MB", "61,885 faint, 265 isolated and 2 unseen",
                 "195 of 207 frames", "second pass", "MoGe-2"):
        assert fact in SOURCES, fact


def test_homes_stay_with_the_listing_features_the_showcase_and_the_questions() -> None:
    html = landing()
    homes = html[html.index('<section id="homes"'):html.index("<h2>Real rooms.</h2>")]
    assert "<h2>Made for rentals.</h2>" in homes and homes.count('<article class="feature">') == 6
    assert '<a class="btn" href="/signin">Make a listing</a>' in homes
    assert '<a class="tile-link" href="/showcase/' + ROOM + '">' in html
    assert re.findall(r"<summary>([^<]+)</summary>", html) == [
        "How long does a scene take?", "What should I film?", "Who can see a scene?",
        "What happens to enquiries?"]
    assert "Real rooms." not in landing(featured=False, shown=[])


def test_the_copy_is_plain_and_claims_nothing_the_product_doesnt_do() -> None:
    for html in (landing(), landing(featured=False), pages.signin_page("t")):
        text = words(html).lower()
        for word in ("ai-powered", "revolution", "seamless", "cutting-edge", "stunning", "magic",
                     "effortless", "instantly", "world-class", "next-gen", "game-chang",
                     "measuring tool", "measure distances", "floor plan", "reference run",
                     "two to four minutes", "90 days", "30 to 95"):
            assert word not in text, word


def test_the_poster_is_the_logo_free_rooms_frame_and_small() -> None:
    poster = (REPO_ROOT / "app" / "viewer" / "posters" / f"{ROOM}.webp").read_bytes()
    assert poster[:4] == b"RIFF" and poster[8:12] == b"WEBP" and len(poster) < 300_000
    # The same frame the public site shows, captured from the hand-edited, logo-free splat.
    assert poster == (REPO_ROOT / "site" / "assets" / "showcase-room.webp").read_bytes()
    from app.handler import STATIC_TYPES, VIEWER_FILES, find_route
    assert f"posters/{ROOM}.webp" in VIEWER_FILES and STATIC_TYPES[".webp"] == "image/webp"
    route, params = find_route("GET", POSTER)
    assert route is not None and route.kind == "public" and params["file"] == f"posters/{ROOM}.webp"


# Feature: site-redesign, Property 3: for any showcase entries and featured entry, every number in
# the landing page's own words is in the Sources, and the page holds no rupee sign

plain_titles = st.text(alphabet="abcdefghijklmnopqrstuvwxyz ABCDEFGHIJKLMNOPQRSTUVWXYZ", min_size=1,
                       max_size=30).filter(lambda value: value.strip() != "")
NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")


def numbers(text: str) -> set[str]:
    """The numbers of two digits or more, and every decimal, in a text."""
    found = {token.rstrip(",") for token in NUMBER.findall(text)}
    return {token for token in found if len(token) > 1}


@settings(max_examples=100, deadline=None)
@given(st.lists(st.tuples(job_ids, plain_titles), max_size=4, unique_by=lambda entry: entry[0]),
       st.sampled_from(["none", "first", "room"]), st.booleans())
def test_property_3_every_number_on_the_landing_page_is_in_the_sources(shown, which, poster) -> None:
    featured = None
    if which == "room":
        featured = (ROOM, "Showcase Room")
    elif which == "first" and shown:
        featured = shown[0]
    html = pages.landing_page(shown[:3], featured=featured,
                              poster=POSTER if poster and featured else None)
    text = words(html)
    known = numbers(SOURCES)
    for number in numbers(text):
        assert number in known, f"{number} isn't in docs/devlog.md or docs/pipeline.md"
    assert "₹" not in html and "reference run" not in text.lower()
    assert html.count("<h1") == 1 and ("room-line" in html) is (which == "room")

