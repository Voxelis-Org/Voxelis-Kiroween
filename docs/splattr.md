# Splattr: splattr.voxelis.in

Splattr is the website on its own domain, with a new look in the style of [voxelis.in](https://voxelis.in/) and home listings with a 3D tour. It's the same Lambda website as before (`app/`), so every feature stays: sign-in, uploads, jobs, the 3D viewer, downloads, share links and the showcase.

## The domain

`voxelis.in` is on Cloudflare, like `kiroween.voxelis.in`. A small Cloudflare Worker on `splattr.voxelis.in` ([`deploy/splattr/worker.js`](../deploy/splattr/worker.js)) passes every request on to the stack's function URL and gives the answer back unchanged, cookies and redirects included. Nothing new runs on AWS and nothing is cached.

The website needs three things to work behind it, all in `app/proxy.py`:

- Form posts come from `https://splattr.voxelis.in`, so the CSRF check takes `[website] site_origin` as well as the function URL's own origin.
- Links the website hands out, like a share link or a listing link, use the origin the visitor is on. The Worker names it in `X-Forwarded-Host`, and only `site_origin` is ever taken from there.
- Behind the Worker every request comes from Cloudflare's addresses. The sign-in and enquiry limits count by the visitor's own address, so the Worker sends it in `X-Splattr-Client-IP` together with a secret in `X-Splattr-Proxy`. The website takes that address only when the secret's SHA-256 matches `[website] proxy_secret_sha256`. While that key is empty, no proxy is trusted.

The job bucket's CORS rules in `cloud/aws-setup.yaml` allow `https://splattr.voxelis.in` too, so a browser on the domain can upload video parts and the viewer can read a splat.

### Setting it up

1. Make the Worker's secret on a laptop, and keep it out of chats, git and logs. This prints only its SHA-256:

   ```bash
   python3 -c "import hashlib, secrets; s = secrets.token_urlsafe(32); open('/tmp/splattr-secret', 'w').write(s); print(hashlib.sha256(s.encode()).hexdigest())"
   ```

2. Put the printed hash in `proxy_secret_sha256` in `config.toml` and commit it. The hash isn't a secret: nobody can get the secret back from it.
3. Whoever has the Cloudflare account for `voxelis.in` deploys the Worker, which makes the DNS record and the certificate for `splattr.voxelis.in`:

   ```bash
   cd deploy/splattr
   npx wrangler secret put PROXY_SECRET < /tmp/splattr-secret
   npx wrangler deploy
   rm /tmp/splattr-secret
   ```

4. The account owner redeploys the website from CloudShell, as [aws-setup.md](aws-setup.md#deploying-it) says. That one change set brings the new code, the new `config.toml` and the bucket's new CORS origin. Its only expected changes are `JobBucket` (Modify, no replacement), `WebsiteFunction` and `WebsiteFunctionUrl` as usual.

`ORIGIN` in `deploy/splattr/wrangler.jsonc` is the stack's `WebsiteUrl` output. If the function URL ever changes, change it there and deploy the Worker again.

Sessions are per domain, so someone signed in on the function URL signs in again on `splattr.voxelis.in`. Both addresses keep working.
