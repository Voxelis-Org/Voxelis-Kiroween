# Fitting Pumpkin smash to a new scene

Pumpkin smash runs on any scene that has a tour's path, with nothing scene-specific in its code. With no layout, it puts pumpkins near the filmed path on its own, which is playable but not tuned. This guide is for fitting it by hand to a real scene, like Samarth's showcase room, with a layout: a small JSON file of where things go. The game's rules for the chat doing it are in [.kiro/steering/pumpkin-smash.md](../.kiro/steering/pumpkin-smash.md).

## What's where

| File | What it holds |
|---|---|
| [`app/viewer/game/rounds.json`](../app/viewer/game/rounds.json) | The round settings for every scene: times, counts, candy, combo, points |
| [`app/viewer/game/lantern-room.json`](../app/viewer/game/lantern-room.json) | The Lantern Room's layout, the worked example |
| [`app/viewer/game/img0653-room.json`](../app/viewer/game/img0653-room.json) | The IMG_0653 room's layout, for its showcase entry: still pumpkins on the beds, the table, the floor by the door and the balcony door's ledge |
| [`app/viewer/audio/lines.json`](../app/viewer/audio/lines.json) | Wisp's lines: the paper's words. There's no recorded voice |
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
  "blocks": [{ "min": [1, -0.2, -2], "max": [2.5, 0.6, 0] }],
  "floor": { "point": [0, 0, 0], "normal": [0, 1, 0] },
  "rounds": [{ "name": "Still pumpkins", "chase": false }, { "hop_seconds": 2 }, { "lanterns": 3 }]
}
```

- `pumpkins`: up to 64 spots, each with the surface's outward `normal`. A pumpkin's centre sits one `radius` out along it, so a floor spot has `[0, 1, 0]`, a shelf too, and a wall spot points out of the wall. Give at least 4 more spots than the busiest round has targets (today 7), so hoppers have somewhere to go. Keep spots more than 2 radii apart.
- `bowls`: candy bowl spots, on a floor or a table, where a player can reach or click them. Two is right for a room.
- `radius`: the pumpkins' radius. Without it, 0.035 of the scene length. A lantern is 2.4 radii tall and a bowl 1.5 radii across.
- `start`: where a game starts, so the pumpkins are in view and in reach. Optional. Without it, the game starts at the point of the filmed path whose eye, looking level, sees furthest before any splats (averaged over a small cone, so a thin door that isn't solid still counts), facing the way the phone did.
- `wisp`: where Wisp floats in from on screen. Optional; from the right without it.
- `bounds`: the box the player's feet stay in. Optional. Keep it the player's radius (about 0.13 of its height) inside the walls, so the eye never goes into one.
- `blocks`: boxes the player can't walk into, like beds, tables and chairs, which the splat alone may leave open or let the player step up onto. The player slides along their sides, and one that starts inside walks out. Optional.
- `floor`: a plane, a `point` on it and its upward `normal`, that the player walks on, for a scene whose splat leaves the floor thin or full of loose bits. Optional.
- `rounds`: up to three objects, one per level, each changing that level's settings in `rounds.json` for this scene only, like `pumpkins`, `seconds`, `candy`, `hop_seconds`, `respawn_seconds` (how soon a smashed or caught pumpkin comes back; 0 for never) or `chase` (whether pumpkins come after the player), and `name`, the level's title on its rules page. Optional. Keep level 1 simple.
- `scene` names the scene for the local best score. `note` is free text.

The website checks a showcase entry's layout when its owner saves it (size, spot counts, numbers, field names), and the viewer checks it again and leaves out anything it can't use.

## Step by step

1. **Get the scene's frame.** Open the job's page in the app, signed in as a showcase owner. The viewer starts at the job's first camera. Move to where a game should start and press **Use this view**: that saves the entry's start view, and its position, yaw and pitch are a good `start` too (read them back from the entry's `settings.json`, `/showcase/<job id>/settings.json`, once it's shown, or ask the owner to copy them).
2. **Find surface points.** In the browser's console on that page, a double-click focuses on the point of the splat under the cursor (the viewer's picker). To read points, a later chat can add a temporary `console.log` of the focus point in `navigate.js`'s `focusOn`, take the points, and remove it before committing. Note the floor's height, and points on tables, shelves and wall faces, with each surface's normal.
3. **Write the layout** in `app/viewer/game/<scene>.json`, like `lantern-room.json`. Start from 12 or so pumpkin spots spread around the room in view of `start`, and 2 bowls near the floor.
4. **Try it locally.** For the Lantern Room, `./scripts/stage_site.sh`, then `npx --yes wrangler@4.169.1 dev --config deploy/cloudflare/wrangler.jsonc`, then Play. For a showcase scene, paste the layout into the entry's **Game layout** box in the showcase manager (`/owner/showcase`) and open its public page.
5. **Tune it.** If pumpkins float or sink, fix the spot's height or normal. If one hides behind something, move it. If a round is too easy or hard, change that round in the layout's `rounds`, not `rounds.json`, unless every scene should change.
6. **Test it.** Add the new layout's file to the layout test in `tests/viewer/smash-rules.test.mjs` (it reads `lantern-room.json` and `img0653-room.json` today: copy one for the new file), and run `uv run pytest tests/test_viewer.py tests/test_site.py`. `scripts/serve_showcase.py --layout <file>` plays it on this laptop.
7. **Ship it.** A showcase entry's layout lives in its entry, saved from the manager, and needs no deploy. A layout file in `app/viewer/game/` reaches the public site when its pull request merges, and the app on its next CloudShell deploy.

## The IMG_0653 room

`img0653-room.json` was measured from job 20261203-050448-1f2fc7's splat with the game's own code: each spot's height from the splat's centres, a check with the walls grid that a solid surface is under it and open room around it, and a clear line to it from six places a player stands. That scene is tilted about 13 degrees in the viewer's frame, so the floor rises from y -3.5 by the balcony door to y 0.4 by the main door, every spot's normal is the floor's, and the layout's `floor` plane is that slope. The room's only glass is the three-leaf balcony door, which reaches the floor, so the two "window sill" pumpkins sit on its bottom ledge. To use it, paste the file into the entry's **Game layout** box in the showcase manager.

## Changing the words

Wisp's lines are `app/viewer/audio/lines.json`: words on the paper, with no recorded voice. Edit the `text`, and update `DEFAULT_LINES` in `smash-story.js` to match: a test checks they agree. Wisp talks to an international audience, so keep lines short, with plain words. The lines never mention shooting, guns or killing, and a test checks that too.
