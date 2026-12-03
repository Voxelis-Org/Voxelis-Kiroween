# The 3D viewer

A web viewer for one finished job's splat. It opens `out/clean.sog`, or `out/train.ply` when the job has no clean copy, and starts at the job's first camera in `out/cameras.json`, with up pointing up.

The camera moves with the PlayCanvas engine's own camera controls, `scripts/esm/camera-controls.mjs` from the engine's v2.24.3 release. It starts in orbit mode, turning around the middle of the scene, so the room can be seen from every side like a dollhouse. The **Walk** button, beside the **Tour** button, switches to walk mode, which looks around from where the camera stands, and back.

- **Laptop:** a left drag orbits, or looks around in walk mode. A right drag, or a left drag with Shift held, pans. The wheel (or a trackpad pinch) zooms. WASD or the arrow keys move, Q and E go down and up, Shift moves twice as fast and Ctrl half as fast. A double-click focuses on the point under it. The **Tour** button starts and ends the tour, and Space pauses it.
- **Phone:** one finger orbits, two fingers pan, a pinch zooms and a double tap focuses on the point under it. In walk mode, the engine's two on-screen joysticks appear under your thumbs: the one on the left half of the screen moves and the one on the right turns. The **Tour** button starts and ends the tour.

Until the splat is on screen, a loading screen shows how much of the file has arrived, as a bar, a percentage and megabytes. With no `Content-Length` from the host, it shows only the megabytes and a sliding bar. Once the download is complete, it says the splat is unpacking while the engine decodes it.

## Modes

The full-window stage, on a showcase entry's page and the public site's Lantern Room, has three modes in its top bar, and one runs at a time: **Explore** (look around and walk with the controls below), **Tour** (the walk-through) and **Play** (Pumpkin smash). Starting one ends the one that was on: the tour stops where it is, or the game ends and puts the room back, and the controls take the camera from wherever it was left. A tour that reaches its end, or a game left from its score sheet, is Explore again. A scene with no tour or no game has no button for it. `modes.js` holds the switch, with no engine, so the tests run it in Node.

`?mode=explore`, `?mode=tour` or `?mode=play` on a showcase page opens that mode after the first click, whose words say which: "Click to explore", "Click to start the tour" or "Click to play". Anything else is Explore, and the old `?play` is Play. The public site's Lantern Room takes `?mode=` too, and `#explore`, `#tour` and `#play`. Splattr's landing page shows the featured showcase entry with two buttons, **Take the tour** (`?mode=tour`) and **Play Pumpkin smash** (`?mode=play`).

## The tour

The **Tour** walks through the room from stop to stop. It never replays the filming. `stops.js` holds all of it, with no engine, so the tests run it in Node.

- **The stops:** a showcase entry's own, which its owner adds on the job's page (name the view, **Add tour stop**) and orders in the showcase manager, or a listing's named rooms. With none, the viewer picks them from the filmed cameras the first time the tour plays. A camera's view is a candidate only when all four hold: the median distance to what it sees, over a fan of 15 rays to the first solid cube of the walls grid, is at least half the median over all cameras; its height is in the middle 60% of the cameras' heights; it looks within 25° of level; and its heading is within 10° of both neighbouring picks', so it isn't in a fast turn. From the candidates, 8 equal sectors of heading each give the one whose nearest quarter of the view is furthest away, so a wide view of the room beats one with a wall close by. A sector with no candidate gives no stop. An automatic stop looks level or a little down, never up at the ceiling, and they're named View 1, View 2 and on.
- **The order:** the stops make one loop, the quickest walk round them all, starting at the one nearest the first camera: every order for 8 stops or fewer, nearest neighbour and 2-opt above that. An owner's stops keep the owner's order.
- **Between stops:** A* finds a way through the walls grid's open cubes (the grid the game builds from the splat, built once for both), keeping near eye height and off the walls. Its corners are cut wherever the straight line stays open, and a smooth curve goes through what's left. Every point of the curve, and every line between them, is checked open, and a curve that isn't falls back to the straight cuts. A stop that no way through the open cubes reaches, like one saved outside the room, is a cut. Without a grid, every leg is straight.
- **Walking:** a leg goes at the filmed-path tour's pace, a scene length every 8 s (about 0.6 m/s for a room 5 m across), speeding up over its first 0.6 s and slowing over its last, and it turns towards the next stop's view on the way, never faster than 30° a second. At each stop it holds 3 s, with the stop's name in the tour's bar. From wherever the camera is, it first glides to the first stop, and after one loop it ends back at the first stop and the stage goes back to Explore.
- **Its controls:** the tour's bar along the bottom shows the stop it's at or walking to and its number, with Previous, Pause, Next and End. On a laptop Space pauses and carries on, ← and → go to the previous and next stop, and Esc ends it. A drag looks around without stopping it, and 1.5 s after the last drag the view eases back. Moving (WASD, ↑ ↓, Q or E), the wheel, a pinch, a right or Shift drag, a double-click or the **Walk** button ends the tour and gives the camera to the controls where the tour left it.

