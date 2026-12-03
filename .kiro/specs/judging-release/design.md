# Design: judging release

Built in one chat on `release/judging`, after the merges of `fix/match-reference`, `feat/splattr` (#30) and `feat/wisp-voice`. `splatpipe/`, `cloud/start.py` and `cloud/runner.py` stay exactly as `fix/match-reference` has them, so nothing here touches the pipeline.

## Modes (Req 1)

`app/viewer/modes.js` is pure, so Node tests it:

- `modeFromSearch(search)`: `'explore'`, `'tour'` or `'play'` from `?mode=`, `'play'` for the old `?play`, `'explore'` for anything else.
- `createModeSwitch({ start, stop })`: one Mode at a time. `switchTo(next)` calls `stop(current)` and then `start(next)`, and does nothing when `next` is already on. `ended(mode)` is for a Mode that ends on its own, like a tour that finishes or a game left from its score sheet: the switch goes back to Explore without calling `stop`.

`stage.js` puts the three buttons in one group in the top bar, each with `aria-pressed`. The viewer's handle gains `startTour()`, `stopTour()`, `stopGame()` (the game's own `finish()`, which restores the room light and hands the camera back), and `onChange` tells the Stage when a Mode ended on its own. The camera hand-over uses the viewer's existing `cameraDriver`: whatever stops leaves `view` where it was, and the next Mode starts from that `view`.

The landing page (`pages.landing_page`) gets the featured entry, and its tile has the two buttons. `/showcase/featured` keeps its redirect.

## Owner_Stops (Req 2.2)

An entry's item gains `tour_stops`, JSON text of `[{ "name", "view" }]`. `app/showcase.py`:

- `check_stop(raw, wc)`: a name of 1 to `showcase_stop_name_chars` with no control characters, and a view as `check_view` takes it.
- `add_stop`, `move_stop` and `remove_stop`, each one conditional update of the entry, at most `showcase_max_stops` Stops.

Routes, each behind the owner check and CSRF like the other owner routes:

| Route | What it does |
|---|---|
| `POST /api/showcase/{job_id}/stops` | adds `{ name, view }` from the owner's viewer on the job's page |
| `POST /owner/showcase/{job_id}/stops` | the manager's Up, Down and Remove: fields `stop` (its index) and `action` |

The job's page, for an owner of a shown or hidden entry, gets `data-stops-url`. `embed.js` turns it into the listing rooms' "name this view and save it" box, with its own words. `settings.json` gains `tour_stops`, `[]` when there are none, so the public page needs no new route.

## Auto_Stops and the tour (Req 2.3 to 2.7)

`app/viewer/stops.js` is pure, so Node tests it. Everything is in the viewer's frame, from `viewerPoses(cameras)` in pick order:

- `viewDepths(grid, poses, fov, reach)`: each camera's median distance to what it sees, the median of `openDepth` over a fan of rays across its field of view.
- `candidateStops(poses, depths)`: the four rules of Req 2.3. The middle 60% of heights runs from the 20th to the 80th percentile. Level is a pitch within 25 degrees. A fast turn is a heading change of more than `FAST_TURN` degrees to either neighbouring pick.
- `pickStops(poses, candidates, depths, count = 8)`: `count` equal sectors of heading, starting at the deepest candidate's, and in each the candidate that sees furthest. An empty sector gives no Stop.
- `loopOrder(points)`: the shortest closed walk through the Stops, starting at the one nearest the first camera; every order for 8 or fewer, nearest neighbour and 2-opt above that.
- `planLeg(grid, from, to)`: A* over the Walls_Grid's open cubes, then the corners cut wherever the straight line stays open, then a smooth curve through what's left. Every sample of the curve is checked open; a leg that can't stay open keeps the A* cubes' middles. Without a grid, a straight line.
- `createStopTour(stops, legs, options)`: the player. It glides from wherever the view is to the first Stop, holds `HOLD_SECONDS` (3) at each Stop with its name, and walks each leg at the tour's walking pace (a scene length every `PACE_SECONDS`), eased in and out, turning at most `TURN_SPEED` degrees a second. `pause`, `resume`, `next`, `previous`, `step(dt, view)` and `stop`. After one loop it stops at the first Stop and ends.

