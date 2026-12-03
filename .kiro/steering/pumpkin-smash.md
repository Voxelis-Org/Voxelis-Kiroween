---
inclusion: manual
---

# Pumpkin smash

Use this when changing Pumpkin smash or fitting it to a scene. The how-to is [docs/pumpkin-smash.md](../../docs/pumpkin-smash.md).

## The game's rules

- Wisp the ghost hosts the game and is never a target. Wisp lives on the page, not in the scene, so nothing can hit Wisp. Never add a ghost, a person or an animal as something to hit.
- Players throw candy corn and smash pumpkins. No shooting, guns, bullets, weapons or killing, in code comments, words on screen, Wisp's lines or docs.
- Three levels, each with its rules page on the haunted paper before it. Level 1 is the original chase in the Lantern Room: pumpkins come after you once you can see them, catch you only while they're on screen, never from under or behind the view, and come back after a smash; a scene's layout may make level 1 still pumpkins, as the IMG_0653 room's does. Level 2 adds hoppers. Level 3 adds glowing lanterns that take two hits and a rare golden pumpkin (+5 s, double points). A catch costs a point; the score never goes below 0. A combo for smashes within 1.5 s. Limited candy corn, refilled at candy bowls. Keep level 1 simple and fun, and add complexity only in later levels.
- Sound only after the Play click, with a mute button: the throw, the smashes, the lanterns' glass, the catches and the candy bowls, from three MIT sound files in `app/viewer/audio/` (8bit-SFX-Library, licence beside them) played through Web Audio. A new sound file needs a licence check and a row in `docs/third-party-licences.md` first. No recorded voice and no text-to-speech service: Wisp's lines are words on the paper, in plain English for listeners whose first language isn't English.
- With reduced motion, nothing sways or floats and every rule shows at once.
- The light is steady: no flicker and no flash. Lights fade in and out over at least half a second.
- The player must never get stuck: keep the rules in smash-physics.js that walk a body out of a wall and free one held still, and the jump buffer.
- Text is system fonts styled with CSS. A web font needs Samarth's OK and a licence row.

## Scene data is data

- Everything about a scene is in its layout JSON (`app/viewer/game/<scene>.json`, or a showcase entry's layout): spots with surface normals, bowls, Wisp's entry point, the start, the bounds, the blocks, the floor plane and any round changes. Never put a scene's numbers in the JavaScript.
- Settings for every scene go in `app/viewer/game/rounds.json`, and the same numbers in `DEFAULT_RULES` in `smash-rules.js`: a test checks they agree.
- Wisp's lines go in `app/viewer/audio/lines.json` and `DEFAULT_LINES` in `smash-story.js`: a test checks they agree.
- With no layout the game must still play, placing pumpkins near the camera path.

## Tests to update

- `tests/viewer/smash-rules.test.mjs`: rounds, scoring, combo, candy, bowls, stars, the best score, layouts, placement, the lines, and the word check. A new scene's layout gets its own copy of the Lantern Room's layout test.
- `tests/viewer/smash.test.mjs` and `tests/viewer/smash-world.test.mjs`: the throw, the shapes, the walls' grid and the body.
- `tests/test_viewer.py`: the website serves every file the viewer imports (add new modules and JSON to `VIEWER_FILES` in `app/handler.py`).
- `tests/test_site.py`: the public site stages the game's files.
- Run `uv run pytest tests/test_viewer.py tests/test_site.py tests/test_website_public_showcase.py`, then the whole suite before pushing.