`tour.js` keeps the filmed path, which haunted mode's ghost and Pumpkin smash still use.

## Getting around

`navigate.js` sets the engine's camera controls up for a splat. Distances are in scene lengths, the diagonal of the camera centres' box (with no cameras file, the diameter of the splat's box), because COLMAP's scale is arbitrary.

- **Orbit mode** turns around a point straight ahead of the camera, as far ahead as the middle of the scene: the centre of the camera centres' box, or with no cameras file the centre of the splat's box. So the starting camera stays exactly where the phone was, and the room turns around its middle. A camera looking away from the middle turns around a point 0.1 scene lengths ahead instead. The wheel and a pinch zoom between 0.01 and 10 scene lengths from the point.
- **Walk mode** turns the view in place. On a laptop the wheel and a right drag still zoom and pan, so only the left drag changes. On a phone, walk mode is the joysticks only.
- **Moving** with the keys or a joystick goes at 0.4 scene lengths a second, the speed the tour's walk is based on. In orbit mode the keys fly too, and the next left drag orbits again around the point ahead.
- **Focusing:** a double-click or double tap finds the point of the splat under it with the engine's picker, which draws the splat once more at half the canvas's size and reads its depth, counting splats down to 10% opacity. The engine's own 30% missed about 1 spot in 20 inside a filmed room. Orbit mode glides to turn around that point at the same distance, and walk mode turns to face it. Over the background it does nothing.
- **Keys:** the engine's keyboard source listens on the whole window, so the viewer moves its key listeners to pass on only keys pressed while the viewer has the focus, and lets go of every key when the focus leaves it. Keys pressed with Cmd or Alt never move it, because macOS sends no key-up for a key let go while Cmd is held.
- **Handing the camera over:** the controls write the camera every frame. While the tour plays, or while something else borrows the camera (anything in `borrowers` in `viewer.js`, which holds pumpkin smash), the controls still read their input, so their counts of held keys, buttons and fingers stay right, but the viewer puts the camera where the tour or the borrower wants it. A borrower's round gets the viewer's old drag, pinch, wheel and WASD handling from `controls.js`, which moves the viewer's view for its own movement to build on. When the camera comes back, the controls pick up in the visitor's mode from wherever it was left, turning around the point ahead.

## Haunted mode

A Halloween easter egg, off by default and never saved. Press H while the viewer has focus, or tap the Voxelis logo in the top left three times within a second, to turn it on or off. It dims the room, with a cold vignette at the edges, and sends a faint ghost along the filmed path (`tour.js`) at the tour's pace, looping. The ghost starts at the point of the path nearest the middle of the view that's at least 0.3 scene lengths in front of the camera. It's an SVG over the canvas, placed each frame where its point shows on screen, so the splat never hides it. With `prefers-reduced-motion`, it glides without bobbing. A job with no tour has no ghost, but the room still dims.

It's plain HTML, CSS and JavaScript with no build step and no iframe. It runs on the PlayCanvas engine 2.24.3 (MIT), drawn with WebGL 2. Engine 2.11.0 was the first to read the SOG version 2 that splat-transform 3.8.0 writes, 2.11.1 to 2.11.7 fixed it, and 2.24.0 added reading each file's anti-aliasing flag. The engine also reads SOG version 3, but not the old version 3 layout of splat-transform 3.11.0 and 3.11.1, so if splat-transform ever moves past 3.8.0, skip those two.

## Pumpkin smash

A Halloween game that runs on any scene with a filmed path, hosted by Wisp the ghost. How to fit it to a new scene is in [docs/pumpkin-smash.md](../../docs/pumpkin-smash.md), and its rules for a later chat in [.kiro/steering/pumpkin-smash.md](../../.kiro/steering/pumpkin-smash.md).

- **The opening:** the **Pumpkin smash** button (or **Play** on the full-window stage, or P) stops the tour, turns haunted mode off and dims the room. Wisp floats in and a haunted paper unrolls: a torn, softly glowing parchment that sways a little. It's level 1's rules page: Wisp's lines from `audio/lines.json` appear on it one at a time in ink at reading speed, each with its subtitle along the bottom, then that level's rules, worked out from its settings (`levelRules` in `smash-rules.js`), and how to play. Its buttons are **Start**, **Skip** (everything at once) and **Sound on/off**. With `prefers-reduced-motion` the paper doesn't sway and every line shows at once.
- **The levels:** Start gives a 3-2-1, then three levels from `game/rounds.json`, each adding to the one before. Level 1 is the chase the first game had: pumpkins float about the room, notice you only once you can see them, glow hotter with an angry face and come after you round the walls at your eye height, and a smashed one comes back somewhere else, away from you, a moment later. A chasing pumpkin catches you only after it's been on screen for 0.4 s, never from under or behind the view: out of view it holds back, just out of reach, until you turn to face it. Level 2 adds pumpkins that hop between spots and a tighter candy supply. Level 3 adds glowing lanterns that take two hits and a rare golden pumpkin (+5 s, double points). A pumpkin that catches you costs a point, with a soft orange glow at the edges of the view, and the score never goes below 0. Before levels 2 and 3 the paper comes back with that level's rules page and waits for **Start**, and the mouse comes free to press it. A scene's layout can change any level: the IMG_0653 room's has still pumpkins, then hoppers, then lanterns and gold, and nothing chases you.
- **Scoring:** a pumpkin scores 1 and a lantern 3. Smashes within 1.5 s of each other build a combo that multiplies the points, up to 5. Each round has a limited number of candy corn, and a candy bowl, clicked or walked into, fills it up again and is empty for a few seconds.
- **The throw:** on a laptop the candy corn always leaves the crosshair in the middle of the screen, a ring with a dot at the aim point, shown all through a round, with the mouse locked or free. On a phone it leaves the point you tap. It flies on an arc that rises above the aim and comes down where it was aimed, for 0.2 to 0.55 s by its length. A hit counts only inside the target's real shape as drawn: a pumpkin is a radius wide and 0.7 of a radius high each way, a lantern a quarter of its size wide and half of it high. A burst's pieces near the camera are drawn smaller, so none fills the view.
- **The end:** the paper comes back as the score sheet: the score, 0 to 3 stars from the whole game's score (none for 0, one for any points, 25 for two, 50 for three), each level's smashes, catches and points, and the best score in this browser (`localStorage`), while Wisp says one of 3 end lines. **Play again** or **Back to exploring**.
- **Laptop controls:** the mouse is locked to the view while a round runs, so moving it looks around, and a click throws at the crosshair. WASD walk, Space jumps, G flies (Q and E go down and up), V shows you over your shoulder, and M mutes. Esc frees the mouse and pauses; Esc again, or End smash, ends the game and puts the room back. Where the browser won't lock the mouse, a drag looks around and a click still throws at the crosshair.
- **Phone controls:** drag to look, tap to throw where you tap, and pinch to move.
- **Where things go:** a scene's Layout (`game/lantern-room.json` for the Lantern Room, or a showcase entry's own) lists pumpkin spots with their surface normals, candy bowl spots, where Wisp floats in from, where a game starts, the play bounds, blocks the player can't walk into (beds and tables) and a floor plane the player walks on. A pumpkin sits one radius out from its spot along the normal. With no Layout, the spots come from `smash-place.js`: near the filmed path, short of the first wall and spread out, and the game starts, looking level, at the point of the filmed path that sees furthest before any splats.
- **Wisp** lives on the page, never in the scene, so a throw can never reach it. There's no shooting, no guns and no killing: you throw candy corn and smash pumpkins.
- **Walls and light:** the splat's centres are counted into a grid of cubes, and a cube with enough splats in it is solid, leaving out floaters and fog; outside the grid is open. You bump into walls, a candy corn stops at the first one, and gravity holds you to the floor. A body that ends up inside something walks straight out of it, and one held still for half a second with a move key down slips free, so you're never stuck. A jump pressed up to 0.15 s early, or just after stepping off a bump, still happens, and fog overhead doesn't stop it. The room is dimmed and lit through the engine's `gsplatModifyVS` chunk with steady orange light from every pumpkin, no flicker and no flash: a pumpkin's light fades in as it appears and out over half a second once it's smashed, and the room warms only slowly as you get fired up.
- **Shapes and sound:** the pumpkins, lanterns, bowls, candy corn, bursts and your body are made in code as instanced meshes. The sounds are three 8-bit sound effects from Marcos Mendes's [8bit-SFX-Library](https://github.com/iamdevmarcos/8bit-SFX-Library) (MIT, `audio/SFX-LICENSE.txt`), unmodified and played through Web Audio: `laser-3.wav` for a throw (higher and quieter for a hop), `explode-3.wav` for a smash (higher for a lantern's glass, lower for a catch) and `collect-3.wav` for a candy bowl. They load on the Play click, not with the page. There's no recorded voice: Wisp's lines are words on the paper.

