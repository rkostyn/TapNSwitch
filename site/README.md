# Splash Page

The page at [tapnswitch.com](https://tapnswitch.com): one HTML file, one
stylesheet and the app's icons (`favicon.svg`, `favicon.ico` and
`apple-touch-icon.png`, copied from `app/public/`). There is no JavaScript and
no build step.
What it must say is under Splash Page in
[`docs/requirements.md`](../docs/requirements.md).

## Preview it

Open `index.html` in a browser, or serve it the way Cloudflare does (needs
Node.js 22.19 or later):

    cd site/
    npx wrangler dev

`.assetsignore` lists the files that are published. Everything else in this
folder, such as this README, answers 404. **A new file for the page, such as an
image, needs its own line there.**

## Test it

From the repo root, with the API's virtualenv:

    api/venv/bin/python -m pytest site/tests

CI runs the same tests, and checks the copy against `GLOSSARY.md` on pull
requests.

## Cloudflare setup

Done once, by the owner, in the Cloudflare dashboard. After that every push to
`main` that changes this folder goes live, and other branches get a preview
address.

1. **Email Routing**, before the new address is published: turn it on for
   `tapnswitch.com`, add the owner's inbox as a destination address, and open
   the verification mail Cloudflare sends there. Then add a routing rule that
   sends `hello@tapnswitch.com` to it, and send a test mail. Keep the
   destination out of this repo; it is public.
2. **Workers project**: under Workers & Pages, create a project from this
   GitHub repo, separate from the app's.
   - Name: `tapnswitch-splash`, the same as `name` in `wrangler.jsonc`
   - Production branch: `main`, with builds for other branches turned on
   - Root directory: `site` <!-- glossary-ok -->
   - Build command: none
   - Deploy command: `npx wrangler deploy`
   - Preview command, for other branches: `npx wrangler preview`
   - Build watch paths: include `site/*`, so other changes don't redeploy it
3. **Custom domain**: in the project, Settings > Domains & Routes > Add > Custom
   Domain, `tapnswitch.com`. Cloudflare creates the DNS record and the HTTPS
   certificate. Delete any CNAME record already on that name first.
4. **www**: under Rules, add a redirect rule with the wildcard pattern
   `https://www.tapnswitch.com/*`, redirecting to `https://tapnswitch.com/${1}`
   with status 301 and the query string preserved. It needs a proxied DNS record for
   `www`; let the dashboard create one if it offers to. Turn on Always Use HTTPS
   under SSL/TLS > Edge Certificates, so `http://` addresses work as well.
5. **Web Analytics**: add `tapnswitch.com` and leave automatic setup on.
   Cloudflare adds its own cookie-free script as it serves the page, so none
   belongs in `index.html`. If no visits show up after a day, check that the
   script is in the page's source.

Check afterwards that `https://tapnswitch.com` shows the page,
`https://www.tapnswitch.com` lands on it, and
`https://tapnswitch.com/README.md` answers 404.
