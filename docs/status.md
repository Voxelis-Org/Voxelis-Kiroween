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
| Browser viewer | Drag to look, scroll or pinch to zoom, walk with keyboard controls or joysticks, a tour, haunted mode and Pumpkin smash, hosted by Wisp the ghost, with its sounds made in code. |
| Public demo | Open an interactive, procedurally built Lantern Room at [kiroween.voxelis.in](https://kiroween.voxelis.in/), whose Showcase and Make your own buttons go to splattr.voxelis.in. |

## Open work

| Work | Status |
| --- | --- |
| Deploy | Samarth merges `release/judging` to `main` and runs the deploy in CloudShell. The change set shows a Modify of WebsitePolicy (DeleteItem on the table, and reading `samples/`), a Modify of JobBucket (the CORS rule for splattr.voxelis.in from #30) and the function's new code. He uploads the sample video to `samples/` and the logo-free splat as the showcase entry's `out/showcase.sog`. |
| Showcase viewer | Three separate modes (Explore, Tour and Play), a tour that walks between named stops instead of replaying the filming, and Pumpkin smash fitted to the IMG_0653 room are being built on `release/judging` from the [judging release spec](../.kiro/specs/judging-release/). |
| Website verification | The [website checklist](../.kiro/specs/website/tasks.md) still tracks additional property tests, compliance checks and integration coverage. |

The public demo exercises the rendering and camera path without uploading footage or starting an AWS job. The [AWS setup guide](aws-setup.md) explains how to deploy and verify the reconstruction app in your account.
