"""The site redesign spec (.kiro/specs/site-redesign): the start page's two choices and its filming
tips, checked against the pipeline's own words, that no page of the app shows the old site's
name or links to it, the landing page, whose every number is checked against the devlog and
docs/pipeline.md, the job page's one Share button, its script route and what a shared page
never holds, the UI pass (the stylesheet's two scales, contrast, focus, reduced motion and one
primary button a page), and that the signed-in app calls a job's result a scene."""

from __future__ import annotations

import re
from datetime import date

from hypothesis import given, settings
from hypothesis import strategies as st

from app import pages
from app.listings import Details, Enquiry, Listing, Room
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
    "Use your phone's wide lens (0.5x) if it has one, keep that one lens for the whole video, and "
    "hold the phone sideways.",
    "Walk through the place. Don't stand in one spot and turn: the camera has to move for depth "
    "to be worked out.",
    "Keep a few objects in every frame: furniture, a door, a window or a corner of the room. "
    "Never fill the frame with a blank wall, floor or ceiling, even for a second.",
    "Film each thing from two or three sides, and avoid close-ups.",
    "To show the ceiling, tilt up a little while the top of the walls stays in view.",
    "Move slowly and steadily at chest height, turn gently, and end where you started. One or two "
    "minutes per room is enough.",
    "Keep the lights on and people out of the frame, and cover screens and logos you don't want "
    "in the scene.",
]
RULES_LINE = "Wide lens (0.5x). Walk, don't spin. Keep objects in every frame, never a blank wall."


def test_how_to_film_has_the_seven_tips_in_order() -> None:
    html = start()
    assert "<h2>How to film</h2>" in html and "How to film a home" not in html
    listed = re.findall(r"<li>(.*?)</li>", html[html.index('<ol class="tip-list">'):])
    assert [pages.html.unescape(tip) for tip in listed] == TIPS
    # No tip sends anyone to film a bare ceiling: "tilt up now and then" is gone.
    assert "now and then" not in words(html)


def test_the_tips_agree_with_the_pipelines_own_words() -> None:
    """Each tip against what the steps do and say (Req 1.5)."""
    source = {name: (REPO_ROOT / "splatpipe" / name).read_text(encoding="utf-8")
              for name in ("train/scene.py", "frames/__init__.py", "cameras/solve.py", "errors.py")}
    # 1. Every pick shares one lens, and the showcase room's video was filmed on the 0.5x one.
    assert "the one lens that every pick shares" in PIPELINE_DOC
    assert "Its video was filmed on the phone's 0.5x wide lens" in DEVLOG
    # 2. A camera that never moved can't be trained.
    assert "The camera didn't move" in source["train/scene.py"]
    # 3. The camera solve asks for texture, which a blank wall, floor or ceiling doesn't have.
    assert "film surfaces with more texture" in source["cameras/solve.py"]
    # 4. The clean step drops what fewer than two frames see.
    assert "fewer than `min_seen_frames` (2) training frames see" in PIPELINE_DOC
    # 5. The camera solve warns when a video never looks up, and the tip keeps the top of the
    #    walls in view, so nobody films a blank ceiling to follow it.
    assert "The video never looked up, so the ceiling and the top of the walls will be missing" in PIPELINE_DOC
    assert TIPS[4] == "To show the ceiling, tilt up a little while the top of the walls stays in view."
    # 6. The frames step asks for slow, steady movement.
    assert "moves slowly and steadily through the place" in source["frames/__init__.py"]
    # 7. And for good light.
    assert "in good light" in source["frames/__init__.py"]


def test_the_three_rules_sit_in_one_accent_line_directly_above_the_choices() -> None:
    assert pages.FILM_RULES == RULES_LINE
    line = f'<p class="film-rules">{pages.esc(RULES_LINE)}</p>'
    for sample in (True, False):
        html = start(sample=sample)
        assert html.count('class="film-rules"') == 1, sample
        assert f'<form id="start-form" class="start-form panel">{line}<div class="sources' in html, sample
    assert ".film-rules { color: var(--signal); font-size: var(--t-3); font-weight: 700; }" in STYLE
    # Each rule is one of the first three tips, said short.
    assert "wide lens (0.5x)" in TIPS[0] and "Don't stand in one spot and turn" in TIPS[1]
    assert "Keep a few objects in every frame" in TIPS[2] and "blank wall" in TIPS[2]
    # With jobs stopped there's no form, so no rules line either.
    stopped = pages.start_page(PRESETS, "fast", csrf="c", stop_line="Stopped for today.", part_retries=3)
    assert "film-rules" not in stopped
    # The intro runs the page's width in the smaller size and the head is tight, which keeps the
    # choices, the quality options and Start on screen at 1366x768.
    assert ".page-start .lede { max-width: none; font-size: var(--t-3); }" in STYLE
    assert ".page-start .page-head { padding: var(--s-5) 0 var(--s-4); }" in STYLE


def test_the_intro_and_the_faq_say_the_same_as_the_tips() -> None:
    line = pages.FILMING_LINE
    # Two sentences, starting with the wide lens and the objects-in-every-frame rule.
    assert line.startswith("Use your phone's wide lens (0.5x) if it has one, and keep a few objects in "
                           "every frame, never a blank wall, floor or ceiling.")
    assert len(re.findall(r"[.!?](?:\s|$)", line)) == 2
    for phrase in ("slowly and steadily", "one or two minutes per room", "don't stand in one spot and turn"):
        assert phrase in line, phrase
    for sample in (True, False):
        intro = re.search(r'<p class="lede">(.*?)</p>', start(sample=sample)).group(1)
        assert pages.html.unescape(intro).startswith(line), sample
        assert ("No video? Use our sample." in intro) is sample
    landing = pages.landing_page([])
    answer = landing[landing.index("What should I film?"):]
    assert f"<p>{pages.esc(line)}</p>" in answer[:answer.index("</details>")]
    for old in ("Two to four minutes", "doors open", "now and then", "Film a video while you walk"):
        assert old not in start() and old not in answer[:answer.index("</details>")]


