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
   npx --yes wrangler@4.169.1 deploy
   npx --yes wrangler@4.169.1 secret put PROXY_SECRET < /tmp/splattr-secret
   rm /tmp/splattr-secret
   ```

4. Once this branch is merged to `main` (CloudShell's steps clone `main`), the account owner redeploys the website from CloudShell, as [aws-setup.md](aws-setup.md#deploying-it) says. That one change set brings the new code, the new `config.toml` and the bucket's new CORS origin. Its only expected changes are `JobBucket` (Modify, no replacement), `WebsiteFunction` and `WebsiteFunctionUrl` as usual.

`ORIGIN` in `deploy/splattr/wrangler.jsonc` is the stack's `WebsiteUrl` output. If the function URL ever changes, change it there and deploy the Worker again.

Until that redeploy, the domain shows the website already deployed, and its forms, sign-in included, are refused, because the deployed code takes form posts only from the function URL's own origin.

Right after the Worker's first deploy, a network whose DNS asked for `splattr.voxelis.in` before the record existed keeps answering that it doesn't exist for up to 30 minutes, the negative-cache time in the zone's SOA record (1800 seconds). `dig @1.1.1.1 splattr.voxelis.in` shows the record meanwhile. Wait, or use a resolver like 1.1.1.1 or the browser's secure DNS.

Sessions are per domain, so someone signed in on the function URL signs in again on `splattr.voxelis.in`. Both addresses keep working.

## The look

The pages follow voxelis.in's design: the dark ink background, one sticky header with the cube mark, big tight headings, bordered tiles with 16-pixel corners, pill labels and the one blue signal colour (`app/static/style.css`). The font is the system's Helvetica Neue or Arial: voxelis.in's Archivo is under the SIL Open Font License, which isn't on our licence list, so it isn't shipped. On a phone the header's links scroll sideways, so there's no menu script. Every size in the stylesheet comes from one type scale and one spacing scale in its `:root`, and each page has at most one primary button.

Every page is still a plain `str` template in `app/pages.py` with every value through `html.escape`, no inline script or style, and the same Content-Security-Policy. The pages:

| Page | Who sees it | What's new |
|---|---|---|
| `/` | Everyone signed out; a signed-in account goes on to `/jobs` | The landing page: what the pipeline makes, with the featured room's poster and its own numbers, what a scene is for, the pipeline's five steps, the listing features, up to three showcase rooms and short answers. |
| `/signin` | Everyone | The same form, beside the three steps. |
| `/jobs`, `/start`, `/jobs/<job id>` | Signed in | Scenes, New scene and the job's page in the new look. A job's result is a scene: "tour" is only the viewer's Tour mode and what a listing shows. New scene has the upload and our sample video side by side, with one Start button and the filming tips beside them. A finished job's page has one **Share** button beside the title: one click makes the share link, shows it and copies it. The owner of a finished or running job gets **Make a listing**. |
| `/shared/<token>` | Anyone with the link | The scene's viewer under a small "Made with Splattr" label. The job's own address, `/jobs/<job id>`, stays private. |
| `/showcase`, `/showcase/<job id>` | Everyone | Tiles in the new look; the full-window stage is unchanged. |
| `/listings`, `/listings/new`, `/listings/<id>`, `/enquiries` | Signed in, each account its own | New: the listings, below. |
| `/l/<listing id>` | Anyone with the link | New: a listing's public page. |

The viewer walks from the start, with no mode button, and has a Full screen button on every page that shows it. Tour, the help, haunted mode and Pumpkin smash are on the showcase and job pages. Its `embed.js` adds a listing's room buttons and the owner's room tools, and its settings take `ghosts`, which a listing turns off so H and the logo taps can't start haunted mode on someone's flat.

## Listings

A listing is a home for rent or for sale, made from one of the account's own scenes. It's one link, `/l/<listing id>`, that a broker or an owner sends to anyone: the 3D tour with its named rooms, the price and the details, and the ways to get in touch.

1. Film the home and start its scene on **New scene**, as before.
2. On the job's page press **Make a listing**, or pick the scene on **Listings → New listing**. A scene that's still being made is fine: the listing shows the details at once and the 3D tour when it's ready.
3. Fill in the details: rent or sale, the kind of home, the rent or price with the deposit and maintenance in rupees, bedrooms (0 for 1 RK), bathrooms, balconies, the area in square feet, the floor, furnishing, the locality, city and address, when it's free, preferred tenants, amenities, a description, and the contact name, phone and email. An empty title becomes one like "2 BHK apartment for rent in Indiranagar".
4. On the listing's page, walk to each room in the tour, name it and press **Save this room**. Visitors get a **Jump to** button for each. **Use this view** sets where the tour starts.
5. Copy the link, or press **Share** where the browser has a share sheet.

A visitor's page shows the tour, the room buttons, the price in Indian digit grouping (₹1,50,000, and ₹1.25 Cr for a sale), the key facts, the amenities and the description, a link to the area in Google Maps, and a contact card: a Call button when the owner shows their number, an Email button when they gave one, and a message form with a name, a phone or email, a message and an "I'd like to visit" time. On a phone the quick buttons stay along the bottom of the screen. The page has Open Graph tags, so a chat app shows the title and the price with the link, and `noindex` so search engines leave it out.

Messages land in the owner's **Enquiries**, with Call and email buttons, and can be marked as handled. The listings page shows each listing's views, enquiries and new enquiries. A listing can be paused, which makes its link say the home is no longer available, published again, or removed, which makes its link the 404.

### What the table holds

| Item | Key | Holds |
|---|---|---|
| A listing | `listing` / `id#<listing id>` | The owner, the job, the state (live, paused or removed), the details and rooms as JSON text, the start view, the times and the view and enquiry counts |
| The account's list | `account#<name>` / `listing#<listing id>` | When it was made |
| An enquiry | `account#<name>` / `enquiry#<epoch seconds>#<8 hex>` | The listing, the visitor's name, phone, email, message and visit time, new or done, and `expires_at` |
| The enquiry limits | `enquiry-limit` / `address#<SHA-256 of the address>#<UTC hour>` and `enquiry-limit` / `listing#<listing id>#<UTC day>` | A count and `expires_at` |

