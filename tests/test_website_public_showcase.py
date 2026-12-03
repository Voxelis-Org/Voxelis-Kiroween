"""The public showcase and the owners' showcase manager, end to end over the fake: what a visitor
with no sign-in sees, that a hidden or unfinished entry and every other file stays private, the
redirects to presigned links and their cache headers, and that only an owner with a valid CSRF_Token
changes anything."""

from __future__ import annotations

import base64
import json
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from app import pages
from app.handler import handle
from app.showcase import changed_stops, check_layout, check_settings, check_stop, settings_of
from cloud.errors import CloudError
from tests.website_helpers import JOB_ID, event, json_body, seed_job, sign_in_as, website, website_config

OTHER = "20261202-120000-fedcba"


@pytest.fixture
def deps(tmp_path: Path):
    deps = website(tmp_path)
    deps.static.update({"/viewer/stage-page.js": b"export {};", "/viewer/stage.css": b".stage{}",
                        "/viewer/audio/lines.json": b'{"version": 2, "lines": []}'})
    seed_job(deps, account="judges")
    return deps


def call(deps, method: str, path: str, **kwargs) -> dict:
    return handle(event(method, path, **kwargs), deps, deps.clock())


def text(answer: dict) -> str:
    raw = answer.get("body", "")
    return base64.b64decode(raw).decode() if answer["isBase64Encoded"] else raw


def put_entry(deps, job_id: str = JOB_ID, **fields) -> None:
    item = {"pk": "showcase", "sk": f"job#{job_id}", "title": "Old mill", "licence": "cc-by",
            "credit": "Ada, example.org", "added_at": 1}
    item.update(fields)
    deps.aws.items[("showcase", f"job#{job_id}")] = item


def entry_item(deps, job_id: str = JOB_ID) -> dict:
    return deps.aws.items[("showcase", f"job#{job_id}")]


def assert_404(answer: dict) -> None:
    assert answer["statusCode"] == 404 and text(answer) == pages.not_found_page()
    assert "amazonaws" not in answer["headers"]["Content-Security-Policy"]


SCENE_PATHS = ["", "/clean.sog", "/cameras.json", "/settings.json", "/viewer/viewer.js"]


# What a visitor sees

def test_an_empty_showcase_says_so_and_featured_goes_to_the_showcase(deps) -> None:
    answer = call(deps, "GET", "/showcase")
    assert answer["statusCode"] == 200 and "No rooms are shown yet." in text(answer)
    assert 'href="/">Splattr\'s homepage</a>' in text(answer)
    assert "voxelis.in/#" not in text(answer) and "Lantern Room" not in text(answer)
    for query in ("", "mode=tour", "mode=play", "mode=x"):
        featured = call(deps, "GET", "/showcase/featured", query=query)
        assert featured["statusCode"] == 302 and featured["headers"]["Location"] == "/showcase"


def test_an_entry_from_before_this_change_starts_hidden(deps) -> None:
    put_entry(deps)                                  # no "shown", as every entry today
    assert JOB_ID not in text(call(deps, "GET", "/showcase"))
    for tail in SCENE_PATHS:
        assert_404(call(deps, "GET", f"/showcase/{JOB_ID}{tail}"))
    assert not any(op == "s3_download_link" for op, _ in deps.aws.calls)


def test_a_shown_entry_is_public_with_its_viewer_and_scene_files(deps) -> None:
    put_entry(deps, shown=True)
    listing = text(call(deps, "GET", "/showcase"))
    assert f'<a class="tile-link" href="/showcase/{JOB_ID}">' in listing and "Old mill" in listing
    page = call(deps, "GET", f"/showcase/{JOB_ID}")
    html = text(page)
    assert page["statusCode"] == 200
    assert f'data-splat-url="/showcase/{JOB_ID}/clean.sog"' in html
    assert f'data-cameras-url="/showcase/{JOB_ID}/cameras.json"' in html
    assert f'data-settings-url="/showcase/{JOB_ID}/settings.json"' in html
    assert 'data-credit="Footage: Ada, example.org, CC BY"' in html
    policy = page["headers"]["Content-Security-Policy"]
    assert "worker-src blob:" in policy and "media-src" not in policy
    assert "https://voxelis-kiroween-jobs-fake.s3.us-east-1.amazonaws.com" in policy
    assert "/download" not in html and "/jobs/" not in html and "csrf" not in html


def test_the_splat_and_cameras_are_redirects_to_presigned_links(deps) -> None:
    put_entry(deps, shown=True)
    splat = call(deps, "GET", f"/showcase/{JOB_ID}/clean.sog")
    assert splat["statusCode"] == 302 and splat["body"] == ""
    assert splat["headers"]["Cache-Control"] == "public, max-age=900"
    link = deps.aws.links[splat["headers"]["Location"]]
    assert link.key == f"jobs/{JOB_ID}/out/clean.sog" and link.filename is None
    assert (link.expires - deps.aws.now).total_seconds() == 3600
    cameras = call(deps, "GET", f"/showcase/{JOB_ID}/cameras.json")
    assert cameras["statusCode"] == 302 and cameras["headers"]["Cache-Control"] == "no-store"
    assert deps.aws.links[cameras["headers"]["Location"]].key == f"jobs/{JOB_ID}/out/cameras.json"


