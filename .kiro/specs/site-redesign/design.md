# Design: site redesign

Built on `feat/site-redesign` from `release/judging`. The pages are `str` templates in `app/pages.py`, styled by `app/static/style.css`, with `app/static/app.js` on signed-in pages. Nothing here touches `splatpipe/` or the cloud code.

## Where the facts come from

| Fact on a page | Source |
|---|---|
| a 2-minute phone video | the Showcase_Room's job record: `video_seconds` 123.7 |
| 207 frames placed, in one piece | devlog, "The two-pass solve": one piece of 207 frames |
| 937,848 splats; 1,000,000 trained; 6.6 MB | devlog, "The splat" |
| 31 minutes on one GPU | devlog, "The splat": 31 minutes on one g5.8xlarge |
| a pick every 0.6 s | devlog, "pick every 0.6 s"; `docs/pipeline.md`, Step: frames |
| 195 of 207 frames with a depth prior | the Showcase_Room's `reports/depth.json` |
| 15,000 steps | `docs/pipeline.md`, `max_splats`; the Showcase_Room's `reports/train.json` |

`pages.SHOWCASE_ROOM` holds the room's job ID and these numbers in one place. The devlog's entry for this work records the two that the devlog didn't hold yet, the video's length and the depth fit, so a test can check every number on the landing page against the Sources' text.

## The New scene page (Req 1)

`start_page` lays out one form, `#start-form`:

- Two choice cards in one row, each a `label` round a radio `name="source"`: `upload` (checked) holds the drop zone, and `sample` holds the sample's words, the badge and the "Download it" link (`#download-sample`). With `sample=False` the upload card is alone and there is no radio.
- The quality options, then the message, the progress bar and the one Start button, `#start`.
- "How to film" sits in the side column from 980 px, and under the form below that.

`app.js` reads the chosen source on submit: `sample` calls `startSample`, anything else the upload. Choosing a file selects `upload`. The file input is required only while `upload` is chosen, and the button's words follow the choice: "Start" or "Start with our sample video". The ids `start-form`, `dropzone`, `video`, `video-name`, `upload-progress`, `progress`, `progress-percent`, `message` and `start` stay. `#start-sample`, the second button, goes: one Start button serves both.

The tips are `pages._TIPS`, starting with the wide lens. The ceiling tip is "To show the ceiling, tilt up a little while the top of the walls stays in view": the cameras step warns when a video never looks up (`docs/pipeline.md`, Step report fields), and a tip that only said to tilt up could lead someone to film a blank ceiling. The Sources neither back nor contradict "end where you started" and "hold the phone sideways": the camera solve runs without loop detection and the frames step reads the video's rotation. Both stay as worded. The showcase room's video was filmed on the 0.5x lens, which the devlog records.

`pages.FILM_RULES` is the one line of three rules, a `p.film-rules` in the accent colour as the form's first child, directly above the two choices. At 1366 px it fits the form's column on one line. `pages.FILMING_LINE` is the same advice in two sentences, and both the page's intro and the FAQ's answer are that text.

## The Old_Site's address (Req 2)

- `_footer` drops the link. `public_showcase_page` loses `site`, and its empty state links to `/`.
- `showcase_featured` redirects to `/showcase` with nothing featured, whatever `?mode=` says.
- `stage_page` loses `site`: the stage's home is `/`.
- `public_site` leaves `config.toml`, `app/config.py` and the tests. `LANTERN_ROOM` leaves the handler.
- A test renders every page and checks its visible text for "kiroween" and its links for the Old_Site's host. The job bucket's own name, inside a presigned address, is not shown text and is left alone.

## The landing page (Req 3)

Sections, in order: hero, the room's numbers, "What it's for" (`#uses`), "How the pipeline works" (`#how`), "Made for rentals" (`#homes`), the showcase rooms, the FAQ.

The poster is `app/viewer/posters/<job id>.webp`, the same 61 KB frame as `site/assets/showcase-room.webp`, which was captured from the logo-free splat. It's in `VIEWER_FILES`, so the existing public route `GET /showcase/<job id>/viewer/<file>` serves it, and only while that entry is shown. `landing_page` takes the featured entry and shows the poster when `posters/<its job id>.webp` is a viewer file. The numbers line shows when the featured job is the Showcase_Room. `STATIC_TYPES` gains `.webp`.

The drawn listing and its CSS go, and so does the featured card, whose two buttons the hero now has. The FAQ's answers hold no number outside the Sources: the time a scene takes is the Showcase_Room's 31 minutes, and how long enquiries are kept is said on each listing's message form, from `[website] enquiry_keep_days`.

## Sharing (Req 4)

- `result_page` puts the Share control in the heading row. With no link it's a form, `#share-form`, whose button posts to `POST /jobs/<id>/share`, so it works without JavaScript and shows the link on the next page.
- With JavaScript, `app.js` posts to `POST /api/jobs/<id>/share`, a new signed-in script route that returns `{ "link": ... }` from the same `shares.make_link`. It fills the share panel, shows it and copies the link, through `ClipboardItem` with a promise where the browser has it, so the copy still counts as part of the click.
- A link's token is kept only as a hash, so a link that's already on can't be shown again. The button then opens the panel, which says so and offers "Make a new link", which turns the old one off, and "Turn the link off".
- A line under the heading says the page's own address is private and the share link is the one to send.

## The rest of the UI (Req 5)

- `:root` gains a type scale, `--t-1` to `--t-6` plus three display sizes, and a spacing scale, `--s-1` to `--s-9`, on a 4 px grid. Every `font-size`, `gap`, `padding` and `margin` in the stylesheet uses them.
- One Primary button a page: the page head's action, or the form's submit, or an empty state's action. Cards' actions, the public header's "Get started" and panels' inner buttons are plain. On the public listing page the phone bar's first button is the Primary on a phone and the contact card's on a laptop.
- Cards are flex columns with their action at the bottom, so a row's cards match in height.
- Scene naming: `_NAV` says Scenes and New scene; the job list, the start page, the job page, the listing pages' words about a job's result, the shared page and `app.js`'s messages follow. "Tour" stays for the viewer's Tour mode and a listing's 3D tour.

## Correctness properties

1. For any presets and either sample flag, the New scene page has one form, one Start button, every id `app.js` uses, and the sample choice exactly when the sample is offered.
2. For any showcase entries, no public page's visible text holds "Kiroween", and no link goes to the Old_Site.
3. For any showcase entries and featured entry, every number in the landing page's own words is in the Sources, and the page holds no rupee sign.
4. For any job and share state, the job page has at most one Share button, and a shared page holds no CSRF token, no private address and no download link.
5. For any jobs, listings and enquiries, every page has at most one Primary button outside the phone bar.
6. For any jobs, no signed-in page calls a job's result a tour.
