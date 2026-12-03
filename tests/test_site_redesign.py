"""The site redesign spec (.kiro/specs/site-redesign): the start page's two choices and its filming
tips, checked against the pipeline's own words."""

from __future__ import annotations

import re

from hypothesis import given, settings
from hypothesis import strategies as st

from app import pages
from tests.website_helpers import REPO_ROOT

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
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", body))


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