NOTE = 'data-note="Laptop logos removed by hand after training"'


def linked_keys(deps) -> set[str]:
    return {link.key for link in deps.aws.links.values()}


def test_a_showcase_copy_takes_clean_sogs_place_on_the_public_page_only(deps) -> None:
    seed_job(deps, account="judges", files=("clean.sog", "cameras.json", "showcase.sog"))
    put_entry(deps, shown=True)
    page = text(call(deps, "GET", f"/showcase/{JOB_ID}"))
    assert NOTE in page and f'data-splat-url="/showcase/{JOB_ID}/clean.sog"' in page
    splat = call(deps, "GET", f"/showcase/{JOB_ID}/clean.sog")
    assert splat["statusCode"] == 302
    assert deps.aws.links[splat["headers"]["Location"]].key == f"jobs/{JOB_ID}/out/showcase.sog"
    # The job's own page, viewer and download keep the pipeline's clean.sog, with no note.
    deps.aws.links.clear()
    cookies, _ = sign_in_as(deps, "judges")
    result = text(call(deps, "GET", f"/jobs/{JOB_ID}", cookies=cookies))
    assert "Laptop logos" not in result
    download = call(deps, "GET", f"/jobs/{JOB_ID}/download", cookies=cookies)
    assert deps.aws.links[download["headers"]["Location"]].key == f"jobs/{JOB_ID}/out/clean.sog"
    assert f"jobs/{JOB_ID}/out/showcase.sog" not in linked_keys(deps)


def test_without_a_copy_the_public_page_serves_clean_sog_with_no_note(deps) -> None:
    put_entry(deps, shown=True)
    assert "data-note" not in text(call(deps, "GET", f"/showcase/{JOB_ID}"))
    splat = call(deps, "GET", f"/showcase/{JOB_ID}/clean.sog")
    assert deps.aws.links[splat["headers"]["Location"]].key == f"jobs/{JOB_ID}/out/clean.sog"


def test_a_showcase_copy_never_makes_an_entry_public_on_its_own(deps) -> None:
    seed_job(deps, account="judges", files=("clean.sog", "cameras.json", "showcase.sog"))
    put_entry(deps)                                            # hidden
    for tail in SCENE_PATHS:
        assert_404(call(deps, "GET", f"/showcase/{JOB_ID}{tail}"))
    seed_job(deps, OTHER, account="judges", files=("train.ply", "cameras.json", "showcase.sog"))
    put_entry(deps, OTHER, shown=True)                         # shown, but no clean.sog
    for tail in SCENE_PATHS[:-1]:
        assert_404(call(deps, "GET", f"/showcase/{OTHER}{tail}"))
    # The copy has no public address of its own.
    put_entry(deps, shown=True)
    copy = call(deps, "GET", f"/showcase/{JOB_ID}/showcase.sog")
    assert copy["statusCode"] in (303, 404)
    assert copy["headers"].get("Location") in (None, "/signin")
    assert not any(op == "s3_download_link" for op, _ in deps.aws.calls)


def test_the_manager_says_which_file_each_entry_serves(deps) -> None:
    seed_job(deps, account="judges", files=("clean.sog", "cameras.json", "showcase.sog"))
    seed_job(deps, OTHER, account="judges")
    third = "20261203-120000-aaaaaa"
    seed_job(deps, third, account="judges", status=None, files=("train.ply",), reports=())
    for job_id in (JOB_ID, OTHER, third):
        put_entry(deps, job_id, shown=True)
    cookies, _ = owner(deps)
    page = text(call(deps, "GET", "/owner/showcase", cookies=cookies))
    lines = {job_id: page.split(f'id="e{job_id}-splat">', 1)[1].split("</p>", 1)[0]
             for job_id in (JOB_ID, OTHER, third)}
    assert lines[JOB_ID].startswith("Splat: out/showcase.sog, edited by hand.")
    assert "Laptop logos removed by hand after training" in lines[JOB_ID]
    assert lines[OTHER].startswith("Splat: out/clean.sog, as the pipeline made it.")
    assert lines[third].startswith("Not public yet")


def test_the_settings_are_the_defaults_until_the_owner_sets_them(deps) -> None:
    put_entry(deps, shown=True)
    data = json_body(call(deps, "GET", f"/showcase/{JOB_ID}/settings.json"))
    assert data == {"fov": 100, "start_view": None, "fullscreen": True, "tour": True,
                    "haunted": False, "move_speed": 100, "smash": True, "layout": None,
                    "tour_stops": []}


