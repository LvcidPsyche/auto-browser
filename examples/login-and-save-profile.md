# Login once and save an auth profile

Use this when you want a reusable logged-in session.

This walkthrough signs in to a local demo page, [`fixtures/login.html`](./fixtures/login.html), so it needs no
account anywhere. The same steps apply to a site you are authorized to use, for a workflow its terms permit, once its
host is in `ALLOWED_HOSTS` ([`docs/responsible-use.md`](../docs/responsible-use.md)).

It uses the default stack, where every session shares one browser in the `browser-node` container. With isolated
sessions (`docker-compose.isolation.yml`, `docker_ephemeral`), each session's browser runs in its own container and
cannot reach this page.

## Flow

1. Create a session.
2. Navigate to the login page.
3. Take over manually to sign in, including any MFA or CAPTCHA.
4. Save the auth profile.
5. Start future sessions from that profile.

## Serve the demo page

The browser runs in the `browser-node` container, so serve the page from there. With the stack running, run these
from your auto-browser folder in a second terminal, and leave the server running:

```bash
docker compose cp examples/fixtures/. browser-node:/tmp/demo-site
docker compose exec --user browser browser-node python3 -m http.server 8100 --bind 127.0.0.1 --directory /tmp/demo-site
```

The default `ALLOWED_HOSTS` lists `127.0.0.1`, so sessions may open `http://127.0.0.1:8100/login.html`.

## Example

Run these from your auto-browser folder. The controller demands its API token, which it
saves to `data/api-token` on first start. Load the header once per shell (if you set
`API_BEARER_TOKEN`, use `$API_BEARER_TOKEN` in place of `$(cat data/api-token)`):

```bash
AUTH=(-H "Authorization: Bearer $(cat data/api-token)")
```

Create a session and capture the session id:

```bash
SESSION_ID=$(
  curl -s "${AUTH[@]}" http://127.0.0.1:8000/sessions \
    -X POST \
    -H 'content-type: application/json' \
    -d '{"name":"demo-login","start_url":"http://127.0.0.1:8100/login.html"}' \
  | jq -r '.id'
)

echo "$SESSION_ID"
```

Request takeover to sign in by hand:

```bash
curl -s "${AUTH[@]}" "http://127.0.0.1:8000/sessions/$SESSION_ID/takeover" \
  -X POST \
  -H 'content-type: application/json' \
  -d '{"reason":"Complete manual login"}' | jq
```

An isolated session's full link, with its noVNC password, comes from `scripts/takeover_link.sh <session_id>`.

You can also open the local takeover UI directly:

```text
http://127.0.0.1:6080/vnc.html?autoconnect=true&resize=scale
```

In the takeover view, sign in to the demo page with any username and password. The page then reads
`Signed in as <username>`.

After manual login:

```bash
curl -s "${AUTH[@]}" "http://127.0.0.1:8000/sessions/$SESSION_ID/auth-profiles" \
  -X POST \
  -H 'content-type: application/json' \
  -d '{"profile_name":"demo-default"}' | jq
```

Optional sanity check:

```bash
curl -s "${AUTH[@]}" http://127.0.0.1:8000/auth-profiles | jq
```

Close the first session (the default `MAX_SESSIONS` is 1):

```bash
curl -s "${AUTH[@]}" -X DELETE "http://127.0.0.1:8000/sessions/$SESSION_ID" | jq
```

Resume later from the profile and capture the new session's id:

```bash
REUSE_ID=$(
  curl -s "${AUTH[@]}" http://127.0.0.1:8000/sessions \
    -X POST \
    -H 'content-type: application/json' \
    -d '{"name":"demo-reuse","start_url":"http://127.0.0.1:8100/login.html","auth_profile":"demo-default"}' \
  | jq -r '.id'
)
```

Check that it opened signed in: the page text should read `Signed in as <username>`. The demo cookie lasts 24 hours,
so after that the page asks you to sign in again.

```bash
curl -s "${AUTH[@]}" "http://127.0.0.1:8000/sessions/$REUSE_ID/observe?preset=text" | jq -r '.text_excerpt'
```

Close it, so a rerun of this walkthrough has a free session slot:

```bash
curl -s "${AUTH[@]}" -X DELETE "http://127.0.0.1:8000/sessions/$REUSE_ID" | jq
```
