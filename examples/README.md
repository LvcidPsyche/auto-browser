# Examples

These are small curl-first examples for common flows.

More walkthroughs:

- `claude-desktop-setup.md`
- `login-and-save-profile.md`
- `fill-a-form.md`
- `extract-feed-posts.md`
- `mcp-resources.md` — MCP resources & subscription notifications
- `claude_desktop_config.json`

Run these from your auto-browser folder. The controller demands its API token, which it
saves to `data/api-token` on first start. Load the header once per shell (if you set
`API_BEARER_TOKEN`, use `$API_BEARER_TOKEN` in place of `$(cat data/api-token)`):

```bash
AUTH=(-H "Authorization: Bearer $(cat data/api-token)")
```

## 1. Create a session

```bash
curl -s "${AUTH[@]}" http://127.0.0.1:8000/sessions \
  -X POST \
  -H 'content-type: application/json' \
  -d '{"name":"demo","start_url":"https://example.com"}' | jq
```

## 2. Observe the page

```bash
curl -s "${AUTH[@]}" http://127.0.0.1:8000/sessions/<session-id>/observe | jq
```

## 3. Capture a lightweight screenshot

```bash
curl -s "${AUTH[@]}" http://127.0.0.1:8000/sessions/<session-id>/screenshot \
  -X POST \
  -H 'content-type: application/json' \
  -d '{"label":"checkpoint"}' | jq
```

## 4. Save a reusable auth profile

```bash
curl -s "${AUTH[@]}" http://127.0.0.1:8000/sessions/<session-id>/auth-profiles \
  -X POST \
  -H 'content-type: application/json' \
  -d '{"profile_name":"example-default"}' | jq
```

## 5. List auth profiles

```bash
curl -s "${AUTH[@]}" http://127.0.0.1:8000/auth-profiles | jq
```

## 6. Resume a new session from a saved profile

This reuses the `demo-default` profile from [`login-and-save-profile.md`](./login-and-save-profile.md), after that
walkthrough's sign-in, save and close steps.

```bash
curl -s "${AUTH[@]}" http://127.0.0.1:8000/sessions \
  -X POST \
  -H 'content-type: application/json' \
  -d '{"name":"demo-reuse","start_url":"http://127.0.0.1:8100/login.html","auth_profile":"demo-default"}' | jq
```

## 7. Type a secret safely

```bash
curl -s "${AUTH[@]}" http://127.0.0.1:8000/sessions/<session-id>/actions/type \
  -X POST \
  -H 'content-type: application/json' \
  -d '{"element_id":"op-password","text":"secret","sensitive":true}' | jq
```

## 8. Ask for human takeover

```bash
curl -s "${AUTH[@]}" http://127.0.0.1:8000/sessions/<session-id>/takeover \
  -X POST \
  -H 'content-type: application/json' \
  -d '{"reason":"Manual checkpoint"}' | jq
```

An isolated session's full link, with its noVNC password, comes from `scripts/takeover_link.sh <session_id>`.

## 9. List MCP tools

```bash
curl -s "${AUTH[@]}" http://127.0.0.1:8000/mcp/tools | jq
```

## 10. Call one MCP tool through the convenience endpoint

```bash
curl -s "${AUTH[@]}" http://127.0.0.1:8000/mcp/tools/call \
  -X POST \
  -H 'content-type: application/json' \
  -d '{
    "name": "browser.list_sessions",
    "arguments": {}
  }' | jq
```