def test_the_viewer_files_and_wisps_lines_are_public_only_beside_a_shown_entry(deps) -> None:
    put_entry(deps, shown=True)
    module = call(deps, "GET", f"/showcase/{JOB_ID}/viewer/stage-page.js")
    assert module["statusCode"] == 200 and module["headers"]["Cache-Control"] == "public, max-age=3600"
    lines = call(deps, "GET", f"/showcase/{JOB_ID}/viewer/audio/lines.json")
    assert lines["statusCode"] == 200 and lines["headers"]["Content-Type"] == "application/json"
    # The game's three sound effects and their licence are served beside a shown entry.
    from app.handler import load_static
    from tests.website_helpers import REPO_ROOT
    bundle = load_static(REPO_ROOT)
    for name in ("laser-3.wav", "explode-3.wav", "collect-3.wav", "SFX-LICENSE.txt"):
        deps.static[f"/viewer/audio/{name}"] = bundle[f"/viewer/audio/{name}"]
        answer = call(deps, "GET", f"/showcase/{JOB_ID}/viewer/audio/{name}")
        assert answer["statusCode"] == 200, name
    wav = call(deps, "GET", f"/showcase/{JOB_ID}/viewer/audio/laser-3.wav")
    assert wav["headers"]["Content-Type"] == "audio/wav"
    # There's no voice: no clip is served, even one put in the bundle.
    deps.static["/viewer/audio/intro_1.mp3"] = b"ID3" + b"\x00" * 2000
    for bad in ("audio/../handler.py", "audio/intro_1.mp3", "audio/missing.mp3", "README.md",
                "page.js"):
        assert call(deps, "GET", f"/showcase/{JOB_ID}/viewer/{bad}")["statusCode"] == 404, bad
    assert_404(call(deps, "GET", f"/showcase/{OTHER}/viewer/stage-page.js"))


def test_only_a_finished_job_with_a_clean_sog_is_public(deps) -> None:
    seed_job(deps, OTHER, account="judges", status="failed", files=("clean.sog",))
    put_entry(deps, OTHER, shown=True)
    for tail in SCENE_PATHS[:-1]:
        assert_404(call(deps, "GET", f"/showcase/{OTHER}{tail}"))
    third = "20261203-120000-aaaaaa"
    seed_job(deps, third, account="judges", files=("train.ply", "cameras.json"))
    put_entry(deps, third, shown=True)
    for tail in SCENE_PATHS[:-1]:
        assert_404(call(deps, "GET", f"/showcase/{third}{tail}"))
    assert not any(op == "s3_download_link" for op, _ in deps.aws.calls)


def test_the_rest_of_a_shown_job_stays_private(deps) -> None:
    put_entry(deps, shown=True)
    for path in (f"/showcase/{JOB_ID}/clean.ply", f"/showcase/{JOB_ID}/train.ply",
                 f"/showcase/{JOB_ID}/download", f"/jobs/{JOB_ID}", f"/jobs/{JOB_ID}/download",
                 f"/showcase/{JOB_ID}/out/job.json", f"/showcase/{JOB_ID}/../{OTHER}"):
        answer = call(deps, "GET", path)
        assert answer["statusCode"] in (303, 404), path
        assert answer["headers"].get("Location") in (None, "/signin"), path
    assert not any(op == "s3_download_link" for op, _ in deps.aws.calls)


def test_featured_opens_the_featured_shown_entry(deps) -> None:
    put_entry(deps, shown=True, featured=True)
    answer = call(deps, "GET", "/showcase/featured")
    assert answer["statusCode"] == 302 and answer["headers"]["Location"] == f"/showcase/{JOB_ID}"
    # The public site's hero links here with the mode to open in, which goes along.
    for mode in ("explore", "tour", "play"):
        moved = call(deps, "GET", "/showcase/featured", query=f"mode={mode}")
        assert moved["headers"]["Location"] == f"/showcase/{JOB_ID}?mode={mode}"
    for odd in ("mode=evil", "mode=play%26x%3D1", "mode=https://example.org", "play"):
        assert call(deps, "GET", "/showcase/featured", query=odd)["headers"]["Location"] == f"/showcase/{JOB_ID}"
    # A featured entry that's hidden isn't public: the showcase itself, whatever the mode.
    put_entry(deps, shown=False, featured=True)
    for query in ("", "mode=play", "mode=x"):
        assert call(deps, "GET", "/showcase/featured", query=query)["headers"]["Location"] == "/showcase"


def test_the_landing_pages_hero_opens_the_featured_rooms_tour_and_game(deps) -> None:
    tour = 'href="/showcase/featured?mode=tour">Walk through a real room</a>'
    landing = text(call(deps, "GET", "/"))
    assert tour not in landing and 'href="/showcase">See the showcase</a>' in landing   # nothing shown
    put_entry(deps, shown=True)
    landing = text(call(deps, "GET", "/"))
    assert "Real rooms." in landing and tour not in landing              # shown, not featured
    put_entry(deps, shown=True, featured=True)
    landing = text(call(deps, "GET", "/"))
    assert tour in landing
    assert 'href="/showcase/featured?mode=play">Play in it</a>' in landing
    assert 'href="/signin">Scan your own place</a>' in landing
    # This job has no poster among the viewer's files, so the hero has no picture.
    assert "hero-poster" not in landing and "<img" not in landing