def test_a_refused_start_keeps_the_upload_so_the_next_press_doesnt_upload_again() -> None:
    """The page keeps a finished upload while it's open. After no free GPU machine, a clash or a
    failed copy, the next press with the same file starts from it; any other refusal drops it."""
    script = APP_JS.replace("\r\n", "\n")
    assert "const KEEP_AFTER = new Set(['busy', 'conflict', 'copy_failed']);" in script
    keep_check = script.index("if (isKept(file)) {")
    new_upload = script.index("api('POST', '/api/uploads', { name: file.name, size: file.size })")
    assert script.index("api('POST', '/api/precheck'") < keep_check < new_upload
    reuse = script[keep_check:new_upload]
    assert "await startJob(kept.upload, chosen.value);" in reuse and "return;" in reuse
    # The upload is kept only once it's complete, and the same file is the same name, size and time.
    assert script.index("kept = { upload: upload.upload, name: file.name, size: file.size, lastModified: file.lastModified };") \
        > script.index("/complete`, { parts });")
    assert "file.name === kept.name && file.size === kept.size\n      && file.lastModified === kept.lastModified" in script
    assert "if (error instanceof Refusal && !KEEP_AFTER.has(error.kind)) kept = null;" in script
    assert "Your video is uploaded, so pressing Start again won\\'t upload it again." in script
    assert "'Start again (already uploaded)'" in script
    # After a refusal the finished upload bar goes and Start is scrolled back on screen.
    refusal = script[script.index("function showRefusal(button, text) {"):]
    refusal = refusal[:refusal.index("\n  }\n")]
    assert "box.hidden = true;" in refusal and "button.scrollIntoView({ block: 'nearest' });" in refusal
    assert script.count("showRefusal(button, ") == 3            # the function, the upload and the sample
    # The website's refusals carry their kind for the page to read.
    assert "throw new Refusal(data.message || 'Something went wrong. Try again in a minute.', data.error);" in script
    from app import website_start
    assert website_start.busy().kind == "busy"
    for kind in ("conflict", "copy_failed"):
        assert f'"{kind}"' in (REPO_ROOT / "app" / ("limits.py" if kind == "conflict" else "website_start.py")).read_text(encoding="utf-8")


def test_one_start_button_serves_both_choices_in_the_script() -> None:
    assert "form.querySelector('input[name=\"source\"]:checked')" in APP_JS
    assert "if (chosenSource(form) === 'sample') {\n      await startSample(button);" in APP_JS
    assert "api('POST', '/api/jobs/sample', { preset: chosen.value })" in APP_JS
    assert "api('POST', '/api/jobs', { upload, preset })" in APP_JS
    assert "await startJob(upload.upload, chosen.value);" in APP_JS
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
    assert "The live site is at https://splattr.voxelis.in." in readme
    assert f"](https://{OLD_HOST}" not in readme


def test_the_readme_names_the_project_splattr_by_voxelis() -> None:
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    lines = [line for line in readme.splitlines() if line.strip()]
    assert lines[0] == "# Splattr"
    assert lines[1] == "By [Voxelis](https://voxelis.in/), built for Kiroween 2026."
    assert "Splattr turns a phone walkthrough into a 3D Gaussian splat" in readme
    assert "Splattr is released under the [MIT License](LICENSE)." in readme
    for old in ("# Voxelis", "Voxelis turns", "Voxelis is released"):
        assert old not in readme, old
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


# Task 4: sharing

SHARE_STATES = {"no link": pages.ShareState(on=False), "link on": pages.ShareState(on=True),
                "new link": pages.ShareState(on=True, new_link="https://splattr.example/shared/t")}
HOST = "abc123.lambda-url.us-east-1.on.aws"


def job_page(share: pages.ShareState | None, **changes) -> str:
    return pages.result_page(job_view(**changes), csrf="c", poll_seconds=20,
                             viewer=pages.Viewer("https://bucket.example/x.sog", None),
                             download=True, share=share, listing=True)


def shared_page(**changes) -> str:
    return pages.result_page(job_view(**changes), csrf=None, poll_seconds=20,
                             viewer=pages.Viewer("https://bucket.example/x.sog", None, "/shared/t/viewer"),
                             download=False, share=None, shared=True)


def test_one_share_button_sits_beside_the_title_and_is_the_pages_one_primary_button() -> None:
    for name, share in SHARE_STATES.items():
        html = job_page(share)
        heading = html[html.index('<div class="result-heading">'):html.index('<div class="result-actions">')]
        assert html.count('id="share-button"') == 1 and 'id="share-button"' in heading, name
        assert heading.index("<h1>") < heading.index('id="status"') < heading.index('id="share-button"'), name
        assert html.count("btn-primary") == 1, name
        assert '<a class="btn" href="/listings/new?job=20261201-120000-abcdef">Make a listing</a>' in html, name
    assert "share-button" not in job_page(None) and "share-menu" not in job_page(None)


def test_with_no_link_one_click_makes_it_and_the_form_still_works_without_the_script() -> None:
    html = job_page(SHARE_STATES["no link"])
    assert ('<div class="share-menu"><form method="post" action="/jobs/20261201-120000-abcdef/share" '
            'id="share-form" data-job="20261201-120000-abcdef"><input type="hidden" name="csrf" value="c">'
            '<button id="share-button" type="submit" class="btn btn-primary">Share</button></form>'
            '<p id="share-status" role="status"></p><section id="share" hidden>') in html
    panel = html[html.index('<section id="share" hidden>'):html.index("</section>", html.index('id="share"'))]
    assert '<input id="share-link" readonly value="">' in panel and 'id="copy-share-link"' in panel
    assert "Anyone with this link can open this scene without signing in." in panel
    assert 'action="/jobs/20261201-120000-abcdef/share/off"' in panel and "Make a new link" not in panel
    # The script makes the link through the script route, shows the panel and copies the link
    # inside the click, with the plain copy for browsers without ClipboardItem.
    assert "api('POST', `/api/jobs/${form.dataset.job}/share`, {})" in APP_JS
    assert "new ClipboardItem({" in APP_JS and "navigator.clipboard.writeText(value)" in APP_JS
    assert "panel.hidden = false;" in APP_JS and "field.value = value;" in APP_JS
    assert "shareButton();" in APP_JS


