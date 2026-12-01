# Design: showcase and game

## Routes (app/handler.py)

A new route kind, `public`, sits beside `open` and `shared`. A public route runs with no Session and no CSRF (it is GET only).

| Route | What it answers |
|---|---|
| `GET /showcase` | the public list of shown entries, or the empty page |
| `GET /showcase/featured` | 302 to the featured Public_Entry, or to the Lantern Room on the Site |
| `GET /showcase/{job_id}` | the full-window viewer page |
| `GET /showcase/{job_id}/clean.sog` | 302 to a presigned link, `Cache-Control: public, max-age=showcase_cache_seconds` |
| `GET /showcase/{job_id}/cameras.json` | 302 to a presigned link |
| `GET /showcase/{job_id}/settings.json` | the entry's checked settings and Layout as JSON |
| `GET /showcase/{job_id}/viewer/{file}` | a file of `VIEWER_FILES`, as `shared_static` serves it |

`_public_entry` reads the entry with one `table_get` and refuses it unless `shown` is true. The page and the scene files also check the Job's status with `job_view` and that `clean.sog` is in `out/`. A presigned link's lifetime is `showcase_link_seconds`, and the `clean.sog` redirect may be cached for `showcase_cache_seconds`, which the config check keeps below it.

The owner's routes are `page` routes under `/owner/showcase`: the manager (GET), add (POST), save one entry (POST), remove (POST) and `POST /api/showcase/{job_id}/view` for "Use this view" (a `script` route with the CSRF header). Each one checks `session.account in showcase_owners` first and refuses with 403.

## Data (app/showcase.py)

The entry item `showcase` / `job#<id>` keeps `title`, `licence`, `credit`, `added_at`, and gains `shown` (bool, absent means hidden), `order` (int), `featured` (bool) and `settings` and `layout` (JSON text). `check_settings` and `check_layout` validate an owner's input against `[website]` limits and give readable errors. Marking an entry featured clears the flag on the others.

## Viewer (app/viewer/)

- `mountViewer(container, sources, options)` takes `options.settings` (fov, startView, tour, haunted, moveSpeed, smash) and `options.layout`, and returns a handle: `destroy`, `toggleTour`, `playGame`, `currentView`, `onChange`.
- `cameras.js` gains `horizontalFov` and `verticalFov(h, width, height)`. The viewer recomputes the vertical field of view on every resize, so the horizontal one stays put.
- `settings.js` clamps the entry's settings in the browser (pure, tested).
- `stage.js` is the full-window page: the top bar, "Click to explore", full screen with the webkit fallback, F and Esc, the 3-second hide. The showcase page and the Site's Lantern Room both use it.

## Game (app/viewer/smash-*.js)

- `smash-rules.js` (pure): the 3 levels (the chase first, then hoppers, then lanterns and gold), clock, respawns, catches, score, combo, candy, bowls, golden bonus, lantern hits, stars and the local best.
- `smash-layout.js` (pure): checks a Layout and turns it into spots; with none, it asks `smash-place.js` for spots near the camera path.
- `smash-story.js` (DOM): Wisp, the haunted paper, the voice lines with subtitles, countdown, Wisp between rounds, and the score sheet.
- `smash.js` keeps the engine parts (meshes, light, throws, bursts, walking) and runs the rules.
- `game/rounds.json` holds the round settings and `game/lantern-room.json` the Lantern Room's Layout.

## Voice

`audio/lines.json` maps a line id to its text and file. `scripts/make_voice.py` copies files from `.voice/` or calls Sarvam once per line. The viewer plays a clip with an `Audio` element after the Play click; without the file it shows the words for a time based on their length.

## Site

`site/index.html` is the landing page. `site/demo.js` opens the Lantern Room in `stage.js` for both Explore and Play. `scripts/stage_site.sh` copies every viewer module, `game/`, `audio/`, `_headers` and `_redirects`.