## Files

| File | What it is |
|---|---|
| `viewer.js` | `mountViewer(container, sources, options)`: the engine, the canvas, loading, the buttons and the input. `options.settings` is a showcase entry's settings, and the handle it returns plays the tour or the game and gives the camera's view |
| `motion.js` | Whether the camera moved since the last frame, from its world transform. Every frame's end checks it and a moving camera asks for the next frame, for drags, keys, the tour, walk mode and game rounds alike. The canvas keeps one resolution, at most 1.5 pixels per CSS pixel, and changes size only when its container does: resizing a WebGL canvas clears its picture, so a lower resolution while moving blurred the view and flashed it at every stop |
| `settings.js` | A showcase entry's settings from its `settings.json`, checked and clamped: the horizontal field of view, the start view, full screen, tour, haunted mode, move speed, Pumpkin smash and its layout |
| `stage.js`, `stage-controls.js`, `stage.css` | The full-window stage for laptops: the top bar with the three modes that hides after 3 seconds, "Click to explore", full screen with WebKit's fallback, F and the help. `stage-controls.js` holds its pure parts |
| `modes.js` | The stage's three modes, one at a time, and the mode a page's `?mode=` asks for |
| `stage-page.js` | A public showcase entry's page, `/showcase/<job id>`: reads its settings and opens the stage |
| `wisp.svg` | Wisp, Pumpkin smash's ghost and the public site's mascot |
| `params.js` | Which files to load, from a URL parameter or from data attributes |
| `cameras.js` | Reads `out/cameras.json` and works out the starting camera, the middle of the scene and every camera in the viewer's frame |
| `navigate.js` | The engine's camera controls set up for a splat: orbit and walk mode, the orbit's point, focusing, keeping the keys inside the viewer, double taps, the joysticks' places and who drives the camera |
| `controls.js` | Turning, zooming and walking by hand, for the tour's looking around and for anything that borrows the camera |
| `stops.js` | The tour: the automatic stops from the cameras, their loop, the way between stops through the walls grid, and the player that walks it |
| `tour.js` | The filmed path from the cameras, which haunted mode and Pumpkin smash use, and its own player |
| `haunt.js` | Haunted mode: the dimming, the ghost and the logo's three taps |
| `smash.js` | Pumpkin smash: its button, the light, the meshes, the mouse lock, input, and the round on screen |
| `smash-play.js` | Pumpkin smash's motion: the throw and what it reaches, the pieces' gravity, spin and fading, the pools, and the light |
| `smash-rules.js` | Pumpkin smash's rules: the three levels, countdown, clock, the chase, respawns, catches, score, combo, candy and bowls, lanterns' two hits, the golden pumpkin, stars and the local best, from `game/rounds.json` |
| `smash-layout.js` | Where things go: a scene's Layout read and checked, spots for a scene with none, dealing spots, hops and the play bounds |
| `smash-story.js` | Wisp, the haunted paper with each level's rules page, the subtitles, the countdown and the score sheet |
| `game/rounds.json`, `game/lantern-room.json`, `game/img0653-room.json` | The round settings for every scene, the Lantern Room's Layout, and the IMG_0653 room's, to paste into its showcase entry |
| `audio/lines.json` | Wisp's lines, the paper's words |
| `smash-place.js` | The grid of open and solid space from the splat's centres, without floaters and fog, and where pumpkins and lanterns go |
| `smash-physics.js` | Your body bumping into walls, standing, stepping, jumping and flying, the pumpkins' chase, line of sight, mouse look and the camera over your shoulder |
| `smash-human.js` | The person you play, made in code, and their walk, jump, flight and throw |
| `smash-meshes.js` | The pumpkin's wedges, stem and face, the candy corn, the sweet, the sparkle, the lantern and its shards, made in code |
| `smash-sound.js`, `audio/*.wav`, `audio/SFX-LICENSE.txt` | The throw, hop, smash, lantern, caught and bowl sounds: three MIT sound files played through Web Audio, and their licence |
| `smash.css` | Pumpkin smash's score, fury bar, clock, mute button, crosshair, pause and end panels. `smash.js` links it from beside itself |
| `loading.js` | The loading screen's percentage and megabytes |
| `embed.js` | Starts a viewer in every element with a `data-splat-url`, for the website |
| `page.js`, `index.html` | The standalone page, for testing on a laptop |
| `viewer.css` | Styles only `.splat-viewer`, what's inside it and the standalone page, and pumpkin smash's button |
| `package.json` | Only tells Node that these `.js` files are ES modules, for the tests. No dependencies |
| `vendor/playcanvas.min.mjs`, `vendor/camera-controls.mjs`, `vendor/PLAYCANVAS-LICENSE.txt` | The engine, its camera controls script and their licence. Git ignores `vendor/`: `scripts/fetch_viewer_engine.py` downloads them, and points the camera controls' import of `'playcanvas'` at `./playcanvas.min.mjs` as it writes them |