def test_the_showcase_rooms_poster_is_served_beside_its_public_page(deps) -> None:
    from app.handler import load_static
    from app.pages import SHOWCASE_ROOM
    from tests.website_helpers import REPO_ROOT
    room = SHOWCASE_ROOM.job_id
    poster = f"/showcase/{room}/viewer/posters/{room}.webp"
    deps.static[f"/viewer/posters/{room}.webp"] = load_static(REPO_ROOT)[f"/viewer/posters/{room}.webp"]
    seed_job(deps, room, account="judges")
    assert_404(call(deps, "GET", poster))                    # no entry: no poster
    put_entry(deps, room, shown=True, featured=True, title="Showcase Room")
    answer = call(deps, "GET", poster)
    assert answer["statusCode"] == 200 and answer["headers"]["Content-Type"] == "image/webp"
    assert answer["headers"]["Cache-Control"] == "public, max-age=3600"
    landing = text(call(deps, "GET", "/"))
    assert (f'<a class="hero-poster" href="/showcase/featured?mode=tour" '
            'aria-label="Walk through Showcase Room in 3D">'
            f'<img src="{poster}" width="1200" height="900"') in landing
    assert "This room: a <b>2-minute</b> phone video" in landing
    assert "img-src 'self'" in call(deps, "GET", "/")["headers"]["Content-Security-Policy"]
    put_entry(deps, room, shown=False, featured=True, title="Showcase Room")
    assert_404(call(deps, "GET", poster))                    # hidden: no poster
    assert "hero-poster" not in text(call(deps, "GET", "/"))


def test_shown_entries_are_listed_in_their_order(deps) -> None:
    seed_job(deps, OTHER, account="judges")
    put_entry(deps, JOB_ID, shown=True, order=2, title="Second")
    put_entry(deps, OTHER, shown=True, order=1, title="First")
    listing = text(call(deps, "GET", "/showcase"))
    assert listing.index("First") < listing.index("Second")


# The owners' manager

def owner(deps) -> tuple[dict, str]:
    return sign_in_as(deps, "samarth")


def form(csrf: str, **fields: str) -> str:
    from urllib.parse import urlencode
    return urlencode({"csrf": csrf, **fields})


SAVE = {"title": "Old mill", "licence": "cc-by", "credit": "Ada, example.org", "order": "0",
        "fov": "100", "move_speed": "100", "fullscreen": "on", "tour": "on", "smash": "on"}


def test_the_manager_works_with_zero_entries(deps) -> None:
    cookies, _ = owner(deps)
    page = call(deps, "GET", "/owner/showcase", cookies=cookies)
    assert page["statusCode"] == 200 and "Nothing in the showcase yet." in text(page)
    jobs = text(call(deps, "GET", "/jobs", cookies=cookies))
    assert 'href="/owner/showcase">Manage the showcase</a>' in jobs


def test_anyone_else_gets_403_and_changes_nothing(deps) -> None:
    put_entry(deps)
    before = dict(entry_item(deps))
    cookies, csrf = sign_in_as(deps, "judges")
    assert "Manage the showcase" not in text(call(deps, "GET", "/jobs", cookies=cookies))
    assert call(deps, "GET", "/owner/showcase", cookies=cookies)["statusCode"] == 403
    for path, body in (("/owner/showcase", form(csrf, job_id=OTHER, title="x", licence="own")),
                       (f"/owner/showcase/{JOB_ID}", form(csrf, **SAVE, shown="on")),
                       (f"/owner/showcase/{JOB_ID}/remove", form(csrf))):
        assert call(deps, "POST", path, cookies=cookies, body=body)["statusCode"] == 403, path
    view = call(deps, "POST", f"/api/showcase/{JOB_ID}/view", cookies=cookies,
                headers={"x-csrf-token": csrf}, body=json.dumps({"position": [0, 0, 0], "yaw": 0,
                                                                  "pitch": 0}))
    assert view["statusCode"] == 403 and json_body(view)["error"] == "forbidden"
    assert entry_item(deps) == before


