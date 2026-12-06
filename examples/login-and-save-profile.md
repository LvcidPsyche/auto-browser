# Login once and save an auth profile

Use this when you want a reusable logged-in session.

This walkthrough signs in to a local demo page, [`fixtures/login.html`](./fixtures/login.html), so it needs no
account anywhere. The same steps work on a site you are authorized to use, for a workflow its terms permit
([`docs/responsible-use.md`](../docs/responsible-use.md)).

## Flow

1. Create a session.
2. Navigate to the login page.
3. Take over manually to sign in, and for MFA or a CAPTCHA if one appears.
4. Save the auth profile.
5. Start future sessions from that profile.

## Serve the demo page

The browser runs in the `browser-node` container, so serve the page from there. With the stack running, copy it in
from your auto-browser folder, then start a web server in a second terminal and leave it running (Ctrl-C stops it):

```bash
docker compose cp examples/fixtures/. browser-node:/tmp/demo-site
docker compose exec --user browser browser-node python3 -m http.server 8100 --bind 127.0.0.1 --directory /tmp/demo-site
```

The default `ALLOWED_HOSTS` lists `127.0.0.1`, so sessions may open `http://127.0.0.1:8100/login.html`. Signing in
there keeps one cookie naming the user; the password is neither stored nor sent.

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

Request takeover to sign in by hand (on a real site, this is also where you complete MFA, a CAPTCHA or any manual
recovery):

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

If you just want the raw create-session request:

```bash
curl -s "${AUTH[@]}" http://127.0.0.1:8000/sessions \
  -X POST \
  -H 'content-type: application/json' \
  -d '{"name":"demo-login","start_url":"http://127.0.0.1:8100/login.html"}' | jq
```

After manual login:

```bash
curl -s "${AUTH[@]}" "http://127.0.0.1:8000/sessions/$SESSION_ID/auth-profiles" \
  -X POST \
  -H 'content-type: application/json' \
  -d '{"profile_name":"demo-default"}' | jq
```

Close the first session (the default `MAX_SESSIONS` is 1):

```bash
curl -s "${AUTH[@]}" -X DELETE "http://127.0.0.1:8000/sessions/$SESSION_ID" | jq
```

Resume later. The new session opens the demo page already signed in:

```bash
curl -s "${AUTH[@]}" http://127.0.0.1:8000/sessions \
  -X POST \
  -H 'content-type: application/json' \
  -d '{"name":"demo-reuse","start_url":"http://127.0.0.1:8100/login.html","auth_profile":"demo-default"}' | jq
```

Optional sanity check:

```bash
curl -s "${AUTH[@]}" http://127.0.0.1:8000/auth-profiles | jq
```