The tests are in `tests/viewer/*.test.mjs`, which `tests/test_viewer.py` runs with Node's built-in test runner. They need no npm package.

## On a laptop

```
uv run python scripts/fetch_viewer_engine.py
uv run python -m http.server 8000 --bind 127.0.0.1
```

Then open `http://127.0.0.1:8000/app/viewer/?url=/data/jobs/<job id>/out/` from the repo root. A URL ending in `/` is a job's `out/` folder: the viewer tries `clean.sog`, then `train.ply`, and reads `cameras.json` beside them. `?url=` can also name one `.sog` or `.ply` file, and `&cameras=` a cameras file. A signed link signs only its own file, so with a signed splat link and no `&cameras=`, the viewer frames the splat from outside without the cameras. The standalone page has the same Content-Security-Policy as below in a `<meta>` tag, so a laptop test also tests the policy.

## What it needs from the website

The website does all of this: its handler serves the files under `/viewer/`, and under `/shared/<token>/viewer/` for a share link, and its result page fills the Viewer_Slot.

### Its files

The website serves these from the bundle, read into `Deps.static` like `app.js`:

| Route | File | Content-Type |
|---|---|---|
| `GET /viewer/viewer.css`, `/viewer/smash.css` | the same names in `app/viewer/` | `text/css; charset=utf-8` |
| `GET /viewer/embed.js` | `app/viewer/embed.js` | `text/javascript; charset=utf-8` |
| `GET /viewer/viewer.js`, `/viewer/params.js`, `/viewer/cameras.js`, `/viewer/navigate.js`, `/viewer/controls.js`, `/viewer/tour.js`, `/viewer/haunt.js`, `/viewer/loading.js`, `/viewer/smash.js`, `/viewer/smash-play.js`, `/viewer/smash-place.js`, `/viewer/smash-meshes.js`, `/viewer/smash-sound.js`, `/viewer/smash-physics.js`, `/viewer/smash-human.js`, `/viewer/modes.js`, `/viewer/stops.js` | the same names in `app/viewer/` | `text/javascript; charset=utf-8` |
| `GET /viewer/vendor/playcanvas.min.mjs` | the engine, 2,895,086 bytes | `text/javascript; charset=utf-8` |
| `GET /viewer/vendor/camera-controls.mjs` | the engine's camera controls, 32,599 bytes as written | `text/javascript; charset=utf-8` |
| `GET /viewer/vendor/PLAYCANVAS-LICENSE.txt` | the MIT licence of the engine and its scripts, which its terms ask us to keep with them | `text/plain; charset=utf-8` |