def test_an_owner_post_needs_the_csrf_token_and_a_sign_in(deps) -> None:
    put_entry(deps)
    cookies, csrf = owner(deps)
    bad = call(deps, "POST", f"/owner/showcase/{JOB_ID}", cookies=cookies,
               body=form("wrong", **SAVE, shown="on"))
    assert bad["statusCode"] == 403 and "shown" not in entry_item(deps)
    signed_out = call(deps, "POST", f"/owner/showcase/{JOB_ID}", body=form(csrf, **SAVE, shown="on"))
    assert signed_out["statusCode"] == 303 and signed_out["headers"]["Location"] == "/signin"
    no_header = call(deps, "POST", f"/api/showcase/{JOB_ID}/view", cookies=cookies,
                     body=json.dumps({"position": [0, 0, 0], "yaw": 0, "pitch": 0}))
    assert no_header["statusCode"] == 403 and "settings" not in entry_item(deps)


def test_the_owner_adds_shows_features_and_removes(deps) -> None:
    seed_job(deps, OTHER, account="judges")
    cookies, csrf = owner(deps)
    added = call(deps, "POST", "/owner/showcase", cookies=cookies,
                 body=form(csrf, job_id=JOB_ID, title="Old mill", licence="own"))
    assert added["statusCode"] == 303 and entry_item(deps)["title"] == "Old mill"
    assert "shown" not in entry_item(deps)            # added hidden
    put_entry(deps, OTHER, featured=True, shown=True)
    saved = call(deps, "POST", f"/owner/showcase/{JOB_ID}", cookies=cookies,
                 body=form(csrf, **{**SAVE, "fov": "110", "order": "3"}, shown="on", featured="on",
                           haunted="on"))
    assert saved["statusCode"] == 303
    item = entry_item(deps)
    assert item["shown"] is True and item["featured"] is True and item["order"] == 3
    assert entry_item(deps, OTHER)["featured"] is False      # one featured at a time
    assert json.loads(item["settings"])["fov"] == 110 and json.loads(item["settings"])["haunted"]
    assert call(deps, "GET", "/showcase/featured")["headers"]["Location"] == f"/showcase/{JOB_ID}"
    removed = call(deps, "POST", f"/owner/showcase/{JOB_ID}/remove", cookies=cookies, body=form(csrf))
    assert removed["statusCode"] == 303 and ("showcase", f"job#{JOB_ID}") not in deps.aws.items
    assert call(deps, "POST", f"/owner/showcase/{JOB_ID}/remove", cookies=cookies,
                body=form(csrf))["statusCode"] == 404


@pytest.mark.parametrize(("changes", "words"), [
    ({"fov": "59"}, "field of view"), ({"fov": "121"}, "field of view"), ({"fov": "x"}, "field of view"),
    ({"move_speed": "401"}, "move speed"), ({"order": "-1"}, "order"),
    ({"licence": "cc-by-sa", "credit": ""}, "credit"), ({"title": ""}, "title"),
    ({"layout": "{"}, "json"), ({"layout": '{"pumpkins": []}'}, "pumpkins"),
    ({"layout": '{"pumpkins": [{"position": [0, 0, 0]}]}'}, "normal"),
    ({"layout": '{"pumpkins": [{"position": [0,0,0], "normal": [0,1,0]}], "guns": 1}'}, "know"),
])
def test_a_bad_save_is_refused_with_a_readable_message(deps, changes, words) -> None:
    put_entry(deps)
    before = dict(entry_item(deps))
    cookies, csrf = owner(deps)
    answer = call(deps, "POST", f"/owner/showcase/{JOB_ID}", cookies=cookies,
                  body=form(csrf, **{**SAVE, **changes}))
    assert answer["statusCode"] == 400 and words in text(answer).lower().replace("&#x27;", "'")
    assert entry_item(deps) == before


def test_a_layout_is_saved_and_served_with_the_settings(deps) -> None:
    put_entry(deps, shown=True)
    cookies, csrf = owner(deps)
    layout = {"version": 1, "pumpkins": [{"position": [1, 0, 2], "normal": [0, 1, 0]}],
              "bowls": [{"position": [0, 0, 1]}], "wisp": [0, 1, 0],
              "bounds": {"min": [-3, 0, -3], "max": [3, 2, 3]}}
    saved = call(deps, "POST", f"/owner/showcase/{JOB_ID}", cookies=cookies,
                 body=form(csrf, **SAVE, shown="on", layout=json.dumps(layout)))
    assert saved["statusCode"] == 303
    assert json_body(call(deps, "GET", f"/showcase/{JOB_ID}/settings.json"))["layout"] == layout
    call(deps, "POST", f"/owner/showcase/{JOB_ID}", cookies=cookies,
         body=form(csrf, **SAVE, shown="on", layout=""))
    assert "layout" not in entry_item(deps)


