# Fitting Pumpkin smash to a new scene

Pumpkin smash runs on any scene that has a tour's path, with nothing scene-specific in its code. With no layout, it puts pumpkins near the filmed path on its own, which is playable but not tuned. This guide is for fitting it by hand to a real scene, like Samarth's showcase room, with a layout: a small JSON file of where things go. The game's rules for the chat doing it are in [.kiro/steering/pumpkin-smash.md](../.kiro/steering/pumpkin-smash.md).

## What's where

| File | What it holds |
|---|---|
| [`app/viewer/game/rounds.json`](../app/viewer/game/rounds.json) | The round settings for every scene: times, counts, candy, combo, points |
| [`app/viewer/game/lantern-room.json`](../app/viewer/game/lantern-room.json) | The Lantern Room's layout, the worked example |
| [`app/viewer/audio/lines.json`](../app/viewer/audio/lines.json) | Wisp's lines: the paper's words, the subtitles and the voice clips |
| [`app/viewer/smash-rules.js`](../app/viewer/smash-rules.js) | The rules, which read `rounds.json` and a layout's `rounds` |
| [`app/viewer/smash-layout.js`](../app/viewer/smash-layout.js) | Reads a layout; places things when there's none |
| [`tests/viewer/smash-rules.test.mjs`](../tests/viewer/smash-rules.test.mjs) | The tests for rounds, scoring, combo, candy, placement and the files |

## The layout

Everything is in the viewer's frame: +y up, in the scene's own units (COLMAP's, which aren't metres). A spot is a point on a surface.

```json
{
  "version": 1,
  "scene": "old-mill",
  "radius": 0.12,
  "start": { "position": [0, 1.4, 2], "yaw": 0, "pitch": -15 },
  "pumpkins": [{ "position": [0.5, 0.0, -1.2], "normal": [0, 1, 0] }],
  "bowls": [{ "position": [-0.8, 0.0, 0.4] }],
  "wisp": [0, 2.2, -1],
  "bounds": { "min": [-3, -0.2, -3], "max": [3, 2.5, 3] },
  "rounds": [{}, { "hop_seconds": 2 }, { "lanterns": 3 }]
}
```

- `pumpkins`: up to 64 spots, each with the surface's outward `normal`. A pumpkin's centre sits one `radius` out along it, so a floor spot has `[0, 1, 0]`, a shelf too, and a wall spot points out of the wall. Give at least 4 more spots than the busiest round has targets (today 7), so hoppers have somewhere to go. Keep spots more than 2 radii apart.
- `bowls`: candy bowl spots, on a floor or a table, where a player can reach or click them. Two is right for a room.
- `radius`: the pumpkins' radius. Without it, 0.035 of the scene length. A lantern is 2.4 radii tall and a bowl 1.5 radii across.
- `start`: where a game starts, so the pumpkins are in view and in reach. Optional. Without it, the game starts at the point of the filmed path whose eye, looking level, sees furthest before any splats (averaged over a small cone, so a thin door that isn't solid still counts), facing the way the phone did.
- `wisp`: where Wisp floats in from on screen. Optional; from the right without it.
- `bounds`: the box the player may walk and fly in. Optional.
- `rounds`: up to three objects, one per level, each changing that level's settings in `rounds.json` for this scene only, like `pumpkins`, `seconds`, `candy`, `hop_seconds`, `respawn_seconds` (how soon a smashed or caught pumpkin comes back; 0 for never) or `chase` (whether pumpkins come after the player). Optional. Keep level 1 simple: the chase alone.
- `scene` names the scene for the local best score. `note` is free text.

The website checks a showcase entry's layout when its owner saves it (size, spot counts, numbers, field names), and the viewer checks it again and leaves out anything it can't use.

## Step by step

1. **Get the scene's frame.** Open the job's page in the app, signed in as a showcase owner. The viewer starts at the job's first camera. Move to where a game should start and press **Use this view**: that saves the entry's start view, and its position, yaw and pitch are a good `start` too (read them back from the entry's `settings.json`, `/showcase/<job id>/settings.json`, once it's shown, or ask the owner to copy them).
2. **Find surface points.** In the browser's console on that page, a double-click focuses on the point of the splat under the cursor (the viewer's picker). To read points, a later chat can add a temporary `console.log` of the focus point in `navigate.js`'s `focusOn`, take the points, and remove it before committing. Note the floor's height, and points on tables, shelves and wall faces, with each surface's normal.
3. **Write the layout** in `app/viewer/game/<scene>.json`, like `lantern-room.json`. Start from 12 or so pumpkin spots spread around the room in view of `start`, and 2 bowls near the floor.
4. **Try it locally.** For the Lantern Room, `./scripts/stage_site.sh`, then `npx --yes wrangler@4.169.1 dev --config deploy/cloudflare/wrangler.jsonc`, then Play. For a showcase scene, paste the layout into the entry's **Game layout** box in the showcase manager (`/owner/showcase`) and open its public page.
5. **Tune it.** If pumpkins float or sink, fix the spot's height or normal. If one hides behind something, move it. If a round is too easy or hard, change that round in the layout's `rounds`, not `rounds.json`, unless every scene should change.
6. **Test it.** Add the new layout's file to the layout test in `tests/viewer/smash-rules.test.mjs` (it reads `lantern-room.json` today: copy that test for the new file), and run `uv run pytest tests/test_viewer.py tests/test_site.py`.
7. **Ship it.** A showcase entry's layout lives in its entry, saved from the manager, and needs no deploy. A layout file in `app/viewer/game/` reaches the public site when its pull request merges, and the app on its next CloudShell deploy.

## Changing the words

Wisp's lines are `app/viewer/audio/lines.json`. Edit the `text`, then make the clips again with `uv run python scripts/make_voice.py --speaker <id>` (see its `--help`). It keeps the voice, tone (pitch, pace and temperature) and effect `lines.json` names, so the new clip matches the rest. Wisp is a deep, slow ghost for an international audience: keep lines short, with plain words. Bulbul v4 Flash has no SSML, so a line's feeling is in its punctuation: "!" and "?" lift the voice, "..." holds a pause and a comma makes a short one. Emoji do nothing, made-up sounds like "Hehe" come back garbled, and a word in capitals may be spelled out, so leave them out. `temperature` (0.75) makes the delivery a little livelier than Sarvam's 0.6, and more can garble words, so listen to every new clip. Every line is captioned in the game, and update `DEFAULT_LINES` in `smash-story.js` to match: a test checks they agree. The lines never mention shooting, guns or killing, and a test checks that too.