- The scripts are ES modules, and browsers refuse a module with any other Content-Type under `nosniff`. They import each other by relative path, so they must sit side by side under `/viewer/`, with the engine and its camera controls under `/viewer/vendor/`.
- `index.html` and `page.js` are only for the laptop. The website doesn't need to serve them.
- Every other file here is in `VIEWER_FILES` in `app/handler.py`, which serves them under `/viewer/` and `/shared/<token>/viewer/`. `tests/test_viewer.py` checks that every file a viewer module imports or links is in it.
- **The engine isn't in git**, so the Deploy_Command's `git archive` doesn't have it. After extracting `app/` into the build folder, the deploy runs `python3.11 scripts/fetch_viewer_engine.py --into <build>/app/viewer/vendor` from the same commit. It uses only the standard library, and it checks all three files against their pinned sha256, and the camera controls again as written, so a commit still always builds the same bundle bytes.
- A Lambda function URL answers at most 6 MB. The engine is 2.9 MB, about 3.9 MB once base64-encoded, so it fits. Sending it gzipped, 0.75 MB, is faster on a phone when the request's `Accept-Encoding` allows it.
- `Cache-Control: no-store` would send the 2.9 MB engine again with every Result_Page. The viewer's files hold no Account data, so something like `Cache-Control: private, max-age=3600` suits them.