def test_use_this_view_saves_the_start_view(deps) -> None:
    put_entry(deps, shown=True)
    cookies, csrf = owner(deps)
    result = text(call(deps, "GET", f"/jobs/{JOB_ID}", cookies=cookies))
    assert f'data-use-view-url="/api/showcase/{JOB_ID}/view"' in result and "data-settings=" in result
    view = {"position": [1.5, 2, -3], "yaw": 45, "pitch": -10}
    answer = call(deps, "POST", f"/api/showcase/{JOB_ID}/view", cookies=cookies,
                  headers={"x-csrf-token": csrf}, body=json.dumps(view))
    assert answer["statusCode"] == 200 and json_body(answer) == {"ok": True}
    data = json_body(call(deps, "GET", f"/showcase/{JOB_ID}/settings.json"))
    assert data["start_view"] == {"position": [1.5, 2.0, -3.0], "yaw": 45.0, "pitch": -10.0}
    bad = call(deps, "POST", f"/api/showcase/{JOB_ID}/view", cookies=cookies,
               headers={"x-csrf-token": csrf}, body=json.dumps({**view, "pitch": 91}))
    assert bad["statusCode"] == 400
    judges, _ = sign_in_as(deps, "judges")
    assert "data-use-view-url" not in text(call(deps, "GET", f"/jobs/{JOB_ID}", cookies=judges))


def test_the_cloudshell_command_still_adds_and_the_manager_lists_it(deps) -> None:
    import io

    from app.showcase_command import showcase_main
    from tests.website_helpers import REAL_CONFIG, T0
    out = io.StringIO()
    code = showcase_main(["add", JOB_ID, "--title", "From CloudShell", "--licence", "own"],
                         environ={"AWS_EXECUTION_ENV": "CloudShell"}, make_aws=lambda region: deps.aws,
                         out=out, config_path=REAL_CONFIG, now=T0)
    assert code == 0 and "hidden" in out.getvalue()
    cookies, _ = owner(deps)
    page = text(call(deps, "GET", "/owner/showcase", cookies=cookies))
    assert "From CloudShell" in page and "Hidden" in page


# Tour stops

VIEW = {"position": [1, 2, 3], "yaw": 30, "pitch": -5}
STOP = {"name": "By the window", "view": VIEW}


def add_stop(deps, cookies: dict, csrf: str, stop: object) -> dict:
    return call(deps, "POST", f"/api/showcase/{JOB_ID}/stops", cookies=cookies,
                headers={"x-csrf-token": csrf}, body=json.dumps(stop))


def stop_names(deps) -> list[str]:
    return [stop["name"] for stop in json.loads(entry_item(deps).get("tour_stops", "[]"))]


def test_the_owner_adds_tour_stops_on_the_job_page_and_they_are_served_in_order(deps) -> None:
    put_entry(deps, shown=True)
    cookies, csrf = owner(deps)
    result = text(call(deps, "GET", f"/jobs/{JOB_ID}", cookies=cookies))
    assert f'data-stops-url="/api/showcase/{JOB_ID}/stops"' in result
    for name in ("Door", "By the window"):
        answer = add_stop(deps, cookies, csrf, {**STOP, "name": f"  {name} "})
        assert answer["statusCode"] == 200 and json_body(answer) == {"ok": True, "name": name}
    data = json_body(call(deps, "GET", f"/showcase/{JOB_ID}/settings.json"))
    assert [stop["name"] for stop in data["tour_stops"]] == ["Door", "By the window"]
    assert data["tour_stops"][0]["view"] == {"position": [1.0, 2.0, 3.0], "yaw": 30.0, "pitch": -5.0}
    # The owner's preview on the job's page tours the same stops.
    result = text(call(deps, "GET", f"/jobs/{JOB_ID}", cookies=cookies))
    assert "&quot;tour_stops&quot;:[{&quot;name&quot;:&quot;Door&quot;" in result
    judges, _ = sign_in_as(deps, "judges")
    assert "data-stops-url" not in text(call(deps, "GET", f"/jobs/{JOB_ID}", cookies=judges))


def test_a_stop_needs_the_owner_a_sign_in_and_the_csrf_token(deps) -> None:
    put_entry(deps, shown=True, tour_stops=json.dumps([STOP]))
    before = dict(entry_item(deps))
    cookies, csrf = sign_in_as(deps, "judges")
    refused = add_stop(deps, cookies, csrf, STOP)
    assert refused["statusCode"] == 403 and json_body(refused)["error"] == "forbidden"
    assert call(deps, "POST", f"/owner/showcase/{JOB_ID}/stops", cookies=cookies,
                body=form(csrf, stop="0", action="remove"))["statusCode"] == 403
    owner_cookies, owner_csrf = owner(deps)
    assert call(deps, "POST", f"/api/showcase/{JOB_ID}/stops", cookies=owner_cookies,
                body=json.dumps(STOP))["statusCode"] == 403
    assert call(deps, "POST", f"/owner/showcase/{JOB_ID}/stops", cookies=owner_cookies,
                body=form("wrong", stop="0", action="remove"))["statusCode"] == 403
    signed_out = call(deps, "POST", f"/owner/showcase/{JOB_ID}/stops",
                      body=form(owner_csrf, stop="0", action="remove"))
    assert signed_out["statusCode"] == 303 and signed_out["headers"]["Location"] == "/signin"
    assert call(deps, "POST", f"/api/showcase/{JOB_ID}/stops", headers={"x-csrf-token": owner_csrf},
                body=json.dumps(STOP))["statusCode"] in (401, 403)
    assert entry_item(deps) == before
    assert add_stop(deps, owner_cookies, owner_csrf, STOP)["statusCode"] == 200