A listing ID is 10 characters from 31 letters and digits, about 8 x 10^14 IDs, so links can't be guessed. The website never deletes a listing or an enquiry: removing a listing sets its state, and the table's TTL deletes enquiries after `enquiry_keep_days`. Its role's one DeleteItem is for the showcase manager's Remove.

### Safety and privacy

- The public routes are `GET /l/<id>`, `GET /l/<id>/viewer/<file>` and `POST /l/<id>/enquire`. A malformed ID gets the 404 with no table read; an unknown or removed one gets the same 404. The enquiry form takes no session, so it has the origin check but no CSRF token, and every page shows only one listing.
- An enquiry needs a name and a phone number or an email. A hidden field that only robots fill makes the form answer as sent and keep nothing. Each address may send `enquiry_per_address_hour` enquiries an hour and each listing takes `enquiry_per_listing_day` a UTC day, so nobody can fill an owner's inbox or the table. The address is kept only as a SHA-256 in the counter's key.
- A visitor's name and number go only to the listing's owner, the form says so, and they're deleted after `enquiry_keep_days` (90).
- Only the owner's account can see or change a listing's owner pages; anyone else gets the 404. A listing can only use a scene its own account started.
- Nothing about listings costs money: they're table items and the job that already ran. Starting a scene is the same job, with the same limits.

### Its settings

`[website]` in `config.toml`: `site_origin`, `proxy_secret_sha256`, `listing_max_per_account`, `listing_max_rooms`, `listing_max_description_chars`, `listing_max_text_chars`, `listing_max_price`, `listing_max_area_sqft`, `listing_max_count`, `listing_max_floor`, `enquiry_max_message_chars`, `enquiry_keep_days`, `enquiry_per_address_hour` and `enquiry_per_listing_day`, each with its comment there.

### Not done yet

- No email to the owner when an enquiry comes in: they see it in Enquiries. Sending one needs Amazon SES.
- No photos or floor plan beside the tour, which would need uploads to a new prefix of the job bucket.
- No sign-up: brokers and owners use accounts the account owner makes with `app.account_command`, so every job still counts against the website's limits.
