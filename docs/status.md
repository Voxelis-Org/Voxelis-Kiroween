# Project status

Last reviewed 3 December 2026 against `release/judging`, the branch that brings `main` everything for judging in one merge.

## On main

| Area | Current functionality |
| --- | --- |
| Capture and camera solve | Pick a sharp frame every 0.6 s of video, solve the OPENCV cameras with COLMAP 4.2.1's global mapper in two passes, and level the scene. The second pass starts from the first pass's final focal length and is kept only when its largest group of joined frames is at least as big as the first pass's. On IMG_0653 it gives one piece of 207 frames where one pass split into 139 + 67. |
| Depth and training | Produce MoGe depth priors and train a 3D Gaussian splat with gsplat's MCMC strategy, using the depth loss, normal terms, start points and scale regulariser of the reference run of IMG_0653, a 1,000,000-splat default budget, and a scene extent that leaves stray cameras out. A job can continue if depth estimation fails. |
| Output | Write the training PLY, remove broken, unseen, faint and isolated splats when cleanup succeeds, and export a compressed SOG for the web with the splats at 5% opacity or more. |
| AWS jobs | Launch one GPU instance per job, record progress and reports, enforce an instance deadline, and support status checks and downloads from the CLI. |
| Website | Splattr at [splattr.voxelis.in](https://splattr.voxelis.in/), a Cloudflare Worker in front of the function URL: a signed-out landing page, sign-in, a direct multipart S3 upload or our sample video, fast/default/quality presets, quota reserved before launch, live status, a finished job's download and revocable share link, and home listings with named rooms and an enquiry inbox. |
| Showcase | The public showcase the account owner curates in the app. An entry serves a hand-edited `out/showcase.sog` in place of `clean.sog` when its job has one, and says so on its page, and the manager can remove entries. |
| Browser viewer | Walk from the start: drag to look, move with the keyboard or the on-screen joysticks, and a Full screen button on every viewer, haunted mode and Pumpkin smash, hosted by Wisp the ghost, with three MIT-licensed 8-bit sound effects. The showcase stage has three modes, Explore, Tour and Play, one at a time. The tour walks from stop to stop through the walls grid, the owner's stops or ones picked from the filmed cameras, and never replays the filming. The canvas keeps one resolution while the camera moves, so the view never blurs or flashes. |
| Public demo | [kiroween.voxelis.in](https://kiroween.voxelis.in/)'s hero shows the Showcase Room, the featured filmed room, and opens it on splattr.voxelis.in to explore or to play. The procedurally built Lantern Room still opens on the page, and the Showcase and Make your own buttons go to splattr.voxelis.in. |

## Open work

| Work | Status |
| --- | --- |
| Deploy | Samarth merges `release/judging` to `main` and runs the deploy in CloudShell. The change set shows a Modify of WebsitePolicy (DeleteItem on the table, and reading `samples/`), a Modify of JobBucket (the CORS rule for splattr.voxelis.in from #30) and the function's new code. He uploads the sample video to `samples/` and the logo-free splat as the showcase entry's `out/showcase.sog`. |
| Website verification | The [website checklist](../.kiro/specs/website/tasks.md) still tracks additional property tests, compliance checks and integration coverage. |

The public demo exercises the rendering and camera path without uploading footage or starting an AWS job. The [AWS setup guide](aws-setup.md) explains how to deploy and verify the reconstruction app in your account.