@pytest.mark.parametrize(("stop", "words"), [
    ({**STOP, "name": ""}, "name"), ({**STOP, "name": "   "}, "name"),
    ({**STOP, "name": "x" * 41}, "name"), ({**STOP, "name": "a\x07b"}, "name"), ({"view": VIEW}, "name"),
    ({**STOP, "view": {"position": [0, 0], "yaw": 0, "pitch": 0}}, "view"),
    ({**STOP, "view": {"position": [0, 0, 0], "yaw": 0, "pitch": 91}}, "view"),
    ({"name": "Door"}, "view"), (["Door"], "understood"),
])
def test_a_bad_stop_is_refused_with_a_readable_message(deps, stop, words) -> None:
    put_entry(deps, shown=True)
    before = dict(entry_item(deps))
    cookies, csrf = owner(deps)
    answer = add_stop(deps, cookies, csrf, stop)
    assert answer["statusCode"] == 400 and words in json_body(answer)["message"].lower()
    assert entry_item(deps) == before


def test_an_entry_holds_at_most_its_limit_of_stops(deps) -> None:
    assert website_config().showcase_max_stops == 12
    put_entry(deps, shown=True)
    cookies, csrf = owner(deps)
    for n in range(12):
        assert add_stop(deps, cookies, csrf, {**STOP, "name": f"Stop {n}"})["statusCode"] == 200
    full = add_stop(deps, cookies, csrf, {**STOP, "name": "One more"})
    assert full["statusCode"] == 400 and "at most 12 tour stops" in json_body(full)["message"]
    assert len(stop_names(deps)) == 12


def test_the_manager_moves_and_removes_stops(deps) -> None:
    put_entry(deps, shown=True, tour_stops=json.dumps([{"name": n, "view": VIEW} for n in "ABC"]))
    cookies, csrf = owner(deps)
    page = text(call(deps, "GET", "/owner/showcase", cookies=cookies))
    assert page.count(f'action="/owner/showcase/{JOB_ID}/stops"') == 3 and "1. A" in page

    def act(index: int, action: str) -> dict:
        return call(deps, "POST", f"/owner/showcase/{JOB_ID}/stops", cookies=cookies,
                    body=form(csrf, stop=str(index), action=action))

    moved = act(2, "up")
    assert moved["statusCode"] == 303 and moved["headers"]["Location"] == f"/owner/showcase#entry-{JOB_ID}"
    assert stop_names(deps) == ["A", "C", "B"]
    assert act(0, "down")["statusCode"] == 303 and stop_names(deps) == ["C", "A", "B"]
    assert act(0, "up")["statusCode"] == 303 and stop_names(deps) == ["C", "A", "B"]
    assert act(1, "remove")["statusCode"] == 303 and stop_names(deps) == ["C", "B"]
    assert act(5, "remove")["statusCode"] == 400 and act(0, "sideways")["statusCode"] == 400
    assert stop_names(deps) == ["C", "B"]
    act(0, "remove")
    act(0, "remove")
    assert "tour_stops" not in entry_item(deps)
    assert json_body(call(deps, "GET", f"/showcase/{JOB_ID}/settings.json"))["tour_stops"] == []
    assert "No tour stops yet" in text(call(deps, "GET", "/owner/showcase", cookies=cookies))


def test_a_stored_stop_that_no_longer_reads_is_left_out(deps) -> None:
    stored = [STOP, {"name": "", "view": VIEW}, {"name": "Bad", "view": {"position": [0]}}, "x"]
    put_entry(deps, shown=True, tour_stops=json.dumps(stored))
    data = json_body(call(deps, "GET", f"/showcase/{JOB_ID}/settings.json"))
    assert [stop["name"] for stop in data["tour_stops"]] == ["By the window"]
    put_entry(deps, shown=True, tour_stops="not json")
    assert json_body(call(deps, "GET", f"/showcase/{JOB_ID}/settings.json"))["tour_stops"] == []


@settings(max_examples=200, deadline=None)
@given(st.integers(0, 12), st.lists(st.tuples(st.integers(-1, 14), st.sampled_from(["up", "down", "remove"])),
                                    max_size=30))
def test_property_moves_and_removes_keep_every_stop_not_removed_once_each(count, actions) -> None:
    names = [f"S{n}" for n in range(count)]
    stops = [{"name": name, "view": VIEW} for name in names]
    removed = []
    for index, action in actions:
        if not 0 <= index < len(stops):
            with pytest.raises(CloudError):
                changed_stops(stops, index, action)
            continue
        if action == "remove":
            removed.append(stops[index]["name"])
        stops = changed_stops(stops, index, action)
    kept = [stop["name"] for stop in stops]
    assert len(set(kept)) == len(kept)
    assert sorted(kept + removed) == sorted(names)


