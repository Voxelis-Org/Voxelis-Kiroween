# Tasks: showcase and game

Built in one chat on `feat/showcase-game`, one commit per task, staged by path. Every task writes its own tests.

- [ ] 1. Redirect: `deploy/cloudflare/_redirects`, staged in `scripts/stage_site.sh` with every viewer module; a test reads both. Check with `wrangler dev`. (Req 1.1)
- [ ] 2. Public showcase: the `public` route kind and its routes, the entry's new fields, `check_settings` and `check_layout`, the owner's manager and "Use this view", `[website]` keys, CSP with `media-src`, the CloudShell command's hidden adds. Unit tests for every route, the owner check, CSRF, zero entries, hidden by default, and the route-kind test that fails on any other route with no sign-in. (Req 2.1 to 2.8)
- [ ] 3. Viewer for laptops: `stage.js`, the showcase page, horizontal field of view, start view, move speed, settings clamps, pixel ratio 1.5. Node tests for the field of view and the clamps. (Req 3.1 to 3.4)
- [ ] 4. Landing page: `site/` with Wisp, the four buttons, Built with Kiro, reduced motion, and the App's sign-in and showcase look. A test checks the links, labels and the 1 MB budget. (Req 4.1 to 4.4)
- [ ] 5. Pumpkin smash: rules, layout, story, the Lantern Room Layout, `docs/pumpkin-smash.md` and the manual steering file. Node tests for rounds, scoring, combo, candy and placement. (Req 5.1 to 5.7)
- [ ] 6. Voice: `audio/lines.json`, `scripts/make_voice.py`, `.voice/` in `.gitignore`, the README credit and the licence row. Unit tests for the script with a fake HTTP call and no key in any output. (Req 6.1 to 6.3)
- [ ] 7. Whole suite, the Public demo build, the PR.
