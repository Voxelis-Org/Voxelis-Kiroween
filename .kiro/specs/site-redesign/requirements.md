# Requirements: site redesign

Splattr's website leads with what the pipeline makes, then what it's used for, with homes as one use. The New scene page lets a judge with no video start from our sample without scrolling. Every fact and number on a page comes from `docs/devlog.md`, `docs/pipeline.md` or a job's reports. Listings stay Splattr's product for homes.

## Terms

- **Scene**: a finished job's result, the 3D Gaussian splat and its viewer. In the signed-in app a job's result is called a scene.
- **Tour**: the viewer's Tour mode, and what a listing shows. Never a job's result.
- **Showcase_Room**: job `20261203-050448-1f2fc7`, the IMG_0653 room, the featured showcase entry.
- **Sources**: `docs/devlog.md`, `docs/pipeline.md`, and a job's record and reports (`input/job.json`, `out/job.json`, `out/reports/*.json`).
- **Old_Site**: kiroween.voxelis.in, served from `site/` and `deploy/cloudflare/`.
- **Primary button**: a `.btn-primary`.

## Limits on the whole change

L1. No new public route, no new dependency and no web font.
L2. Every existing route and form keeps working, and so does every element id `app/static/app.js` uses.
L3. No page says or implies that home listings weren't the focus.
L4. No page cites the reference run.
L5. Nothing is deployed, no paid job starts, and nothing under `data/` is committed.

## 1. The New scene page

1.1 Two choices sit side by side at the top: "Upload your video" and "Use our sample video". The sample choice has an accent border and a "No video? Start here" badge. With no sample in the bucket, only the upload choice shows.
1.2 Both choices, the quality options and the Start button are visible without scrolling at 1366x768.
1.3 One Start button serves both choices. With the sample chosen it starts the job from the sample through `POST /api/jobs/sample`; otherwise it uploads the chosen file as before.
1.4 The sample's words are "Our sample: a 2-minute walk round one room, filmed on a phone", with a "Download it" link to `GET /start/sample`. They say nothing about sound.
1.5 "How to film" has seven tips, in this order: the wide lens (0.5x), one lens for the whole video and the phone sideways; walk through the place; a few objects in every frame and never a blank wall, floor or ceiling; two or three sides and no close-ups; the ceiling, with the top of the walls in view; slowly and steadily, ending where you started, one or two minutes per room; lights on, people out, screens and logos covered. A tip that disagrees with the Sources is fixed to agree with them.
1.6 The page's intro and the landing page's "What should I film?" answer say the same as the tips in one or two sentences, starting with the wide lens and the objects-in-every-frame rule.
1.7 One line directly above the two choices, in the accent colour, gives the three rules nobody should miss: "Wide lens (0.5x). Walk, don't spin. Keep objects in every frame, never a blank wall."

## 2. The Old_Site's address

2.1 The footer has no link to the Old_Site.
2.2 An empty showcase says no rooms are shown yet and links to Splattr's homepage. `/showcase/featured` with no featured entry redirects to `/showcase`.
2.3 A showcase entry's stage links home to Splattr's homepage. `[website] public_site` is removed when nothing else reads it.
2.4 The README's live address is https://splattr.voxelis.in.
2.5 No page of the app shows the word "Kiroween" or links to kiroween.voxelis.in. `site/` and `deploy/cloudflare/` stay as they are.

## 3. The landing page

3.1 The hero's headline is for any place: "Any place, in 3D.", with the sub "Splattr turns one phone video into a 3D scene. Walk through it, share it with a link, or play a game inside it."
3.2 The hero shows a poster of the featured room that opens its tour on click, when the app has a poster for that entry's job. No public page carries invented listing data.
3.3 The hero's buttons are "Walk through a real room" (`/showcase/featured?mode=tour`), "Play in it" (`?mode=play`) and "Scan your own place" (`/signin`). With nothing featured, the first two give way to "See the showcase".
3.4 Under the hero, when the Showcase_Room is featured, one line gives its own numbers: a 2-minute phone video, 207 frames placed, 937,848 splats, 31 minutes on one GPU.
3.5 "What it's for" has three cards: Show a home, linking to the homes section; Look over a place from anywhere, with the line that a scene is an estimate, not a measurement; and Play inside it.
3.6 "How the pipeline works" has the five steps, Frames, Cameras, Depth, Training and Cleanup, one plain line each with one number, and links to the GitHub repo and `docs/pipeline.md`.
3.7 "Made for rentals", the showcase section and the FAQ stay, tightened. The signed-out nav is How it works, What it's for, For homes, Showcase.
3.8 The copy is plain and specific, claims nothing the product doesn't do today, and holds no number the Sources don't.

## 4. Sharing

4.1 `/shared/<token>` and `/l/<id>` open with no sign-in. `/jobs/<id>` stays private.
4.2 A finished job's page has one Share button at the top, next to the title. With no share link, one click makes the link, shows it and copies it. With a link already on, the button opens the share panel, which can make a new link or turn the link off.
4.3 The page says the address in the browser's bar is private and the share link is the one to send.
4.4 Signed out, a share link and a listing link load their page, the viewer's files, the splat and the cameras.

## 5. The rest of the UI

5.1 The stylesheet has one type scale and one spacing scale, and its sizes come from them.
5.2 Every page has at most one Primary button in view.
5.3 Forms align, cards in a row are the same height, and every list has a real empty state.
5.4 Focus is visible, text meets WCAG AA contrast on its background, and reduced motion is respected.
5.5 In the signed-in app a job's result is a Scene: the nav says "Scenes" and "New scene", and page titles and buttons match. Done completely or not at all.
5.6 Every page is checked at 1366x768 and 390x844 in headless Chrome, with before and after screenshots in `data/ui/`.