### The Content-Security-Policy

The website's policy plus two sources:

```text
default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' blob:; worker-src blob:; connect-src 'self' <s3_origin>; form-action 'self'; frame-ancestors 'none'; base-uri 'none'
```

- `worker-src blob:`: the engine sorts the splats in a Web Worker that it starts from a `blob:` URL. Without `worker-src`, browsers fall back to `script-src 'self'`, which blocks it. Tested in Chrome: the worker is refused and nothing is drawn.
- `img-src blob:`: Safari on WebGL decodes the `.sog`'s WebP images through a `blob:` URL in an `<img>`. Chrome and Firefox use `createImageBitmap` and don't need it. This comes from the engine's source and hasn't been tested in Safari yet.
- `connect-src 'self' <s3_origin>` is already the website's. The viewer fetches the splat and `cameras.json` from the job bucket with `fetch()`, and nothing else.
- There's no inline script or style, no `eval` and no WebAssembly, so nothing else is needed. The engine sets the canvas's size through `element.style`, and the viewer moves the loading bar, the ghost and walk mode's joysticks the same way, which the policy doesn't block. The ghost's SVG is built with `createElementNS`, with no `style` attributes. Pumpkin smash adds a `<link>` to `smash.css` on our own origin, which `style-src 'self'` allows, and Web Audio needs nothing from the policy.
- No import map: the engine's camera controls import it as `'playcanvas'`, which a browser resolves only through an import map, and an import map is an inline `<script>`, which `script-src 'self'` blocks. So the fetch step points that import at `./playcanvas.min.mjs`. The viewer imports the engine as `./vendor/playcanvas.min.mjs`, the same URL, so the browser loads it once and the controls share its classes.

