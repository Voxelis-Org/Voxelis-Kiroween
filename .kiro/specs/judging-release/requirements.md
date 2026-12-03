# Requirements: judging release

The judges open the showcase on splattr.voxelis.in. This spec covers what `release/judging` adds after the merges: three separate viewer modes, a tour that walks through the room, Pumpkin smash fitted to the IMG_0653 room, and a sample video for judges with no footage of their own. Samarth merges the branch once and redeploys once. The pipeline stays exactly as `fix/match-reference` has it.

## Terms

- **Stage**: the full-window showcase viewer, `app/viewer/stage.js`, on `/showcase/<job id>` and the public site's Lantern Room.
- **Mode**: what has the camera on the Stage: Explore (free look and walk), Tour or Play (Pumpkin smash).
- **Stop**: a named view `{ name, view: { position, yaw, pitch } }` in the viewer's frame.
- **Owner_Stops**: the Stops a showcase owner saved for an entry, in its order.
- **Auto_Stops**: the Stops the viewer picks from the job's cameras when there are no Owner_Stops.
- **Walls_Grid**: the grid of solid and open cubes the game builds from the splat's centres (`buildOpenGrid` in `smash-place.js`).
- **Room_Layout**: the IMG_0653 room's game layout, `app/viewer/game/img0653-room.json`.
- **Sample**: our sample video, `[website] sample_video_key` in the job bucket.

## 1. Three modes

1.1 The Stage's top bar has three buttons, Explore, Tour and Play, and shows which Mode is on.
1.2 Starting a Mode ends the one before it: the tour stops, a game ends with its room light restored, and the camera goes on from where the last Mode left it, with no jump.
1.3 `?mode=explore`, `?mode=tour` and `?mode=play` open that Mode after the first click. An unknown value is Explore. The old `?play` still opens Play.
1.4 The landing page's featured entry has two buttons, "Take the tour" (`?mode=tour`) and "Play Pumpkin smash" (`?mode=play`).

## 2. The tour

2.1 The tour walks from Stop to Stop. It never replays the filmed path.
2.2 A showcase owner can add the viewer's current view as a named Stop on the job's page, and reorder and delete Stops in the showcase manager. Owner_Stops are stored with the entry, checked on the server, and served in the entry's `settings.json`. Saving needs the owner, a sign-in and CSRF, like every owner change.
2.3 With no Owner_Stops, the tour uses Auto_Stops. A camera view is a candidate only when all four hold: the median distance from the camera to what it sees is at least half the median over all frames; the camera's height is in the middle 60% of all camera heights; the view is within 25 degrees of level; and the camera isn't in the middle of a fast turn.
2.4 From the candidates, about 8 Stops are picked spread evenly by heading, and ordered as one loop.
2.5 Between Stops the camera moves at walking speed on a smooth eased path and turns slowly. It holds 3 s at each Stop with the Stop's name shown.
2.6 The path between Stops never passes through a solid cube of the Walls_Grid. Without a grid, it goes straight.
2.7 Pause, next and previous work from the tour's own controls and the keyboard; Esc ends the tour.

## 3. Pumpkin smash in the IMG_0653 room

3.1 The game is played first in headless Chrome on the IMG_0653 splat, and every problem found is listed with screenshots before anything changes.
3.2 The Room_Layout puts pumpkins only on real surfaces: both beds, the table, the floor by the door and the window sill. None floats or sits inside a wall, and every one is visible from the play area. Candy bowls sit on the floor in two corners, and Wisp enters from the balcony door.
3.3 The player stays inside the room and can't walk through walls or the beds.
3.4 A throw leaves the crosshair on a visible arc. A hit counts only within the pumpkin's real size. Every smash has its effect and its sound.
3.5 The rules stay, with Samarth's two changes of 3 December: a rules page on the haunted paper before every level, and no recorded voice (no Sarvam), while the throw and every other sound stay. So: Wisp and the paper before each level, three rounds (still pumpkins, hopping pumpkins, then lanterns that need 2 hits and a rare golden pumpkin), combos, limited candy corn, and an end score sheet with stars and the local best. Wisp is never a target. No shooting words.
3.6 Mouse lock on click, Esc pauses, touch controls on phones, and at least 50 frames a second on a laptop's integrated GPU.
3.7 The game work is its own commit, so Samarth's review can change it without touching the rest.

## 4. The sample video

4.1 `[website] sample_video_key = "samples/IMG_0653-no-audio.mov"`. An empty key turns the sample off.
4.2 On the signed-in Start page, "Download our sample video" gives a presigned link to the Sample that lasts 5 minutes.
4.3 "Start a job with our sample video" copies the Sample inside S3 into the new job's `input/` and starts the job through the usual checks and limits: the Stop_Time, the preset, the image gate, the Video_Check, the Reservation, then the spend guard before the copy and the launch. There is no browser upload.
4.4 WebsiteRole may read `samples/*` (list and get) and still writes nowhere new.