def test_with_a_link_on_the_panel_says_it_cant_be_shown_again_and_offers_a_new_one_or_off() -> None:
    html = job_page(SHARE_STATES["link on"])
    assert ('<details class="share-menu"><summary class="btn btn-primary" id="share-button">Share'
            '</summary><section id="share"><h2>Share</h2>') in html
    panel = words(html[html.index('<section id="share">'):html.index("</details>", html.index('id="share"'))])
    assert ("A share link is on. It was shown once, when it was made, and can't be shown again. "
            "Making a new link turns the old one off.") in panel
    assert "Make a new link" in panel and "Turn the link off" in panel
    assert 'id="share-link"' not in html and "share-form" not in html
    fresh = job_page(SHARE_STATES["new link"])
    assert '<details class="share-menu" open>' in fresh
    assert '<input id="share-link" readonly value="https://splattr.example/shared/t">' in fresh
    assert "Copy it now: it's shown only once." in words(fresh)
    assert fresh.count("Make a new link") == 1 and fresh.count("Turn the link off") == 1


def test_the_page_says_its_own_address_is_private_and_the_share_link_is_the_one_to_send() -> None:
    line = ("The address in your browser's bar is private: it opens only for you, signed in. To "
            "show this scene to someone else, send the share link.")
    for name, share in SHARE_STATES.items():
        html = job_page(share)
        assert line in words(html), name
        assert html.index('class="result-bar"') < html.index('class="private-note"') < html.index('id="viewer-slot"')
    # No such line where there's no link to send: an unfinished job, and the shared page itself.
    assert "private-note" not in job_page(None, status="running", result_file=None)
    assert "private" not in words(shared_page()).lower()


def site(tmp_path):
    from tests.website_helpers import seed_job, website
    deps = website(tmp_path)
    seed_job(deps)
    return deps


def ask(deps, method: str, path: str, **kwargs) -> dict:
    from app.handler import handle
    from tests.website_helpers import event
    return handle(event(method, path, **kwargs), deps, deps.clock())


def test_the_script_route_makes_a_link_that_opens_signed_out(tmp_path) -> None:
    from tests.website_helpers import json_body, sign_in_as
    deps = site(tmp_path)
    cookies, csrf = sign_in_as(deps, "judges")
    answer = ask(deps, "POST", f"/api/jobs/{JOB}/share", cookies=cookies, body="{}",
                 headers={"x-csrf-token": csrf, "content-type": "application/json"})
    assert answer["statusCode"] == 200
    link = json_body(answer)["link"]
    match = re.fullmatch(rf"https://{re.escape(HOST)}/shared/([A-Za-z0-9_-]{{43}})", link)
    assert match and match.group(1) not in str(deps.aws.items)      # only its hash is kept
    assert ask(deps, "GET", f"/shared/{match.group(1)}")["statusCode"] == 200
    # A second click's link turns the first off, as the form's does.
    again = json_body(ask(deps, "POST", f"/api/jobs/{JOB}/share", cookies=cookies, body="{}",
                          headers={"x-csrf-token": csrf}))["link"]
    assert again != link and ask(deps, "GET", f"/shared/{match.group(1)}")["statusCode"] == 404
    assert ask(deps, "GET", again.removeprefix(f"https://{HOST}"))["statusCode"] == 200


def test_the_script_route_refuses_without_a_session_the_token_or_the_owners_finished_job(tmp_path) -> None:
    from tests.website_helpers import json_body, seed_job, sign_in_as
    deps = site(tmp_path)
    path = f"/api/jobs/{JOB}/share"
    signed_out = ask(deps, "POST", path, body="{}")
    assert signed_out["statusCode"] == 401 and json_body(signed_out) == {"error": "signed_out"}
    cookies, csrf = sign_in_as(deps, "judges")
    for headers in ({}, {"x-csrf-token": "wrong"}):
        refused = ask(deps, "POST", path, cookies=cookies, body="{}", headers=headers)
        assert refused["statusCode"] == 403 and json_body(refused)["error"] == "csrf"
    # The form's token in the body doesn't count for a script route.
    assert ask(deps, "POST", path, cookies=cookies, body=f"csrf={csrf}")["statusCode"] == 403
    other, other_csrf = sign_in_as(deps, "other")
    assert ask(deps, "POST", path, cookies=other, body="{}",
               headers={"x-csrf-token": other_csrf})["statusCode"] == 404
    seed_job(deps, "20261202-120000-abcdef", status=None, files=(), reports=("frames",))
    unfinished = ask(deps, "POST", "/api/jobs/20261202-120000-abcdef/share", cookies=cookies,
                     body="{}", headers={"x-csrf-token": csrf})
    assert unfinished["statusCode"] == 400 and "finished job" in json_body(unfinished)["message"]
    assert ask(deps, "GET", path, cookies=cookies)["statusCode"] == 404      # POST only
    assert not [key for key in deps.aws.items if key[0] == "share"]


def test_a_jobs_own_address_stays_private_while_its_share_link_opens(tmp_path) -> None:
    from tests.website_helpers import json_body, sign_in_as
    deps = site(tmp_path)
    cookies, csrf = sign_in_as(deps, "judges")
    link = json_body(ask(deps, "POST", f"/api/jobs/{JOB}/share", cookies=cookies, body="{}",
                         headers={"x-csrf-token": csrf}))["link"]
    for path in (f"/jobs/{JOB}", f"/jobs/{JOB}/download"):
        signed_out = ask(deps, "GET", path)
        assert signed_out["statusCode"] == 303 and signed_out["headers"]["Location"] == "/signin"
    other, _ = sign_in_as(deps, "other")
    assert ask(deps, "GET", f"/jobs/{JOB}", cookies=other)["statusCode"] == 404
    shared = ask(deps, "GET", link.removeprefix(f"https://{HOST}"))
    assert shared["statusCode"] == 200 and f'href="/jobs/{JOB}' not in shared["body"]
    # Both routes that open without signing in are of their own kinds, and the job's isn't.
    from app.handler import find_route
    assert find_route("GET", "/shared/" + "a" * 43)[0].kind == "shared"
    assert find_route("GET", "/l/abcdefghjk")[0].kind == "listing"
    assert find_route("GET", f"/jobs/{JOB}")[0].kind == "page"
    assert find_route("POST", f"/api/jobs/{JOB}/share")[0].kind == "script"


