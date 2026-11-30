# Project status

Last reviewed 30 November 2026 against `main` and the open pull requests.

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
| Wall depth correction | [PR #22](https://github.com/Voxelis-Org/Voxelis-Kiroween/pull/22) adds a wall-specific refinement stage before training. It estimates planar wall facets, corrects depth priors in those areas, and preserves other pixels. |
| Viewer controls and Pumpkin Smash | [PR #24](https://github.com/Voxelis-Org/Voxelis-Kiroween/pull/24) adds orbit and walk modes, pan, focus picking, mobile joysticks, and Pumpkin Smash. |
| Website verification | The [website checklist](../.kiro/specs/website/tasks.md) still tracks additional property tests, compliance checks and integration coverage. A full signed-in run with a real upload and AWS GPU needs an account and approved job spend. |

The public demo exercises the rendering and camera path without uploading footage or starting an AWS job. The [AWS setup guide](aws-setup.md) explains how to deploy and verify the reconstruction app in your account.
