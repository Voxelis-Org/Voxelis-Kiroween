# Public demo

[kiroween.voxelis.in](https://kiroween.voxelis.in/) serves the project overview and an interactive sample on the Cloudflare Worker named `kiroween`. It uses the same static asset setup as the Revenant demo.

## What visitors can try

Select **Explore the demo** to open the Lantern Room. Drag to turn, scroll or pinch to zoom, and use **Tour** to follow the authored path. A desktop keyboard can also move forward, back, and sideways while the viewer has focus. The sample is a fictional room generated directly as Gaussian splats by [`scripts/build_demo_scene.py`](../scripts/build_demo_scene.py). The poster shows that same scene. A browser with WebGL 2 can load the interactive version.

**Explore the demo** and **Play Pumpkin smash** open the Lantern Room in the full-window stage. "Click to explore" enters full screen, F toggles it and Esc leaves it, and the top bar's Help lists the controls. Play opens Wisp's opening and the game. `#explore` and `#play` at the end of the address open the room straight away, which is where an empty public showcase sends people.

**See the showcase** and **Make your own** go to the AWS app: [`deploy/cloudflare/_redirects`](../deploy/cloudflare/_redirects) sends `/showcase`, `/showcase/*`, `/app` and `/app/*` to the app's own domain, [splattr.voxelis.in](https://splattr.voxelis.in/), with a 302. Its Worker passes each request on to the function URL ([splattr.md](splattr.md)). The public showcase needs no sign-in and shows only the entries its owner shows; video upload, job history, downloads and share links run in the [signed-in AWS app](aws-setup.md#the-website).

## Contribute and deploy

Edit `site/` for the public pages, `app/viewer/` for the shared viewer, or `scripts/build_demo_scene.py` for the Lantern Room. Open a pull request to `main` and check the **Public demo** workflow. It tests the viewer and builds the Cloudflare bundle. Once the change is merged, the same workflow publishes the tested commit to [kiroween.voxelis.in](https://kiroween.voxelis.in/).

The [Actions tab](https://github.com/Voxelis-Org/Voxelis-Kiroween/actions/workflows/public-demo.yml) shows deploy status. To redeploy the current `main` without a code change, select **Run workflow** and choose `main`.

### Deployment credentials

The `kiroween-production` GitHub environment is restricted to `main`. Set `CLOUDFLARE_ACCOUNT_ID` as an environment variable and `CLOUDFLARE_API_TOKEN` as an environment secret. Use an account-owned token with Workers Editor access scoped to the existing `kiroween` Worker. The workflow uploads a version and sends all traffic to it. The custom domain continues to point to that Worker. See [Cloudflare's Workers permissions guide](https://developers.cloudflare.com/workers/authorization/).

## Build and deploy locally

These commands require Python 3.11+, Node.js 22+, and access to the Cloudflare account that manages `voxelis.in`.

```sh
./scripts/deploy_site.sh --dry-run
./scripts/deploy_site.sh
```

Wrangler uses the account's existing login. The [Worker configuration](../deploy/cloudflare/wrangler.jsonc) maps only `kiroween.voxelis.in` as a custom domain. Cloudflare manages the hostname's DNS and TLS.

[`scripts/stage_site.sh`](../scripts/stage_site.sh) stages the public pages, `_headers`, `_redirects`, and every viewer module, stylesheet and drawing, with the game's layouts and Wisp's lines, under `dist/kiroween-site/`. It copies the E2 logo and favicon from `app/static/`, generates the sample PLY and cameras JSON, and fetches the pinned PlayCanvas engine and its MIT licence. AWS job files, uploads, account data and credentials are outside that list.

Use Wrangler to serve the staged files locally.

```sh
./scripts/stage_site.sh
npx --yes wrangler@4.169.1 dev --config deploy/cloudflare/wrangler.jsonc
```