# Feature: site-redesign, Property 4: for any job and share state, the job page has at most one
# Share button, and a shared page holds no CSRF token, no private address and no download link

share_states = st.one_of(st.none(), st.builds(pages.ShareState, on=st.booleans()),
                         st.builds(pages.ShareState, on=st.just(True),
                                   new_link=titles.map(lambda value: f"https://s.example/shared/{value}")))
job_views = st.builds(lambda job, status, cameras, seconds: job_view(
    job_id=job, status=status, has_cameras=cameras, run_seconds=seconds,
    result_file="clean.sog" if status in ("done", "done_with_warnings") else None),
    job_ids, st.sampled_from(["done", "done_with_warnings", "running", "failed", "ended"]),
    st.booleans(), st.floats(min_value=0, max_value=20000))


@settings(max_examples=100, deadline=None)
@given(job_views, share_states, st.one_of(st.none(), titles), st.booleans())
def test_property_4_one_share_button_and_a_shared_page_gives_nothing_private_away(
        view, share, title, listing) -> None:
    viewer = pages.Viewer("https://bucket.example/x.sog", None)
    owner = pages.result_page(view, csrf="token-c", poll_seconds=20, viewer=viewer, download=True,
                              share=share, title=title, listing=listing)
    assert owner.count('id="share-button"') == (0 if share is None else 1)
    assert owner.count("btn-primary") <= 1 and owner.count('id="share"') <= 1
    assert ("private-note" in owner) is (share is not None)
    shared = pages.result_page(view, csrf=None, poll_seconds=20, download=False, share=None,
                               viewer=pages.Viewer("https://bucket.example/x.sog", None, "/shared/t/viewer"),
                               shared=True, title=title)
    for absent in ("csrf", "token-c", "/download", "share-button", 'id="share"', "/static/app.js",
                   "/signout", "private-note"):
        assert absent not in shared, absent
    assert not [link for link in links(shared) if link.startswith("/jobs") or view.job_id in link]


# Task 5: the rest of the UI

RULES = re.findall(r"([^{}]+)\{([^{}]*)\}", re.sub(r"/\*.*?\*/", "", STYLE, flags=re.S))
ROOT = dict(re.findall(r"(--[\w-]+):\s*([^;]+);", STYLE[STYLE.index(":root {"):STYLE.index("}", STYLE.index(":root {"))]))
SIZED = re.compile(r"(?<![\w-])(font-size|font|(?:row-|column-)?gap|padding(?:-(?:top|right|bottom|left))?|"
                   r"margin(?:-(?:top|right|bottom|left))?)\s*:\s*([^;]+)")
STEP = r"var\(--s-[1-9]\)"
SPACE = re.compile(rf"0|auto|{STEP}|max\({STEP}, env\(safe-area-inset-(?:left|right|bottom), 0px\)\)"
                   rf"|clamp\({STEP}, \d+vw, {STEP}\)")


def tokens(value: str) -> list[str]:
    """A CSS value's parts, split on the spaces outside brackets."""
    parts, depth, now = [], 0, ""
    for char in value.strip():
        depth += (char == "(") - (char == ")")
        if char == " " and depth == 0:
            parts, now = parts + ([now] if now else []), ""
        else:
            now += char
    return parts + ([now] if now else [])


def sized() -> list[tuple[str, str, str]]:
    """Every font, gap, padding and margin in the stylesheet, with the rule it's in."""
    return [(selector.strip(), prop, value.strip()) for selector, body in RULES
            for prop, value in SIZED.findall(body) if not selector.strip().startswith(":root")]


def test_the_stylesheet_has_one_type_scale_and_one_spacing_scale() -> None:
    text = [float(ROOT[f"--t-{n}"].removesuffix("rem")) for n in range(1, 7)]
    assert text == sorted(set(text)) and text[0] * 16 >= 13 and text[2] == 1.0     # body is 16 px
    for n in (1, 2, 3):
        assert re.fullmatch(r"clamp\([\d.]+rem, [\d.]+vw, [\d.]+rem\)", ROOT[f"--t-d{n}"])
    space = [int(ROOT[f"--s-{n}"].removesuffix("px")) for n in range(1, 10)]
    assert space == sorted(set(space)) and space[0] == 4
    assert all(step % 4 == 0 for step in space)                                    # a 4 px grid
    assert "--t-7" not in ROOT and "--s-10" not in ROOT and "--t-d4" not in ROOT


def test_every_font_size_comes_from_the_type_scale() -> None:
    sizes = [(selector, prop, value) for selector, prop, value in sized() if prop.startswith("font")]
    assert len(sizes) > 70                  # the parser sees them all
    for selector, prop, value in sizes:
        if prop == "font":
            assert value == "inherit" or value == "var(--t-3)/1.5 var(--font)", selector
        else:
            assert re.fullmatch(r"var\(--t-(?:[1-6]|d[1-3])\)", value), f"{selector}: {value}"
    assert "rem" not in "".join(value for _, _, value in sizes)


def test_every_gap_padding_and_margin_comes_from_the_spacing_scale() -> None:
    spaces = [(selector, prop, value) for selector, prop, value in sized() if not prop.startswith("font")]
    assert len(spaces) > 200                # the parser sees them all
    for selector, prop, value in spaces:
        if prop == "gap" and value == "1px":
            continue                    # a rule line between the cells of a facts table
        for token in tokens(value):
            assert SPACE.fullmatch(token), f"{selector}: {prop}: {value}"


