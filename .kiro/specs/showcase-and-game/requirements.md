# Requirements: showcase and game

The judges open kiroween.voxelis.in on their laptops on 1 December. This spec makes that site the front door: it links into the app, shows a public showcase that the account owner curates, and turns Pumpkin smash into a game that can be fitted to any scene. It builds on `feat/viewer-controls` (#24) merged with `main`, and replaces #24.

## Terms

- **Site**: the Cloudflare Worker at kiroween.voxelis.in, built from `site/` by `scripts/stage_site.sh`.
- **App**: the AWS website (Lambda function URL) in `app/`.
- **Showcase_Owner**: an Account named in `[website] showcase_owners`.
- **Public_Entry**: a showcase entry that is shown, whose Job finished as done or done with warnings and has `out/clean.sog`.
- **Layout**: a scene's game data in JSON: pumpkin spots with surface normals, candy bowl spots, Wisp's entry point, play bounds, and optional round settings.

## 1. Redirect

1.1 The Site sends `/app`, `/app/*`, `/showcase` and `/showcase/*` to the App's function URL with a 302, through `deploy/cloudflare/_redirects`, staged like `_headers`.

## 2. Public showcase

2.1 These routes answer with no sign-in, as a new route kind `public`: `GET /showcase`, `GET /showcase/featured`, `GET /showcase/{job_id}`, and that page's files: viewer modules, `clean.sog`, `cameras.json` and `settings.json` (the entry's settings and Layout). The route test fails for any other route that needs no sign-in.
2.2 Each `/showcase/{job_id}…` route answers only for a Public_Entry. Anything else gets the plain 404 page. `clean.ply`, `train.ply`, downloads, job pages, uploads and other jobs are never public.
2.3 `clean.sog` and `cameras.json` are redirects to presigned S3 links, as share links serve them, never bytes in the Lambda body. The `clean.sog` redirect carries a long public cache header.
2.4 Public pages get the shared pages' Content-Security-Policy plus `media-src 'self'` for the voice files.
2.5 Entries that exist before this change, and entries the CloudShell command adds, start hidden.
2.6 With no Public_Entry, `/showcase` says the first rooms are on their way and links to the Lantern Room and its game on the Site. `/showcase/featured` with no featured Public_Entry redirects to the Lantern Room.
2.7 A Showcase_Owner gets a showcase manager in the App: add or remove any finished job, show or hide it, set its order, mark one featured, and set title, licence and credit (credit required for CC BY and CC BY-SA), and the settings in 2.8. It works with zero entries. Every owner POST needs sign-in, the owner check and CSRF; anyone else gets 403. The CloudShell command keeps working.
2.8 Per-entry settings, checked on the server and clamped in the viewer: horizontal field of view (default 100, 60 to 120), a start view saved by the owner's "Use this view" button, open in full screen (default on), tour, haunted mode, move speed, Pumpkin smash on or off, and an optional Layout.

## 3. Viewer for laptops

3.1 The showcase page is only the viewer: the canvas fills the window (100vw by 100dvh) under a small top bar (logo, title, credit, Full screen, Tour, Play, Help) that hides after 3 seconds without input.
3.2 "Click to explore" covers the first frame. That click enters real full screen when the entry says so, with the webkit fallback; an iPhone stays full-window. F toggles full screen and Esc leaves it. Keyboard, mouse, trackpad pinch and touch keep working.
3.3 The horizontal field of view stays the same on every window shape.
3.4 The page loads `clean.sog` only, shows progress in MB and caps the pixel ratio at 1.5.

## 4. Landing page

4.1 Dark purple and pumpkin orange, light fog motion, Aarsh's logo and Wisp, an original ghost drawing, as the mascot.
4.2 Buttons: Explore the demo, Play Pumpkin smash, See the showcase (`/showcase`), Make your own (`/app`).
4.3 It says the Lantern Room is procedural and the showcase scenes come from phone videos, keeps How it works and adds Built with Kiro with links.
4.4 Under 1 MB before any 3D loads, works on phones and respects reduced motion. The App's sign-in and showcase pages share the look.

## 5. Pumpkin smash

5.1 After Play (the click that allows sound) the scene dims, Wisp floats in and a haunted paper unrolls. The rules appear on it line by line as Wisp says each one, as real text. Buttons: Start, Skip, Mute. With reduced motion there is no sway and every line shows at once.
5.2 Start gives a 3-2-1 countdown, then 3 levels, each adding to the one before: level 1 is the original chase, with pumpkins that come after you and come back after a smash; level 2 adds pumpkins that hop between spots; level 3 adds lantern pumpkins that need 2 hits and a rare golden pumpkin (+5 s, double points). A pumpkin that catches you costs a point, and the score never goes below 0. The light stays steady, with no flicker or flash.
5.3 Smashes within 1.5 s of each other build a combo. Candy corn is limited per round and candy bowls refill it.
5.4 Wisp pops in between rounds and is never a target. No shooting, guns or killing words.
5.5 The paper comes back as the score sheet: score, 1 to 3 stars from the whole game's score, level breakdown and a local best, while Wisp says one of 3 end lines. Buttons: Play again, Back to exploring.
5.6 Everything scene-specific is data. With no Layout the game places pumpkins near the camera path as `smash-place.js` does. The Lantern Room has a hand-made Layout, and a showcase entry can carry its own.
5.7 `docs/pumpkin-smash.md` and the manual steering file `.kiro/steering/pumpkin-smash.md` tell a later chat how to fit the game to a new scene.

## 6. Voice

6.1 Wisp's lines live in `app/viewer/audio/lines.json`, one clip per line; the text is also the paper's text and the subtitles.
6.2 `scripts/make_voice.py` uses audio from `.voice/` when it's there, and otherwise makes the clips with Sarvam's REST API (`bulbul:v4-flash`, `en-IN`). The key comes only from `SARVAM_API_KEY` or a gitignored `.env`, and is never printed, logged or committed. The browser never calls Sarvam.
6.3 Audio plays only after the Play click, a Mute button silences it, and the words always show.