The viewer builds the Walls_Grid once, with the game's own `buildWallsGrid` (moved from `smash.js` to `smash-place.js` so the tour and the game share it), when the tour or the game first needs it. The tour's bar shows the Stop's name and its number, and Previous, Pause, Next and End. Space pauses, the left and right arrows go to the previous and next Stop, Esc ends the tour; a drag looks around and eases back, as the filmed-path tour did. `tour.js` keeps the filmed path, which the game and haunted mode still use.

## Pumpkin smash in the IMG_0653 room (Req 3)

Step one is a headless Chrome session over the local stage with the IMG_0653 splat and cameras, which plays each round and saves screenshots under `data/shots/`. The problems it shows decide the code changes, which stay in the game's own files and the Room_Layout.

- The Room_Layout, `app/viewer/game/img0653-room.json`, has pumpkin spots with normals on both beds, the table, the floor by the door and the window sill, two bowls on the floor in corners, `wisp` at the balcony door, a `start`, `bounds` around the room, and `blocks`, boxes the player can't enter, for the beds. Its `rounds` make level 1 still pumpkins, level 2 hoppers and level 3 lanterns and a golden pumpkin. The spots come from the Walls_Grid and the splat's centres on this laptop, read with a small script under `data/`, and each is checked to sit on solid cubes with open cubes above it and an open line from the play area.
- `check_layout` on the website takes the `radius`, `start` and `blocks` fields the viewer reads, so the layout can be pasted into the showcase manager.
- The body keeps out of `blocks` and `bounds` as it keeps out of solid cubes.
- A throw flies from just under the crosshair on an arc to where the crosshair's ray meets the first pumpkin or the first solid cube. A hit uses the pumpkin's drawn radius, a lantern's drawn size, with nothing added.

## Sample video (Req 4)

`[website]` gains `sample_video_key` (empty, or a key under `samples/` ending in `.mov` or `.mp4`) and `sample_link_seconds` (300).

| Route | What it does |
|---|---|
| `GET /start/sample` | a page route: 303 to a presigned GET of the Sample with its file name, for `sample_link_seconds`; the 404 page when the key is empty or the Sample isn't there |
| `POST /api/jobs/sample` | a script route: `website_start.start_sample` with the chosen preset |

`start_sample` runs the same steps as `start` from an Upload: the Stop_Time and preset, the image gate, `check_video` over range reads of the Sample, the Job_Record, the machine choice, the Reservation, then `launch_job`, which calls the spend guard before `place_inputs` copies the Sample with `s3_copy`. A Reservation from the Sample has no Upload item to mark, so `take` writes three items and `give_back` has no Upload to free. The job item records `source: sample`.

The Start page has a small panel with the two actions; the start button uses the chosen preset and goes to the new job's page. WebsitePolicy gains two statements, `ListSamples` (`s3:ListBucket` with prefix `samples/*`) and `ReadSamples` (`s3:GetObject` on `samples/*`). Its Description stays word for word, since a new Description replaces a managed policy.

## Correctness properties

1. For any list of poses and depths, every Auto_Stop meets all four rules of Req 2.3, and there are at most `count` of them.
2. For any set of Stops, `loopOrder` visits each one exactly once.
3. For any Walls_Grid and two open points that A* joins, every sample of `planLeg`'s path is in an open cube.
4. For any sequence of `switchTo` calls, at most one Mode is on and `stop` ran for each Mode before the next started.
5. For any preset and limits, a Sample start that's refused leaves the Limit_Counters as they were, and one that passes holds exactly one Reservation.