def luminance(colour: str) -> float:
    channels = [int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast(text: str, surface: str) -> float:
    lighter, darker = sorted((luminance(ROOT[text]), luminance(ROOT[surface])), reverse=True)
    return (lighter + 0.05) / (darker + 0.05)


def test_text_meets_aa_contrast_on_every_surface() -> None:
    aa = 4.5
    for surface in ("--ink", "--deep", "--raised"):
        for text in ("--paper", "--fog", "--signal", "--success", "--warn", "--danger"):
            assert contrast(text, surface) >= aa, f"{text} on {surface}: {contrast(text, surface):.2f}"
    for text, surface in (("--on-signal", "--signal"), ("--on-signal", "--signal-deep"),
                          ("--danger", "--danger-bg"), ("--ink", "--paper")):
        assert contrast(text, surface) >= aa, f"{text} on {surface}"
    # No text colour in the stylesheet is outside those, and nothing fades its words: opacity is
    # for hidden inputs, a disabled button and two drawings.
    colours = {value.strip() for _, body in RULES for value in re.findall(r"(?<![\w-])color:\s*([^;]+)", body)}
    assert colours <= {f"var({name})" for name in ("--paper", "--fog", "--signal", "--success", "--warn",
                                                    "--danger", "--on-signal", "--ink")} | {"inherit"}
    assert "--dim" not in STYLE
    faded = {selector.strip() for selector, body in RULES
             for value in re.findall(r"(?<![\w-])opacity:\s*([\d.]+)", body) if value not in ("0", "1")}
    assert faded == {'.btn:disabled, .btn[aria-disabled="true"]', ".card-cube", ".wisp-mascot"}
    assert "::placeholder { color: var(--fog); opacity: 1; }" in STYLE


def test_focus_is_visible_on_every_control() -> None:
    assert ":focus-visible { outline: 2px solid var(--signal); outline-offset: 2px; }" in STYLE
    # A control whose real input is hidden shows the ring on its box.
    for box in (".seg-option", ".preset-card", ".dropzone"):
        assert f"{box}:has(input:focus-visible) {{ outline: 2px solid var(--signal); outline-offset: 2px; }}" in STYLE
        hidden = [body for selector, body in RULES if selector.strip().startswith(box) and "input" in selector]
        assert any("opacity: 0" in body for body in hidden), box
    # The only rule that drops the outline draws its own ring instead.
    dropped = [(selector.strip(), body) for selector, body in RULES if "outline: none" in body]
    assert [selector for selector, _ in dropped] == ["input:focus, select:focus, textarea:focus"]
    assert "border-color: var(--signal)" in dropped[0][1] and "box-shadow: 0 0 0 3px var(--signal-ring)" in dropped[0][1]
    # A ring inside a clipped box sits inside it.
    assert ".tile-link:focus-visible { outline-offset: -3px; }" in STYLE


def test_reduced_motion_stops_every_transition_and_the_smooth_scroll() -> None:
    block = STYLE[STYLE.index("@media (prefers-reduced-motion: reduce) {"):]
    assert "html { scroll-behavior: auto; }" in block
    assert "*, *::before, *::after { transition: none !important; animation: none !important; }" in block
    assert ".hero-poster:hover img { transform: none; }" in block
    assert "scroll-behavior: smooth" in STYLE[:STYLE.index("@media (prefers-reduced-motion")]


def test_cards_in_a_row_match_in_height_with_their_action_along_the_bottom() -> None:
    assert ".card, .tile, .listing-card { display: flex; flex-direction: column;" in STYLE
    assert ".card-body { display: flex; flex: 1; flex-direction: column;" in STYLE
    for rule in (".card-action { margin-top: auto;", ".tile-go { margin-top: auto;",
                 ".listing-card .copy-row { margin-top: auto; }", ".use-link { margin-top: auto;"):
        assert rule in STYLE, rule
    # No grid of cards lines its items up at the top, which would let their heights differ.
    for selector, body in RULES:
        if re.search(r"\.(cards|tiles|listing-cards|uses|features|steps-grid)\b", selector):
            assert "align-items: start" not in body, selector


DETAILS = Details(title="2 BHK apartment for rent in Indiranagar", kind="rent", property_type="apartment",
                  price=35000, deposit=100000, maintenance=2500, bedrooms=2, bathrooms=2, balconies=1,
                  area_sqft=1150, furnishing="semi", floor=3, total_floors=5, available_from=None,
                  tenants="any", locality="Indiranagar", city="Bengaluru", address=None,
                  description="Sunny corner flat.", amenities=("lift",), contact_name="Asha",
                  contact_phone="+919876543210", contact_email="asha@example.com", show_phone=True)
LISTING_ID = "abcdefghjk"


def a_listing(state: str = "live", **changes) -> Listing:
    details = Details(**{**DETAILS.__dict__, **changes})
    return Listing(listing_id=LISTING_ID, account="judges", job_id=JOB, state=state, details=details,
                   rooms=(Room(name="Kitchen", view={"position": [0, 0, 0], "yaw": 0, "pitch": 0}),))


def an_enquiry(state: str = "new", phone: str | None = "+919123456780",
               email: str | None = "p@example.com") -> Enquiry:
    return Enquiry(enquiry_id="1764590400-00000000", listing_id=LISTING_ID, name="Priya", phone=phone,
                   email=email, message="Is it free from January?", visit=True,
                   visit_time="Saturday morning", state=state, created_at=1764590400)


def listing_pages(listing: Listing, enquiries: list[Enquiry]) -> dict[str, str]:
    """The pages a listing is on, for its owner and for a visitor."""
    wc = website_config()
    link = f"https://splattr.example/l/{listing.listing_id}"
    viewer = pages.Viewer("https://bucket.example/x.sog", None)
    return {
        "listings": pages.listings_page([(listing, link, 1)], csrf="c"),
        "listing, new": pages.listing_new_page([job_view()], csrf="c", wc=wc, job_id=JOB),
        "listing, no scene": pages.listing_new_page([], csrf="c", wc=wc, job_id=None),
        "listing, manage": pages.listing_manage_page(listing, csrf="c", wc=wc, link=link, view=job_view(),
                                                     viewer=viewer, new_enquiries=1),
        "listing, public": pages.listing_public_page(listing, link=link, viewer=viewer, tour_state="ready",
                                                     wc=wc, today=date(2026, 12, 1)),
        "enquiries": pages.enquiries_page(enquiries, {LISTING_ID: listing.details.title}, csrf="c",
                                          keep_days=wc.enquiry_keep_days),
    }


def primaries(html: str) -> int:
    """A page's primary buttons outside the phone bar."""
    bar = re.search(r'<nav class="phone-bar".*?</nav>', html, flags=re.S)
    return (html.replace(bar.group(0), "") if bar else html).count("btn-primary")


def test_every_page_has_at_most_one_primary_button() -> None:
    built = {**every_page(), **listing_pages(a_listing(), [an_enquiry(), an_enquiry("done")]),
             "listing, paused": listing_pages(a_listing("paused"), [])["listing, manage"],
             "showcase manager, empty": pages.owner_showcase_page([], csrf="c", licences=FOOTAGE_LICENCES,
                                                                  wc=website_config())}
    for name, html in built.items():
        assert primaries(html) <= 1, name
    # The pages with one clear next thing to do have exactly one.
    for name in ("landing", "sign-in", "jobs", "jobs, none", "start", "job", "showcase, empty",
                 "listings", "listings, none", "listing, new", "listing, no scene", "listing, manage",
                 "listing, public", "enquiries, none", "showcase manager"):
        assert primaries(built[name]) == 1, name
    assert '<a class="btn" href="/signin">Get started</a>' in built["landing"]


def test_the_public_listings_primary_is_the_first_way_to_reach_the_lister() -> None:
    def page(**changes) -> str:
        return listing_pages(a_listing(**changes), [])["listing, public"]

    def bar(html: str) -> str:
        return re.search(r'<nav class="phone-bar".*?</nav>', html, flags=re.S).group(0)

    call = page()
    assert '<a class="btn btn-primary btn-wide" href="tel:+919876543210">' in call
    assert '<a class="btn btn-wide" href="mailto:asha@example.com">Email</a>' in call
    assert '<button type="submit" class="btn btn-wide">Send message</button>' in call
    assert bar(call) == ('<nav class="phone-bar" aria-label="Contact">'
                         '<a class="btn btn-primary" href="tel:+919876543210">Call</a>'
                         '<a class="btn" href="#contact">Message</a></nav>')
    email = page(show_phone=False)
    assert '<a class="btn btn-primary btn-wide" href="mailto:asha@example.com">Email</a>' in email
    assert "tel:" not in email and "+91" not in words(email)      # a number that isn't shown stays private
    message = page(show_phone=False, contact_email=None)
    assert '<button type="submit" class="btn btn-primary btn-wide">Send message</button>' in message
    assert bar(message) == ('<nav class="phone-bar" aria-label="Contact">'
                            '<a class="btn btn-primary" href="#contact">Message</a></nav>')
    # On a phone the bar carries the primary, so the contact card's is drawn plain there.
    assert ("@media (max-width: 979px) {\n  .contact-card .btn-primary { border-color: var(--line-strong); "
            "background: transparent; color: var(--paper); }") in STYLE.replace("\r\n", "\n")
    assert "@media (min-width: 980px) { .phone-bar { display: none; }" in STYLE


def test_a_listing_reaches_its_lister_by_call_email_or_the_message_form_only() -> None:
    """No page links to a third-party chat app or names one, and the form has no option for one."""
    name = "whats" + "app"                    # spelled in two parts, so the repo itself never holds it
    built = {**every_page(), **listing_pages(a_listing(), [an_enquiry(), an_enquiry("done")])}
    for page_name, html in built.items():
        assert name not in html.lower(), page_name
        assert not [link for link in links(html) if "wa." + "me" in link], page_name
    form = built["listing, new"]
    assert re.findall(r'<label class="check"><input type="checkbox" name="([a-z_]+)"', form) == ["show_phone"]
    assert not hasattr(DETAILS, name)
    enquiries = built["enquiries"]
    assert 'href="tel:+919123456780"' in enquiries and 'href="mailto:p@example.com"' in enquiries
    manage = built["listing, manage"]
    actions = manage[manage.index('<div class="result-actions">'):manage.index("</div></div>", manage.index('<div class="result-actions">'))]
    assert links(actions) == [f"https://splattr.example/l/{LISTING_ID}"]
    # A listing stored before this, with the old option on, still reads.
    from app.listings import details_from, details_text
    import json
    stored = {**json.loads(details_text(DETAILS)), name: True}
    assert details_from(stored) == DETAILS
    for path in ("app/pages.py", "app/listings.py", "app/handler.py", "README.md", "docs/splattr.md",
                 "docs/devlog.md", ".kiro/steering/product.md"):
        assert name not in (REPO_ROOT / path).read_text(encoding="utf-8").lower(), path


def test_every_list_has_a_real_empty_state() -> None:
    wc = website_config()
    empties = {
        "jobs": pages.job_list_page([], csrf="c"),
        "listings": pages.listings_page([], csrf="c"),
        "listing, no scene": pages.listing_new_page([], csrf="c", wc=wc, job_id=None),
        "enquiries": pages.enquiries_page([], {}, csrf="c", keep_days=wc.enquiry_keep_days),
        "showcase": pages.public_showcase_page([]),
        "showcase manager": pages.owner_showcase_page([], csrf="c", licences=FOOTAGE_LICENCES, wc=wc),
    }
    for name, html in empties.items():
        box = html[html.index('<div class="empty'):]
        box = box[:box.index("</div></div>") if "empty-actions" in box else box.index("</div>")]
        assert '<span class="empty-mark" aria-hidden="true">' in box, name
        assert re.search(r"<p><strong>[^<]+\.</strong> [^<]+\.</p>", box), name      # what's missing, then what to do
        # The way forward is the page's one primary button; the manager's is its Add form above.
        assert box.count("btn-primary") == (0 if name == "showcase manager" else 1), name
        assert primaries(html) == 1, name
    assert "Lantern Room" not in empties["showcase manager"]
    assert "the public showcase says no rooms are shown yet" in empties["showcase manager"]
    # A listing with no rooms and a showcase entry with no tour stops say so in a line.
    bare = Listing(listing_id=LISTING_ID, account="judges", job_id=JOB, state="live", details=DETAILS)
    manage = pages.listing_manage_page(bare, csrf="c", wc=wc, link="https://s/l/x", view=job_view(),
                                       viewer=pages.Viewer("https://b/x.sog", None), new_enquiries=0)
    assert "No rooms yet." in manage
    assert "No tour stops yet" in every_page()["showcase manager"]


def test_a_job_still_being_made_says_where_its_scene_will_show() -> None:
    for status in ("starting", "running"):
        html = pages.result_page(job_view(status=status, result_file=None, step=2), csrf="c",
                                 poll_seconds=20, viewer=None, download=True, share=None)
        assert ('<section id="viewer-slot" aria-labelledby="viewer-label" class="tour-wait">'
                '<h2 id="viewer-label">3D viewer</h2>') in html, status
        assert "The scene shows here when the job is done. This page checks on it by itself" in words(html)
        assert 'data-poll-seconds="20"' in html              # and it does check: the script polls
    # A job that ended has no such line: its error or its warnings say what happened.
    for status in ("failed", "ended", "done"):
        html = pages.result_page(job_view(status=status, result_file=None), csrf="c", poll_seconds=20,
                                 viewer=None, download=True, share=None)
        assert "tour-wait" not in html and "The scene shows here" not in html, status


def test_forms_line_up_on_one_grid_and_every_label_has_its_control() -> None:
    built = {**every_page(), **listing_pages(a_listing(), [an_enquiry()])}
    for name, html in built.items():
        ids = set(re.findall(r'\bid="([^"]+)"', html))
        for wanted in re.findall(r'<label[^>]*\bfor="([^"]+)"', html):
            assert wanted in ids, f"{name}: a label for {wanted} with no control"
    manager = built["showcase manager"]
    assert manager.count('class="owner-form"') == 2 and 'class="stack"' not in manager
    assert manager.count('<div class="form-grid">') == 2 and manager.count('<div class="form-grid three">') == 1
    three = manager[manager.index('<div class="form-grid three">'):]
    assert three[:three.index("</div></div>")].count('<div class="field">') == 3
    assert "@media (min-width: 640px) { .form-grid.three { grid-template-columns: repeat(3, minmax(0, 1fr)); } }" in STYLE
    # Inputs, selects and buttons share one height, and a legend sits under its section's rule.
    control = next(body for selector, body in RULES if selector.strip() == "input, select, textarea")
    button = next(body for selector, body in RULES if selector.strip() == ".btn")
    assert "min-height: 44px;" in control and "min-height: 44px;" in button
    assert "legend { float: left; width: 100%;" in STYLE and "legend + * { clear: both; }" in STYLE


# Feature: site-redesign, Property 5: for any jobs, listings and enquiries, every page has at most
# one Primary button outside the phone bar

statuses = st.sampled_from(["done", "done_with_warnings", "running", "starting", "failed", "ended"])
views = st.lists(st.builds(lambda job, status: job_view(
    job_id=job, status=status, result_file="clean.sog" if status.startswith("done") else None),
    job_ids, statuses), max_size=4, unique_by=lambda view: view.job_id)
listing_changes = st.fixed_dictionaries({
    "kind": st.sampled_from(["rent", "sale"]), "show_phone": st.booleans(),
    "contact_phone": st.sampled_from([None, "+919876543210"]),
    "contact_email": st.sampled_from([None, "asha@example.com"]), "title": titles})
enquiry_lists = st.lists(st.builds(an_enquiry, st.sampled_from(["new", "done"]),
                                   st.sampled_from([None, "+919123456780"]),
                                   st.sampled_from([None, "p@example.com"])), max_size=4)


@settings(max_examples=100, deadline=None)
@given(views, st.lists(st.tuples(st.sampled_from(["live", "paused"]), listing_changes), max_size=3),
       enquiry_lists, st.booleans())
def test_property_5_every_page_has_at_most_one_primary_button(jobs, listed, enquiries, owner) -> None:
    wc = website_config()
    built = [pages.job_list_page(jobs, csrf="c", owner=owner),
             pages.listing_new_page(jobs, csrf="c", wc=wc, job_id=jobs[0].job_id if jobs else None),
             pages.enquiries_page(enquiries, {}, csrf="c", keep_days=wc.enquiry_keep_days),
             pages.listings_page([(a_listing(state, **changes), "https://s/l/x", len(enquiries))
                                  for state, changes in listed], csrf="c")]
    for view in jobs:
        built.append(pages.result_page(view, csrf="c", poll_seconds=20, viewer=None, download=True,
                                       share=pages.ShareState(on=owner) if view.result_file else None,
                                       listing=view.status not in ("failed", "ended")))
    for state, changes in listed:
        built += list(listing_pages(a_listing(state, **changes), enquiries).values())
    for html in built:
        assert primaries(html) <= 1
        bar = re.search(r'<nav class="phone-bar".*?</nav>', html, flags=re.S)
        assert bar is None or bar.group(0).count("btn-primary") == 1


# Task 6: a job's result is a scene

# Where "tour" still belongs: the viewer's Tour mode and a listing's 3D tour.
TOUR_PHRASES = ("3D tour", "the tour above", "tour's first view", "the link shows the tour once",
                "Tour stops", "tour stop", "The tour walks", "the tour picks", "Tour")
OLD_NAMES = ("Your tours", "New tour", "Open tour", "Room tour", "No tours yet", "tour's page",
             "Film a new tour", "a tour you have", "start a tour", "home's tour", "tour of the home",
             "The tour is", "own tours", "Tours are")


def without_tour_phrases(text: str) -> str:
    for phrase in TOUR_PHRASES[:-1]:
        text = text.replace(phrase, " ")
    return re.sub(r"\bTour\b", " ", text)        # the Tour mode's own name


def test_the_nav_says_scenes_and_new_scene_and_the_titles_match() -> None:
    jobs = pages.job_list_page([job_view()], csrf="c")
    assert '<a href="/jobs" aria-current="page">Scenes</a><a href="/start">New scene</a>' in jobs
    assert "<title>Your scenes · Splattr</title>" in jobs and '<h1 class="page-title">Your scenes</h1>' in jobs
    assert '<a class="btn btn-primary" href="/start">New scene</a>' in jobs
    assert 'href="/jobs/20261201-120000-abcdef">Open scene</a>' in jobs
    assert ">View job</a>" in pages.job_list_page([job_view(status="running", result_file=None)], csrf="c")
    none = pages.job_list_page([], csrf="c")
    assert "<strong>No scenes yet.</strong> Film a place and turn it into a 3D scene." in none
    assert '<div class="empty-actions"><a class="btn btn-primary" href="/start">New scene</a></div>' in none
    new = start()
    assert "<title>New scene · Splattr</title>" in new and '<h1 class="page-title">New scene</h1>' in new
    assert '<a href="/start" aria-current="page">New scene</a>' in new
    assert "make a listing from the job's page" in words(new)
    stopped = pages.start_page(PRESETS, "fast", csrf="c", stop_line="Stopped for today.", part_retries=3)
    assert "<title>New scene · Splattr</title>" in stopped


def test_the_job_page_and_the_shared_page_call_the_result_a_scene() -> None:
    owner = words(job_page(SHARE_STATES["no link"]))
    assert "To show this scene to someone else, send the share link." in owner
    assert "Anyone with this link can open this scene without signing in." in owner
    assert "Anyone with this link can open this scene" in words(job_page(SHARE_STATES["new link"]))
    shared = shared_page()
    assert "<title>3D scene · Splattr</title>" in shared and "<h1>3D scene</h1>" in shared
    for html in (job_page(SHARE_STATES["no link"]), job_page(SHARE_STATES["link on"]), shared):
        assert "tour" not in words(html).lower()
    stage = (REPO_ROOT / "app" / "viewer" / "stage.js").read_text(encoding="utf-8")
    assert "options.title ?? '3D scene'" in stage and "Room tour" not in stage


def test_listing_pages_pick_a_scene_and_show_a_tour() -> None:
    wc = website_config()
    new = words(pages.listing_new_page([job_view()], csrf="c", wc=wc, job_id=JOB))
    assert "Pick the home's scene and fill in what a visitor needs to know." in new
    assert "The 3D tour Scene" in new                     # the section's name, then the field's
    assert "A scene that's still being made is fine: the link shows the tour once it's ready." in new
    none = words(pages.listing_new_page([], csrf="c", wc=wc, job_id=None))
    assert "A listing needs a scene of the home first. Film it and start its scene, then come back." in none
    empty = pages.listings_page([], csrf="c")
    assert ('<a class="btn btn-primary" href="/start">New scene</a>'
            '<a class="btn" href="/listings/new">Use a scene you have</a>') in empty
    assert "start its scene, then make a listing of it" in words(empty)
    running = pages.listing_manage_page(a_listing(), csrf="c", wc=wc, link="https://s/l/x",
                                        view=job_view(status="running", result_file=None, step=2),
                                        viewer=None, new_enquiries=0)
    assert "The scene is running (step 2 of 5). The listing shows the details now and the 3D tour once it's ready." in words(running)
    # What a listing shows keeps its name.
    assert "Each listing is one link with a home's 3D tour" in words(empty)
    public = listing_pages(a_listing(), [])["listing, public"]
    assert '<h2 id="viewer-label">3D tour</h2>' in public


def test_no_signed_in_page_or_message_keeps_an_old_name() -> None:
    built = {**every_page(), **listing_pages(a_listing(), [an_enquiry()]),
             "listing, no rooms": pages.listing_manage_page(
                 Listing(listing_id=LISTING_ID, account="judges", job_id=JOB, state="live", details=DETAILS),
                 csrf="c", wc=website_config(), link="https://s/l/x", view=job_view(),
                 viewer=pages.Viewer("https://b/x.sog", None), new_enquiries=0)}
    for name, html in built.items():
        text = words(html)
        for old in OLD_NAMES:
            assert old not in text, f"{name}: {old}"
        if name in ("stage", "landing", "landing, nothing shown", "listing, public"):
            continue            # public pages, where a tour is the Tour mode or a listing's
        assert "tour" not in without_tour_phrases(text).lower(), name
    assert "Scenes are generated estimates of a place, not measurements." in words(built["jobs"])
    for path in ("app/handler.py", "app/static/app.js", "app/static/public.js", "app/shares.py",
                 "app/website_start.py", "app/statuses.py", "app/limits.py"):
        source = (REPO_ROOT / path).read_text(encoding="utf-8")
        for old in OLD_NAMES:
            assert old not in source, f"{path}: {old}"
    assert '"Pick one of your own scenes."' in (REPO_ROOT / "app" / "handler.py").read_text(encoding="utf-8")


def test_the_docs_use_the_same_names() -> None:
    splattr = (REPO_ROOT / "docs" / "splattr.md").read_text(encoding="utf-8")
    for line in ("Scenes, New scene and the job's page", "made from one of the account's own scenes",
                 "start its scene on **New scene**", "A listing can only use a scene its own account started."):
        assert line in splattr, line
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    assert "Finished scenes can be downloaded" in readme
    for text in (splattr, readme, (REPO_ROOT / "docs" / "aws-setup.md").read_text(encoding="utf-8")):
        for old in OLD_NAMES:
            assert old not in text, old


# Feature: site-redesign, Property 6: for any jobs, no signed-in page calls a job's result a tour

@settings(max_examples=100, deadline=None)
@given(views, share_states, st.booleans(), st.booleans())
def test_property_6_no_signed_in_page_calls_a_jobs_result_a_tour(jobs, share, owner, sample) -> None:
    wc = website_config()
    built = [pages.job_list_page(jobs, csrf="c", owner=owner), start(sample=sample),
             pages.listings_page([], csrf="c"),
             pages.listing_new_page(jobs, csrf="c", wc=wc, job_id=jobs[0].job_id if jobs else None)]
    built += [pages.result_page(view, csrf="c", poll_seconds=20, viewer=None, download=True,
                                share=share if view.result_file else None, listing=True)
              for view in jobs]
    built += [pages.listing_manage_page(a_listing(), csrf="c", wc=wc, link="https://s/l/x", view=view,
                                        viewer=None, new_enquiries=0) for view in jobs]
    for html in built:
        text = words(html)
        assert "tour" not in without_tour_phrases(text).lower()
        assert ">Scenes</a>" in html and ">New scene</a>" in html
    for html in built[:2]:                  # the job list and the start page never say it at all
        assert "tour" not in words(html).lower()