### The job bucket's CORS

The viewer reads the bucket from the website's origin, so the bucket's CORS needs a second rule beside `website-part-uploads`:

```yaml
- Id: website-viewer-reads
  AllowedMethods: [GET, HEAD]
  AllowedOrigins:
    - !Join ["", ["https://", !Select [2, !Split ["/", !GetAtt WebsiteFunctionUrl.FunctionUrl]]]]
```

It needs no `AllowedHeaders`, because the viewer's requests set no header of their own, and no `ExposedHeaders`, because `Content-Length`, which the loading percentage reads, is always exposed. The viewer sends no cookies to the bucket.

### How the Result_Page starts it

For a Done or Done with warnings Job with a Result_File, the Viewer_Slot gets the viewer's element after its heading, and the page loads the stylesheet and `embed.js`:

```html
<link rel="stylesheet" href="/viewer/viewer.css">
...
<section id="viewer-slot" aria-labelledby="viewer-label">
  <h2 id="viewer-label">3D viewer</h2>
  <div class="splat-viewer" data-splat-url="{esc(splat link)}" data-cameras-url="{esc(cameras link)}"></div>
</section>
<script type="module" src="/viewer/embed.js"></script>
```

- `data-splat-url` is a Presigned_Link that signs `get_object` for the Result_File: `out/clean.sog`, or `out/train.ply` when there's no clean copy, which is what `result_file` already picks. The viewer reads the file type from the link's path, so the link must end in `.sog` or `.ply` before its query string. A link to `/jobs/<id>/download` won't do, because its path has no extension.
- `data-cameras-url` is a second Presigned_Link, for `out/cameras.json`. Leave the attribute out when the Job has no `out/cameras.json`, or when `out/reports/cameras.json` doesn't say done. The viewer then frames the splat from outside.
- `esc()` both values, as every value on a page is: a signed link holds `&`.
- The links only need to last until the page has started the downloads, because S3 checks a link's expiry when a request starts. The Download_Links' expiry is enough.
- The website design makes links only for the Result_File. These two GET links widen that rule, and its property test, to the Result_File and `out/cameras.json` of the same Jobs: the Account's held job or a Showcase_Entry.
- The viewer draws only while it's on screen. It keeps the keyboard to itself only while it has focus, which it takes on the first tap or click.
- A Job with no Result_File gets no viewer element, and so no viewer.

### A listing's rooms

A listing's page (docs/splattr.md) adds two attributes, and its named rooms are its tour's stops. `data-rooms` is a JSON list of `{ "name", "view" }`, each view `{ position, yaw, pitch }` in degrees as `currentView()` gives it, and becomes a **Jump to** row of buttons under the viewer that call the handle's `goToView(view)`: it stops the tour and gives the camera to the controls at that view. On the owner's page `data-rooms-url` adds a box to name the room the camera is in, which posts `{ name, view }` there with the page's CSRF token. A listing's settings set `ghosts` to false, so H and the logo taps leave haunted mode off.

## Phones

- It draws with WebGL 2, with no anti-aliasing, at no more than 1.5 device pixels per CSS pixel on a touch screen (2 with a mouse), and only while it's on screen.
- The `.sog` is the phone copy. A `train.ply` of a `quality` job can hold 3,000,000 splats, about 700 MB, too much for a phone, so the website should show the PLY only when there's no clean copy, as `result_file` does.
- The canvas has `touch-action: none`, so a drag or a pinch moves the camera, not the page.
- The engine's controls read the Gamepad API every frame, which some browsers give only to https pages and localhost. On a phone trying a laptop's copy over plain http, the viewer gives the controls an empty list of gamepads, so they still work.