def test_check_stop_trims_the_name_and_keeps_the_view() -> None:
    wc = website_config()
    assert check_stop({"name": " Door ", "view": VIEW}, wc) == {
        "name": "Door", "view": {"position": [1.0, 2.0, 3.0], "yaw": 30.0, "pitch": -5.0}}
    assert check_stop({"name": "x" * 40, "view": VIEW}, wc)["name"] == "x" * 40


# The checks on their own
def test_check_settings_keeps_the_limits() -> None:
    wc = website_config()
    good = {"fov": 60, "move_speed": 25, "fullscreen": False, "tour": False, "haunted": True,
            "smash": False, "start_view": None}
    assert check_settings(good, wc) == good
    for bad in ({"fov": 121}, {"fov": True}, {"move_speed": 24}, {"tour": "yes"},
                {"start_view": {"position": [0, 0], "yaw": 0, "pitch": 0}},
                {"start_view": {"position": [0, 0, float("nan")], "yaw": 0, "pitch": 0}}):
        with pytest.raises(CloudError):
            check_settings({**good, **bad}, wc)


def test_stored_settings_that_no_longer_fit_fall_back_to_the_defaults() -> None:
    from app.showcase import ShowcaseEntry
    wc = website_config()
    entry = ShowcaseEntry(JOB_ID, "t", "own", None, 0, settings={"fov": 500})
    assert settings_of(entry, wc)["fov"] == 100
    assert settings_of(None, wc)["fullscreen"] is True


def test_the_repos_room_layouts_pass_the_check_as_they_are() -> None:
    wc = website_config()
    root = Path(__file__).resolve().parents[1] / "app" / "viewer" / "game"
    for name in ("img0653-room.json", "lantern-room.json"):
        text = (root / name).read_text(encoding="utf-8")
        assert len(text.encode("utf-8")) <= wc.showcase_layout_max_bytes, name
        assert check_layout(text, wc) == json.loads(text), name


@pytest.mark.parametrize(("field", "value", "words"), [
    ("blocks", [{"min": [1, 0, 0], "max": [0, 0, 0]}], "blocks"),
    ("blocks", [{"min": [0, 0, 0]}], "blocks"),
    ("blocks", "beds", "blocks"),
    ("radius", 0, "radius"),
    ("radius", True, "radius"),
    ("start", {"position": [0, 0], "yaw": 0, "pitch": 0}, "start"),
    ("start", {"position": [0, 0, 0], "yaw": 0, "pitch": 95}, "start"),
    ("rounds", [{"chase": "no"}], "rounds"),
    ("rounds", [{"name": "x" * 41}], "rounds"),
    ("rounds", [{"name": "two\nlines"}], "rounds"),
    ("floor", {"point": [0, 0, 0], "normal": [1, 0, 0]}, "floor"),
    ("floor", {"point": [0, 0], "normal": [0, 1, 0]}, "floor"),
])
def test_check_layout_refuses_bad_blocks_start_radius_and_rounds(field, value, words) -> None:
    spot = {"position": [0, 0, 0], "normal": [0, 1, 0]}
    with pytest.raises(CloudError, match=words):
        check_layout(json.dumps({"pumpkins": [spot], field: value}), website_config())


def test_check_layout_takes_true_or_false_and_a_name_in_rounds() -> None:
    spot = {"position": [0, 0, 0], "normal": [0, 1, 0]}
    rounds = [{"name": "Still pumpkins", "chase": False, "hop_seconds": 0}, {}, {"lanterns": 2}]
    data = {"pumpkins": [spot], "rounds": rounds, "radius": 0.3,
            "start": {"position": [1, 2, 3], "yaw": 10, "pitch": -20},
            "blocks": [{"min": [0, 0, 0], "max": [1, 1, 1]}],
            "floor": {"point": [0, -1, 0], "normal": [-0.1, 1, 0]}}
    assert check_layout(json.dumps(data), website_config()) == data


def test_check_layout_limits_its_size_and_spots() -> None:
    wc = website_config()
    assert check_layout("  ", wc) is None
    spot = {"position": [0, 0, 0], "normal": [0, 1, 0]}
    with pytest.raises(CloudError, match="bytes"):
        check_layout(json.dumps({"pumpkins": [spot], "note": "x" * 20000}), wc)
    with pytest.raises(CloudError, match="spots"):
        check_layout(json.dumps({"pumpkins": [spot] * 65}), wc)
    with pytest.raises(CloudError, match="bounds"):
        check_layout(json.dumps({"pumpkins": [spot], "bounds": {"min": [1, 0, 0], "max": [0, 0, 0]}}), wc)
    assert check_layout(json.dumps({"pumpkins": [spot]}), wc) == {"pumpkins": [spot]}
