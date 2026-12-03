# Voxelis · Kiroween

<img src="app/static/voxelis.svg" width="72" height="72" alt="Voxelis E2 logo">

Voxelis turns a phone walkthrough into a 3D Gaussian splat you can explore, download, and share. It picks sharp frames, solves camera poses with COLMAP, estimates depth with MoGe, and trains the splat with gsplat on AWS.

**[Explore the live demo →](https://kiroween.voxelis.in/)** · [Project status](docs/status.md) · [AWS setup](docs/aws-setup.md)

The public demo opens a fictional Lantern Room in the same PlayCanvas viewer used by the app. Drag to look around, scroll or pinch to zoom, and press **Tour** to follow its authored camera path. The sample was generated for the demo. Uploads and reconstruction run through the signed-in AWS app in [`app/`](app/).

## What works

- **Film and reconstruct.** The pipeline picks frames, solves cameras, optionally estimates depth and refines it on plain walls, trains a splat, then optionally cleans it, drops every splat under 5% opacity from both the cleaned PLY and its compressed viewer copy, and caps the viewer copy's splat count per preset. Job reports record timing and warnings for each stage.
- **Run and monitor jobs.** The web app uploads video directly to S3, starts a per-job GPU worker within configured limits, and displays upload progress and job status.
- **Explore, download, and share.** The browser viewer opens cleaned SOG files or falls back to the training PLY. Finished tours can be downloaded, added to a signed-in showcase, or shared through a revocable link.
- **Work in progress.** Orbit/walk controls plus Pumpkin Smash ([#24](https://github.com/Voxelis-Org/Voxelis-Kiroween/pull/24)) are tracked separately. See [project status](docs/status.md) for what remains to verify.

## Install

Install [uv](https://docs.astral.sh/uv/getting-started/installation/) and Node 22 or later. Run these commands from the repo root.

```sh
uv sync
npm ci
uv run pytest
```

Python and Node tests cover the pipeline, cloud orchestration, app, and viewer. Laptop installs use CPU-friendly dependencies. The AWS image supplies CUDA, PyTorch, gsplat and the depth model. Local inputs and results go under the git-ignored `data/` directory.

For laptop viewer setup, see the [viewer guide](app/viewer/README.md#on-a-laptop). To build or publish the public demo, see the [demo deployment guide](docs/public-demo.md).

## Run your own copy

Follow the [AWS setup guide](docs/aws-setup.md) to deploy the CloudFormation stack and configure the runner and read profiles in `us-east-1`. Your account needs a GPU quota and a project machine image. Budget about $3 and 75 min for one image build as an estimate, and check the current configuration before launching it.

```sh
uv run python -m cloud.image
uv run python -m cloud.smoke
uv run python -m cloud.start path/to/walkthrough.mov --preset fast
uv run python -m cloud.status <job-id>
uv run python -m cloud.download <job-id>
```

The first three commands print an estimate and require `APPROVED_SPEND=1` on the individual command before they launch a paid AWS instance. Check the configured prices and times in [`config.toml`](config.toml). The [pipeline reference](docs/pipeline.md) describes stages, presets, outputs, and CLI options.

## Project docs

- [Project status](docs/status.md) and [development log](docs/devlog.md)
- [Public demo and Cloudflare deployment](docs/public-demo.md)
- [AWS and signed-in app operations](docs/aws-setup.md)
- [Kiro usage](docs/kiro-usage.md), [specs](.kiro/specs), and [third-party licences](docs/third-party-licences.md)

Voxelis is released under the [MIT License](LICENSE).

Voice: Sarvam AI Bulbul v4 Flash. Wisp's lines in Pumpkin smash are made once, offline, by [`scripts/make_voice.py`](scripts/make_voice.py); the browser never calls Sarvam.
