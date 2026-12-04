# Splattr

By [Voxelis](https://voxelis.in/), built for Kiroween 2026.
<img src="app/static/voxelis.svg" width="72" height="72" alt="Voxelis E2 logo">

Splattr turns a phone walkthrough into a 3D Gaussian splat you can explore, download, and share. It picks sharp frames, solves camera poses with COLMAP, estimates depth with MoGe, and trains the splat with gsplat on AWS.

**[Open Splattr →](https://splattr.voxelis.in)** · [Project status](docs/status.md) · [AWS setup](docs/aws-setup.md)

<p>
  <img src="docs/media/tour.gif" width="49%" alt="The tour walking through the showcase room">
  <img src="docs/media/play.gif" width="49%" alt="Pumpkin smash played inside the showcase room">
</p>

Both clips are the [showcase room](https://splattr.voxelis.in/showcase/featured), made from a 2-minute phone video: the tour on the left, Pumpkin smash on the right.

The live site is at https://splattr.voxelis.in. Its showcase opens a real room, filmed on a phone and reconstructed by this pipeline, in the PlayCanvas viewer. Drag to look around, walk with WASD or the on-screen joysticks, press **Tour** for a walk-through, or play Pumpkin smash in it. Uploads and reconstruction run through the signed-in AWS app in [`app/`](app/).

## What works

- **Film and reconstruct.** The pipeline picks frames, solves cameras, optionally estimates depth, trains a splat, then optionally cleans and compresses it. Job reports record timing and warnings for each stage.
- **Run and monitor jobs.** The web app uploads video directly to S3, starts a per-job GPU worker within configured limits, and displays upload progress and job status.
- **Explore, download, and share.** The browser viewer opens cleaned SOG files or falls back to the training PLY. Finished scenes can be downloaded, added to a signed-in showcase, or shared through a revocable link.
- **Live for judging.** `main` is deployed at https://splattr.voxelis.in, and the showcase room opens without sign-in.

## Built with Kiro

| Kiro feature | In this repo |
| --- | --- |
| Specs | 12 specs in [`.kiro/specs`](.kiro/specs), with 655 of 686 tasks ticked |
| Hooks | [`guard`](.kiro/hooks/guard.json) blocks paid AWS commands, force pushes and pushes to main. [`devlog`](.kiro/hooks/devlog.json) wrote 492 entries in the [devlog](docs/devlog.md) |
| Steering | 9 files in [`.kiro/steering`](.kiro/steering) |
| Skills | 6 skills in [`.kiro/skills`](.kiro/skills) |
| Custom agent | A read-only [reviewer](.kiro/agents/reviewer.md) |
| Power and MCP | aws-infrastructure-as-code runs a cfn-guard check on [`cloud/aws-setup.yaml`](cloud/aws-setup.yaml) |
| Property tests | 45 test files use Hypothesis |

More in [docs/kiro-usage.md](docs/kiro-usage.md).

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
- [Splattr: splattr.voxelis.in, the new look and home listings](docs/splattr.md)
- [Kiro usage](docs/kiro-usage.md), [specs](.kiro/specs), and [third-party licences](docs/third-party-licences.md)

Splattr is released under the [MIT License](LICENSE).

Pumpkin smash has no recorded voice: Wisp's lines are words on screen. Its sound effects are three MIT-licensed 8-bit sounds from Marcos Mendes's [8bit-SFX-Library](https://github.com/iamdevmarcos/8bit-SFX-Library).
