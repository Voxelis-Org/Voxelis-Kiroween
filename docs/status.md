# Project status

Last reviewed 1 December 2026 against `main` and the open pull requests.

## On main

| Area | Current functionality |
| --- | --- |
| Capture and camera solve | Pick sharp, well-spaced frames from a phone video, solve camera intrinsics and poses with COLMAP, and level the scene. |
| Depth and training | Produce optional MoGe depth priors and train a 3D Gaussian splat with gsplat. A job can continue if depth estimation fails. |
| Output | Write the training PLY, remove unsupported splats when cleanup succeeds, and export a compressed SOG for the web. |
| AWS jobs | Launch one GPU instance per job, record progress and reports, enforce an instance deadline, and support status checks and downloads from the CLI. |
| Signed-in app | Accept a direct multipart S3 upload, present fast/default/quality presets, reserve quota before launch, show live status, and provide a finished-job download, showcase, and revocable share link. |
| Browser viewer | Drag to look, scroll or pinch to zoom, walk with keyboard controls, and play a smoothed camera path when usable poses are available. An optional haunted mode changes the scene's appearance. |
| Public demo | Open an interactive, procedurally built Lantern Room at [kiroween.voxelis.in](https://kiroween.voxelis.in/), with its own authored path and the repo's PlayCanvas viewer. |

## Open work

| Work | Status |
| --- | --- |
| Showcase and game | The `feat/showcase-game` pull request replaces #24. It brings #24's orbit and walk modes, pan, focus picking and mobile joysticks, and adds the public showcase the account owner curates in the app, the full-window laptop viewer, the new landing page, and Pumpkin Smash as a template for any scene, hosted by Wisp the ghost. Wisp's voice clips wait for a Sarvam key. |
| Pipeline overhaul | In progress on `feat/pipeline-overhaul`: motion-bucket frame selection with plain-wall depth refinement, the PLY cleanup filters plus a hard 5% opacity floor on both `clean.ply` and the verified viewer SOG, which is capped at 600k / 900k / 1.5M splats. Presets now quote 60 / 90 / 150 minutes and keep their 120 / 180 / 360-minute caps. Cloud timing and real-scene PlayCanvas performance await validation. |
| Website verification | The [website checklist](../.kiro/specs/website/tasks.md) still tracks additional property tests, compliance checks and integration coverage. A full signed-in run with a real upload and AWS GPU needs an account and approved job spend. |

The public demo exercises the rendering and camera path without uploading footage or starting an AWS job. The [AWS setup guide](aws-setup.md) explains how to deploy and verify the reconstruction app in your account.
