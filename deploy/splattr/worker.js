// splattr.voxelis.in: passes every request on to the website's Lambda function URL and gives its
// answer back unchanged, cookies and redirects included. docs/splattr.md says how to deploy it.
//
// It tells the website three things in headers the website reads (app/proxy.py):
//   X-Forwarded-Host      the domain the visitor is on, so links the website hands out use it
//   X-Splattr-Client-IP   the visitor's own address, for the sign-in and enquiry limits
//   X-Splattr-Proxy       the secret PROXY_SECRET, so the website trusts that address
// Any X-Splattr-* header a visitor sends is dropped first, so nobody can pass one of their own.
// ORIGIN, in wrangler.jsonc, is the function URL. PROXY_SECRET is a Worker secret, never in git.

const OWN_PREFIX = 'x-splattr-';
// Headers Cloudflare or the browser set that the function URL must not get from us.
const DROPPED = ['host', 'x-forwarded-host', 'x-forwarded-proto', 'x-real-ip'];

export default {
    async fetch(request, env) {
        const incoming = new URL(request.url);
        const target = new URL(incoming.pathname + incoming.search, env.ORIGIN);
        const headers = new Headers();
        for (const [name, value] of request.headers) {
            if (!name.startsWith(OWN_PREFIX) && !DROPPED.includes(name)) {
                headers.append(name, value);
            }
        }
        headers.set('x-forwarded-host', incoming.host);
        const address = request.headers.get('cf-connecting-ip');
        if (address && env.PROXY_SECRET) {
            headers.set('x-splattr-client-ip', address);
            headers.set('x-splattr-proxy', env.PROXY_SECRET);
        }
        const hasBody = request.method !== 'GET' && request.method !== 'HEAD';
        return fetch(target, {
            method: request.method,
            headers,
            body: hasBody ? request.body : undefined,
            // A 302 or 303 from the website goes to the browser as it is.
            redirect: 'manual',
        });
    },
};
