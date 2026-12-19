# Changelog

All notable changes to auto-browser are documented here.

## [Unreleased]

## [1.20.0] — 2026-12-18

A minor release over 1.19.2. Removes the optional browser presentation overrides and adds `HUMAN_LIKE_INPUT` and `AGENT_IDENTITY` settings, along with site-specific metadata cleanups and controller dependency updates. Update the controller and browser-node images together; all packages move to `1.20.0`, with the client, LangChain, and MCP bridge packages changing only in version (and the MCP metapackage's matching `auto-browser-client>=1.20.0` floor).

### Upgrade notes

- **`STEALTH_ENABLED`, `STEALTH_PROFILE`, and `USER_AGENT_POOL` are removed**, along with the browser overrides they set. Setting `STEALTH_ENABLED` to a true value stops startup and names the setting to remove; any other value of these three settings is ignored with a warning.
- **Sessions use the browser's own user agent, time zone, and locale.** Passing `user_agent` on session create or fork still sets the session's user agent.
- **`HUMAN_LIKE_INPUT=false` switches pointer moves, clicks, focus, and typing to direct mode;** the default (`true`) is unchanged. Setting `AGENT_IDENTITY` also selects direct mode and refuses an explicit `HUMAN_LIKE_INPUT=true`. Update both the controller and browser-node images together.

### Added

- **`HUMAN_LIKE_INPUT` (#319).** Set `HUMAN_LIKE_INPUT=false` for direct pointer movement, clicks, focus, and typing without randomized offsets or inter-key pauses while keeping focus checks, actionability checks, and typing-budget limits.
- **`AGENT_IDENTITY` (#320).** Set `AGENT_IDENTITY=<name>` (`[A-Za-z0-9._-]{1,64}`) to append `Agent/<name>` to the browser's native User-Agent on new, forked, and shadow sessions, require explicit `user_agent` overrides to include that token, and use direct input mode.

### Changed

- **Optional browser presentation overrides removed (#317).** Removed `STEALTH_ENABLED`, `STEALTH_PROFILE`, `USER_AGENT_POOL`, and the associated controller and browser-node presentation overrides.
- **Site-specific metadata and benchmark cleanups (#321).** Auth profile saves no longer write a `platform` field (existing saved metadata keys remain readable), unused startup extension state was removed, and the Mind2Web benchmark adapter lane was removed.
- **Controller dependency updates (#318).** Updated 21 pinned Python minor and patch dependencies in `controller/requirements.txt`, `controller/requirements-dev.txt`, and `controller/constraints.txt`.

## [1.19.2] — 2026-12-18

A patch release over 1.19.1. An operator's rejection pauses the agent's own approvals across the controller, and a
click or type whose target cannot be read is refused. A new setting and two placeholders set an isolated session's
takeover URL behind a reverse proxy. Read the upgrade notes first: stop the running controller before you start
1.19.2, which runs one controller process per approval store. The controller and browser-node images change; the
client, LangChain and MCP bridge packages change only in version, in their READMEs and, for the client, in a module
docstring.

### Upgrade notes

- **One controller process per approval store.** Stop the running controller, then start 1.19.2 with one uvicorn
  worker. The image's command runs one worker; if you start uvicorn yourself, pass `--workers 1` and
  `--lifespan on`. A start while another process holds the store waits up to 30 s, then stops with a message that
  names the lock file. A `WEB_CONCURRENCY` above 1 in the controller's environment logs a runtime policy warning at
  the start. At shutdown the controller waits up to 15 s for the approval store's writes: let your process manager
  wait for it. The controller's user needs to write in `APPROVAL_ROOT` and in the directory of `STATE_DB_PATH`;
  leave the lock files it makes there in place.
- **Keep `APPROVAL_ROOT` and `STATE_DB_PATH` outside `ARTIFACT_ROOT`, `UPLOAD_ROOT` and `AUTH_ROOT`.** A start with
  `APPROVAL_ROOT`, or the directory of `STATE_DB_PATH`, inside one of them is refused.
- **An operator's rejection pauses the agent's own approvals** across the controller. With
  `AUTONOMOUS_APPROVALS=true` the agent's approve is refused, and an action under an approval the agent gave itself
  is refused while the pause stands; over MCP the refusal carries the code `approval_suspended`, and an agent step
  carries it in its `execution`. Read the pause at `GET /approvals/agent-pause` and lift it at
  `POST /approvals/agent-pause/lift`, with a JSON body (`{}`, or one with a `comment`); the lift is audited as
  `agent_pause_lifted`, and an operator's approve of the rejected approval takes it out of the pause too. Once
  `API_ADMIN_OPERATORS` is set, only an operator it lists, using a named `API_BEARER_TOKENS` credential, may use
  the two routes. The pause is kept in `.agent-pause.state` in `APPROVAL_ROOT`: back up `APPROVAL_ROOT` whole, dot
  files included. An operator's rejection made while `AUTONOMOUS_APPROVALS` is off is held in the pause too: read the
  pause, and lift it if need be, when you turn `AUTONOMOUS_APPROVALS` on.
- **A click or type whose target cannot be read is refused.** Over REST the action is answered 409
  `target_classification_failed` (retryable), an agent step answers HTTP 409, and an agent run ends at that step
  with status `error`: observe the page again and retry.
- **Approval answers can carry `controller_reason`.** It holds the controller's own sentence on why it asks, for a
  click or type whose target the controller reads as a kind other than the agent's label, and for a browser action
  in the governed profile; `reason` starts with it. Where the approval keeps the typed text hidden, `[REDACTED]`
  follows in place of the agent's reason; otherwise, for such a click or type, the agent's reason follows, and a
  governed action's `reason` is the sentence alone.
- **An operator's rejection in a session is removed once it is older than `APPROVAL_RETENTION_DAYS`,** as other
  decided approvals are; one in controller scope, or one the agent pause holds, is kept.
- **In an upload's `file_path` and a session's `storage_state_path`, write a folder of `UPLOAD_ROOT` or `AUTH_ROOT`,
  or a file in `AUTH_ROOT` itself, as its root lists it.** A name in another case can answer as a missing file, on a
  disk that ignores case too.
- **`ISOLATED_TAKEOVER_PATH` is read as a template.** It takes `{port}` and `{session_id}`; a literal brace is
  written `{{` or `}}`. Another placeholder, a format spec or conversion on one, or an unpaired brace is refused at
  startup.

### Fixed

- Where an approval keeps the typed text hidden, `[REDACTED]` replaces the agent's reason for it in approval records
  and events, witness receipts, and step, run and job records.
- An operator's rejection pauses the agent's own approvals across the controller, until an operator lifts the pause
  or approves each rejected approval it holds.
- One controller process holds an approval store: a second process on the same store does not start.
- A click or type whose target cannot be read is refused (409 `target_classification_failed`, retryable).
- An MCP tool call the approval guard refuses carries the guard's own `code`, such as `approval_suspended`.
- The approval, agent job, session and witness stores answer a record only to the id the controller gave it, and a
  file in a folder of `UPLOAD_ROOT` or `AUTH_ROOT` is found only under the folder name its root lists.

### Added

- **`ISOLATED_TAKEOVER_PORT` sets the port in an isolated session's takeover URL (#277).** `auto`, the default,
  keeps the host port Docker published; `none` leaves the port out, for a reverse proxy that serves
  `ISOLATED_TAKEOVER_HOST` on the scheme's own port (443 with `ISOLATED_TAKEOVER_SCHEME=https`); a number puts
  that port in. An empty value means `auto`, and any other value is refused at startup. Thanks to @mgkvibez
  (#290).
- **`ISOLATED_TAKEOVER_PATH` takes `{port}` and `{session_id}` (#290).** With `ISOLATED_TAKEOVER_PORT=none` or a
  number, a path with neither gives every isolated session's link the same address, and a proxy has nothing to
  pick the session's container by. With `/vnc/{port}/vnc.html?autoconnect=true&resize=scale`, the proxy maps
  `/vnc/<port>/` to that session's published port, and noVNC opens its WebSocket beside the page, at
  `/vnc/<port>/websockify`, so it follows the same rule. The proxy passes the browser's `Host` header through.
  A path without its leading slash gets one. `{port}` is the published host port whatever `ISOLATED_TAKEOVER_PORT`
  is, including `none`, where it appears only in the path. Any other placeholder, a format spec or conversion on
  one, or an unpaired brace, is refused at startup, and so is a placeholder together with
  `ISOLATED_TUNNEL_ENABLED=true`: a tunnel's link goes straight to the container.

### Documentation

- **The MCP client guide** describes the agent pause and one controller process per approval store, **the
  production hardening guide** the pause and what a failed target read answers, **the deployment guide** the one
  process and the pause file in a backup, and **the LLM adapter guide** what an agent step meets under the pause and
  on a failed target read. `.env.example` notes the pause and the one process beside the settings they touch.
- **`docs/responsible-use.md`** covers authorized use, which contributions the project accepts, testing on local
  pages or `example.com`, and how a platform can reach the maintainers privately. The README, `CONTRIBUTING.md`,
  `AGENTS.md`, the pull request and issue templates and the three package READMEs point to it.
- **The login-and-save-profile walkthrough signs in to a local demo page** served from `browser-node`, instead of a
  live third-party sign-in page. Signing in through human takeover is now a normal step, and the walkthrough closes
  the first session (`MAX_SESSIONS=1`) and checks that the second session is signed in.
- **The agent eval matrix drops `wikipedia-search-read`,** the only case that started on a public site other than the
  reserved `example.com`.
- **The README no longer embeds the demo GIF,** which used a live third-party sign-in page.

## [1.19.1] — 2026-12-06

A security release over 1.19.0. An explicit per-session `proxy_server` is refused unless `ALLOWED_PROXY_HOSTS` lists
it, never takes the default proxy's credentials, and is no longer offered on MCP's `browser.create_session`; a proxy
persona saved through the API or MCP is held to the same list when it is saved and each time a session uses it. A
share link's observe poll returns the page's address without its credentials, query string or fragment. Typed secrets
no longer reach orchestrator step results, run logs or job records, and the approval of a type on a secret or unread
field keeps only a keyed digest on disk. A type's preview reads its field in the isolated world, and one rule now
judges secret field names on every surface, reading attributes only in the null namespace. Chromium is 159.0.8154.6
(Playwright 1.65.2 in the controller and 1.65.1 in browser-node). Ten page-script constants that no application code
used are removed.

Read the upgrade notes first: an explicit `proxy_server` on `POST /sessions`, and a persona saved through the API or
MCP, needs its proxy in `ALLOWED_PROXY_HOSTS`, and MCP callers choose a `proxy_persona` instead; review
`PROXY_PERSONA_FILE` for personas saved through the API before the upgrade; orchestrator step results and job records
carry `[REDACTED]` for typed secrets; and a pending or approved type on a secret or unread field from before the
upgrade is to be requested again.

The controller and browser-node images change; update them together, since Playwright's server takes only a client of
its own major.minor. The client, LangChain and MCP bridge packages change only in version.
Advisories: GHSA-qvmp-v9x6-qwp3, GHSA-2wqq-mcxv-mxv8, GHSA-vhw9-32f7-j6vg, GHSA-gh2m-vgxw-67w6, GHSA-jvhm-389h-vgcf,
GHSA-pjvj-xg4r-8x56 and GHSA-4gxw-fhhg-g4wq, fixed in this release.

### Upgrade notes

- **Orchestrator step results now redact typed secrets, reversing the earlier note that `decision` kept what
  the model wrote (`CHANGELOG.md` 1.18.0).** Whenever a step is marked `sensitive=True`, its execution sets
  `text_redacted=True`, or its approval read the field as `secret`/`unread`, `decision["text"]` is replaced with
  `"[REDACTED]"` and `raw_text` is omitted before returning HTTP responses, writing `agent_steps.jsonl` /
  `agent_runs.jsonl`, or storing job records. `AgentJobStore.startup()` scrubs pre-1.19.1 job JSON files; operators
  who require retroactive scrubbing of older per-session `agent_steps.jsonl` / `agent_runs.jsonl` files should rotate
  or remove historical session artifact directories.
- **Approvals on secret/unread fields now store keyed digests on disk.** Non-`sensitive` `type` approvals
  whose field read as `secret` or `unread` now store only a keyed HMAC digest in the approval file store and SQLite
  (`PRAGMA secure_delete = ON`), keeping plaintext in memory only for 24 hours; pending or approved secret/unread
  approvals from before a controller restart or migration will require re-requesting approval via the existing
  `PermissionError` message. An operator's rejection of such a `type` (or of a `sensitive` one) still stops an
  agent's own approval of the same action after a restart, matched on everything but the text.
- **Per-session `proxy_server` overrides are refused by default and removed from MCP `browser.create_session`.**
  Operators who pass explicit `proxy_server` values on `POST /sessions` must list allowed targets in
  `ALLOWED_PROXY_HOSTS` (exact `scheme://host[:port]`, `host:port`, or `host`, comma-separated; no wildcards;
  `http`, `https`, and `socks5` schemes only—`socks5h` is refused because Chromium 159 does not support it: a page
  load through it fails, and `socks5` already has the proxy resolve host names).
  MCP callers should select an operator-configured `proxy_persona` instead. A persona saved (created or updated)
  through the API or MCP (`POST /proxy-personas`, `browser.create_proxy_persona`) is held to the rules of an explicit
  `proxy_server` too. Its server must be a plain `scheme://host[:port]` (a trailing `/` is allowed): one that carries
  a username and password, uses `socks5h`, or has a path, a query, a fragment or a port that does not parse is refused
  as invalid (400, or a tool error) even when its host is listed, and one whose host is not in `ALLOWED_PROXY_HOSTS`
  is refused with 403 (or a tool error). A save that passes is stored as its canonical `scheme://host:port` and marked
  `"saved_through": "api"` in `PROXY_PERSONA_FILE`. Updating a hand-written persona through the API, to rotate its
  password for example, therefore needs its server to pass both checks. A marked persona is checked again each time a
  session uses it, so removing its host from `ALLOWED_PROXY_HOSTS` stops it, as does a hand edit that leaves it a
  server the check cannot parse: the session is refused (403 on `POST /sessions` and fork, the cron webhook's answer
  for a refused run, a tool error on MCP). `DEFAULT_PROXY_SERVER` and personas the operator writes in
  `PROXY_PERSONA_FILE` keep working without `ALLOWED_PROXY_HOSTS`. Personas saved through the API or MCP before 1.19.1
  carry no mark and are treated as hand-written, so review `PROXY_PERSONA_FILE` after upgrading and remove any whose
  server you did not mean to allow.

### Security

- **Orchestrator and agent job storage no longer persist plaintext typed secrets.** Before, `BrowserOrchestrator`
  and `AgentJobQueue` wrote raw `decision["text"]` and `raw_text` to HTTP responses, `agent_steps.jsonl`,
  `agent_runs.jsonl`, and job JSON files even when `sensitive=True` or `text_redacted=True`. Both now redact secret
  typed text and drop `raw_text` before creating `AgentStepResult`, and `AgentJobStore.startup()` scrubs pre-upgrade
  job records.
- **Approval storage no longer persists plaintext passwords on secret/unread fields when `sensitive=False`.**
  Before, `ApprovalStore._stored_action` hashed `action.text` only when `action.sensitive` was `True`, leaving
  plaintext on disk and in SQLite for non-`sensitive` `type` approvals on `secret`/`unread` fields. Now all
  secret/unread `type` approvals are stored as keyed digests, `_actions_match` and `_needs_held_text` match and
  restore held text cleanly across reuse and `field_read` transitions, SQLite enables `PRAGMA secure_delete = ON`,
  and startup migrates pre-1.19.1 plaintext secret/unread records with a one-time `VACUUM`.
- **Type action previews now show typed text only for ordinary read-write text fields that read not secret in the
  isolated world, and report `text_redacted_reason` when withheld.** Both `element_id` and selector-mode `type` holds
  now run inside the isolated `PageWorld` (`FocusedField`) so main-world prototype or `document.activeElement`
  spoofing cannot trick a preview into showing a password, check closed shadow roots via a single bounded CDP
  `DOM.describeNode` call, and propagate `text_redacted_reason` into trace events and Playwright exports.
- **Secret field names are now judged by one unified linear rule across DOM reads, approvals, network headers,
  witness receipts, run traces, and tool-call URL previews, and page scripts read attributes strictly in the null
  namespace (`getAttributeNS(null, ...)`).** Before, separate surfaces checked different word lists (missing names
  such as `cvv`, `pin`, `ssn`, `passwd`, `api_key`, `cc-csc`, and `one-time-code`), URL previews left `#fragment`
  parameters unscrubbed, and non-null-namespace decoy attributes could shadow real field attributes under
  `getAttribute`. All surfaces now share `pii_secret_fields` (with the 25-name plain allowlist such as `max_tokens`
  and `next_page_token`, a 256-character fail-closed name cap, and deterministic structural caps on raw CDP DOM
  nodes/attributes and trace item count/depth so ordinary large pages and multi-step runs stay intact while hostile
  payloads fail closed).
- **Docker publish workflow now isolates PR builds to `contents: read` and gates `workflow_dispatch` on `main` or
  `v*` tags with green CI.** Before, `pull_request` jobs shared write permissions with the publish job and
  manual `workflow_dispatch` runs could push and attest `sha-*` images from unreviewed branches.
- **Explicit per-session `proxy_server` overrides now require `ALLOWED_PROXY_HOSTS`, never inherit default proxy
  credentials, and are no longer exposed on MCP `browser.create_session`.** Before, `browser.create_session` in the
  default `curated` MCP profile and `POST /sessions` forwarded arbitrary `proxy_server` URLs (such as cloud metadata
  or internal hosts) without an allowlist check, and an explicit `proxy_server` without credentials silently fell back
  to `DEFAULT_PROXY_USERNAME` and `DEFAULT_PROXY_PASSWORD`. Now `SessionCreation.create` refuses explicit
  `proxy_server` unless it matches `ALLOWED_PROXY_HOSTS` (default empty), rejects embedded URL credentials,
  whitespace/control chars, and unsupported `socks5h`, forwards only the canonicalized `scheme://host:port` to
  Playwright, binds credentials strictly to their proxy source, strips `proxy_server`/`proxy_username`/`proxy_password`
  from MCP `browser.create_session` (retaining `proxy_persona`), strips embedded credentials from persona API
  summaries, and records credential-free `proxy_target` in `session_created` audit and witness metadata. A persona
  saved through `POST /proxy-personas` or MCP `browser.create_proxy_persona` (in the `full` profile), which could
  still point a `proxy_persona` session at such a URL, now passes the same check when it is saved and again each time
  a session uses it, while personas written in `PROXY_PERSONA_FILE` by hand are not checked, and persona summaries
  also strip credentials from a server written without a scheme (`user:pass@host:port`).
- **`GET /share/{token}/observe` now strips authority credentials, query strings, and fragments from the returned
  URL.** Before, shared view polls returned raw `session.page.url`, exposing OAuth query parameters (including
  percent-encoded names) and `#access_token=...` fragments to unauthenticated share link viewers. The route now
  returns only the credential-free scheme, host, port, and path.

### Fixed

- **`scripts/check_playwright_pins.py --installed` now verifies installed pip and npm Playwright versions against the
  repository pins**, catching stale local `.venv` or `browser-node/node_modules` installs even when both sides share
  the same stale Chromium revision.
- **Benchmark & eval script reliability:** `benchmarks/webarena/run_stage0.py` now writes `run.json` after live
  smoke execution with the real status (`smoke-executed`/`skipped`/`failed`), passes `base_url="http://127.0.0.1"`,
  sets `API_BIND_SCOPE=loopback` and `ENABLE_TRACING=true`, checks observe/screenshot responses, closes sessions
  before fetching `GET /sessions/{id}/trace`, saves screenshots and traces, and returns non-zero on failure;
  `benchmarks/adapters/verifier_adapter.py` reads `auth_state.profile_name`; `ControllerEvalClient.run_spec()` always
  closes its session in `finally`; and `scripts/fixture_live.py` uses exit code `77` for skipped runs instead of `0`.
- **A shutdown that lands while a run's step, a returned run's end or a refusal is being written no longer leaves
  the job's record and its audit saying different things.** Before, a job stopped while a step was being recorded
  could read after the restart as interrupted on restart (`agent_job_interrupted_on_restart`) though its audit
  already held the interruption, and one stopped while its end was being recorded could be listed completed or
  failed while its last audit event said it was interrupted. Now a job a shutdown stops while a step is being
  recorded keeps that step and reads interrupted (`agent_job_interrupted`) once the stop is recorded and after a
  restart. Stopped while its end is being written to its record, a run that has returned keeps its completed or
  failed status and its result, and a job refused because the operator who queued it no longer has a named
  credential keeps its failed status and reason; their audit ends with `agent_job_finished`, not an interruption.
- **A popup's console output from while it loaded is no longer missing.** A popup's early console lines (an OAuth
  callback's, say) were missing from `get_console_messages` and from the console messages in the agent's
  observations: on every run for a line that reached Playwright before Playwright reported the popup, such as one an
  opener wrote to the console of a window it had just opened onto a page, and on a busy machine for a line the popup
  logged as it loaded, when the controller handled the popup's report late. The controller subscribed to a page's
  console output only once Playwright had reported the page, and Playwright passes a console message on only to a
  subscriber it already has. It now subscribes to the console output of each session's browser context as it sets
  the session up, before the session's first navigation, and keeps a message only as the output of a page the
  session has attached, judged by its page as before.

### Changed

- **The seccomp profile for Chromium's sandbox follows moby's default as Docker Engine 29.10.0 ships it** (it was
  29.9.2's). One rule differs: the `socket` call is allowed for the address families moby now lists, where it was
  allowed for every family below 38. For the twelve left out (3 to 6, 11, 12, 19, 20, 23, 25, 34 and 37: AX.25,
  IPX, AppleTalk and other legacy protocols) the call is refused, and Unix, IPv4, IPv6 and netlink sockets open
  as before; both measured in a container under the old profile and the new.
- Controller dependencies: FastAPI 0.165.0 (`>=0.165.0,<0.166`), pydantic 2.14.4, pydantic-core 2.50.5,
  pydantic-settings 2.16.3, pyotp 2.12.1, annotated-doc 0.0.7, certifi 2026.11.20 and PyYAML 6.0.4. Development
  and test tools: pytest-asyncio 1.5.0 (`>=1.5.0,<1.6`), ruff 0.17.6, coverage 7.17.4, cachecontrol 0.15.0,
  filelock 4.3.0 and platformdirs 4.14.8. `controller/constraints.txt` is resolved again under a cutoff of
  2026-11-22 03:00 UTC, the one its header names.
- One-time codes are still typed for 80-bit secrets (16 base32 characters), which many sites issue and pyotp 2.12.1
  refuses by default (its minimum is 112 bits): the autofill sets that minimum to zero through the class attribute
  pyotp documents for it, and the code it types is pyotp's own.
- **The packages are built with the build tools the repository pins.** `controller/constraints.txt` now pins the two
  build backends the packages name, setuptools 84.2.1 and hatchling 1.33.0, and what hatchling needs (pathspec 1.1.1,
  tomlkit 0.15.2 and trove-classifiers 2026.9.21.13 are new to it), through a third input,
  `controller/requirements-build.txt`, which also names pip; it already pinned build 1.6.1 and pip 26.3. The release
  workflow and CI's `package-build` job install build, and the pip that build installs each backend with, under that
  file, and they and the release audit hand it to every build with build's `--dependency-constraints-txt`, which holds
  the backend each build installs to the version the file pins; before, each build took the newest release its
  `pyproject.toml`'s floor allowed. Measured on the three published packages with a copy of the file that pins each
  backend one release back: their builds took the older backend with the option and the newest without it. After the
  last build, `scripts/check_wheel_build_tools.py` fails unless the build and pip installed in the Python that ran the
  builds are the versions the file pins, and the backend and version each wheel names in its `WHEEL` file are the ones
  it pins. The release workflow runs it before the artifact upload, so another build or pip, or a wheel built with
  another backend version, stops the release before anything is uploaded to PyPI.
- **Chromium 159.0.8154.6, up from 156.0.8078.4: Playwright 1.65.2 in the controller (pip) and 1.65.1 in
  browser-node (npm), up from 1.64.1 on both.** The two name the same Chromium build, and Playwright's server takes
  only a client of its own major.minor, so update the controller and browser-node images together. Running the
  controller from a checkout: after installing the new requirements, run `python -m playwright install chromium`.
  Chrome stable for Linux was 158.0.8127.88 on 2026-11-24; 159.0.8154.6 is the first Chrome 159 beta build.
  `controller/constraints.txt` no longer pins pyee, which Playwright 1.65 does not use.
- `browser.get_cookies` with `urls` returns what Playwright 1.65 matches, which follows the cookie rules more
  closely: a cookie whose path is `/api` is no longer returned for `/apiv2` (it still is for `/api/x`), and a
  host-only cookie of `h.example` is no longer returned for `sub.h.example`. Measured with both Playwright versions.
- Playwright 1.65's default `--disable-features` list adds `HttpsFirstBalancedModeAutoEnable`,
  `TcpPortRandomizationWin` and `PreconnectToSearch`, and drops `DialMediaRouteProvider`, `GlobalMediaControls`,
  `BlockOriginHeaderModificationOnRedirect`, `Translate` and `AutoDeElevate`. The copy browser-node and the
  controller pass, which keeps storage partitioning on, follows it.
- **Attach modes: some Chrome builds, not every Chrome from 155 on, abort a credentialed, preflighted cross-origin
  redirect without the switch.** The README, `docs/deployment.md`, `docs/production-hardening.md`, `.env.example` and
  the readiness warning said that while the gate is attached, Chrome 155 and later abort a credentialed cross-origin
  request that needed a CORS preflight once it is redirected. They now say that some builds do: of the Chrome for
  Testing builds measured on Windows, 156.0.8078.4 aborts it, and 155.0.8059.84, 156.0.8078.47, 156.0.8078.80,
  157.0.8103.38, 158.0.8127.88 and 159.0.8154.6 follow it. The documented switch,
  `--disable-features=BlockOriginHeaderModificationOnRedirect,AvoidCorsURLLoaderRestartOnRedirect`, is unchanged, for an
  operator's Chrome that aborts. The controller's log warning now says that it is older Chrome (Chromium 151) that fails
  cross-origin 307/308 POST redirects in the operator's own tabs while the gate is attached; the builds above let 307
  and 308 through.
- The stealth user-agent pool claims Chrome 159 and 158, and Edge 159, to match the Chromium 159 browser-node ships.
  It claimed Chrome 156 and 155, and Edge 156.
- A saved auth profile's `platform` label is no longer set for one of the four sites it recognised: a profile saved from
  that site now has `"platform": null`. Profiles saved earlier keep the label they were saved with.

### Removed

- Ten page-script constants of `app.browser_scripts` that no application code has used since 1.0.5. Only code that reads
  them from that module is affected.
- One `app.state` name kept for old extensions: an old extension that reads it gets `AttributeError` where it got
  `None`.

## [1.19.0] — 2026-11-22

A security and correctness release over 1.18.1, from the findings the reviews of 1.18.1 left open and from reviews of
this release's own changes. A Codex decision call starts no MCP server from the system, managed, home or project
configuration and turns Codex's command tools off, and a Claude Code call loads no MCP server. In an image built with
`INSTALL_AGENT_CLIS=true`, Codex's own sandbox now runs beneath the CLI sandbox. A form's named controls and a
document's named elements no longer answer for the reads that decide where a type's text goes, what its approval shows
and what a click lands on. Under the CLI sandbox, a provider CLI can no longer signal the controller, or reach an
abstract Unix socket of a process outside it, on Linux 6.12 or later, and no longer reaches the temp files the
controller now keeps in `/data`; the sandbox's check takes in the controller's whole import path, the `.env` it reads
its settings from, where the compliance manifest and the host bridge's socket are kept, and the stores no setting
names. The root (Glama) image starts again; it had failed at every start since 1.15.0.

Read the upgrade notes first: an image built with `INSTALL_AGENT_CLIS=true` is to be built again; a uvicorn you start
yourself takes `--lifespan on`; a controller run on a host with the CLI sandbox is started from its own directory; one
controller runs on a `/data`; the Codex host bridge's unit is installed again; and a Codex decision call asks Codex
two questions before it runs, and is not made where an answer is not the call's.

The controller image and the root (Glama) image change; the browser-node image changes in its base, now pinned by
digest, and in what its build is sent; the client, LangChain and MCP bridge packages change only in version.
Advisories: GHSA-9v9h-gv73-5jjp, GHSA-c2cr-c94c-2v34 and GHSA-vpxx-qj67-35rj, fixed in this release.

### Upgrade notes

- **Rebuild an image built with `INSTALL_AGENT_CLIS=true`.** Its codex now comes from Codex's GitHub release, not from
  npm (see Fixed); an image built before keeps the npm package's codex, whose own sandbox cannot run under the CLI
  sandbox, until it is built again with the compose files and `.env` you run it with. Under
  `docker-compose.host-subscriptions.yml` that is
  `docker compose -f docker-compose.yml -f docker-compose.host-subscriptions.yml up -d --build`: the overlay sets
  `INSTALL_AGENT_CLIS=true`, and `docker compose build controller` without it builds an image with no CLI unless `.env`
  or the shell's environment sets it. In the rebuilt image Codex's own sandbox runs beneath the CLI sandbox under
  `read-only` and `workspace-write`, and the image disables the MCP servers a Codex home names (see Security). With
  `INSTALL_AGENT_CLIS=true` the build now stops on an architecture other than amd64 and arm64, for which no codex build
  is pinned.
- **If you start uvicorn yourself, add `--lifespan on`** (`docs/deployment.md` gives the whole command). Without it a
  malformed `CONTROLLER_ALLOWED_HOSTS` still leaves the controller serving a 500 to every request (see Fixed). The
  image's command and the root image's entrypoint pass it.
- **If you run the controller on a host with the CLI sandbox, start it from its own directory.** The sandbox now judges
  the controller's whole import path (see Security), and `uvicorn` and `python -m uvicorn` put the working directory
  first on it: started from `/` (a systemd system service's default `WorkingDirectory=`), the provider CLI calls are
  reported (one warning), and with `CLI_SANDBOX_REQUIRED=true` none runs, though no CLI can write a module there. Start
  it from `controller/`, as the image does from `/app`, or set the service's `WorkingDirectory=` to it.
- **Run one controller on a `/data`.** At its start the controller now empties its own temp directory,
  `/data/controller-tmp` (see Security), so a second controller that the same user starts on the same `/data` removes
  the temp files the first is using: the screenshot of an OCR in progress, and the profile and downloads of a browser
  Playwright launched for it.
- **The Codex host bridge's unit names its checkout `/path/to/auto-browser`, a placeholder: install it again to take up
  what changed.** It named one developer's checkout in your home, in `WorkingDirectory=` and in the option's commented
  `InaccessiblePaths=` lines (see Changed). A copy installed before keeps that path, or the one you put there, and none
  of this. To take up the new unit, in this order, so that the bridge never runs without the lines you changed:
  1. keep a copy of the one installed:
     `cp ~/.config/systemd/user/codex-host-bridge.service ~/codex-host-bridge.service.kept`;
  2. stop the bridge: `systemctl --user stop codex-host-bridge.service`;
  3. from your checkout's root, run the steps `docs/deployment.md` gives (the Codex host bridge's user-service
     template), which put the checkout's path in place of the placeholder, enable the unit without starting it, and
     refuse, before they make or write anything, a path the unit cannot take (a space, a quote, or one of `&`, `|`, `\`,
     `%`) or a run from a directory that does not hold `ops/systemd/codex-host-bridge.service`;
  4. where you had turned the option on, take the comment marks off the new copy's `PrivateUsers=`, `InaccessiblePaths=`
     and `ExecStartPre=` lines and add any path you had added to its lists; carry over from the kept copy any other line
     you changed;
  5. `systemctl --user daemon-reload`;
  6. start it: `systemctl --user start codex-host-bridge.service`.

  A copy made with `cp` alone and not edited does not start: systemd cannot change to its `WorkingDirectory=`.
- **A Codex decision call asks Codex two questions before it runs, and is not made where an answer is not the call's.**
  Before each `codex exec` the controller (`OPENAI_AUTH_MODE=cli`) and the Codex host bridge now run
  `codex <the call's -c flags> features list` (the look) and `codex <the call's -c flags> mcp list --json` (see
  Security), and the list once more where it names a server that is on: two short Codex commands before each call, or
  three. The bridge uses the host's own Codex, the one `--codex-path` names (`codex` by default), which has to answer
  both. The call is not made, and the agent step fails once, with no retry, as `502` (`Provider request failed`), where:
  - a feature the call turns off still reads on in the look (each but `unified_exec`, which on its own brings the model
    no tool). A profile the configuration selects, the managed configuration, a `[features]` table in
    `/etc/codex/requirements.toml` or an older name for the feature in the home config's `[features]` table can turn one
    back on against the command line. The controller's log names the feature, and the bridge's does for a call through
    the bridge: turn it off in the place that turns it on.
  - a server is still listed as on under the call's table, which sets `enabled=false` for it: codex-cli 0.114.0 keeps on
    one that `/etc/codex/managed_config.toml` names with `enabled = true`, where there is no
    `/etc/codex/requirements.toml`. The controller's log names the server, or the bridge's for a call through the
    bridge: take it out of `/etc/codex/managed_config.toml`.
  - Codex fails either command: it exits non-zero or prints no list, as on a `config.toml` Codex cannot read or parse.
    Where it exited non-zero, the controller's log has what it printed on its standard error, up to a length, or the
    bridge's log for a call through the bridge.

  Either command that does not answer within the call's timeout ends the call as a `codex exec` that times out does.
  Measured with codex-cli 0.114.0, the version the controller image installs.

### Security

- **A Codex call starts no MCP server from the system, managed, home or project configuration.** codex-cli 0.114.0
  starts the MCP servers named in the home's `config.toml` (`CODEX_HOME`, else `~/.codex`), `/etc/codex/config.toml`,
  `/etc/codex/managed_config.toml` and a trusted project root's `.codex/config.toml`, found from `--cd` up to a `.git`,
  and a `-c mcp_servers={}` turns off none of them. Each Codex call, the controller's (`OPENAI_AUTH_MODE=cli`) and the
  Codex host bridge's, now runs `codex <its -c flags> mcp list --json` in the call's own directory, with the exec's
  environment and within the call's timeout, then passes the exec `-c project_root_markers=[]`, which makes the call's
  own directory the project root, and one `-c mcp_servers={"<name>"={enabled=false},...}` that sets `enabled=false` for
  each server listed. Where the list names a server that is not already off, the list is run once more with that table,
  and no `codex exec` is made while a server is still listed as on: codex-cli 0.114.0 keeps on a server that
  `/etc/codex/managed_config.toml` names with `enabled = true`, against that table (measured, where there is no
  `/etc/codex/requirements.toml`). A list that exits non-zero (as on a `config.toml` Codex cannot read or parse, where
  `codex exec` refuses to run too) or prints no list ends the call before any exec too, and one that does not answer
  within the call's timeout ends it as a `codex exec` that times out does. `codex mcp list --json` prints each server's
  environment and header values on its standard output, so nothing of that output goes into a log or an error, on the
  controller or the bridge, but its length and the names of servers it lists. A running bridge answers a call that ends
  so before its exec (a server still on, or a list that exits non-zero or prints no list) with 409, a refusal the
  controller does not retry, and a list out of time with 504. Measured with a server planted in each layer: none
  started, the model was offered no MCP tool, and the decision came back, with and without the image's
  `/etc/codex/requirements.toml`; and with a server the managed configuration keeps on, the call was refused with no
  exec where that file is moved aside, and no server started where it is in place. The `agent-cli-image` workflow checks
  the bridge and the controller's call so.
- **A Codex decision call turns Codex's command tools off, and is not made where Codex still lists one as on.**
  Under the controller's Codex command and the bridge's, codex-cli 0.114.0 offered the model `exec_command` and
  `write_stdin`, and where Codex could run a command (see Fixed), one the model asked for ran without approval. Both now
  pass `-c features.shell_tool=false -c features.unified_exec=false` on every call: the model is offered `update_plan`,
  `request_user_input` and `view_image`, and `apply_patch` where the model's own catalog entry brings it, and the
  decision comes back (measured under `read-only` and `workspace-write`). Codex rejects a file edit the model asks for
  under `read-only`, the default: the `agent-cli-image` workflow sends one for a new file in the call's directory and
  one in the temp directory, and neither is written. Before each call the controller and the bridge also run
  `codex <the same flags> features list` (the look), and make no call where a feature the call turns off still reads on
  (each but `unified_exec`, which on its own brings the model no tool): a profile the configuration selects, the managed
  configuration, a `[features]` table in `/etc/codex/requirements.toml` or an older name for the feature in the home
  config's `[features]` table can turn one back on against the command line. The refusal names the feature in the log.
  The workflow turns at least one feature on in each of those four places: the call is refused in each, and its
  controls, run without the look (and, for the profile and the managed configuration, without the call's feature
  settings), are offered the tools those features bring. A look that exits non-zero, or whose output is not the rows of
  a features list (an empty one, or a line whose first word is not shaped like a feature's name), ends the call as well.
  The decision needs no command: the page goes in on stdin, the screenshot as `--image`.
- **A Claude Code call loads no MCP server.** Claude Code 2.1.72 started the servers of `~/.claude.json` (user and local
  scope) and of the home's `.mcp.json` (the CLI's working directory is its home), and `--tools ""` left them. Each call
  now passes `--strict-mcp-config` with no `--mcp-config`: none loads, and the decision comes back (measured).
- **No MCP server named in Codex's home loads, in an image built with `INSTALL_AGENT_CLIS=true`.** Each Codex call
  passed `-c mcp_servers={}` to load none, but Codex merges a `-c` table into its configuration key by key, so a server
  named in `CLI_HOME/.codex/config.toml` (the host's own, under `docker-compose.host-subscriptions.yml`, or one a
  command of the model's wrote there) stayed enabled: measured with codex-cli 0.114.0, `codex mcp list` still showed it.
  The image now writes `/etc/codex/requirements.toml`, owned by root, mode 0644, holding `mcp_servers = {}`. Codex then
  lists such a server as `disabled: requirements (/etc/codex/requirements.toml)`, and
  `-c mcp_servers.<name>.enabled=true` does not turn it back on. With the image's settings, no grant of the CLI sandbox
  reaches `/etc/codex`.
- **A form's named controls and a document's named elements no longer answer for the reads that decide where a type's
  text goes, what its approval shows and what a click lands on.** These in-page scripts read parts of the DOM through
  properties. A form's named controls answer for the form's own properties in every JavaScript world (in
  `<form><input name="parentNode"></form>` the form's `parentNode` is that input), and by selector, where the scripts
  run in the page's own world, so does what a page defines on its own nodes. So by selector a shadow root that gave
  itself the element a type named for its `host` made focus in a plain field of another component pass for focus in that
  element, and the text went into the plain field; and a label given a plain field for its `control` made the approval
  of a type into the password field it stands for read `plain` and show the text. By selector, element_id or point, a
  hidden input named `parentNode` in a form inside a button made a click on the form's text read as a press on that
  input, so a click labelled `read` on a "Delete account" button went on unclassified; and a control named
  `isContentEditable` kept an approval's read from counting a form that is editable by what it is in, and so from
  reading the form's secret name. By selector, an image named `elementFromPoint` stood in for the document's own, so the
  check that the pointer finds a click's target threw and the click was refused, and a frame given its own
  `getBoundingClientRect` moved the point it was asked at. Controls named `childNodes` or `ownerDocument` in a form
  inside a "Delete account" button, or in a form drawn as one, made the read of a click's target throw, by selector,
  element_id or point, and one named `innerText` left a form drawn as the button with no name: a click labelled `read`
  on it went on unclassified. A form has no `labels`, but a control so named answers for them: in a form drawn as a
  "Remove" button, a select named `labels` whose option reads "Remove filter" was read as the button's fuller name,
  which excused its short one, and a click labelled `read` on it went on unclassified, by selector, element_id or point.
  One named `shadowRoot` in the form under a click's point made the reads of what is under a point throw: by point the
  click went on unclassified, and by selector on a wrapper the button fills it was refused. By selector an image named
  `defaultView` made the read of a click's target throw, and the read of where a click Playwright places is pressed; and
  by element_id, controls named `checkVisibility`, `getClientRects`, `scrollIntoViewIfNeeded` or `scrollIntoView` (the
  scroll that takes a covered target from under its cover) in the form a click or a type names made it fail. And by
  selector or element_id, a control named `isContentEditable` in a form under a disabled button, an `aria-disabled` one
  or a label for a disabled input made the form read as enabled, so a click on the form pressed it where a click waits
  for its target to be enabled. Each of these now reads as on the same page without them: a type whose focus is in
  another field is refused, the approval reads `secret`, such a click is held for approval, a click or a type they
  failed is made, and a click on such a form waits for the form to be enabled. These reads now go through the
  prototypes' own getters and methods, which each script that makes them (a type's focus checks and its hold on the
  field, the approval's read, the reads of a click's target and of what is under a point, the check that the pointer
  finds a click's target, the place and the watch of a click Playwright places, and by element_id the wait for a click's
  or a type's target to be ready) takes as it starts: those of a node's parent, children, type, root, shadow root, host,
  slot, tag, local name, document and window and whether it is connected, of an element's attributes, text, `matches`,
  `closest`, `getBoundingClientRect`, `getClientRects`, `checkVisibility` and `scrollIntoViewIfNeeded`, of a label's
  `control`, of a document's or a shadow root's focused element and `elementFromPoint`, and `isContentEditable`,
  `querySelectorAll` and the listener methods. In the element ids' world no page script reaches those. An element's
  label elements are read only where its kind has them. And by selector a control named `hasAttribute` in the form a
  type names made the type skip the click that gives its field focus: Playwright's own check that the target is enabled
  read it as a property. That check is now the controller's own read, the one a target by element_id is read by, and the
  type no longer skips the click.
- **An approval's read of the fields a type's text can go to counts them as the browser has them.** It looked an input's
  type up from its `type` attribute trimmed, so `type="hidden "`, which the browser has as a text field, was no field,
  and one named as a secret beside a plain field read `plain` and the approval showed the text. And it counted an
  element inside the one the type names as editable by its `contenteditable` attribute, so a text box named as a secret
  and editable by what it is in was not counted (the same), while one whose attribute says `inherit`, in nothing
  editable, was, though it takes no text. It now takes a form control by the type the browser has, and anything else by
  `isContentEditable` (a hidden input or a checkbox in an editor is still no field). By that alone every block of an
  editor is a field, and an editor of 20,000 paragraphs took 2.9 s to read, over 3 s with an `id` on each, past the
  read's bound of a second: so of an editor it reads the editing host and, inside it, only what carries a `role` or a
  field's name by an attribute other than `id` (a text box named as a secret), and it answers fields alike in every
  attribute once. Such an editor is now read within that bound either way. Inside an editor, a block in the light DOM
  whose parent is editable is no editing host, a `contenteditable` of its own included (focus goes to the editor that
  holds it, measured), and it is read only where it carries a `role` or a field's name by an attribute other than `id`,
  or is the element the type names; 1.18.1 read one with its own `contenteditable` by that attribute. One whose parent
  is not editable (an editor inside a `contenteditable="false"` region of another) is an editing host, and is read. So
  is an editable element at the top of a shadow root though its host is editable: it takes focus and the text itself.
- **An approval's read no longer says `plain` by a field that is disabled, read-only, hidden, in an `inert` subtree, or
  outside an open light-DOM modal dialog or, with none open, the fullscreen element.** A disabled, read-only or hidden
  plain field counted as a field the type's text could go to, so beside a component that takes its keys itself (a text
  box the page draws, whose own name is never read) the approval read `plain` and showed the text. Such a field (hidden
  by `hidden`, `display` or `visibility`, in an `inert` subtree, across shadow roots too, or outside an open light-DOM
  modal dialog or, with none open, the fullscreen element) no longer makes the read `plain`; named as a secret, it still
  makes it `secret`, since a page can enable or show it as the type focuses. While a modal dialog is open, only the top
  one escapes an `inert` subtree it is in, as the browser has it, and which is on top the read cannot tell: so an
  `inert` subtree between a field and the outermost open light-DOM modal dialog it is in counts, and a field not inside
  every open light-DOM modal dialog counts as unable to take text. A field in a top dialog nested under `inert` in a
  lower one, or beside a lower one, so counts as unable to take text though the browser gives it focus (the read fails
  closed). With no modal dialog open, the fullscreen element is modal: it is not made inert by an `inert` subtree it is
  in, and a field outside it counts as unable to take text; while a dialog is open, a fullscreen element escapes no
  `inert` subtree. A field whose walk up to the document runs past 256 steps counts as unable to take text. While a
  modal dialog in the light DOM is open, an `inert` subtree above a shadow root's modal dialog counts. With none open in
  the light DOM, a shadow root's modal dialog stops the walk as the fullscreen element does. Of a fullscreen element in
  a shadow root the document names the host it is in, which stands in for it: a field outside that host is read as
  unable to take text. A plain field the page shows only once what holds it is focused (a search box that opens on
  focus) is hidden when the approval reads it, so that approval now reads `unread` and shows no text, where it read
  `plain`.
- **A fenced frame is a frame to the in-page checks, as an iframe is.** The frame tags they knew were `iframe`, `frame`,
  `object` and `embed`, so a plain field beside a `<fencedframe>` made an approval read `plain` though the text can go
  into the frame's document, and a click by element_id on a button a fenced frame filled went into the frame, where one
  an iframe fills is refused as covered. Two points on one were taken for one element, so a click by coordinates there
  landed off its point, as on no iframe; and a placed click whose target holds one, where the pointer is over it, was
  refused. `<portal>` is on the list as well, though Chromium 156 has no such element.
- **The TOTP autofill reads a field's attributes as a type's hold does.** It read them with a copy of that script of its
  own, through the field's own `getAttribute` and `id`, which a page can define on the field: a promo-code field that
  said it took a one-time code had the code typed into it, and Enter submitted its form (on a checkout page, the order).
  It now reads them with the hold's script, through `Element.prototype`'s.
- **The TOTP autofill stops typing the code once it finds the page has left the named host.** It checked the host before
  the typing and after it, before Enter, but not between the keys, so a key handler that sent the page to another host
  had the rest of the code typed into whatever had focus there (four of the six digits, in one run measured). It now
  checks before each key, in the same step as the key is sent, and types none after a check that finds the page gone: no
  key goes out once the controller has heard the page left. Where its fill of the field failed it pressed select-all and
  Delete into whatever had focus, on whatever page was there by then, which emptied another host's field: each is now
  pressed only where the page is still on a named host and focus is in the field, asked before each key as the code's
  are, and each waits 2 seconds at most for the page, as a type's clear does, past which no code is typed: it waited
  with no bound, and a page that never acknowledged one held the session.
- **A type that clears its field takes its hold on the field before the clear, not after it.** Taken after, the hold
  heard nothing of a focus move during the clear: a select-all handler that sent focus from a password field to a plain
  one in the same element the type named kept the preview of the text meant for the password field, and a move away and
  back between the clear's checks passed them both. Its preview is now withheld. The hold reads the field once the clear
  is done as well, as the hold taken then did: a field the clear's Delete makes a password field keeps no preview
  however it reads once the text is in. By selector, the clear's checks also took focus in a frame inside the named
  element for focus in it, as by `element_id` they do not, and the clear's keys and the text went to the frame's
  document: the type is now refused there (`focus_lost`), unless focus was already in a frame inside it as the type
  began.
- **A field the page makes a password field while the text goes in keeps no preview.** The hold on the field a type's
  text goes to heard only focus moves, and read the field's attributes as it was taken (once the clear was done) and as
  it was given back: a field the text's first key made a password field and its last key a plain one again read plain at
  each, and the preview of a text 13 of whose 14 keys went into a password field was kept, by selector and by
  `element_id` (as in 1.18.1). The hold now hears a change of any attribute it reads (`type`, `name`, `id`,
  `placeholder`, `aria-label`, `autocomplete`) from its take on, and a type during which the page changed one withholds
  its preview, though the attribute came back. That is the cost: a field whose page sets one of them as the text goes
  in, even to the value it had (a page that writes the same placeholder or `aria-label` again at each input), loses its
  preview. A page that changes other attributes of the field (a class, `aria-invalid`, the `value` attribute) changes
  nothing.
- **Under the CLI sandbox, a provider CLI can no longer signal the controller, or reach an abstract Unix socket of a
  process outside it, on Linux 6.12 or later.** The CLI sandbox's Landlock ruleset handled files alone, so a
  prompt-injected CLI, a process of the controller's user, could stop or kill the controller and any other process of
  that user, another call's CLI among them, and connect to an abstract Unix socket any of them listened on. Where the
  kernel has Landlock's scopes (its ABI 6) the ruleset now sets both: a CLI signals, and connects to the abstract
  sockets of, only the processes it started (measured on Linux 6.18: the signal and the connect to a process outside
  answer `EPERM`).
- **The CLI sandbox's check of the controller's own code takes in its whole import path, and no longer all of `/usr`.**
  1.18.1's check took in the controller's package, its interpreter, `sys.prefix`, `sys.base_prefix` and where its
  packages are installed, but not the rest of `sys.path`: on a host run started from a directory a CLI may write
  (`/tmp`, `CLI_HOME`), or with a `PYTHONPATH` entry there, a sandboxed CLI could leave a module (a `json.py`, under
  `python -m uvicorn` or in that `PYTHONPATH` entry) that the controller imported in the standard library's place at its
  next start, outside the sandbox, with no warning, under `CLI_SANDBOX_REQUIRED=true` too. The check now takes each
  entry of `sys.path` (as written, a `..` after a link read after the link, and a relative one taken from the working
  directory) and the standard library's directories in place of the two prefixes, so such a host run is reported, and
  with `CLI_SANDBOX_REQUIRED=true` runs no provider CLI. Where the working directory was removed while the controller
  runs (a release directory swapped under it), a relative entry without a `..` part is passed over, as nothing can be
  made where it leads, and one with a `..` part is reported, as where it leads past the removed directory cannot be
  said; so is a relative `PLAYWRIGHT_BROWSERS_PATH`, `..` or not, which Playwright's driver resolved under that
  directory at its start. With a distribution's Python, whose prefixes are both `/usr`, a directory a CLI may write
  elsewhere in `/usr` (`/usr/local/lib/node_modules`) was reported, and refused under `CLI_SANDBOX_REQUIRED=true`, where
  the controller runs no code from it; it no longer is, unless a program the controller runs leads there. The check
  takes in each directory of the controller's `PATH` too (a relative one, the empty one among them, read from the
  working directory, as `exec` reads it, and `/bin` and `/usr/bin` where `PATH` is not set), and each program the
  controller runs outside the sandbox where `exec` finds it, through its links: `tesseract` and `autossh` in each `PATH`
  directory, `HARNESS_UV_COMMAND`'s program (where `HARNESS_VERIFIER`, `uv` or `ensemble`, runs it) there or as written,
  each later word of that command and each word a shell reads in one (as `sh -c` and `env -S` split a command string,
  read both at space, tab and line breaks alone and at every ASCII whitespace and at its operators, again until no word
  is new), as a program where it has no `/` and as a path (a script it runs or a file it reads or writes, the part after
  `=` of a word and each part of a ':' list among them, but for a URL's host and for the root itself), the files Python
  runs from the working directory for the module each such word may name (the word after `-m`, a `/` in it or not, or
  uv's module after its `-m` or `--module` and any options, and the parts after the first letter and after the first `m`
  of a word led by one `-`, `mod` in `-mmod`, `-uBmmod` or pytest's `-pmod`; each name on the way and the module itself,
  as a package's `__init__` or as a file, in every form this Python imports: source, bytecode, extension; and a
  package's `__main__`; for a name that holds a `/`, the names on the way before the first part that holds one, which
  Python imports before it fails there), the working directory itself wherever the verifier runs (Python puts it, or a
  directory in it, first on the verifier's import path under `-m` or `-c`, from stdin, for a script run from there and
  for an empty part of a `PYTHONPATH` list, and `pytest` collects every `test_*.py` under it: a host run that gives CLIs
  a directory in it is reported; start the controller from one that holds none given, as the image does from `/app`),
  and where Playwright finds shadow browse's Chromium on a host (`PLAYWRIGHT_BROWSERS_PATH` as Playwright joins it, or
  `~/.cache/ms-playwright` where it is unset). `/usr/local/bin`, where npm links a CLI it updates in
  `/usr/local/lib/node_modules`, is reported where a CLI may write it and it is on the controller's `PATH`, and so are a
  `tesseract` on the `PATH` that links into a directory a CLI may write and, with `/usr/local/lib/node_modules` given, a
  verifier npm links into it from `/usr/local/bin`, as 1.18.1 did where the directory given lay in its prefix (`/usr`,
  or the image's `/usr/local`); a `PATH` directory, a verifier named by its path, a script its command runs or a file it
  reads or writes, or a `PLAYWRIGHT_BROWSERS_PATH` in a directory a CLI may write (`/tmp`), which 1.18.1 never judged,
  are reported too: `--log /dev/null` among them, as `docs/deployment.md` says. So is the bytecode prefix, where
  `PYTHONPYCACHEPREFIX` sets one: a `.pyc` a CLI leaves there ran in place of the standard library's `json` at the next
  start (measured), with nothing said. So are the places named by the variables the controller hands those programs,
  where a value holds a `/`, each value read as a word of the verifier's command is (Tesseract's `TESSDATA_PREFIX` and
  `OMP_*`; the driver's `DEBUG`, `DEBUG_FILE`, `DISPLAY`, `WAYLAND_DISPLAY`, `DBUS_SESSION_BUS_ADDRESS`,
  `XDG_RUNTIME_DIR`, judged one way, and its `PW_*` and `PLAYWRIGHT_*` names; `AUTOSSH_*`; those
  `HARNESS_UV_ENV_PASSTHROUGH` hands the verifier, but `HOME`, the temp names, `XAUTHORITY` and `XDG_RUNTIME_DIR`; the
  CA bundles' names and `SHELL`; not `XAUTHORITY`, `HOME`, the temp names or, unless passed through, `PATH`): with
  `TESSDATA_PREFIX` in a directory a CLI may write, a CLI set Tesseract's parameters, file writes among them (measured),
  and nothing was said. The image's import path and `PATH` hold no directory a CLI may write, and it sets no bytecode
  prefix and none of those variables.
- **The CLI sandbox checks the `.env` the controller reads its settings from.** The controller reads `.env` from its
  working directory at its start, and 1.18.1's check judged that directory only where the controller's own code lay in
  it (a run from a checkout): a host run of installed code started from a directory a CLI may write (`/tmp`, `CLI_HOME`)
  let a sandboxed CLI write the next start's settings there (`CLI_SANDBOX_ENABLED=false`, a token of its own), with no
  warning. That `.env` is now judged with the other places read at the start: reported, and with
  `CLI_SANDBOX_REQUIRED=true` no CLI runs.
- **The CLI sandbox checks where the compliance manifest and the host bridge's socket are kept.** It checked the
  secrets' and the stores' settings, but not `COMPLIANCE_MANIFEST_PATH`, which the controller writes at its start where
  `COMPLIANCE_TEMPLATE` is set, through a temporary file beside it, or `OPENAI_HOST_BRIDGE_SOCKET`, whose answers the
  controller takes for the bridge's Codex. Set in a directory a CLI may write (`CLI_HOME`, `/tmp`), a sandboxed CLI
  could leave a link at the manifest's temporary name, which the controller's next start writes through, or bind a
  socket of its own at the bridge's path and answer the controller's Codex calls, with no warning, under
  `CLI_SANDBOX_REQUIRED=true` too. The manifest is now checked as a store is, and the socket as a store is but for lying
  outside `/data`.
- **The CLI sandbox checks the stores no setting names.** The isolated sessions' runtime root, `browser-sessions` beside
  `ARTIFACT_ROOT`'s place (each session's browser profile, and the endpoint file the controller takes for its
  browser's), and the witness keys' place where `WITNESS_ROOT` cannot be made, `witness` beside `AUDIT_ROOT`'s, were in
  no list the check judged: `CLI_SANDBOX_WRITABLE=/data/browser-sessions` gave a sandboxed CLI those profiles and
  endpoint files with no warning, under `CLI_SANDBOX_REQUIRED=true` too. Each is now checked as a store is.
- **The host bridge unit's option hides the controller's stores as they are when the bridge starts, not only its
  secrets.** Turned on, it hid the checkout's `.env`, the secrets' places and `data/cli-home` from the bridge's Codex,
  which runs outside the CLI sandbox, and left it the approvals with their digest key, the audit log, the sessions, the
  jobs and the mesh's peers, to read and, where the checkout is the bridge's user's, to change. Its `InaccessiblePaths=`
  lines and its start-up check now name each store's place at its setting's default (`data/approvals`, `data/audit`,
  `data/sessions`, `data/jobs`, `data/memory`, `data/harness`, `data/mcp`, `data/crons`, `data/share`, `data/tunnels`,
  `data/artifacts`, `data/uploads` and `data/compliance-manifest.json`), `data/browser-sessions`, which no setting
  names, and `data/db`, where the docs put `STATE_DB_PATH`, and `data/mesh` in place of `data/mesh/identity`, so that
  the peers file, which the controller replaces by a rename, is hidden with it. The option stays off as shipped, and a
  copy of the unit installed before keeps its old lines (see Upgrade notes).
- **Under the CLI sandbox, a provider CLI no longer reaches the temp files the controller now keeps in `/data`.** The
  controller, and the children it starts, kept them in the system temp directory, which the CLI
  sandbox gives every CLI to write: a prompt-injected CLI, which runs as the controller's user, could read the
  screenshot an OCR writes to `/tmp` while Tesseract reads it, read or replace the profile (its cookies) and the
  downloads of a browser Playwright launches on the controller, as shadow browse does, and read or rewrite what the
  Universal Verifier's command stages there (the trace it is given, which it may read back to judge). At its start the
  controller now makes `/data/controller-tmp`, mode `0700`, removes what an earlier start left in it, and keeps its own
  temp files there, SQLite's among them in the image (a store's sort or temp table larger than its cache, measured
  with the image's SQLite), as Tesseract, Playwright's
  driver, the Universal Verifier's command and `autossh` do theirs; the sandbox closes it to every CLI, and a CLI's own
  `TMPDIR` stays the operator's (measured in the image: the OCR leaves and makes nothing in `/tmp`, and a CLI under the
  sandbox can neither list nor read the directory). Where `/data` is not there, or that directory cannot be made in it
  or be the controller's alone (a link, another user's, a mode other than `0700`), or what an earlier start left in it
  cannot be removed by the controller's user (a directory of mode `0500` holding a file), the controller keeps the
  system temp directory and says why in one warning at its start; the image's root step hands a directory a
  `CONTROLLER_RUN_AS=root` start left back to the controller's user, as it does the controller's other files. Each CLI
  call judges the controller's temp directory as it judges a secret's place: one that lies outside `/data`, in a
  directory a CLI may write, or holds one is one warning, and with `CLI_SANDBOX_REQUIRED=true` an error, and no CLI
  runs. Where the CLI sandbox is off, or there is no Landlock, the directory's mode stops nothing. The host bridge
  unit's option hides `data/controller-tmp` too.

### Fixed

- **Codex's own sandbox now runs beneath the CLI sandbox, in an image built with `INSTALL_AGENT_CLIS=true`.** The image
  installed codex-cli 0.114.0 from npm, whose binary is the musl build. Its sandbox helper opens `/` with `O_PATH`,
  which Rust's standard library drops on musl, so the open reached the kernel as an open of `/` for reading and the CLI
  sandbox refused it: under `CODEX_SANDBOX_MODE=read-only` (the default) and `workspace-write` the helper failed, and no
  command Codex's model asked for ran. Under `danger-full-access`, and with `CODEX_BRIDGE_ALLOW_HOST_EXEC=true`, Codex
  runs the command with no sandbox of its own, beneath the CLI sandbox alone, and those commands ran in 1.18.1's image
  too (measured): 1.18.0's notes and the GHSA-9qq7 advisory said no command ran in any mode. The decision the controller
  asks Codex for needs no command. The image now installs the glibc build of the same release from Codex's GitHub
  release (`rust-v0.114.0`, for amd64 and arm64): it checks the tarball, and then the binary in it, against pinned
  sha256s (the binaries verified first against the release's sigstore bundles) and installs it as
  `/usr/local/bin/codex`, owned by root, mode 0755. npm installs only the image's other CLIs. What a command of the
  model's reaches there, measured with Codex run as the controller runs it (uid 10002, the CLI sandbox's grants, a call
  directory in the CLI home) on Docker Desktop:
  - `read-only`: it reads what the CLI sandbox leaves readable, which inside `/data` is the CLI home (Codex's sign-in,
    and the other CLIs' where they share the home) and, by the CLI sandbox's grants, what `CLI_SANDBOX_WRITABLE` names
    there and the call's screenshot; it writes no file's content and cannot connect (a connect to 127.0.0.1 was
    refused).
  - `workspace-write`: it also writes `/tmp` and its working directory (the call's directory); a file in the home itself
    and one beside Codex's `config.toml` were refused, and it cannot connect.
  - `danger-full-access` and `CODEX_BRIDGE_ALLOW_HOST_EXEC=true`: everything the CLI sandbox allows, which includes
    writing the CLI home (and so the configuration the next call reads) and connecting.
  No setting reads or writes the rest of `/data`. A new workflow, `agent-cli-image`, builds that image on both
  architectures on a change to the controller's Dockerfile, `.dockerignore` or entrypoint, the controller's code
  (`controller/app/`), the Codex host bridge, a file under `scripts/ci/` or the workflow itself. It runs Codex there the
  same way against a stand-in model that asks for
  one command, and fails unless each setting reaches what `docs/deployment.md` ("Codex's own sandbox") says. With MCP
  servers planted where each CLI reads them, it has the Codex host bridge and the controller's Codex and Claude calls
  each make a decision, and fails unless none starts a server, the controller's calls offer the model no command
  tool, and each decision comes back. Other changes to the image's inputs do not start it.
- **The root (Glama) image installs its requirements under `controller/constraints.txt`, as the controller image does.**
  It installed `requirements.txt` alone, so each build resolved the dependency tree afresh and could take a release
  published that hour. No workflow built it: a new one, `glama-image`, builds it and drives it as an MCP client
  (`initialize`, then `tools/list`) on any change to what the image copies, `controller/app` included.
- **A malformed `CONTROLLER_ALLOWED_HOSTS` now stops the image's start, where the controller served a 500 to every
  request.** The Host check refuses a malformed entry (a wildcard written other than `*` or `*.example.com`, brackets
  round anything but an IPv6 address) when the app's middleware is built, at its first call, the lifespan's startup.
  Under uvicorn's default `--lifespan auto` a failure there reads as an app without a lifespan: uvicorn logged
  `ASGI 'lifespan' protocol appears unsupported.` at INFO and served, the controller's own startup never ran, and
  `GET /healthz` answered 500. The image's command and the root image's entrypoint now pass `--lifespan on`, so uvicorn
  logs the error and exits (status 3) without serving.
- **The root (Glama) image's entrypoint starts its stdio bridge only once uvicorn answers `/healthz`.** It polled for 60
  seconds and then started the bridge whatever the answer, so a uvicorn that had already exited left the bridge talking
  to nothing and the container running. It now ends with uvicorn's status (1 where that is 0) when uvicorn exits before
  it is healthy, and with 1 when the 60 seconds run out.
- **The root (Glama) image starts again; it had failed at every start since 1.15.0.** Its entrypoint set
  `SESSION_ISOLATION_MODE=glama_inspect`, a mode no code named, which skipped the startup connect to a browser-node only
  because it was not `shared_browser_node`; 1.15.0 refuses an unknown mode, so the server failed at import and the
  bridge started with nothing behind it. A new setting, `CONNECT_AT_STARTUP` (default `true`), says what the image
  needs: with it `false` the controller starts without connecting to the shared browser-node, and the first call that
  needs the browser connects. The image sets it, and it answers MCP's `initialize` and `tools/list` again (20 tools,
  measured on the image built from this release; `glama-image` checks that both are answered, with at least one tool, on
  every change to what the image copies, and fails on 1.18.1's image). uvicorn's output there now goes to stderr: stdout
  is the bridge's, one MCP message a line, and uvicorn's access log put lines of its own among them.
- **A type into a field in a form with a control named after a DOM property is no longer refused.** A control named
  `nodeType` stopped the focus check's walk up from the field at the form, so focus in the field was not focus in the
  element around it, and the type ended in `focus_lost`. Controls named `addEventListener` and `removeEventListener` on
  a focused form failed the type's hold: by element_id the type failed, and by selector its preview was withheld. One
  named `querySelectorAll` left an approval's read `unread`. By selector, a component whose shadow root defines a `host`
  of its own was refused the same way. And the check before a press that the pointer finds its target no longer runs on
  without end from a form with a control named `parentNode`, which it walked to and back from, holding the page and the
  click: it reads the form's own parent, and stops at 256 steps as the click target's walks do, so a target more than
  256 nodes above what the pointer finds is not found there (a no: the click is then one Playwright places, and for an
  action whose target is read that click is refused). A control named `getAttribute` or `querySelectorAll` made observe
  fail on the page with `TypeError: form.getAttribute is not a function` (or `form.querySelectorAll`): the page summary
  read each form's attributes and fields through the form's own properties. So observe gave no element_id there, and a
  type by selector into a field of the form failed the same way before anything was typed. Observe now lists such a page
  as it lists it without the control, with the control among the form's fields, and a type into the field, by selector
  or by the element_id observe gives, puts its text there. In observe's list a control named `disabled` or `href` gave a
  form `"disabled": true` or `"href": {}`, and a select named `labels` gave it the select's text for its label; and a
  button whose `aria-labelledby` names a form was named by that form's control named `innerText`
  (`[object HTMLInputElement]`). 1.18.1 did the same. Each now reads as without the control.
- **A page whose `addEventListener` or `removeEventListener` throws keeps no more of a type's listeners than those whose
  own removal threw.** By selector the hold on the field a type's text goes to puts its listeners on in the page's own
  world, with what the page has made of those methods. One that threw as it went on ended the take with the listener
  before it left on the field for good, and one that threw as it came off left those after it. Each now goes on and
  comes off on its own: a listener whose own removal throws stays on the field, and the others come off. A hold that
  could not put one on withholds the type's preview, as one whose field lost focus does.
- **A click's own questions to a page that stops answering, and a type's focus check and clear, end at their bounds.** A
  click Playwright places asked its target's handle for the box and set the pointer watch up on it with no bound, and
  the question whether the pointer finds the target asked each handle on its way up the frames with none: a Locator's
  own `timeout` bounds only the look-up of the element. Each is now asked within what the click's budget leaves (each
  call of the question, on its way up the frames, within a second at most), and where one is not answered by then the
  click's result is a timeout, as at any of its other waits; the question before a human-like press is asked within a
  second in all, since its no hands the click to one Playwright places, which needs the rest; the handles it took are
  given back together, the question's within about a second and the click's own within about another (in 1.18.1 they
  were given back one after another with no bound, and a page that answered no disposal held the click). By selector,
  each of a type's checks that focus is in its field answers within a second, and one that does not counts as a no; the
  type's focus click reads its target's box within a second, then has a second for its human-like click (a box not read
  by then makes the click one Playwright places, and a click that runs out of it gives way, as before, to focusing the
  field by script). The clear's select-all and Delete are each bounded at 2 seconds, the least a keystroke is given, and
  where a key is not acknowledged by then the type's result is `typing_timeout`, with none of its text typed. And a type
  whose field cannot be found again is refused before select-all, which was pressed first, into whatever had focus.
- **A click cancelled between pressing the mouse button and letting it go no longer leaves the button pressed.** The
  press sent the button down, paused, then sent it up, and a cancel in the pause (a client that gave up), or while the
  page had not yet answered the button going down, skipped the up: whatever ran next on the page began with the button
  held. It is let go as a drag's is, within 5 seconds, and the cancel then goes on. A click or a drag that went in, but
  whose button is not let go within those 5 seconds, also where the browser does not answer the cancel of the release,
  ends as `mouse_not_released` (504, not to be retried): the button went down and may still be held, so observe the page
  before acting again. A drag's ended as an untyped `RuntimeError`. Where the press or the drag itself failed, was
  cancelled or ran past its deadline, its own error is the one reported, and a release that then fails is only logged: a
  drag at its deadline ends with the deadline's error, which says nothing of the button. Only a cancel that arrives
  while that release is waited for is raised instead.
- **A type cancelled as the page answered one of its keystrokes, or by selector one of its questions, no longer goes on,
  on the image's Python 3.11.** There, `asyncio.wait_for` answered a caller cancelled in the loop turn its call answered
  with that answer, so the cancel was lost: the next keystroke was typed, a key of the clear pressed, or a take read on.
  The bounds of each keystroke and key of the clear now raise the cancel, and by selector so do those of a type's
  questions to its field and of its take's read.
- **The CLI sandbox's launcher makes no Landlock call on a machine whose numbers for those calls it does not know.** It
  called them by the numbers 444 to 446 on any machine, and on alpha, ia64 and MIPS Landlock's calls have other numbers.
  It now runs on x86-64 and arm64, 32-bit x86 and Arm, RISC-V 64, ppc64le and s390x, whose kernels number the calls so,
  and elsewhere exits with its own status and a line naming the machine: provider CLIs then start without it, with the
  "no Landlock" warning, and with `CLI_SANDBOX_REQUIRED=true` none starts. A 32-bit process on an x86-64 kernel that
  names itself `x86_64` is refused too, since an x32 one, whose numbers differ, cannot be told from it; one with the
  32-bit personality (`linux32`) names itself `i686` and is taken, with i386's numbers, its own.
- **The CLI sandbox's warnings name each path whole.** They cut each path they quoted at 200 characters, so a CLI that
  padded the name of a directory it made past that, and swapped in a link to it, hid where the link leads; and a second
  such place, the same in its first 200 characters, made the same text, which is written once for the process, so it was
  never written. What the sandbox refused was not affected.
- **A temp directory or `HOME` of the CLI's that the CLI sandbox does not give is said.** A `TMPDIR`, `TEMP`, `TMP` or
  `HOME` of the CLI's environment that resolves into `/data` outside `CLI_HOME` and the entries of
  `CLI_SANDBOX_WRITABLE`, or that no directory given holds once resolved (one in `/tmp` linked elsewhere, which a CLI
  may swap), and a `/tmp`, `/var/tmp` or `/dev` that resolves into `/data`, got no rule, and nothing was said: the CLI
  could not write there, and the log did not say why. Each written as an absolute path that no directory given holds is
  now one warning, which refuses nothing, as an entry of `CLI_SANDBOX_WRITABLE` is. A `/var/tmp` that is not there is
  still passed over in silence as a shared directory (a `TMPDIR` that names it is said, as one naming any other
  directory that is not there and that no directory given holds is), and a directory written as `CLI_HOME` is (its
  `HOME`, a `TMPDIR`, an entry of `CLI_SANDBOX_WRITABLE`) is named by the home's own warning alone.
- **A directory a CLI may write is no longer left without a rule for lying where a directory dropped later leads.** The
  CLI sandbox gives no rule to a directory that lies in another it gives, and a directory that holds another as written
  takes its place. Judged in turn, a directory passed over for lying where an earlier one leads kept no rule once a
  later entry took that one's place, though it lay in nothing kept: a `TMPDIR` where `HOME` leads, with `HOME` a link in
  an entry of `CLI_SANDBOX_WRITABLE`, or `CLI_SANDBOX_WRITABLE=/opt/link,/srv/t/sub,/opt` with `/opt/link` leading to
  `/srv/t`. The CLI could not write it (closed, not open). Each is now judged again against what is kept: both get a
  rule of their own.
- **The host bridge unit's start-up check refuses a directory left searchable.** The commented `ExecStartPre=` check of
  the option that hides the checkout's secrets from the bridge refused a start only while a hidden path could still be
  read (`-r`), so a directory left searchable but not readable passed, though a file in it whose name is known still
  opens (`data/auth/profiles/...`). It now refuses one that can be read or searched (`-x`), with a message that says so.
  A copy of the unit installed before keeps the old check (see Upgrade notes).

### Changed

- **Every image's base is pinned by digest, its tag kept for the reader.** The controller, browser-node and root (Glama)
  images build on `python:3.11-slim`, and reverse-ssh and the smoke bastion on `alpine:3.21`, each at the digest the tag
  named when it was pinned (pushed 2026-11-08); before, a build took whatever the tag named that day. Dependabot now
  proposes each base's newer digest, with one docker entry listing each Dockerfile's directory and the 3-day cooldown
  its other entries have. Each build context has a `.dockerignore` that keeps out `.git`, `.venv*`, `node_modules`,
  `__pycache__`, `data/` and `.env*`, with no exception and nothing its Dockerfile copies: a build of the root image was
  sent the whole checkout, `data/` and any `.env` included, though it copies only a few paths of it.
- **The Codex host bridge's unit runs the bridge with `NoNewPrivileges=yes`, in a checkout the install names.** The unit
  sets `NoNewPrivileges=yes` (the kernel's no_new_privs flag for the bridge and what it starts), which needs no user
  namespace. The unit's checkout is now a placeholder that `docs/deployment.md`'s install replaces with yours (see
  Upgrade notes), where it named one developer's, and the docs' install had no step to change it.
  `ProtectSystem=strict`, `ProtectHome=read-only` and `ReadWritePaths=` (the socket's directory, Codex's home and
  `/tmp`) ship as commented options.

## [1.18.1] — 2026-11-15

A security patch over 1.18.0, from the findings the reviews of 1.18.0 left open. Codex works again under
`docker-compose.host-subscriptions.yml`, where every call had failed since 1.15.0, and its readiness now checks that it
can make its call directory. The controller no longer follows what a provider CLI leaves in its own home: a FIFO or a
link at Codex's `config.toml`, a link in a path the config names, a call directory moved aside. The CLI sandbox now
checks where the controller keeps its stores, and its own code, as it checks its secrets, follows the links on the
way to each path, and quotes the paths it logs. A token in `BROWSER_WS_ENDPOINT`'s query, userinfo or fragment no
longer reaches the log. `browser.get_local_storage` reads in the controller's isolated world and bounds its answer;
the TOTP autofill presses no Enter on a page that left its host while the code was typed; a share link minted without
a lifetime lives `SHARE_TOKEN_TTL_MINUTES`; and a tunnel released twice no longer frees a newer tunnel's port. The
release workflow and audit refuse a CI count they cannot read, a lock that pins nothing, an advisory they cannot read
and more secret shapes. The controller's dependencies are updated (FastAPI 0.162.4, pydantic 2.14.3).

Read the upgrade notes first: a copy of the host-subscription override kept outside this repository needs the new
tmpfs entry; with `CLI_SANDBOX_REQUIRED=true`, a store outside `/data`, a host run from a checkout or virtualenv a CLI
may write, or a writable entry or `CLI_HOME` reached through such a place now stops provider CLIs; a Codex
`config.toml` that is a link or larger than 1 MiB is not read; a share link minted without a lifetime follows
`SHARE_TOKEN_TTL_MINUTES` where that is not 60; and every `browser.get_local_storage` read answers with
`truncated`.

The controller image changes, and the browser-node image in how it redacts an endpoint it prints; the LangChain
package changes in its error redaction; the client and MCP bridge packages change only in version. Advisories:
GHSA-9qq7-x8h7-87fv and GHSA-363m-96wq-fxmg, fixed in this release.

### Upgrade notes

- **A copy of `docker-compose.host-subscriptions.yml` kept outside this repository needs the new tmpfs entry.** The
  override now mounts an empty tmpfs at `CLI_HOME` (see Fixed); the override in this repository needs nothing. A copy
  made before 1.18.1 still leaves Codex unable to make its call directory where the controller does not run as root,
  as by default, and the controller now says so: Codex's
  readiness is not ready, with the reason, and with `APP_ENV=production` and `OPENAI_AUTH_MODE=cli` the controller
  refuses to start, Claude and Gemini with it, where before it started and every Codex call failed. Add the entry to
  the copy's `volumes`, beside the four read-only sign-ins:

  ```yaml
  - type: tmpfs
    target: ${CLI_HOST_HOME:-/home/botuser}
    tmpfs:
      size: 67108864  # 64 MiB
  ```

  Never set `CLI_HOST_HOME` to `/root` with it: every user in the container could then write root's home there.
- **A Codex `config.toml` that is a link, or larger than 1 MiB, is no longer read.** The Codex path-compatibility
  shim reads `CLI_HOME/.codex/config.toml` only as a regular file of at most 1 MiB that is itself at that name (see
  Security), and logs a warning for anything else there; the `.codex` links such a file names are not made. Put the
  file itself in `CLI_HOME/.codex`, at most 1 MiB, and restart the controller: a file it refused is not looked at
  again before the next start. On Windows, which cannot open a file without following a link, a link there is still
  read.
- **A `.codex` path in `config.toml` that passes through a link in `CLI_HOME` is no longer linked.** Where a
  directory on such a path inside `CLI_HOME`, before its `.codex`, is a link (`CLI_HOME/projects` linked elsewhere),
  the shim now makes nothing through it and logs a warning that names the path (see Security); a `.codex` already at
  the path's end, a link or not, is left as it is. Make that directory a plain one, or make the `.codex` link
  yourself. On Windows, which cannot open a directory this way, the shim works by path as before.
- **With `CLI_SANDBOX_REQUIRED=true`, a store kept outside `/data` now stops provider CLIs.** A Linux host run that
  keeps `APPROVAL_ROOT`, `STATE_DB_PATH` or another of the controller's stores (see Security) outside `/data`, in a
  directory a CLI may write, or holding one (a `CLI_SANDBOX_WRITABLE` entry inside it), ran its CLIs with that store
  open to them and said nothing. It now gets the sandbox's warning, unless an earlier one comes first (see
  Security), and with `CLI_SANDBOX_REQUIRED=true` no provider CLI runs (`Provider request failed`). Keep the stores
  under `/data`, as the image does, with no writable entry inside one.
- **With `CLI_SANDBOX_REQUIRED=true`, a host run from a checkout or a venv a CLI may write now stops provider CLIs.**
  Where the checkout, the virtualenv or the interpreter lies in `/tmp`, `/var/tmp`, `CLI_HOME` or an entry of
  `CLI_SANDBOX_WRITABLE`, or holds such an entry (see Security), the CLIs ran, and a CLI could change the code the
  controller runs. Now the sandbox's warning names the place, and with `CLI_SANDBOX_REQUIRED=true` no provider CLI
  runs. Move the checkout and its virtualenv out of those directories, and keep the entries out of them.
- **A `CLI_SANDBOX_WRITABLE` entry or a `CLI_HOME` whose way to its target passes through `/tmp`, or another
  directory a CLI may write, is no longer given.** Such an entry, a link to a link in `/tmp` say, is now passed over
  with a warning that says where it resolves (one that leads into a directory the CLI is given anyway, `/tmp` itself,
  needs no warning: that directory's rule covers it), and such a `CLI_HOME` is said to be refused, as one that is a
  link in `/tmp` was already; with `CLI_SANDBOX_REQUIRED=true` the refused home stops provider CLIs (see Security).
  Set the entry or the home to its real path, or keep the links on its way out of the directories a CLI may write.
- **A share link minted without a lifetime now lives `SHARE_TOKEN_TTL_MINUTES`, where that is set to other than
  60.** Such a link lived 60 minutes whatever the setting said (see Fixed); it now lives as long as the setting says,
  and one set above 1440 is read as 1440, with a warning at startup. A client that wants 60 minutes there asks for
  `ttl_minutes: 60`. `ttl_minutes` may now be `null`, which means the same as leaving it out, and its default in the
  request's and the tool's schema is `null`, not 60.
- **`browser.get_local_storage` reads what the browser holds, and cuts an answer past 1,000,000 characters.** A page's
  own replacement of its storage functions (`Storage.prototype.getItem`, `window.localStorage`) no longer changes what
  the read returns, and an answer is cut at 1,000,000 characters (see Security). Every answer that reads the store
  now carries `truncated`, `true` where something was cut or left out. Read a store that large one key at a time.

### Security

- **A FIFO at Codex's `config.toml` no longer holds the controller.** The Codex path-compatibility shim reads
  `CLI_HOME/.codex/config.toml` at the first Codex call after each start, on the controller's event loop, and it
  opened whatever was at that name and waited for it. A CLI may make a FIFO there, in its own home, and the read
  then waited for a writer: the controller answered nothing meanwhile (on Linux, nothing ran for the 5 seconds a
  probe waited). The shim now reads the file as the controller reads a call's `decision.json`: only a regular file of
  at most 1 MiB that is itself there, opened without waiting. A FIFO, a link, a directory or a larger file is not
  read, and a warning says which it was, once. On Windows a link there is still followed.
- **The Codex path-compatibility shim no longer makes directories through a link in `CLI_HOME`.** For a path under
  `CLI_HOME` that `config.toml` names (`CLI_HOME/x/deep/.codex/...`), the shim makes any missing directories and a
  `.codex` link to the real one. It made them by path, and the controller is not under the CLI sandbox: a CLI writes
  that config and can put links in its home, so with `CLI_HOME/x` linked to `/data/auth` the controller made
  directories of the CLI's naming in `/data/auth`, where the sandbox keeps the CLI out. The shim now opens each part
  from the one before it and makes the next one there, never through a link: a part that is a link when the shim
  comes to it, or that a CLI puts back as one before the shim opens it, stops that path with a warning naming it (the
  directories made before it stay), and one swapped after the shim opened it leads nowhere, as the shim goes on in
  the directory it opened. Paths through plain directories the controller may read are linked as before; on Windows,
  which cannot open a directory this way, the shim works by path as before.
- **A Codex call's directory moved aside by a CLI no longer leads the controller elsewhere.** The controller makes
  each Codex call's working directory in `CLI_HOME`, makes the call's schema file in it, reads the call's
  `decision.json` from it and removes it after, all outside the CLI sandbox. It did each of these by path, so a CLI
  working in the home meanwhile (another call's, at the same time) could move the directory aside and leave a link at
  its name: the controller then made the schema file in the place the link led to, took a `decision.json` there for
  the call's decision, and failed the call when it came to remove the directory. 1.18.0 named this as a limit. The
  controller now makes the directory from a descriptor of `CLI_HOME`, opens it at once without following a link,
  and keeps that descriptor: the
  schema file is made, and `decision.json` read, in the directory it made, wherever that has been moved, and the
  directory is removed without following a link. Where a link has been left at its name the directory stays, a
  warning says so, and the call's outcome stands; so does one that holds a directory the CLI made read-only, which
  1.18.0 opened up by path to remove. On Windows, which cannot open a directory this way, all of it is done by path
  as before.
- **The CLI sandbox now checks where the controller keeps its stores, as it checks its secrets.** It warned where
  `API_TOKEN_FILE`, `AUTH_ROOT` or another secret's setting named a place outside `/data`, or one a CLI may write,
  and said nothing of the stores: with `APPROVAL_ROOT` or `STATE_DB_PATH` kept outside `/data`, a sandboxed CLI could
  read the approvals' digest key or the controller's state, under `CLI_SANDBOX_REQUIRED=true` too, and the log had
  no line about it. `APPROVAL_ROOT`, `AUDIT_ROOT`, `STATE_DB_PATH`, `SESSION_STORE_ROOT`, `JOB_STORE_ROOT`,
  `MEMORY_ROOT`, `HARNESS_ROOT`, `MESH_PEERS_PATH`, `MCP_SESSION_STORE_PATH`, `CRON_STORE_PATH`,
  `SHARE_REVOCATION_STORE_PATH`, `ISOLATED_TUNNEL_KNOWN_HOSTS_PATH`, `ISOLATED_TUNNEL_INFO_ROOT`,
  `REMOTE_ACCESS_INFO_PATH`, `ARTIFACT_ROOT` and `UPLOAD_ROOT` are now checked the same way: the warning names each
  one that is left open, and `CLI_SANDBOX_REQUIRED=true` refuses to run the CLI. The sandbox names one condition at a
  time, the first it finds: a refused home, then the controller's code, then the secrets and stores, so a store left
  open is named once the two before it are put right. Kept in their default places under
  `/data`, as in the image, nothing changes.
- **The CLI sandbox now reports a host run whose own code a CLI could change, and refuses it under
  `CLI_SANDBOX_REQUIRED=true`.** The launcher that starts each provider CLI under the sandbox is a file of the
  controller's package, and the controller's interpreter runs it before any ruleset. On a Linux host run whose
  checkout or virtualenv lies in a directory a CLI may write (`/tmp`, `/var/tmp`, `CLI_HOME`, the CLI's `TMPDIR`, an
  entry of `CLI_SANDBOX_WRITABLE`), a sandboxed CLI could add to the launcher, and the next call ran what it added
  outside the sandbox, with no warning, under `CLI_SANDBOX_REQUIRED=true` too; the same held for the rest of the
  package, the interpreter and the installed packages at the controller's next start. The sandbox's check of what
  the controller reads at its start now takes in its own code: its package with the launcher, its interpreter as it
  was started and once resolved, `sys.prefix`, `sys.base_prefix` and where its packages are installed. Where a CLI
  may write one of them the warning names it, and `CLI_SANDBOX_REQUIRED=true` refuses to run the CLI; without that
  setting the CLI runs after the warning, as after the sandbox's other warnings, so set it on a host run. The image
  keeps all of these out of what a CLI may write.
- **A `CLI_SANDBOX_WRITABLE` entry that leads through a place a CLI may write is no longer given where it leads.**
  The sandbox gives each entry as its resolved path. It looked at the entry as written, at where it resolves and at
  each leading part of it resolved, but not at the links on the way: an operator's link outside every directory a
  CLI may write, to a link in `/tmp` (`/opt/x` to `/tmp/sub/inner`), was given at wherever `/tmp/sub/inner`
  pointed, and a CLI could point it at any directory the controller's user may write, the controller's own code
  among them, and be given that to write at the next call. Each place Linux looks up on the way now counts too, for
  the entries, the CLI home and the secrets' and stores' paths alike: such an entry is passed over with a warning
  that says where it resolves, and a secret reached that way is reported as open.
- **A directory name with a line break in it no longer starts lines of its own in the controller's log.** The CLI
  sandbox's warnings name the directories they are about, as written and, where it can be read, where each
  resolves. A CLI may make a
  directory with a line break in its name in its own home and point a link it can swap at it (one an operator's
  `CLI_SANDBOX_WRITABLE` entry resolves through, say); the next call's warning then carried the name as it was, and
  what followed the line break read as a log line of its own. The warnings now quote each path a setting or a
  lookup gave them, its line breaks escaped.
- **A token in `BROWSER_WS_ENDPOINT`'s query, userinfo or fragment no longer reaches the controller's log.** The
  controller names the endpoint it connects to in three places: the log line at every connect, the connect failure
  message (which names a configured `BROWSER_WS_ENDPOINT`, and which readiness, deep health and the startup log
  write to the log) and the line that logs Playwright's own connect error. Each replaced only the endpoint's path
  with `<redacted>`, so a hosted browser's endpoint with its token anywhere else (`wss://host?token=...`,
  `wss://user:token@host/...`, a `#` fragment), or with its scheme in capitals (`WSS://`), was logged whole, token
  and all. Every Playwright endpoint the
  controller prints (the browser-node's, or `BROWSER_WS_ENDPOINT`) now keeps only its scheme, host and port, with
  `/<redacted>` where it had anything more; one whose host and port cannot be read plainly is printed as its scheme
  alone (`ws://<redacted>`). So is an endpoint in the browser sandbox details of `/readiness`, which went through
  the same redaction; the browser-node's log and sandbox report and the CI sandbox scripts redact the same way.
- **A session's tunnel released a second time no longer frees a port another session's tunnel holds.** With
  `ISOLATED_TUNNEL_ENABLED=true`, each session's takeover tunnel reserves a remote port on the bastion, and its
  release frees the port. A tunnel released again, as two closes of one session made together could do, freed its
  port again, whichever tunnel held it by then: the next session's tunnel was then started on a port a newer session's
  tunnel still held. A release now acts only on the tunnel the broker holds for that session: one released
  already, or given up while it started, is left alone, and one whose teardown failed is torn down again at its next
  release or at shutdown.
- **The TOTP autofill no longer presses Enter on a page that left the named host while the code was typed.** After
  each step that waits on the page (the search for the field, its focus click, its clearing), the autofill checks
  again that the page is on a host in `totp_hosts` and not refused. After the typing it did not, so a page that a
  key handler sent to another host as the code was typed had Enter pressed into it, which submits whatever form has
  the focus there. It checks there too now, just before Enter, and such a page gets no Enter; one that leaves in
  the moment between that check and the key is not caught.
- **`browser.get_local_storage` no longer returns what the page chooses, nor an answer of any size.** It read the
  storage in the page's own JavaScript world, so a page that replaced `Storage.prototype.getItem` answered the read
  itself: 20 million characters in a probe, every one returned to the agent, far more than a page's storage can hold.
  The read now runs in the controller's isolated world, as `browser.get_html` with `text_only` and
  `browser.find_elements` do, where the page's own JavaScript does not answer for its storage. A store can hold
  megabytes by itself all the same, and a key as long as a value, so the answer is bounded too: its keys and values,
  counted as the answer writes them (a quote, a backslash or a line break takes two characters there, any other
  control character six), with eight characters more for each entry, come to at most 1,000,000 characters, the most
  any tool's `max_chars` accepts, and an answer cut there says `truncated: true`. The tool is in the `storage` pack,
  which the default profile leaves out.

### Fixed

- **Codex works again under `docker-compose.host-subscriptions.yml`, broken since 1.15.0.** 1.15.0 moved the
  directory each Codex call works in from the system temp dir into `CLI_HOME`. The override sets `CLI_HOME` to the
  host-style home (`/home/botuser` by default) and mounts the host's `.codex`, `.claude`, `.claude.json` and
  `.gemini` read-only inside it, but nothing made the home itself: the container runtime made it, as the parent of
  those mounts, owned by root with mode 0755, and the controller, which does not run as root there, could not make
  a directory in it. Every Codex call failed (`Agent step failed`, and in the log `could not make a working directory
  under the CLI home`) while the provider list showed Codex ready. The override now mounts an empty 64 MiB tmpfs at
  that home (mode 1777, `noexec`, emptied at every start), and the four sign-ins stay read-only inside it. A CI step
  runs the override with `/bin/true` as Codex and fails where the call directory cannot be made.
- **Codex's readiness, and a production start, now check that a directory can be made in `CLI_HOME`.** Readiness
  asked only whether `CLI_HOME` existed and held `.codex`, so a home the controller could not write showed ready.
  Codex is now not ready there, with the reason (`codex cannot make its call directory under CLI_HOME
  /home/botuser (Permission denied)`, naming the setting's path and not the one the error carried), and with
  `APP_ENV=production` and `OPENAI_AUTH_MODE=cli` the controller refuses to start. The check makes one directory and
  removes it at once; where a CLI working in the home has filled or removed it meanwhile, the home still counts as
  writable and the log has a warning that names no path (one it replaced with another empty directory is removed
  without one). The Claude and Gemini CLIs make no such directory and are
  not checked.
- **The release audit's secret scan finds more of OpenAI's and Slack's key shapes, and AWS secret access keys.** It
  found an OpenAI key written `sk-` or `sk-proj-` and then the key, but not OpenAI's service account, admin and user
  keys (`sk-svcacct-`, `sk-admin-`, `sk-None-`), nor Slack's `xoxc-` and `xoxe-` tokens, nor an AWS secret access
  key, so a key of these kinds left in a file the audit reads passed it. It finds them now. An AWS secret access key
  has no prefix of its own, so the scan finds one where it follows its setting's name (`aws_secret_access_key` or
  `AWS_SECRET_ACCESS_KEY`, then `=` or `:`); AWS's documented example secret key is let through only as the PII
  scrubber's tests write it (`aws_secret_access_key=` and the key), as its example key ID already was.
- **The release workflow no longer publishes to PyPI on a count of green CI runs it could not read.** Its gate counts
  the successful `ci.yml` push runs on main for the tagged commit and stops at none. A count that came back as no
  number (`null`, or nothing) failed the gate's comparison as a test, which the `if` around it read as false, so the
  gate passed and the packages went on to PyPI with no green run read. Such a count now stops the release, as it
  already stopped the image workflow.
- **The release audit's Python dependency audit fails on a lock that pins nothing for the image.** It hands
  pip-audit the pins of `controller/constraints.txt` that hold for the image, and pip-audit given none audits
  nothing and passes: an emptied lock, or one whose every line is for another platform, passed the audit. The audit
  now stops there and says so.
- **The release audit checks that the MCP metapackage depends on the client by the client's name.** It took any
  `Requires-Dist` line that began with `auto-browser-client`, so a wheel that depended on another package whose name
  begins so (`auto-browser-client-typo`) passed, as did one whose README held such a line. It now reads the wheel's
  dependencies from its metadata's headers and compares each one's name as pip does, so `auto_browser_client` still
  counts and `auto-browser-client-typo` does not.
- **The release audit's advisory check blocks on an advisory it cannot read.** It blocked only on an advisory whose
  state was `triage`, so one with no state, with its state under another key, or with a state GitHub might add read
  as clear; an entry that was not an object ended the check with a traceback, and a `--from-json` file holding an
  empty object, not a list, passed. Each of these now blocks the release and says to check the advisories by hand. The
  states it knows are GitHub's five: `triage`, `draft`, `published`, `closed` and `withdrawn`.
- **The LangChain integration's errors read a wrapped controller URL as the MCP bridges do.** The integration keeps a
  copy of the bridges' redaction, as it depends on httpx alone. The bridges read the URL as urllib does, without a
  `<URL:...>` or `<...>` wrapper around it; the copy kept the wrapper, so for such a base URL it left the query's and
  the fragment's secrets in a text the bridges redact. httpx refuses such a URL, with an error that holds no secret,
  so nothing was shown; the copy now reads it as the bridges do. The test that holds the copy to the bridges needs the
  client, which the integration's CI job did not install, so it ran in no CI job and missed this; the job now
  installs the client.
- **A share link minted without a lifetime lives as long as `SHARE_TOKEN_TTL_MINUTES` says.** A mint that named no
  `ttl_minutes` (`POST /sessions/{id}/share` with no body or without it, `browser.share_session` without it) made a
  link for 60 minutes whatever the setting said: the route and the tool each put 60 in place of the lifetime not
  given, so a deployment's own default, a shorter one included, never applied. They now leave it to the setting (60
  unless set). A setting longer than a caller may ask for, 1440 minutes, is read as 1440, with a warning at startup:
  a link minted without a lifetime lives no longer than one minted with one.

### Changed

- Controller dependencies: FastAPI 0.162.4 (`>=0.162.4,<0.163`), pydantic 2.14.3, pydantic-core 2.50.4,
  typing-inspection 0.4.5 and click 8.5.1, which 1.16.0 held back as under 72 hours old, and annotated-doc 0.0.6,
  filelock 4.2.10, markdown-it-py 4.3.0 and py-serializable 2.2.0 (#273); `controller/constraints.txt` resolved again
  under a cutoff of 2026-11-12. Dev: ruff 0.17.4.
- The image workflow's `docker/login-action` 4.8.0 (#268).

### Tests

Thirteen guards that held, but that no test would have missed had they been removed, now each have a test that fails
without them: the cut of a cookie's name and destination in a write's record; the kill of a provider CLI whose output
passes its cap; the approval a fast-profile click still asks for where the button's fuller name is too long to read;
a secret field's text hidden in three more approval answers; the selector quoted in the log line of a CDP element read
that fails; the TOTP autofill's check after its focus click; the dashboard's origin check before it sends its token
for a replay's screenshot; the store of revoked share links the controller is built with; the bound on the read of a
Codex call's `decision.json`; the sandbox flags on each Codex path's `codex exec`; the approval store's refusal of an
id that leads out of `APPROVAL_ROOT`; the loss a pre-request gate reports after its browser failed to close; and a
governed tool call's approval counting only while the call holds it. Nothing they cover changes.

## [1.18.0] — 2026-11-14

A security and correctness release over 1.17.0, from the findings the reviews of 1.17.0 left open and from reviews of
this release's own changes. A controller with no API token now refuses a write that a web page sends from another
origin, and no longer answers a DNS-rebound page through a wildcard in `CONTROLLER_ALLOWED_HOSTS`; behind a
`root_path`, a file under `/artifacts` keeps its sandbox. In the fast profile a click on a pay, delete, post or
account button the controller can read asks for approval whatever the model labelled it; a typed text is previewed
only where a read of its field has found it not secret; more log lines quote and cut the text a web page or a mesh
peer sends; and a session closed while it is being created keeps no tunnel. On Linux with Landlock, provider CLIs now
start under a sandbox that closes the controller's data directory to them, outside their own home. Cron webhook keys
are stored hashed, share links can be revoked, and an approval records the operator who decided it where a named
credential proved them.

Read the upgrade notes first, since several change what a running deployment does; among them: a tokenless controller
refuses cross-origin writes and does not start with a wildcard in `CONTROLLER_ALLOWED_HOSTS`; what a CLI reads or
writes under `/data` moves into `CLI_HOME` (or `CLI_SANDBOX_ENABLED=false` keeps 1.17.0's behaviour); MCP `2025-03-26`
is no longer negotiated; the first start hashes the cron webhook keys, schedules run in `CRON_TIMEZONE` (`UTC` by
default), and a job whose owner's named credential is gone is refused; decided approvals are pruned 30 days after
their decision from the first start (`APPROVAL_RETENTION_DAYS=0` keeps them); the new `.tool-call-digest.key` in
`APPROVAL_ROOT` needs a backup; a resumed agent run gets the full `max_steps` of the run it resumes; and a stop waits
at most 5 seconds for the requests in flight, so a uvicorn started your own way needs `--timeout-graceful-shutdown 5`
too.

The controller image changes; the client, LangChain and MCP bridge packages now carry the MIT license text in their
wheels and sdists and otherwise change only in version, and the MCP bridge package requires this client; the
browser-node image changes only in version. Advisories: GHSA-7wq9-v3c2-7x2c, GHSA-h2q4-pwpr-qp4j, GHSA-hvjj-c398-6g72,
GHSA-jv4w-prgx-557p, GHSA-5p5g-q85f-m693, GHSA-5wf5-v2cm-mr2j and GHSA-vq4x-w2m7-hj4f, fixed in this release, and
GHSA-786v-hrgx-6wcx, fixed in 1.8.0 and published with them.

### Upgrade notes

- **MCP protocol `2025-03-26` is no longer negotiated.** A client that initializes with it is offered `2025-11-25`, as
  any other version the controller does not speak is, and one that cannot follow disconnects itself. A session that
  negotiated `2025-03-26` before the upgrade, restored from the session store, goes on at that version as it did,
  with or without the `MCP-Protocol-Version` header, until it initializes again: a stdio bridge that outlives the
  upgrade sends that header on every POST and re-initializes only on a `404`. It then replays its client's own
  `initialize` and keeps the answer, so a `2025-03-26` client behind it goes on at `2025-11-25` without being told;
  the controller answers a session the same at either version. On a session at any other version a `2025-03-26`
  header is refused with `400` and `-32602`.
- **An MCP `initialize` whose `clientInfo` or `capabilities` object is past a bound is refused.** Each may be nested
  at most 32 levels and take at most 64 KiB as JSON (a value that is no object is kept as `{}`, as before); one past
  either answers JSON-RPC error `-32602` and makes no session.
  What MCP defines for the two takes a few levels and well under a kilobyte, so a client is refused only for
  something large of its own that it sends there (an icon as a data URI, for one). A session that an older version
  stored past a bound is dropped at this version's start, which then writes the file of sessions once without it:
  its client is answered `404` on its next request, as after an eviction, and the `initialize` it then sends is
  refused as above until it sends less. That write leaves out each record the start passed over as malformed too.
- **`resources/subscribe` of `browser://audit/events` now answers `-32602`.** No event ever notified that resource, so
  a subscription to it heard nothing. Poll it with `resources/read`. A subscription an older version recorded stays
  silent, as it always was, and `resources/unsubscribe` still removes it.
- **A failed `resources/read` now answers `-32603`, and a page's DOM is capped.** A read that failed for any reason
  but an unknown resource or session (a timeout, a closed page, a policy refusal, a screenshot file that has gone, a
  result that cannot be encoded) answered `-32002` "Resource not found", and a `browser://sessions` or
  `browser://audit/events` read whose listing raised was an unhandled `500` (one whose listing could not be
  encoded answered `-32002`). A client that took `-32002` to mean a resource is gone now
  gets `-32603` for those, and should retry or report them. `browser://<id>/dom` now returns at most 1,000,000
  characters, the most `max_chars` accepts; a longer page ends in an HTML comment that says so and names
  `browser.get_html`, which pages through the rest.
- **A session's second `GET /mcp` ends its first.** A client that keeps two event streams open for one MCP session now
  loses the older one when it opens the newer, and a stream also ends when its session is deleted or evicted. Open one
  stream per session, reconnect only when it has ended, and after reconnecting read again what you watch:
  notifications are not replayed.
- **`DELETE /mcp` with a wrong `MCP-Protocol-Version` no longer deletes the session.** 1.17.0 ignored the header on
  `DELETE`. A version other than the session's now answers `400` and the session stays: `-32602` where the
  controller does not speak it, `-32600` where it does. The session's own version deletes it, `2025-03-26` too for
  a session restored at it. Send the session's version on `DELETE`, or no header, as the stdio bridge does.
- **On a confidential session, `browser.set_cookies` and `browser.set_local_storage` now follow an action's rules, and
  a required hosted Witness must answer.** Both are `account_change`, so a session with `protection_mode=confidential`
  refuses them for an anonymous operator, on a shared takeover surface and in a shared browser process, as it refuses
  a high-risk action: the call answers with the reason and nothing is changed. `browser.set_viewport` is a plain
  write, which those rules do not refuse. All three are refused when the session requires a hosted Witness
  (`WITNESS_REMOTE_REQUIRED_FOR_CONFIDENTIAL`) and it is not configured or does not answer. Send an operator id
  (`X-Operator-Id`), run such sessions with an isolated takeover surface and browser, and keep the hosted Witness
  reachable.
- **`browser.set_viewport` now waits for the session, and can be refused.** At 1.17.0 it ran at once, on any page,
  whatever else held the session. It now waits up to 10 seconds for a session another call holds and then answers
  `The session is busy with another call. Try again.`, is refused while the session's page is one `ALLOWED_HOSTS`
  refuses, and answers `The page moved while it was read` when the page moved during the call, the viewport already
  changed. A client that sets the viewport while a long action or an agent step holds the session now gets an error
  it never got: set the viewport before the action starts, or try again when it has ended.
- **A governed tool now refuses a `workflow_profile` other than `fast` or `governed`.** Any other value (a typo, the
  wrong case, a non-string) used to read as `fast`, so without `FORCE_GOVERNED_APPROVALS` the call ran without the
  approval it asked for (`browser.eval_js` was governed whatever it said, and `harness.start_convergence` on a live
  session was refused). It now answers an error that names the two values, and nothing runs, with
  `FORCE_GOVERNED_APPROVALS` on too, where such a call used to ask for an approval: send one of them, or leave the
  argument out (`null` counts as left out). `browser.queue_agent_run` and `browser.queue_agent_step` refuse such a
  value too: neither is governed, but a `governed` call queues its run or step governed, and a mistyped one left it
  at its request's own `workflow_profile` (`fast` by default). Any other tool that is not governed does not check
  the value, as before.
- **A garbled reply from `browser.find_by_vision`'s model is now a tool error, where most read as `found: false`.**
  That is a reply that is not a JSON object, one with no `found` or a `found` that is neither true nor false, or a
  `found: true` reply whose point is not usable (see Changed). At 1.17.0 a reply that was no JSON, or whose `found`
  was missing or false, read as `found: false`; one that was JSON but no object, or a `found: true` reply with a
  `null` `x`, answered `Tool execution failed`; and one whose `found` was truthy (`"true"`, `1`) and whose `x` and
  `y` passed `int()` (`"640"`, a point outside the screenshot or below zero) was answered as found, with the point.
  A client that took `found: false` to cover those must handle the error, by retrying the call or finding the
  element another way. A reply of `found: false` stays a normal answer: its coordinates are no longer read (a
  `null` or no number there failed at 1.17.0), and its `confidence` is now always 0.0, where the reply's own was
  passed through.
- **A `browser.find_elements` pattern that ran can now be refused.** With `regex=true`, a pattern whose group repeats
  without bound and holds an unbounded repeat of its own or overlapping alternatives, at any depth (`(a+)+$`,
  `(a|aa)+`, `((a|aa))+`), fails validation with a message naming the group and why, where it used to reach the
  page (an alternative that is itself a group is compared as written: `(a|(a))+` passes). Everyday patterns of that
  shape, with a separator between the two repeats, are refused too (`\d+(\.\d+)*`, `\w+(\s+\w+)*`). Those were never
  slow, and an upper bound on the group's repeat, or on each repeat inside it, gets them past the check
  (`\d+(\.\d{1,50})*`, with `{1,50}` in place of `+`); or pass `regex=false` to match the text literally. A bound does
  not make a slow pattern fast: the check does not count a repeat with an upper bound, so `(a{1,50})+$` passes it and
  can hang a page as `(a+)+$` did.
- **A controller with no token now refuses a write from another web origin.** On a tokenless loopback controller
  (`API_ALLOW_TOKENLESS_LOOPBACK=true`), a POST, PUT, PATCH or DELETE that a browser marks `Sec-Fetch-Site:
  cross-site` or `same-site`, or whose `Origin` names another host or port than its `Host` (`Origin: null` and one
  that cannot be parsed included), answers `403`, and so does a `GET /auth-profiles/{name}/export` marked that way,
  since an export writes an archive. A page on another origin, or on another port of the same host, that writes to
  such a controller must be served from the controller's own origin instead. A token does not help a page: nothing
  checks one on such a controller, and a page on another origin cannot send one to a controller that has a token
  either, since no route answers a CORS preflight. A browser extension, or a non-browser client that names an
  origin, needs the controller to have a token, and sends it. A loopback reverse proxy in front of
  such a controller must pass the browser's `Host` through with its port, or the controller needs a token: one that
  rewrites `Host`, or listens on a port other than the scheme's default and forwards the name without it, leaves
  the browser's `Origin` naming another host or port, and every write from the dashboard it serves is refused,
  where 1.17.0 served them. In nginx that is `proxy_set_header Host $http_host;` (`$host` drops the port).
  A request with neither header (curl, an SDK) is
  served as before, and so is one whose `Origin` matches its `Host` with `Sec-Fetch-Site` `same-origin` or `none`.
  `/mesh/receive` is signed and not checked; `/mcp` (and `/mcp/`, which only redirects to it, behind a `root_path` as
  well) keeps its own Origin check and `MCP_ALLOWED_ORIGINS`, so a browser MCP client on a listed origin goes on
  working, while `/mcp/tools/call` is checked like any other write. A controller with a token is not affected.
- **Another operator's auth profile now answers as one that does not exist, everywhere it is read.** A caller reading
  a profile someone else owns gets what a missing profile gets, byte for byte: `GET /auth-profiles/{name}` and
  `GET /auth-profiles/{name}/export` answer `404`, as `POST /sessions` does with `auth_profile` or a
  `storage_state_path` under `profiles/`, where each answered `403`, and `browser.get_auth_profile` and
  `browser.create_session` answer their not-found text, where they named the owner. A client that took `403` to mean
  "it exists but is not yours" must treat `404` as either. A save over such a profile and an import that overwrites
  one stay refused (`403`), and the refusal no longer names the owner. A cron job that names one is refused too:
  `POST /crons` answers `403`, where it accepts a name not saved yet, and `browser.create_cron_job` says the
  profile belongs to another operator. The reads hide whether a profile exists; these writes do not.
  `profile_dir` and `auth_state.path` are gone from the answers of `GET /auth-profiles/{name}`,
  `GET /auth-profiles`, `browser.get_auth_profile` and `browser.list_auth_profiles`: use `profile_name`.
  `GET /sessions/{id}/auth-state` keeps its `path`.
- **The network log of a page `ALLOWED_HOSTS` refuses is now refused, as a raw CDP read of it is.**
  `GET /sessions/{id}/network/requests` and `GET /sessions/{id}/network-log` answer `403` with the same fixed text as
  the raw CDP route, `browser.get_network_log` is a refusal, and `browser://<id>/network` answers `-32603`. The page
  is checked before the read and again after it, so one that moves onto a refused host meanwhile is refused too, and
  so is a session whose active page has closed, as any page read is. A session whose open page is allowed gets its
  log as before, and one whose page is refused gets it again once the page is navigated to an allowed URL.
  Both routes now wait up to 10 seconds for a session another call holds and then answer `409` (`The session is
  busy with another call. Try again.`): at 1.17.0 `GET /sessions/{id}/network/requests` answered at once, whatever
  held the session, and `GET /sessions/{id}/network-log` waited without limit. A client that polls either one while
  an action or an agent step runs must take `409` to mean "try again". `GET /sessions/{id}/network/requests` also
  answers `404` for a session that has gone, as for one with no inspector, where it read the log of a session
  being closed.
- **Refused takeover-link calls write fewer `takeover_link_refused` events.** One source writes one for its first
  refusal in a minute, and the rest of that minute's are only counted until an event reports them in its
  `details.count`: the refusals it reports beside its own. An alert that counts these events must add that field:
  events and counts add up to the refusals, or to more where a shutdown cut a write short (what that event reports
  can be reported twice), or to fewer where more than 1,024 sources are held: the oldest is forgotten, with what it
  had only counted. How many events a minute sees is not fixed: a read with the right
  token writes what is held and the minute goes on, so refusals between such reads write an event after each. An
  event that reports others can come late (with the source's next call, at a maintenance sweep or at a clean
  shutdown: see Fixed), so an alert on a rate should read `details.count` when it arrives, and a controller that is
  killed loses what it had only counted.
- **Cron webhook keys are now stored hashed, and `webhook_key_preview` is gone.** The first start after the upgrade
  replaces every key in the cron store with its SHA-256 hash, so a client goes on using the key it holds; a key or a
  hash it cannot read (a store edited by hand) is left as it is, with a WARNING, or a readable key beside such a hash
  removed, and that job's webhook refuses every key until the key is rotated. A store that
  cannot be re-saved keeps working and the failure is logged; going back to an earlier version leaves each job whose
  key is stored hashed with no usable key. A 1.17.0 controller started over a 1.18.0 cron store hands out each
  stored record whole, so its cron answers show `webhook_key_hash` (a hash of the key, not the key) and, for a job
  that was refused (below), `refusal_audited`. A backup or quarantined copy of the store from before the upgrade
  still holds the keys, and so does a `.crons.json.*.tmp` file beside the store, which a 1.17.0 save that was killed
  part-way leaves there and nothing removes: delete any such file, and rotate the keys if a copy may have been read.
  `GET /crons`, `GET /crons/{id}`, `POST /crons`, `browser.list_cron_jobs` and `browser.create_cron_job` answered the
  key's first 8 characters in `webhook_key_preview`: they now answer
  `webhook_key_id`, a short id derived from the hash that tells keys apart and is no part of the key. A lost key
  cannot be read from the store any more: `POST /crons/{id}/webhook-key/rotate` or `browser.rotate_cron_webhook_key`
  makes a new one and answers it once, ending the old one, and `DELETE /crons/{id}/webhook-key` or
  `browser.revoke_cron_webhook_key` removes it (a stored key it cannot read stays, and the answer is
  `revoked: false`).
- **Cron schedules now run in `CRON_TIMEZONE`, `UTC` by default, not in the controller process's zone.** 1.17.0 gave
  the scheduler no zone, so it used the one its own process saw. In the shipped image that is UTC whatever the
  Docker host's clock says (neither the image nor the compose files set `TZ` or mount `/etc/localtime`), so a
  Docker deployment that added neither keeps its hours: leave `CRON_TIMEZONE` unset there, since setting it to the
  host's zone would move jobs that never moved. A controller run straight on a host that is not on UTC, or in a
  container given a zone of its own (`TZ`), fires its jobs at a different hour after upgrading: a `0 9 * * *` job
  meant nine in that zone and now means nine UTC. To keep the old hours there, set `CRON_TIMEZONE` to that zone's
  name (`America/Chicago`, `Europe/Berlin`). A name the zone database does not know stops the controller at startup.
- **`POST /crons/{id}/trigger` no longer answers `404` for an unknown job.** A caller without the key could tell
  which job ids exist. An unknown id, a job with no key and a wrong key now answer the same `403` (`Not permitted`),
  and so does a job whose stored key cannot be read (a store edited by hand): treat `403` as covering all of them. A
  job that is disabled still answers `409` once the key is proved. So does a
  run the controller refuses to start with the key proved where 1.17.0 answered `403` (an auth state too old or not
  encrypted, a `start_url` that `ALLOWED_HOSTS` refuses or whose load the pre-request gate stops), `404` (a stored
  job with no `goal`) or `400` (a stored job the run's request model refuses). A `start_url` that does not load
  answered `400` and now answers `503`: send that trigger again. The route's `403` now means the key and nothing
  else, and its `400` the request itself: its body, or a job id in the path that is blank or longer than 50
  characters (see Fixed).
- **A cron job whose owner has no named credential any more is refused, and so is a job a named operator queued.**
  A job fires as the token-verified operator who created it, and went on doing so after their token was removed. Each
  fire now checks `API_BEARER_TOKENS` as it is then, where a token listed twice proves only the first operator
  listed with it. An owner no credential names is refused: the answer is
  `{"triggered": false, "job_id": "<id>", "reason": "owner_credential_removed"}`, `last_status` reads
  `refused: owner credential removed`, no session is opened, and a `cron_job_refused` audit event is written when
  the job becomes refused, as the operator `system` for a scheduled fire and as its caller for a trigger; later
  fires of a job still refused write no event and are logged at debug. The job's entry in the cron store records
  that the event is written, so a restart writes no second one. An event the audit store could not take is written
  at the job's next refused fire, and so is one whose writing the cron store could not record, which the audit log
  then holds twice. A fire the credential allows ends the refusal, and the next refusal writes its own event. Where
  the cron store could not record that end, the record of the run that fire queued ends it; so does a run that a
  1.17.0 controller queued over the same store, which keeps the record's mark without knowing it. Where neither the
  end nor a run was recorded, the next refusal may write no event: this version logs an error when that can be so,
  and 1.17.0 logs nothing. A job a named operator queued fails when a worker takes it, with an error that says so,
  if that credential has gone meanwhile. Moving to the shared `API_BEARER_TOKEN` or to no token counts: every job a
  named operator created is then refused. Give the owner a named credential again, or delete the job and create it
  again under a credential that stays. Deleting it needs the owner's credential as well, as listing it does: give
  the credential back for the delete, or stop the controller and remove the job's entry from the cron store
  (`CRON_STORE_PATH`, `/data/crons/crons.json` by default). A job created on the shared token or with no token is
  unowned and runs as before, as does a job queued by an operator named only by a header.
- **A resumed agent run now gets the `max_steps` of the run it resumes, where it got what was left of them.**
  `POST /agent/jobs/{id}/resume` and `browser.resume_agent_job` with no `max_steps` queued a run of the steps the
  first had not used, and of one step when it had used them all. They now queue a run of that run's whole
  `max_steps`, so a resumed run can take more steps than were left: pass `max_steps` to set the number. A resumed run
  also no longer presents the `approval_id` its first run was queued with, so a step of it that needs an approval asks
  for a new one. After a downgrade to 1.17.0, every run job this version left queued fails when it runs, and no run
  job it wrote can be resumed (`400`): its stored request holds `resume_checkpoints` (null for a new run), which
  1.17.0 refuses as a field it does not know.
- **Decided approvals are now deleted 30 days after their decision, and this deletes history.** The first start after
  the upgrade, and each maintenance sweep after it, delete from `APPROVAL_ROOT` and `STATE_DB_PATH` the approvals
  decided, approved or rejected, more than `APPROVAL_RETENTION_DAYS` (default `30`) ago, with a tool call's stored
  arguments. The days count from the decision, for an approval that has run since too, and the decided ones the
  Changed entry lists are kept. A pending approval is never deleted, whatever its age, so the stores still grow with
  approvals nobody decides. `GET /approvals` stops listing the deleted ones, and their ids answer as ids that do not
  exist. The audit log's own events about them stay, within `AUDIT_MAX_EVENTS`. To keep every record, set
  `APPROVAL_RETENTION_DAYS=0` before upgrading, or copy `APPROVAL_ROOT` and the database first. A negative value
  stops the controller at startup.
- **A fast-profile click on a pay, delete, post or account button now asks for approval, whatever its label.** A
  click labelled `read`, `write` or `upload` (an unlabelled click is `write`) on a button whose label starts with
  a phrase such as `Pay`, `Buy`, `Place order`, `Delete`, `Remove`, `Send` or `Change password` now answers
  `approval_required` of that kind, as the same click labelled honestly did. So does a `type` aimed at such a
  button, and a click that names a container when the press lands on such a button inside it. An agent loop that
  ran such clicks unattended in the fast profile now stops there until an operator approves (or the agent itself,
  under `AUTONOMOUS_APPROVALS`). A form submit with no such label still runs unattended (one labelled `read` is
  recorded as `write`, but not where only the press found it), and so do `Send code`, `Remove filter`,
  `Purchase history` and the other harmless continuations (`Send link` by itself asks: it is also the button of a
  share dialog; so does `Send code to all users`, since after `to` a label may go on only with words for where a
  sign-in code goes or what it is for, an address, a masked number, a count of seconds (`30s`) or another of
  `Send`'s tail words: `Send code to me again` runs). A menu's command (`role=menuitem`) is read as a button is, and a
  link inside a button or a menu item as that item. A click or a type, so labelled, by selector on a wrapper with no
  box of its own (`display: contents`) answers `target_has_no_box`, and by `element_id` a click answers
  `element_not_visible` once `ACTION_TIMEOUT_MS` has passed and a type `focus_lost`, with nothing pressed: name an
  element inside it. The direct routes (`POST /sessions/{id}/actions/click` and `/actions/type`) carry no label and
  are not read. The whole table, how a label is read, and what the read does not catch, are in
  `docs/production-hardening.md`.
- **Approvals for tool calls are now matched under a key file, `.tool-call-digest.key` in `APPROVAL_ROOT`: back it up
  with the records.** The first start after the upgrade writes the key there (also when `STATE_DB_PATH` holds the
  records) and rewrites each stored tool call's stand-in, a `request_human_takeover` action whose `action.text` reads
  `<tool> sha256:<digest>`, so that it reads `<tool> hmac-sha256:<key id>:<digest>`, in both stores; no other
  approval's text changes, and one it cannot write is logged and taken at the next start. Pending and approved
  approvals go on covering the same call, and a client that reads the tool's name out of `action.text` has the new
  form to parse. Back up and restore `APPROVAL_ROOT` whole, the dot file included. Restored without the key file, or
  with another one, pending and approved approvals for tool calls are refused with a message that says so and the
  agent asks again; each start logs how many there are, and rejecting them ends that warning. An operator's earlier
  rejection of a tool call then no longer stops an agent's own approval of the same call under
  `AUTONOMOUS_APPROVALS`, and each start logs how many such rejections are stored, in a warning of its own: reject
  the call again when it is asked for, turn `AUTONOMOUS_APPROVALS` off, or restore the key file. The retention
  deletes such a rejection once it is older than `APPROVAL_RETENTION_DAYS`, which ends that warning (with `0` it
  stays, and so does the warning); a key file restored after that does not bring the rejection back. A start that can
  neither read a key from the file nor write one logs a warning and keys with a key of its own, so the approvals for
  tool calls asked for in that process do not outlive it. Its retention deletes no such rejection, in controller
  scope or in an open session: it cannot tell the file's key from one that is gone, and the next start that reads
  the file matches again the rejections kept under it. Nor does such a start rewrite the stand-ins 1.17.0 stored,
  nor does a decision, a claim or a give-back of one there: it logs how many it left, they match their calls there
  as before (a stand-in keyed under the file's key, by a start that read it, matches only where that key is held),
  and the next start that reads the file rewrites them with what was decided of them there (an
  operator's rejection still stops the agent's own approval of the call, and an approval can still run until it
  expires). A file that holds no key is left as it is, to be removed by hand. After a
  downgrade to 1.17.0, an approval for a tool call that 1.18.0 stored or rewrote matches no call there (the call
  answers that the approval does not match the requested action), and the agent asks again. Nor does an operator's
  rejection of a tool call that 1.18.0 stored or rewrote stop an agent's own approval of that call there under
  `AUTONOMOUS_APPROVALS` once the call is asked for again on 1.17.0, with the key file kept or not: 1.17.0 compares
  the stored text as it is (so a pending approval that 1.18.0 stored, approved by its id after the downgrade, is
  still stopped by such a rejection). Reject the call again there, or leave `AUTONOMOUS_APPROVALS` off across the
  downgrade.
- **The image now starts uvicorn with `--timeout-graceful-shutdown 5`: start it your own way, and you must pass it
  too.** A stop waits at most 5 seconds for the requests in flight and then runs the controller's cleanup; without
  the option, a stop with an event stream open (`GET /mcp`, `GET /sessions/{id}/events`) reaches the cleanup only
  once each stream's client has gone, and never where the supervisor kills the process first (see Fixed). If your own
  image, command or process manager starts `uvicorn app.main:app`, add the option, in
  seconds and well under what your supervisor waits before it kills the process (compose waits 60). A call still
  running 5 seconds after a stop is now cancelled, where it ran on until it ended or Docker killed the controller.
  At such a stop uvicorn logs `Cancel N running task(s), timeout graceful shutdown exceeded` at ERROR: that line is
  a normal stop (`docs/deployment.md`, "Stopping the controller").
- **A REST route's `500 Internal error` is logged with no Python traceback under it.** Its ERROR record carried the
  error by its traceback (`Traceback (most recent call last):` and the frames as Python prints them), which an alert
  or a log parser may look for. It now holds, in its message, the route's message, `answered 500 for` the error's
  class and text, the three outermost frames and the ten nearest the raise, a line each, with the count of those
  between, the first three errors it was raised from or while handling, by class and text, with the count of the
  rest, and of a group the first three errors it holds, the same way (see Security): match on `answered 500 for`
  instead. The record carries no `exc_info`, so a handler that reads the exception from it (an error tracker's
  logging integration, a structured formatter) gets the message alone. So are, in the same form,
  `POST /mesh/receive`'s (`mesh.receive failed: answered 500 for`, where it was `mesh.receive error`), the ERROR of
  an agent job worker that crashed on a job (`agent job worker ... crashed on`), of an agent step that failed
  (`agent step failed for session`) and of a background task that failed (`background task ... failed`). This
  is the record of the `500 Internal error` a route answers where it catches the error (41 of the 54 routes under
  `/sessions`, and every route of `/agent/jobs`, `/approvals` and `/audit/events`): an error a route does not catch
  (a cron route's, a proxy persona's read, and under `/sessions` those of the network requests and hooks, the CDP
  element and raw command, the events, the replay, the export script, the trace, the takeover link and the share)
  still reaches Starlette, which answers a plain-text `Internal Server Error`, and the server logs its traceback, as
  before. The WARNING now written behind a `409 Conflict` of `POST /sessions` and `POST /sessions/{id}/fork`
  (`answered 409 for`), which 1.17.0 did not log, has that form with the three frames nearest the raise alone.
- **A controller with no token whose `CONTROLLER_ALLOWED_HOSTS` holds a wildcard no longer starts.** With
  `API_ALLOW_TOKENLESS_LOOPBACK=true` and no token, on a loopback controller not in production (the only one that
  starts without a token), an entry `*`, `*.example.com` or any other wildcard stops startup with a message that
  names it (see Security); a production or exposed controller without a token stops with the error that asks for
  one, as it did. Set a token (`API_BEARER_TOKEN`, or remove `API_ALLOW_TOKENLESS_LOOPBACK`: the controller then
  uses the token in `API_TOKEN_FILE`, and generates one there if the file holds none, and demands it, so every
  client must then send it), or list the exact host names clients use, whose DNS you control. On any controller,
  an entry in brackets round anything but an IPv6 address (`[localhost]`, `[127.0.0.1]`, `[*]`), an IPv6 address
  in brackets with a port (`[::1]:8000`, which never matched a Host), an entry with a stray bracket (`local]host`)
  or a bare `*.` is now refused too: the controller then serves nothing, and every request, `/healthz` included,
  answers `500` with a log line that names the entry (started with `uvicorn --lifespan on`, it does not start).
  Write a name without brackets, and an IPv6 address without a port. The compose files' default no longer lists
  `testserver`: a client that sends `Host: testserver` to a controller started by compose needs it in
  `CONTROLLER_ALLOWED_HOSTS`.
- **An approval asked for a `type` shows its text only where its field read as plain.** An approval now says how
  the field of its `type` read when it was asked for, as `field_read`: `plain`, `secret`, or `unread` (the read
  did not answer within a second, what the type names has no field that takes text, or has a frame in it and no
  field that reads as secret, the caller marked the text `sensitive`, or an earlier release stored the approval).
  Unless it is `plain`,
  `GET /approvals`, `GET /approvals/{id}`, the approval tools, a decision's and an execution's answer and the
  `approval_required` error give its `action.text` as "text hidden: its field reads as secret" or "text hidden:
  its field has not been read", as its webhook's and SSE event's summary do (see Security); a text the caller
  marked `sensitive` shows its stored digest there (`[sensitive text] hmac-sha256:...`), as before, and its summary
  reads "text hidden at the agent's request (sensitive)". A pending approval
  for a `type` that 1.17.0 stored shows no text after the upgrade: decide it from the page, or ask for the same
  action again, which reuses the approval and reads its field. A client that retries
  the action from the `action` an approval answers, not from its own, now sends that text, which the approval does
  not match: retry with the action you asked with. The `text_preview` of a type whose text submits its form and
  leaves the page as its Enter goes in (a search that ends in a newline) is now withheld, and that type's receipt is
  `restricted` (a page whose script submits a moment after the Enter keeps the preview, as the field had focus); so
  is that of any type whose field does not have focus once the text is in, or lost it on the way (a text whose
  Enter moves on to the next field, a field that blurs itself on Enter, a component that hands focus to a field
  in its own open shadow root and takes it back), and of one typed by a selector that names a frame.
- **A `type` by selector that clears its field can now end as `focus_lost` during the clear.** It checks after
  select-all and after Delete that focus is still in the element its selector named, as a type by `element_id`
  does, but for focus in a frame inside that element, which counts as in it by selector and not by `element_id`
  (such a type keeps no preview: see Fixed). A page that moves focus during the clear, or puts another node in the
  field's place as it empties, now gets the retryable `focus_lost` with no text typed, where the text went into
  whatever had focus; so does a type whose element is not found again, or does not answer, within a second. Where
  the page replaced the field, a second type finds the new node. `clear_first: false` skips the clear and its
  checks.
- **Behind a path prefix, `REQUEST_RATE_LIMIT_EXEMPT_PATHS` names paths as the router matches them.** Only a
  controller served behind an ASGI `root_path` (`uvicorn --root-path /api`, `UVICORN_ROOT_PATH`) is affected. The
  list is now compared with the path that follows the prefix, as every other path rule is (see Security), so the
  default list works there as it stands. A deployment that wrote its prefix into the list (for example
  `/api/healthz`) loses that exemption: write each entry without the prefix (`/healthz`). Behind a prefix the
  paths that answer without a token (`/healthz`, `/readyz`, `/version`, `/dashboard` and the rest of that list)
  now do, as they do without one, where each answered `401`.
- **A failed agent step's `error_code` is now `502` or `503` where the provider failed, never the provider's own
  status, and its error text is fixed.** A step the provider failed carried the provider's HTTP status as its
  `error_code`: it was also the
  response status of `POST /sessions/{id}/agent/step`, and it is in the steps of a run and of a queued job's result.
  A `401`, a `404` or a `429` from the provider came back as that. A client that read it must now read `502` (the
  provider refused, and a retry will not help) or `503` (a rate limit, a server error, a timeout, or a connection
  that could not be made or broke while it was read or written: try again later), with the error
  `Provider request failed`. Any other failure of a step now says only `Agent step failed`, where it named the
  error's class and text, and its `error_code` stays null, as before (`/agent/step` answers it `502`): a connection
  the provider closed with no answer and a proxy's refusal are among these, unretried, as in 1.17.0. One step
  error keeps its text: a page that could not be observed says `Could not observe the page:` and the browser's
  error, cut at 300 characters, in the step, the job's checkpoint and a failed job's `error`. A job that failed with
  an error nothing handled now records `Agent job failed`. The detail is in the controller log.
- **`POST /sessions/{id}/agent/step` and `/agent/run` answer an `approval_id` that no record holds with `404`, before
  any step.** A step whose action needed no approval used to run with such an id. Send an `approval_id` with the step
  it was asked for, and not one the approval retention may have removed (see Fixed).
- **In API mode, a Claude or Gemini provider reports its API model, whatever `CLAUDE_CLI_MODEL` or
  `GEMINI_CLI_MODEL` says.** With `CLAUDE_AUTH_MODE` or `GEMINI_AUTH_MODE` at `api` (the default) and a CLI model set,
  `GET /agent/providers` and `browser.list_providers` gave the CLI model as the provider's `model`, and so did a step
  that failed or waited for an approval, while the request itself went out with `CLAUDE_MODEL` or `GEMINI_MODEL`, as
  it always did. They now report the model the request uses. A client that read the CLI model there in API mode reads
  the API model now; in `cli` mode the CLI model is reported as before. Nothing about a request changes. (STORE-30)
- **The Skills Curator's default model is now the provider's model setting.** With `CURATOR_ENABLED=true` and no
  `CURATOR_MODEL`, the curator used its own fixed defaults (`claude-opus-4-7`, `gpt-4o`, `gemini-1.5-pro`), which no
  longer matched the models the controller is set up for. It now uses `CLAUDE_MODEL`, `OPENAI_MODEL` or `GEMINI_MODEL`
  for `CURATOR_PROVIDER`, and the startup line names that model (`model=`). No code calls the curator's model, in
  this release or in 1.17.0 (the post-session review is not wired to a transcript), so no call and no cost changes.
  Set `CURATOR_MODEL` to keep a specific model. (STORE-31)
- **On Linux, a provider CLI (`*_AUTH_MODE=cli`) can no longer open the controller's data directory, except
  `CLI_HOME`, what `CLI_SANDBOX_WRITABLE` names there and the screenshot of its call, and outside it writes only its
  own directories.** Where the kernel has Landlock (5.13 or later), `codex`, `claude` and `gemini` now start under a
  Landlock ruleset: under `/data` each can read and write `CLI_HOME` and what `CLI_SANDBOX_WRITABLE` names there and
  read the screenshot its own call names, and opening, listing or running anything else there answers `EACCES`
  (docs/deployment.md lists what is not refused: a `stat`, a watch, a socket connection); outside `/data` it reads,
  lists and runs what it did before, and writes only in its home, wherever that is, the temp directories, `/dev` and
  the directories the new `CLI_SANDBOX_WRITABLE` names. Move whatever your CLI reads or writes
  under `/data` into `CLI_HOME`: a `CODEX_HOME`, `CLAUDE_CONFIG_DIR` or `GEMINI_CLI_HOME` set elsewhere under `/data`,
  a CA bundle, the CLI's own binary. A CLI that keeps state outside its home (a `CODEX_HOME` or `CLAUDE_CONFIG_DIR`
  set to a directory elsewhere, which the adapters pass on; a directory a tool of yours writes) needs that directory
  in `CLI_SANDBOX_WRITABLE`. With the sandbox on, Codex cannot run a command its model asks for, in any
  `CODEX_SANDBOX_MODE` (measured with codex-cli 0.114.0): its own sandbox does not work beneath this one. The decision
  the controller asks Codex for needs no command. Where any of this cannot be done, or a CLI fails under the ruleset,
  `CLI_SANDBOX_ENABLED=false` starts provider CLIs without it, as 1.17.0 did, which also gives a CLI `/data` again. A
  CLI cannot list `/` itself, on a Linux host run now runs with `no_new_privs` (the image already set it), and on a
  kernel older than 5.19 cannot rename or link a file from one directory to another. On a kernel older than 6.2 it
  can still empty any file the controller's user may write (Landlock refuses `truncate` from 6.2). Where the sandbox
  is off or
  cannot be used, or would leave something open (the list is the Security entry's), the controller logs a warning that
  names the condition, once per process for each distinct line, and still runs the CLI: a host run that uses a `cli`
  provider and keeps its data outside `/data` gets that warning at its first CLI call, and so does one on macOS or
  Windows. Set `CLI_SANDBOX_REQUIRED=true` to have no CLI run there instead. See "The CLI sandbox" in
  docs/deployment.md. (N1)
- **`API_ADMIN_OPERATORS` is new, and once set it refuses the shared token on the admin surfaces.** Nothing changes
  until you set it. Set (`API_ADMIN_OPERATORS=alice,ops`), the maintenance sweep and its status, `GET /readiness`,
  the `/proxy-personas` routes, `GET /mesh/peers`, and the `browser.readiness_check` and proxy persona tools answer
  only an operator it lists, proven by a named credential of `API_BEARER_TOKENS`. The shared `API_BEARER_TOKEN`
  proves no operator, whatever its `X-Operator-Id` says, so every caller on it is answered `403` there, or a tool
  error over MCP: before you set it, move the scripts, dashboard tabs and MCP clients that use these surfaces to a
  listed operator's named token. Ids are compared exactly, and an id no named credential proves admits nobody.
  (AUTH-32)

### Security

- **`browser.set_viewport`, `browser.set_cookies` and `browser.set_local_storage` now leave an audit entry and a
  witness receipt (with `WITNESS_ENABLED`, the default), and follow the witness policy an action does.** These three
  tools change a session outside the action pipeline, and in the fast profile they recorded nothing and no policy
  applied to them. Each call now writes one audit event (`mcp_tool_write`) and, with Witness on, one receipt, on
  success and on failure (a host off `ALLOWED_HOSTS`, a
  Playwright error, a page that moved), naming the tool, the session and what changed: the viewport size, the
  cookies' names and domains or URL origins, the storage type and key. Neither a value nor a hash of one goes in the
  record: a short value's hash can be guessed offline. Before anything touches the page the policy is evaluated as an
  action's is, and a refusal is recorded `blocked` with the policy's fixed text and goes on: a confidential session
  refuses the cookie and storage writes (`account_change`, a high-risk class) for an anonymous operator, on a shared
  takeover surface or in a shared browser process, and a session that requires a hosted Witness refuses all three
  when it is not configured or does not answer (see the upgrade note). Receipts now carry the evidence mode and
  concerns the policy gave them, so a cookie or storage write's is restricted on every session, as a high-risk
  action's is, and withholds what a restricted receipt withholds: a cookie write's keeps neither the cookies' names
  nor their domains (the audit entry keeps them). A governed call's receipt names its approval, as `executed` once
  the call reached the page and `approved` before. A failure's record keeps its error's class only, and the error
  goes on unchanged. A call cancelled after it reached the page is recorded with an unknown outcome, as a cancelled
  action is; one cancelled before it reached the page records nothing, as nothing ran. A record that cannot be
  written fails a change that was made, as an action's does, and is logged with the tool and the session; beside a
  failure's own error it is only logged, and that error's text stays out of the log, as out of the record. (MCP-23)
- **A governed tool no longer reads an unknown `workflow_profile` as `fast`.** The argument is how a caller asks for
  an operator's approval, so a mistyped value (`Governed`, `strict`, a non-string) silently ran the call without one.
  A tool with a governed kind now refuses it, and `policy_profile` likewise, before anything runs, with a message that
  names the two allowed values and does not repeat what was sent (see the upgrade note). So do
  `browser.queue_agent_run` and `browser.queue_agent_step`, which have no governed kind and act on the argument all
  the same: a mistyped profile left the run at its request's own profile, so where that was `fast` (the default) and
  approvals were not forced, every write of the run went without the approval asked for. The argument's
  description in `tools/list` of a governed tool now says what the profile does in every configuration (the queue
  tools' does not name `FORCE_GOVERNED_APPROVALS`, under which their runs and steps run governed whatever either
  profile says), and `browser.create_cron_job`'s description says that the job's runs start under the creating
  call's profile. (MCP-20)
- **A controller with no token refuses a write a web page sends from another origin.** A page on any site could POST
  to a tokenless loopback controller: CORS stops a page reading the answer, not sending the request, and the API has
  no cookies to check, so a form or a no-cors `fetch` reached `POST /maintenance/cleanup` and every action route. The
  controller now refuses, with a `403` and one fixed text, a write a browser marks as `cross-site` or `same-site`, or
  whose `Origin` is not the host and port the request's `Host` names (but for `/mesh/receive`, which is signed, and
  `/mcp`, which keeps its own Origin check), and it does so after the Host check, so a
  DNS-rebinding hostname is refused as a Host error first. `GET /auth-profiles/{name}/export` counts as a write: it
  leaves an archive behind, for a name a page can guess. Host names compare case-insensitively, a port equal to the
  `Origin` scheme's default equals no port, and an `Origin` that cannot be parsed, `null` included, counts as foreign.
  See the upgrade note. (AUTH-24)
- **A request's path or `Host` can no longer write a line of its own into the controller's log, or fill it.** The
  refusal above logged the request's path decoded, so a path holding `%0A` ended the line and what followed read as a
  log line of its own. The path is now logged quoted, a control character as its escape, and so are the path of a
  request refused from a session's browser network and the path in the `unmapped KeyError` warning. The refusal also
  wrote one warning a request, ahead of the rate limiter, so a page left open could write them without end: a client
  host's first refusal is logged, later ones in the next 60 seconds are only counted, and the first after that is
  logged with the count. At most 1024 client hosts are remembered, the oldest forgotten first with its count. Two more
  refusals are answered ahead of the rate limiter, and each now has such a window of its own: a request whose `Host`
  is no loopback name, by client host, and a request from a session's browser network, by its address. A path or a
  `Host` in any of these lines, and the path and the error's text in the `unmapped KeyError` warning, are cut at 200
  characters: one refused request could write a line as long as the server lets a request line be.
- **A mesh peer can no longer write a line of its own into the controller's log.** The capability a registered
  peer's signed request asks for, and the session id it names, were logged as sent: a line break in either ended the
  line. Both are logged quoted now, in the `mesh.policy.denied`, `mesh.policy: PERMIT`,
  `mesh.delegation.approval_required`, `mesh.delegation.approval_denied` and `mesh.delegation.session_verb` lines,
  where `capability=tool:browser.observe` now reads `capability='tool:browser.observe'`, and cut at 200 characters:
  each was as long as the peer's signed body let it be (a capability of some 60,000 characters, a line of 60,132),
  and so was the reason `mesh.policy.denied` gives, which quotes the capability, now quoted and cut too. An
  envelope that fails verification needs no key, only the id of a registered peer, and its
  `mesh.delegation.envelope_invalid` warning
  quoted the envelope's own fields whole: that line is now written once in 60 seconds for the peer named, the next
  one with the count of those between, and its error text is cut at 200 characters. The `mesh.policy.denied` line
  also quoted a URL a grant's `url_allowlist` refused, as the peer sent it: a URL with userinfo is refused for
  having it, so that refusal wrote the password and the query to the log. The line now names the URL's host alone,
  quoted and cut at 200 characters, and says when the URL carried userinfo or a port that cannot be read, for which
  it is refused whatever its host, and, of a host a pattern allows, which of the URL's scheme, port (as written) and
  path no pattern allows with that host, or that the URL writes no port where each pattern of that host names one
  (where its patterns each refuse a different part, it names none: no one pattern allows them together);
  what the peer is answered is the fixed text it was. Under
  `LOG_LEVEL=DEBUG`, a session id that names no record a tool can read was logged as sent too (`no readable record
  for session`), the id of a peer's request or of an MCP call; and with `REDIS_URL` set, while Redis failed, so was
  the id of every session a route or a tool looked up, at WARNING (`redis session read failed for`). Both are quoted
  now, and the session store refuses an id that is no plain name before Redis is asked, as without `REDIS_URL`. The
  DEBUG line also cuts the id at 200 characters and names the error by its class alone, with no traceback under it:
  the traceback repeated the id whole in the store's `KeyError`, so its record held the id twice, uncut.
- **More lines that wrote a caller's or a page's text as it came now quote and cut it.** `memory profile saved` and
  `memory profile loaded` wrote the profile's name, the caller's or that of an agent a page can steer: a line break in
  it began a line of the log, and an ESC reached the terminal. The network inspector's lines that name a request wrote
  the page's URL whole (its query scrubbed, as long as the page made it), and so did the line of a refused page that
  closed while it was moved off. Several lines wrote a Playwright error's text, which can run over several lines and
  quote the selector or the URL an agent gave: a post-action observation withheld or failed, a failure snapshot, a
  step that failed after an action's change, a refused page not moved off, an agent step's observe, an upload's
  check, a CDP route's attach to a session's active tab, a CDP command and an element read (the latter with the
  caller's selector, written whole), a download that was not saved, cancelled or deleted (and the name the page gave
  one whose partial file stayed), a drag's release and scroll watch, the network inspector's own errors (and a
  hook's pattern, with the page's URL it matched, both written whole, and the origin of a URL whose query it could
  not scrub), a session's close steps, a page snapshot, a page the controller loaded that did not load, a page's
  settle, an accessibility snapshot, a bot challenge's probe, a session's extension hooks, an element's upload and
  marker clean-up, a page call sent again, a blocked action's roll-back, an error answer's entry that was left out.
  So does every other line that took a caught error as one of logging's own arguments, some 160 of them (a store's, a
  cron job's, an isolated session's, the harness's, the API token's among them): logging wrote the error's text as it
  is, uncut, a line break in it beginning a line of the log, and of a pydantic `ValidationError` (a stored session
  record that does not validate) each value it refused, a page's title among them. Each now writes the text quoted
  and cut, a `ValidationError`'s as its fields and kinds of refusal alone
  (`'2 refused by SessionRecord: status: literal_error; title: string_type'`), and one that wrote the error by `%r`
  writes its class before it.
  Each of these makes the error's text inside a guard: an error whose text cannot be made (a `KeyError` of a key
  whose `repr` raises) is named `<its text could not be made: RuntimeError>` and the line is written all the same;
  and one that writes the error's whole text follows a text it cut with its length
  (`'xyyy'... (cut from 5041 characters)`).
  So is every other text the controller takes from an error, for an answer, an exception's message or a check of
  the text, where `str()` of an error whose text cannot be made raised out of the `except` that took it, in place of
  the error it was about: the pre-request gate's detach of a session that went with its target (a close met that
  error instead), a CDP connect that failed, an upload's check, a post-action observation, a tool's refusal, a
  route's answer that repeats an error's text. Where such a text is a pydantic `ValidationError`'s, it repeated
  each value the model refused (the first and last characters of a long one), in an answer as in a log line: it is
  now the fields and kinds of refusal alone there too, neither quoted nor cut, though a field's path can hold the
  caller's own text, whole (the key of a dict field, or a key an `extra="forbid"` model does not know). FastAPI's own
  `422` is not such a text, nor is MCP `tools/call`'s `-32602`: each still repeats the refused input.
  `POST /agent/jobs/{id}/resume` of a
  job whose stored request no longer validates answers `400` with what it refused (one with a `goal` that is no
  string and a `max_steps` past the bound:
  `2 refused by AgentRunRequest: goal: string_type; max_steps: less_than_equal`), and a mesh request that does not
  decode is refused as `Malformed DelegationRequest: 1 refused by DelegationRequest: capability: string_type` (the
  delegation manager's own text: the route answers a fixed `403`). The private CLI home's lines and `mesh.peers`'
  line of a peers file it cannot use, which wrote such a text as it came, now quote and cut it.
  Two lines passed the error to logging behind a fallback (`exc.strerror or exc`), where the source test did not
  look: the cleanup sweep's `could not handle` line of an entry under the artifact, upload or auth root, and the line
  of a generated token file whose mode could not be checked. Each writes the error's text quoted and cut now, the OS
  error whole (`"[Errno 13] Permission denied: '/data/uploads/a.bin'"`) where it wrote the reason alone. The
  sweep's line wrote the entry's path as it came as well, and an entry is named as whoever wrote it chose (a member
  of an imported auth profile archive keeps its name, a line break or an ESC in it): the path is quoted and cut at
  200 characters too (with no count of what was cut, which the error's text carries), and the line reads
  `cleanup sweep could not handle '/data/uploads/a.bin': "[Errno 13] Permission denied: '/data/uploads/a.bin'"`.
  The line
  of an isolated session's directory that could not be removed named the first entry left, a file of the browser's
  profile or downloads, and its error as they came: both are quoted and cut.
  The lines that cut an error's text at 200 or 300 characters as it came, a line break and an ESC in it, now quote
  it too: the pre-request gate's (a detach of its session, a page's `targetId` read, and the bypass of a page's
  service workers, which wrote the text whole),
  the window-birth watcher's (a detach, a refused window's close, a re-attach), the prefetch preference's clean-up,
  an isolated browser that did not close, a session that could not be recorded as closed, and a shared browser
  that could not be disconnected.
  The CDP connect failure (`could not connect to Chrome over CDP at`), which `/readyz`, deep health and the startup
  log show, kept the error's first line with its URLs scrubbed and wrote it as it came, an ESC in it and as long as
  Chrome made it: it now quotes and cuts that line, and the URL it names (scheme, host and port, a
  `browser.cdp_attach` caller's own), as `... at 'ws://10.0.0.9:9222': 'BrowserType.connect_over_cdp: ...'`. So do
  the line of a browser-node that could not be reached (its last connect error, which it wrote as the error's repr,
  whole, and now as its class and its text), of a paused request whose frame the pre-request gate could not
  classify, and of a Docker daemon whose `docker info` failed at startup. The `503` of a session whose window-birth
  watcher could not read its new context, or whose pre-request gate could not attach or read the new context,
  repeated the browser's error whole: each now cuts it at 300 characters, as a watcher that could not attach did.
  The lines that wrote a caller's, a page's or a browser's value whole, escaped by `%r` or as it came, now quote and
  cut it: the path of an event stream still open at a shutdown, an operator header that conflicts with the
  credential, a perception preset that is none, the id of a session whose runtime directory is no plain name and of
  one Redis or its file copy could not read, a proxy persona entry passed over or named twice, an awaitable that
  failed while its caller was cancelled (whose repr can hold the error), and the prefetch preference a launched
  browser read back. A `%r` in a log line now writes only the controller's own values and what the operator
  configured.
  An answer or an error's message that named a caller's or a peer's value by its repr escaped it and wrote it
  whole. A mesh peer's capability of a kind this node does not route came back whole in the reply that refused it,
  in its `error` and again in its `result` (`Unknown capability kind`). Each such text now quotes the value the same
  way and cuts it at 200 characters as an unknown MCP method is cut, the mark after the closing quote; a string of
  200 characters or fewer reads as it did, and any other value is its repr, quoted. An approval id no record holds
  (as `governed_approval_id`, which no input model bounds, or `approval_id`) came back as the error's whole text, as
  sent; the new `Unknown approval` answer (see Fixed) quotes and cuts it the same way. They are those two,
  `No saved auth profile`, `No file ... in the auth directory` (and `in this session's auth directory`,
  `in the upload directory`), the CDP element read's `Selector not found`, `Invalid cron schedule`,
  `invalid harness run id`, a memory profile's and a
  proxy persona's refusals (`not found`, `belongs to another operator`, `collides with the existing profile`,
  `cannot be read`), the mesh's `Unknown sender node_id`, `nonce replay from sender`, `Unknown peer node_id`,
  `No grant for capability` and its envelope whose sender or recipient is not the one expected, and the refusals of
  a URL whose host a browser reads otherwise (`writes its host`). The raw CDP route's refusal of a command its
  allowlist does not hold named the caller's method whole in the error's own text, and names it quoted and cut now
  (`CDP command 'xyyy'... is not in the allowed list`). No answer and no log line carried that text, then or now:
  the route answers a fixed `403` (`CDP command is not permitted`), and no MCP tool reaches the raw command.
  `mesh.delegation.reply_verification_failed` wrote the fields of a peer's reply as long as the reply was, and the
  MCP transport's `requested unsupported protocol version` line the `protocolVersion` an `initialize` sent, as long
  as the body: one wrote a line of 90,073 characters. Each is now written quoted, a control character as its escape,
  and cut at 200 characters, as a route's hidden cause is (see Fixed). A line or an answer that quotes a text it cut
  puts the cut mark after the closing quote (`'xyyy'...`): inside it (`'xyyy...'`), the mark read as the text's own
  last characters. The errors in `artifact lookup failed` and `mesh.delegation.envelope_invalid`, which quote the
  name asked for or the envelope's field, were cut as they came, so the cut took their closing quote: each is
  quoted now too. A REST route's `500 Internal error` (that of a route that catches the error; see the upgrade
  note) wrote the route's arguments as they came, a path the caller wrote among them, and the error by a traceback
  that prints its text as it is: it now writes, at ERROR, the route's message with its arguments quoted and cut, the
  error's class and its text quoted and cut, the three outermost frames and the ten nearest the raise, a line each,
  with the count of those between (a `RecursionError`'s record was a thousand lines, one a frame), and the first
  three errors it was raised from or while handling, by class and text, quoted and cut, with the count of the rest
  (see the upgrade note), and of the error or of such an error that is a group (an `ExceptionGroup`, which a
  `TaskGroup` raises) the first three errors it holds, at any depth, the same way, with the count of the rest. The
  record of a route's hidden cause names those errors too. So is written what `POST /mesh/receive`, which takes no
  credential, did not expect, where it wrote a traceback (the error can quote what the peer sent); and so are an
  agent job worker's crash, an agent step that failed and a background task that failed, each a traceback, which
  prints a Playwright error's text as it is. The `RuntimeError` behind a `409 Conflict` of `POST /sessions` and of
  a fork (a persona's name or a URL the caller sent can be in its text), which 1.17.0 did not log, is written as a
  route's hidden cause. Every other log line that takes a caught error's text now quotes and cuts it, made inside
  the guard, wherever a source test can see the error. That test refuses a log call that is passed a caught error
  itself after its message, alone or behind a fallback or a conditional (`exc.strerror or exc`), or its text as it
  is, neither quoted nor cut (an error passed as the message itself is not seen; no line of the controller does
  that); an error's text taken outside the guard by `str()`, `repr()`, `format()`, an f-string, `%` or
  `.format()`, whether of the error, of what it was raised with or of a task's `.exception()`; a log call whose
  arguments are not as many as the conversions of a format written in one piece; and a value written by its repr
  (`%r`, `{value!r}`, `repr()`), in a log format or anywhere else, that its lists do not name with the reason it is
  no caller's, or bounded. It reads the source, and takes for an error what an `except` clause names, or a parameter
  named or
  annotated as one: an error kept under another name (assigned, held in a list, returned by a helper) is not seen,
  nor is a text made earlier and logged under a name of its own, as the entrypoint's hand-over pass writes the OS's
  reason for an entry it could not hand over (escaped, a line each, and not cut). Still written whole: an error's
  text in a traceback, which prints it as it is (an MCP tool's or an agent job's unexpected error and a readiness
  check that failed among them, and otherwise mostly the failures of the controller's own work: a store's, an audit
  event's or a witness receipt's write, a maintenance sweep); the last 800 characters of autossh's own log (read as
  UTF-8 with a bad byte replaced, and stripped), in `session tunnel for ... degraded`; and, where only the standard
  library is at hand, the stdio
  bridge's error texts (on stderr and in its answers, its known secrets taken out) and the entrypoint's line of the
  capabilities it could not drop.
- **A refused start quotes a `*_AUTH_MODE` value only where it could be a mistyped mode.** With
  `APP_ENV=production`, an `OPENAI_AUTH_MODE`, `CLAUDE_AUTH_MODE` or `GEMINI_AUTH_MODE` that is not a mode stops the
  start with an error that quoted the value, and `.env.example` has each a few lines under its provider's API key:
  a key set on the wrong line was written to the log. A value is now quoted, as before, only where it is 16
  characters or fewer and letters and underscores alone, as a mistyped mode is; any other that is not empty is
  described by its length, a short key with a digit or a hyphen in it included. On any other `APP_ENV` the start
  says nothing of such a value, and it was handed out whole in three more places: as the provider's `auth_mode` and
  in its `detail`, both in `GET /agent/providers` (to any holder of a bearer token) and in `browser.list_providers`
  (to the agent), and in the error of an agent step that names the provider. The provider listings now read
  `<a value of 43 characters, not printed>` where the value stood, and the step's error says `Agent step failed`.
- **A read of another operator's auth profile no longer tells a caller that it exists, or whose it is.**
  `GET /auth-profiles/{name}`, `GET /auth-profiles/{name}/export` and `POST /sessions` with `auth_profile` or a
  `storage_state_path` under `profiles/` answered `403` for a foreign profile and `404` for a missing one, and
  `browser.get_auth_profile` and `browser.create_session` named the owner. Each now answers as it does for a profile
  that does not exist (see the upgrade note), and a refused save over such a profile, or an import that would
  overwrite one, no longer names its owner. `profile_dir` and `auth_state.path`, the profile's absolute paths on the
  controller, are no longer in the answer of `GET /auth-profiles/{name}` or `GET /auth-profiles`, nor in that of
  `browser.get_auth_profile` or `browser.list_auth_profiles`, which answer what those routes do, and the
  `browser.get_auth_profile` tool no longer promises them. The audit log stays operator-wide, as
  `docs/production-hardening.md` says: an export's or a save's event there still names the profile. (AUTH-31)
- **A page `ALLOWED_HOSTS` refuses no longer shows in the network log, on any surface.** The log holds the URL of
  every request (one a refused page makes is kept withheld, as its origin alone with no headers or body, as in
  1.17.0), and a page that had moved onto a refused host had the origins of its own requests read back through
  `GET /sessions/{id}/network/requests`, `GET /sessions/{id}/network-log`, `browser.get_network_log` and the
  `browser://<id>/network` resource, none of which checked the page. Each now refuses it, as the raw CDP route does,
  under a bounded wait for the session lock and with fixed text that names no host, checking the page before the read
  and again after it, with the entries read last (see the upgrade note). (AUTH-22)
- **A cron job's webhook key is stored as a hash, and can be rotated and revoked.** The store file held every key
  in plaintext, and every read answered its first 8 characters. The store now holds the SHA-256 of the 256-bit key,
  and a trigger compares hashes with `compare_digest`. Reads answer a non-secret `webhook_key_id` instead, and no key
  or hash reaches any API, MCP or log surface, nor an audit or witness record: a key is answered once, by the call
  that makes it. `POST /crons/{id}/webhook-key/rotate` and `DELETE /crons/{id}/webhook-key`, and the `cron` pack's
  `browser.rotate_cron_webhook_key` and `browser.revoke_cron_webhook_key` (governed as `write` and `destructive`),
  replace or remove a key, on a job the caller may use, and each change writes an audit event (one the audit store
  cannot take is logged, and the change stands). Both tools are
  annotated `destructiveHint: true`: a rotation ends the working key at once, as a revoke does. See the upgrade
  note. (STORE-16)
- **The cron webhook trigger no longer tells an unknown job from a wrong key.** `POST /crons/{id}/trigger` answered
  `404` for an id that does not exist and `403` for a wrong key or a job with no webhook, so anyone with the bearer
  token could list job ids by probing them. All three now make the same comparison, against a fixed digest when there
  is no key, and are refused with the same `403` and text (see the upgrade note). (R5C-1)
- **A cron job no longer fires as an operator whose credential is gone.** A job stores the token-verified operator
  who created it and ran as that operator on every fire, whether or not `API_BEARER_TOKENS` still named them, and a
  queued agent job ran as the operator who queued it the same way. Each fire now reads the credentials as they are at
  that moment, and a job that a token-verified operator queued is refused when a worker takes it if that credential
  has gone, ending as a failed job that never ran. See the upgrade note. (STORE-17)
- **Approvals now record who decided them, and a deployment can refuse an operator's approval of their own request.**
  A record said how an approval was decided (`decided_via`), not by whom, and an operator's rejection made while an
  action held the approval was audited, once its give-back applied it, as the operator running the action. Each
  decision now stores `decided_by`, the operator a named credential proved (for an agent's decision, the operator
  it acts for), in both stores, in `GET /approvals` and `GET /approvals/{id}`, and in the decision's audit event
  and its witness receipt's `metadata`, that rejection's included: its receipt is written as the operator whose
  action was refused. It is `null` under the shared token or none, and for a record stored before this version.
  `APPROVAL_REFUSE_SELF_APPROVAL_OPERATORS` (operator ids, comma-separated, empty by default) refuses a
  listed operator's approve of an approval they asked for with `409` and the reason, the withdraw of a rejection
  waiting on it included; their rejections, and an agent's approval under `AUTONOMOUS_APPROVALS`, are not affected.
  Another operator can approve it only where one can reach it, in a session nobody owns: in a session the asker
  owns, and in controller scope, it stays pending, so list only operators whose calls run in unowned sessions.
  A listed id is compared to the operator's id exactly, case included: one that no credential in
  `API_BEARER_TOKENS` proves refuses nobody, and a start logs a warning that names each such id and says when it
  differs from a credential's only by case. The list takes ids alone, and a secret set there by mistake is not
  written to the log: an entry with a colon is named only up to it, and an entry is counted and not printed when
  what would be printed holds, in whatever case, eight characters in a row of a bearer token of the deployment or,
  of a token of five to eight characters, all but one of them in a row (a token after `Bearer` or `alice=`, in
  quotes, with a character too many or cut short), or holds a token shorter than that as a word of its own, with an
  end of the entry or a character that is no letter and no number on each side (`Bearer dev`, `'dev'`, `alice=dev`;
  `developer` and `dev2` are named). A part of a token that
  stands in its own operator's id as well is not counted (with `alice-prod:alice-prod-9f8a...`, `alice-prod2` is
  named), and an operator id of `API_BEARER_TOKENS`, in whatever case, is still named where its letters are also a
  token's, unless it holds a whole token of eight characters or more. Each length and each run is of the token's
  characters as it is configured, though a sharp s or the ligature fi folds to two (`boss123` is named beside a
  token of a sharp s and `12345`), and a token of dotless i (U+0131) is kept back in upper case too. (AUTH-36)
- **The fast profile no longer takes a model's word for a click on a dangerous button it can read.** A click labelled
  `read`,
  `write` or `upload` asked for no approval, and that label is written by a model reading the page, which text on
  the page can steer. Before the approval decision the target of such a click is now read, found as the click will
  find it: an `element_id` or a point in the controller's isolated world, where no page script runs (a point
  through open shadow roots and into frames of the page's own origin), and a selector by Playwright's own
  resolution, so `text=`, `role=`, `xpath=` and CSS through a shadow root are read as the click reads them, where
  the page's script runs. A `type` is read the same way: it puts the caret in its target by a press on it. A
  button whose label starts, as whole words, with a phrase of a table per kind (`payment`, `destructive`,
  `account_change`, `post`) asks for that kind's approval, and a form's submit button labelled `read` is recorded
  as `write`. A button here is a `button`, a button `input`, `role=button` or `role=menuitem` (a menu's command).
  An element inside a button counts as the button, and so do a `label` of one, text slotted into a component's
  button, and a component that is one; its label is any of its `aria-label`, its text, its `title`, an input's
  value or alt text, the text of its `label` elements, a name on an icon inside it, and the `title` or `text` of
  an SVG in it. A label is read whole and by each of its first three lines, at most 40 characters a line, past a
  leading number or icon name and without the characters that show nothing, and harmless continuations of a phrase
  (`Send code`, `Remove filter`, `Purchase history`) are not asked about, unless the same line goes on to a phrase
  of the table.
  - The press is read once more, with the pointer in place and the mouse still up: a click that names the `div`
    around a "Delete account" button, or a row whose "Delete" shows only under the pointer, lands on a button the
    first read never saw. A button of a kind the action has no approval for is not pressed, and the action asks. A
    click that Playwright has to place (on a wrapper wider than the viewport, one broken over two lines, or one
    covered at its middle) is pressed by the controller at the point Playwright would have picked, so it is read
    where it lands too; on a wrapper with no box of its own (`display: contents`) such an action by selector now
    answers `target_has_no_box` and presses nothing (by `element_id`, see the upgrade note), where it used to click
    a child, and a target the page has taken out
    of its layout when it is to be pressed (`hidden`, `display: none`), or that the pointer does not find where
    the click was placed (made invisible since, or under something), answers `target_moved`, which is retryable
    (one that has left the page, or was made invisible before the pointer was placed, is waited for, as a click
    waits, and ends the click when its time does). A `type`, whose press only puts the caret, focuses its field
    with no press where that press is refused so, as where Playwright refuses its own click (a field that has
    left the page is then waited for up to `ACTION_TIMEOUT_MS` once more). In three places the point is not
    Playwright's, and such a click can be placed beside its target and end when its time does, where it used to
    press: an element CSS turns that a corner of the screen cuts; in a frame, a link over two lines inside
    something CSS turns; and an element CSS turns, by as little as 2 degrees, whose first box has no width (an
    empty inline block, or a zero-width space before a block).
  - A new approval's reason opens with the controller's sentence, which says what the target (or, asked at the
    press, what the click would press) reads as and what the agent labelled the action, before the agent's own
    reason (one already pending for the same action and kind is reused as it stands); the dashboard's confirm
    dialog now labels a reason "what an agent wrote in it is unverified" rather than "as the agent wrote it".
    Retried with that approval, the action runs as the kind approved and spends it, whether or not its target can
    be read again.
  - A link in no button or menu item, bare `Close` or `Cancel`, and a target that cannot be read (the action then
    goes on as labelled, and an info-level log line says so) are not classified, and an action inside a governed
    run's approval is not read. See the upgrade note. (STORE-42)
- **A click by coordinates is pressed on the element at its point, closed shadow roots aside.** The press landed up to
  2.5 pixels from the
  point each way, as a hand's does, on whatever was there: a click aimed at a small control could press its
  neighbour, which the read above had never seen. The moved point is now kept only while the same element is under
  it (compared in the isolated world once the pointer has arrived); otherwise, or when that cannot be told (half a
  second to set the comparison up, half a second to make it), the press is on the point itself. Two points inside
  a frame of another origin are never taken for one element, unless the frame is in a closed shadow root: points
  are compared through open shadow roots only, and in a closed one both find its host, so two of its controls, or
  two points in a frame inside it, are taken for one element and the moved point is kept.
- **A new tool call's approval no longer stores a digest that its arguments alone reproduce.** An approval for a
  governed
  tool call binds the call through a stand-in action whose text was `<tool> sha256:<digest>`, a plain SHA-256 of the
  call's whole arguments, the credentials its preview leaves out included. `GET /approvals`, `browser.list_approvals`
  and the `approval_required` answer serve that text, so whoever could read an approval could guess a short cookie
  value or password offline against it. The store now keeps `<tool> hmac-sha256:<key id>:<digest>`: an HMAC of that
  text under a 32-byte key the controller creates in `APPROVAL_ROOT/.tool-call-digest.key` (mode 0600, written once,
  read at every start), so the same call still matches its approval after a restart, with either store. The plain
  digest is no longer served, nor stored in a new record, and the approval webhook, the SSE event, audit entries and
  witness receipts do not carry it. A record an earlier version stored still matches its call, and the first start
  that finds it rewrites it keyed, in both stores. One that cannot be rewritten is logged and taken at the next
  start: until then, or until a decision or a call writes it, the stores hold its plain digest, and it is listed and
  answered keyed all the same. A start that cannot use the key file (it keys with a key of its own) rewrites none,
  and a decision or a call there writes the plain digest back: it stays until a start that can use the file. An
  approval kept under a key the controller no longer holds cannot be matched to a
  call: an approve of it, and a call that presents one approved earlier, are refused with a message that says so,
  and the agent asks again. The key lies beside the records, so a reader of `APPROVAL_ROOT` itself can still guess:
  the change protects what the API, the MCP tools and a copy of the database alone show. See the upgrade note.
- **A controller with no token no longer answers a DNS-rebound page through a wildcard in
  `CONTROLLER_ALLOWED_HOSTS`.** With `API_ALLOW_TOKENLESS_LOOPBACK=true` and no token, `CONTROLLER_ALLOWED_HOSTS=*`,
  or a suffix such as `*.example.com`, admitted a page whose name its owner points at 127.0.0.1: same-origin to the
  controller, it read and drove the whole API, `/mcp` included. On a controller that requires no credential a wildcard
  now admits no `Host`, for an HTTP request or a WebSocket, and such a controller does not start with one in the list
  (see the upgrade note). Whether a credential is required is read for each request, from the policy the token gate
  reads: with a token configured, the wildcard admits again. Exact names admit as before, and an empty list keeps its
  loopback-only rule and its `/healthz` exception. An exact name is only as safe as its DNS: list only names whose DNS
  you control, or run with a token. Every spelling of a wildcard counts, case and brackets included, and two the Host
  check took are now refused at startup on any controller: brackets round anything but an IPv6 address (they were
  stripped whatever they held, so `[*]` was a `*`), and a bare `*.`, which admitted every name written with its
  trailing dot. The compose files no longer list `testserver`, a single-label name another host on the network can
  answer for (mDNS, LLMNR, a DHCP search domain), and the `400` for a `Host` that is no loopback name now asks for
  exact host names.
- **The TOTP autofill no longer types the code into a page its focus click sent to another host.** The autofill
  checks that the page is on a host the session's `totp_hosts` names before it looks for a one-time-code field and
  again after, then clicks the field to focus it, and typed the live code and pressed Enter with nothing checked
  after that click. A named host's page whose field sends it to another host when pressed (a `mousedown` handler
  that sets `location`) handed the code to that host: a click waits for the navigation its press starts, so the
  other host's page was there by the time the code was typed, into its own field that the autofill's selector
  matched, and submitted, every time in a warm Chromium (10 of 10). The host is now checked once more after the
  focus click, and again once the field is emptied, before the code is typed. A page that moves while the six
  digits are typed is not caught, whether by itself or by a navigation its field starts as the autofill empties
  it (an input handler): emptying the field does not wait for that navigation, so the check after it still finds
  the named host, and the digits typed once it commits go to the other host's field (five of the six in each of
  three runs in Chromium).
  The order is the same in every release since the autofill was bound to the session's hosts, 1.8.1 to 1.17.0 (by
  their code; the probe ran on this release's).
- **A type's text is previewed or shown in its approval only where a read of its field has found the field not
  secret, and its receipt is restricted where it is not previewed.** A `type` keeps a preview of its text
  (`text_preview`, its first 80 characters,
  scrubbed) in its answer, `actions.jsonl`, the session's audit log and its witness receipt, and an approval asked
  for a type shows the text in its summary (the webhook's and the SSE event's), the dashboard's queue and confirm
  dialog, and what `GET /approvals` answers. Whether the text is secret is read from the field's attributes, and the
  text was shown with no read that said "not secret": attributes that could not be read were taken to say it, so a
  password field that came in after the read had timed out (`ACTION_TIMEOUT_MS`) kept the preview, which another
  operator under named credentials (`API_BEARER_TOKENS`) read in `GET /audit/events`; a type whose read failed or
  was cancelled (its field never there, its `element_id`'s element gone) kept the text it was to type in its
  failure record; a type refused before it ran (a policy block, a page `ALLOWED_HOSTS` refuses) kept it in its
  blocked record, no field read and nothing typed; the field was read before the scroll, the focus click and the
  clear, so a login form that makes its field a password field once it is focused (an honest pattern), or as the
  text goes in, had the text typed into a password field with its preview kept, by selector and by `element_id`;
  the field read was the one the type named, not the one its text went to, so a text whose Enter sends focus on
  to a password field (a login in two steps: a user name, Enter, the password) had the rest typed there with its
  preview kept, as had a type by a selector that names a `label` around a password field, a frame whose document
  holds one, or a component with one in its open shadow root;
  and an approval, which a type asks for before it runs (one labelled `post`, `payment`, `account_change` or
  `destructive`, say, and any type in a governed run), showed the text whole whenever the caller had
  not marked it `sensitive`, its webhook included. The preview is now withheld (`text_redacted: true`) when the
  type's target is made, and given back only where the node the text goes to reads as not secret and keeps focus:
  the innermost focused element in the field the type names (through open shadow roots), which the type holds from
  just before the first keystroke, after the focus and the clear, until the text is in, and reads through that
  hold at both ends; the hold changes nothing of what is typed (two entries under Fixed do: a tab in a long text,
  and a type by selector whose page moves focus during its clear). A read that fails or is cancelled withholds it,
  and so does a held node that is not the focused one once the text is in, or that lost focus on the way though it
  has it back:
  a text whose Enter moves focus to another field keeps no preview, nor does one whose field the page replaced
  or took away, one typed by a selector that names a frame (its text goes to a node of the frame's
  document, which is not held), or one whose Enter submits its form and leaves the page (at the Enter: a page whose
  script submits a moment later keeps the preview). Focus is taken to have
  left the held node at a blur or a focus on it, at a focus that arrives anywhere in its own open shadow tree (a
  component that has focus itself and hands it to a field inside it and back hears neither on itself), and where
  it has a shadow root it did not have when it was held; and the focused element is read through the
  prototypes' getters, which an element named `activeElement` does not stand in for. No read waits for a field
  once the text is in, so that last type takes about as long as it did in 1.17.0 (by selector, the medians of
  eight runs in Chromium: 2.5 s, 2.6 s in 1.17.0, and 3.1 s with the field found anew for each read, which waited
  for one that was gone). A type whose preview is withheld has a `restricted` receipt with a
  `sensitive_input` concern, as the caller's `sensitive` flag gives it, without the page's observations before and
  after the type (no observation carries a field's value, but they hold its text excerpt, its interactable elements'
  labels and its URLs, for whoever reads the session's receipts). The policy was asked once, before the action ran,
  when only that flag could say the text was secret, and such a receipt was `standard` with no `sensitive_input`
  concern, though 1.17.0's entry says "a field an action finds sensitive only as it runs restricts that action's
  own receipt": that now holds. What the run was decided by (a block, an approval) is still the policy's answer
  before it. An approval asked for a type now reads first every field its text could go to from the element its
  selector or `element_id` names (no node has focus for the text yet): that element where it takes text (an
  input that text is typed into, a textarea, a select, an editable element), the control of a `label`, and the
  fields inside either, through open shadow roots, in one read, within a second. It says how they read as
  `field_read`: `secret` if one of them does (a `label` or a form around a password field, a component with one
  in its open shadow root), `plain` only where there is one and all of them do, and `unread` where there is none
  (a component that takes its keys itself), where a frame is among what is named and none of them reads as secret
  (its document is not read), or
  where the read did not answer in that time (a field not on the page yet, a busy page). Only `plain`
  shows the text: else it reads "text hidden: its field reads as secret" or "text hidden: its field has not been
  read" in the approval's summary, the queue and the dialog, and in every answer that hands the approval out
  (`GET /approvals` and `GET /approvals/{id}`, the approval tools, an approve's, a reject's and an execution's
  answer, and the `approval_required` error). A later request for the same action reuses the pending approval and
  reads the field again: an `unread` field takes what that read says, a `plain` one turns `secret` if it says so,
  and `secret` stays whatever a later read says (a password field whose "show password" is on reads as plain). A
  pending approval for a type that an earlier release stored does not say how its field read, so it is `unread`,
  its text hidden until such a request reads the field as plain. The approval's stored record keeps the text, as
  before: the action retried with the approval's id is matched against it. A text the caller marked `sensitive`
  is withheld everywhere but in an agent step's `decision`, as before (its approval stores only a digest of it), and
  its field is not read for its
  approval (`field_read` is `unread`). A typed text still shows: as the preview of a field read as not secret, and in
  the approval of one (a
  post's or a message's text is what its approver must see; the approval reads the fields as they are when it
  is asked for, whatever they are by the time the type runs),
  which includes a field whose attributes do not say it is secret (a PIN field with no such type, name or
  `aria-label`), one that turns secret and back again while the text goes in, one in a component's closed shadow root
  (the page shows no node past the component: a preview reads the component, and an approval the fields it shows
  outside that root, `unread` where it shows none), and a text whose focus goes to another field and back
  on a page that stops focus events before its nodes hear them; in an approval's reason, the agent's own
  words, which can quote it; and in an agent step's own `decision` (in its answer, `agent_steps.jsonl` and
  `agent_runs.jsonl`), which is what the model wrote. The case of attributes that could not be read by selector is
  in every release from 0.1.0 (the function was `BrowserManager._locator_is_sensitive_input` before 1.1.0); the
  `standard` receipt in 1.17.0, where a run of that release showed it; the other paths in 1.17.0 (by their code;
  the probes ran on this release's).
- **Behind a `root_path`, a file under `/artifacts` keeps its sandbox.** The controller serves every file under
  `/artifacts` with `Content-Security-Policy: sandbox; ...`, so that an HTML file a visited page made the browser
  download is shown as an inert document and never runs as the controller's origin. The header was chosen by the
  request's whole path, and behind a path prefix (an ASGI `root_path`, which `uvicorn --root-path /api` or
  `UVICORN_ROOT_PATH` sets) that path starts with the prefix: the rule missed, and the file was served without the
  header. The rule now reads the path the router matches, which is what follows the prefix, and reads it before the
  router runs. A controller served without a prefix always sent the header, and one that requires a token answered
  a request for such a file that carries none with `401` either way.
- **Behind a `root_path`, the paths that need no token, no operator id and no rate-limit budget are the router's.**
  Four more rules compared the request's whole path, prefix included, with paths written without one: the token
  gate's list of paths that answer without a token, the operator-id exemptions, `REQUEST_RATE_LIMIT_EXEMPT_PATHS`,
  and `/healthz` in the loopback `Host` check of a controller with no token and no `CONTROLLER_ALLOWED_HOSTS`. So
  behind a prefix `/api/healthz`, `/api/version` and `/api/dashboard` answered `401` with no token; with one,
  `/api/healthz` answered `400` for a missing `X-Operator-Id` where `REQUIRE_OPERATOR_ID` is on; such a tokenless
  controller refused `/api/healthz` under a `Host` that is no loopback name; and no entry of the rate limiter's list
  matched, so a healthcheck and each artifact a token holder loaded counted against the limit. All four now read the
  path the router matches, as does this release's rule that a path which answers without a token asks about no
  session. The rules failed closed, and this opens nothing that is closed without a prefix: `/api/sessions`,
  `/api/metrics`, a file under `/api/artifacts`, `/api/healthz/` and a path that only starts with the prefix still
  answer `401` without a token, a request for `/api/metrics` or a file under `/api/artifacts` with no token or a wrong
  one still counts against the limit, and a `session_id` on a path that needs the token is still checked. See the
  upgrade note for `REQUEST_RATE_LIMIT_EXEMPT_PATHS`.
- **A session closed while it is being created stays as the close left it, and keeps no tunnel.** A create
  registers its session before it has finished starting it: the first page loads, and with
  `SESSION_ISOLATION_MODE=docker_ephemeral` and `ISOLATED_TUNNEL_ENABLED=true` the takeover tunnel then takes
  `ISOLATED_TUNNEL_STARTUP_GRACE_SECONDS` (1 second) to come up. A close of the session in that time, by another
  call or by the controller itself (a lost pre-request gate), released what the session had by then, and the create
  went on beside it. Where it finished, it answered `active` for the closed session and wrote `session_created`
  after `session_closed` in the audit log, and a tunnel that came up after the close had looked for one was
  released by nothing: its SSH process and its remote port stayed until the controller stopped, and a caller who
  repeated this used up the tunnel port range (60 ports by default), after which no session got a tunnel. Where the
  session's pre-request gate was down by then (lost, or closed with an isolated session's browser by that close),
  the create failed instead and rolled the closed session back: its context was closed a second time, its
  directories were removed, and `create_failed` was written over its close reason.
  A create now looks after each of its steps whether its session was closed. If it was, the create stops there,
  releases the tunnel where it came up after the close had looked for one, rolls nothing back, and answers as any
  call on a closed session does: `404` with `code: session_closed`, and the close's `reason` where its record holds
  one by then (`request_gate_lost`), from `browser.create_session` as from `POST /sessions`. The close's record,
  its audit event and the session's directories stay as the close left them. A create that fails by itself now
  takes its session out of the controller's list before its rollback starts, so a close that arrives then finds no
  session to close: a pre-request gate lost while the first page loaded had the controller's close and the create's
  rollback each close the context. One close goes the other way: one that has waited its 10 seconds
  (`CLOSE_LOCK_WAIT_SECONDS`) for a first page still loading closes the browser context to end the load, so the
  create fails with the load's error and rolls its session back, and that close is answered `404` with
  `code: session_closed`. Nothing of the session is left then: no `session_closed` event (a failed create writes
  none) and no directories. Before, that close answered closed while the create's rollback ran beside its teardown,
  the runtime was released twice, and `create_failed` was written over the close's reason.
- **A resumed agent run no longer shows its first run's page text to the planner as the operator's hints.**
  `POST /agent/jobs/{id}/resume` and `browser.resume_agent_job` merged a summary of the first run's checkpoints into
  the new run's `context_hints`, which every planner's prompt prints as operator text, so a URL or a title a page had
  chosen sat beside the operator's instructions. The last six checkpoints (step, status, action, URL, title) are now a
  request field of their own, `resume_checkpoints`, bounded as the hints are (a URL at 500 characters, a title at 200,
  an action at 120). Every planner's prompt (the Claude, Gemini, OpenAI and OpenAI-compatible APIs, the three CLIs and
  the Codex host bridge) shows them inside the observation's JSON, quoted, beside one sentence of the controller's own
  that says the run resumes an earlier one; `context_hints` of a resumed run is the operator's alone. A client can set
  the field on `POST /sessions/{id}/agent/run` and in the `request` of `browser.queue_agent_run` (a step's request
  has no such field), and it is shown as page data whoever set it. A job record an older version wrote can hold the
  merged block in its `context_hints`: a resume cuts it off (but for a record written before 1.8.1, whose merged hints
  could pass 4,000 characters: its resume fails the request's own length check first, `400` with `string_too_long`, as
  it always did), and so does the run of a resumed job queued before the upgrade, which reads its checkpoints from its
  parent's record (none where that record is gone or cannot be read); that job's record keeps what was written. Such a
  job still fails at its session, which a restart does not keep, before any planner is asked: the cut and the
  checkpoints are what the worker would hand a planner. (STORE-24)
- **A failed agent step no longer hands the provider's status, or an error's text, to the caller, but for a page it
  could not observe.** The step's
  `error_code` was the status the provider had answered with, and any failure that was no provider's put its class and
  text, up to 300 characters, into the step's `error`: a `PermissionError` from the CLI home named its path. A
  provider's failure is now `503` where trying again may help (a `429`, a `5xx`, a timeout, a connection that could
  not be made or broke while it was read or written) and `502` where it will not, with the error
  `Provider request failed`; any other failure says `Agent step failed` (a connection the provider closed with no
  answer and a proxy's refusal among them), but for a page that could not be observed, whose step still says
  `Could not observe the page:` and the browser's error, cut at 300 characters.
  The detail was already in the controller log and stays there. A job that failed with an error nothing handled
  (one raised outside the provider call, such as a log file that could not be written) recorded the error's class
  and text, a path among them, in the record that anyone who lists the jobs reads: it records `Agent job failed`
  now. See the upgrade note. (STORE-27)
- **A provider CLI can now be started under a Landlock sandbox that closes the controller's data directory to it but
  for its own files.** A `cli`
  provider's CLI ran as the controller's user with nothing between it and the controller's files, and a page shown
  to the model could prompt-inject it into reading `data/api-token`, `data/takeover-token`, an auth profile or the
  witness and mesh keys: 1.17.0 recorded that as a known limit. On Linux with Landlock the controller now starts the
  CLI through a launcher (`controller/app/cli_sandbox_launcher.py`) that applies a ruleset, sets `no_new_privs` and
  execs the CLI, so the process, its group and the way it is stopped are what they were. The ruleset allows every
  entry beside `/data` to read, list and run, and only the CLI's home (wherever that is), the temp directories,
  `/dev` and what `CLI_SANDBOX_WRITABLE` names to write as well; of `/data` it allows only the CLI's home, where
  that lies there, and what `CLI_SANDBOX_WRITABLE` names there to read and write, and the one screenshot the call
  names to read. Another session's screenshot, a listing of `/data` and every secret kept in its default place there
  are refused, to root too. No directory whose path has a `..` part is given: Linux reads the `..` after any link
  before it, which a CLI may have made, and `CLI_SANDBOX_WRITABLE` refuses one when the settings are read. An entry
  of it that is not a directory, or that once resolved lies in no directory given (one in `/tmp` linked elsewhere),
  is passed over with a warning that refuses nothing. A CLI
  writes nowhere else because the controller is not sandboxed: what a CLI could leave in the controller's own home
  (a `usercustomize.py` in its Python user site, an ssh config) ran at the controller's next start, outside the
  sandbox. The ruleset handles only the rights the running kernel knows, and the launcher never execs without it: a
  kernel call that fails ends it with status `125` and a line that names the call. The controller runs it to apply a
  ruleset and exit at its first CLI call, and keeps that answer for the process where the launcher gave it (a probe
  that timed out or could not be started is run again at the next call). Each of these is a warning, once for each
  distinct line: with `CLI_SANDBOX_ENABLED=false`, where the host is not Linux or that probe fails, and where
  `CLI_HOME` is `/data` or holds it as written, the CLI runs without the sandbox; where `CLI_HOME` only resolves
  into `/data` or to what holds it, or to a place no directory given to the CLI holds (a home in `/tmp` linked
  elsewhere), or has a `..` part, it runs under the sandbox without its home; where a CLI may write the controller's
  own home or a directory in it, as `HOME` or the passwd entry names that home (as with a blank `CLI_HOME`; a
  `CLI_HOME` in it clear of what the controller reads at its start is the CLI's own), or what the controller reads
  at its start (each home's `.ssh` and `.local`, and Python's user base wherever `PYTHONUSERBASE` puts it), or a
  secret's setting names a place outside `/data`, in a directory a CLI may write or holding one, or a path with a
  `..` part, it runs under the sandbox with that left open. With `CLI_SANDBOX_REQUIRED=true` it runs under none of
  them (see the upgrade note). A launcher that fails at a real start after that fails the call, and the CLI is never
  started without it. The controller takes Codex's `decision.json` only as a regular file of at most 1 MiB at its own
  name (a link there, a FIFO or a larger file fails the call), and makes the call's schema file rather than write
  through what is at its name; a link put in place of the call's directory is followed, so the controller can take a
  closed file named `decision.json` there for the call's decision, or make its schema file in a closed directory. The
  sandbox does not stop `stat` and other metadata calls on a file under `/data`, an inotify watch there, `truncate` on
  a kernel older than 6.2, one CLI call
  reaching another's files in `CLI_HOME`, signals and TCP connections to the controller, or a connection to a Unix
  socket under `/data`, the Codex host bridge's among them: docs/deployment.md lists these and the rest. The Codex
  host bridge's Codex runs outside it. (N1)
- **The Codex host bridge's unit carries an option that closes the checkout's secrets to the bridge and its Codex.**
  The bridge's Codex runs on the host as the bridge's user, outside the CLI sandbox, and can read what that user
  can: the checkout's `.env`, `data/api-token`, `data/takeover-token`, the keys under `data/` and the sign-ins of the
  container's CLIs in `data/cli-home`. `ops/systemd/codex-host-bridge.service` now has, commented out,
  `InaccessiblePaths=` lines for those, each with a leading `-`, the `PrivateUsers=yes` that goes with them in a user
  unit, and an `ExecStartPre=` check that refuses to start the bridge while one of those paths can still be read. The
  data directory itself is not among them, since the bridge's socket is in it. The option hides what is at those
  paths when the bridge starts and nothing that comes there later, so the bridge is to be restarted after the
  controller's first start and after any change to `.env` or to the proxy personas. Run by hand in user units on
  GitHub-hosted runners (no CI job runs the unit): on Ubuntu 22.04 the option closes the paths; on Ubuntu 24.04 and
  later, which restrict unprivileged user namespaces by default, it hides nothing, and the check refuses the start.
  The option is off as shipped: "Closing the checkout's secrets to the bridge" in docs/deployment.md says how to turn
  it on and what to check afterwards. (N1)
- **A share link's mint and its first view are in the audit log.** `POST /sessions/{id}/share` and
  `browser.share_session` hand out a link that lets anyone who holds it watch the session, and nothing recorded that
  one was made or that it was used. A mint now writes `share_minted`, as the operator who made the link, before the
  token is answered: one whose event cannot be written fails, and answers no token, as does one whose audit fails
  after its event is written (the trim of the log that follows it, say). The first time a valid token is shown
  something of its session (the share page, a frame or a frame's image) `share_viewed` is written, once per token
  while the controller runs: it remembers the 4,096 tokens viewed last, so after a restart, or once a token is
  forgotten, its next view is recorded again. A view whose event cannot be written answers `500`, as does one whose
  audit fails after its event is written: that event is written again at the link's next view, so the log can hold
  it twice. Both events name the token by `token_sha256`, its SHA-256, and never hold
  it. A `share_viewed` event is the `anonymous` operator's unless the viewer also proved a named credential,
  whatever its `X-Operator-Id` header says. "Share links" in docs/deployment.md describes both. (AUTH-23)
- **A share link can be revoked.** A link worked until it expired, up to 24 hours, with no way to end it short of
  changing `SHARE_TOKEN_SECRET`. `DELETE /sessions/{id}/share`, and `browser.revoke_session_share` over MCP (in the
  `session_admin` pack, governed as `destructive`), now end every link of a session minted so far: each answers `403`
  from then on, and a link minted afterwards works. Whoever may use the session may revoke, as for the mint, and a
  closed session's links can be revoked by its id while its record is kept. A new link carries its mint's stamp,
  and a revoke ends the links stamped up to its own: a stamp in milliseconds that orders mints and revokes, the
  clock's time except after a corrupt store or a clock set back, when stamps run ahead of it (not after a restart
  without the file, when a revoke can miss a link minted before the clock was set back). A link minted before this
  release carries none: it works until it expires, as before, unless its session's links are revoked, which ends it
  too. Revocations are kept in `SHARE_REVOCATION_STORE_PATH` (`/data/share/revocations.json`, mode `0600`),
  so a restart does not bring a revoked link back, and each is dropped once no link it ended can still be unexpired
  by the controller's clock: a revoke made while that clock runs ahead drops them that much too soon, and their
  links work again once it is set right. The file is written at each mint as well as at each revoke: a mint that
  cannot be saved hands out no link, and a revoke that cannot be saved revokes nothing, each answering `503` (over
  MCP, the tool's error with the same text) as when the file cannot be read. A file that cannot be read at startup
  is left where it is, and until a mint, a revoke or a restart can read it no link is honoured and a mint or a
  revoke answers `503`; a file that reads as something the controller did not write is logged, every link minted
  before then is revoked, whatever its stamp, and it is written again (one that cannot be written again counts as
  one that cannot be read). A revoke writes `share_revoked` to the audit log. The `full` tool profile lists one tool
  more, 77 without a vision model. (AUTH-23)
- **A share link's polls are bounded, and a watched session costs one capture however many pages watch it.**
  `GET /share/{token}/observe` needs no API token, and every poll took a capture of its own under the session lock,
  which the session's agent waits for: only the general rate limit, which counts each client address apart, stood
  between one link in many hands and a capture per request. A link is now answered 150 polls a minute, room for ten
  open pages even when their polls arrive late, and `429` with `Retry-After` past that, counted under a digest of
  the token whether or not the general limit is on. And one capture answers every poll of a session that arrives
  while it is taken or within 3 seconds of its end, whichever link the poll came by: a slow capture is waited for
  and not stacked, and one that failed answers the polls of its window too. A viewer that goes away does not cancel
  the capture the others wait for. The token is checked and the session looked up for every poll before a frame is
  reused, so a poll of a revoked link or of a closed session is refused and never answered a frame taken earlier.
  (AUTH-23)
- **The surfaces that belong to no operator can be left to listed operators.** Named credentials keep each
  operator's sessions, approvals and jobs apart, but any credential could run the maintenance sweep and read its
  status, read the readiness report, use the proxy persona routes and tools, and list the mesh peers.
  `API_ADMIN_OPERATORS` lists the operator ids that may. A caller passes when a named credential of
  `API_BEARER_TOKENS` proved its id and the id is listed, compared exactly; anyone else is answered `403` with a
  fixed text that names no operator. The REST routes (`/maintenance/status`, `/maintenance/cleanup`, `/readiness`,
  the four `/proxy-personas` routes, `/mesh/peers`) and the MCP tools that reach the same operations
  (`browser.readiness_check`, `browser.list_proxy_personas`, `browser.create_proxy_persona`,
  `browser.delete_proxy_persona`) make one check, so a refused tool call is a tool error (`code: not_permitted`)
  that reads and changes nothing. Unset, every credential may use them as before. See the upgrade note and
  docs/production-hardening.md. (AUTH-32)
- **A share link's frame says when it could not be PII-scrubbed.** When screenshot scrubbing is on and cannot run
  (no OCR, or a redaction that failed), a screenshot goes out as captured and its result says so in
  `screenshot_pii_scrub`, but a share link's frame said nothing: whoever held the link was shown it as any other
  frame. `GET /share/{token}/observe` now carries the same `screenshot_pii_scrub: {"applied": false, "reason": ...}`,
  and the share page says above the frame that it is not PII-scrubbed and why, for as long as its frames are not.
  With `PII_SCRUB_SCREENSHOT_STRICT=true` such a frame is withheld, and the poll answered `500` with an error in the
  log at every poll; it now answers `503` with a fixed text that says the frame is withheld and names no setting.
  The share route writes no line of its own: a redaction that failed still logs its failure, and audits it unless
  `PII_SCRUB_AUDIT_REPORT=false`, at each capture. In place of the frame, the page now shows a refused poll's own
  text with its status, where it showed only the status. (N9)

### Fixed

- **A click that names a frame, or an element around one, presses once inside the frame.** Before a selector
  click the controller ran Playwright's checks as a trial click, and a trial click sends the mouse down and up for
  real: Playwright cancels the events in the target's own frame, so over a frame the target holds they reached
  the frame's document. A `click` on an `iframe` or on its wrapper pressed the button under the pointer in that
  frame twice (a "Pay" in an embedded checkout, a "Delete"), and so did the click that puts the caret for a
  `type`, since 1.9.0. A click listener a site keeps on `window` in the capture phase saw the trial click as one
  more click too. The checks are now made with no click: a wait for the element to be enabled, then a trial
  hover, which sends the pointer's move and nothing else. The approval read of a fast-profile click depends on
  it: nothing is pressed before the target is read (or its read has failed). Enabled is asked once more as the pointer
  arrives,
  about half a second later: a button the page had turned off by then got a mouse down that the browser gives to
  nobody, under an action that ended as done. Such a click now waits for the button, as Playwright's own does,
  and fails when it stays off. That gap is older than this release, and so is this one: a disabled button that
  a page draws again many times a second (a form that renders again while it validates) ended a click at once,
  at its scroll into view ("Element is not attached to the DOM"), where Playwright's own click waits for the
  button to come on. The scroll is now made again while the click's time lasts. An enabled button such a page
  draws again can still have its press split, as before this release: the mouse is held down 20 to 80 ms, and
  where the element under the pointer is drawn again within that time the browser sends no click, and the
  action ends as done (10 of 20 read clicks on a button replaced every 250 ms). The docs say what the action's
  `verification` shows of it.
- **A click on an element inside a frame is pressed only where the pointer finds that element, but in the cases
  below.** A selector that
  goes into a frame names an element there, and its click is pressed at the middle of the element's box once the
  pointer is found to be on it. For an element in a frame that was never asked: the check ran in the frame's own
  document, which cannot tell where it lies on the screen, and answered yes. Where the element is wider or taller
  than its frame shows (a wide card link, a long form), the middle of its box is outside the frame, and the click,
  or the click that puts the caret for a `type`, pressed whatever the page had there, or nothing past the edge of
  the viewport, and ended as done under the name of the element it never touched. 1.17.0 read nothing at a click's
  press, so such a press went down unread for every caller (the read at the press is new in this release: see
  Security). The pointer is now looked for in the element's document and
  in each document on the way up, where the frame must be what the pointer finds; when it is not, the click is one
  Playwright places, on what the viewport shows of the element. At most eight documents are asked, the target's
  own first: for a target eight or more frames down the ones above are not, which counts as a no, so Playwright
  places the click. An element in a frame is asked as well whether
  the browser has the pointer over it: in a frame that runs in a process of its own (another site's, or a
  sandboxed one) and has a border or padding, Playwright gives every element a box up and left of it by that
  much, the pointer was looked for by that box, and a press near the edge of a small element went down on what
  stands beside it. For an action that is read, whose placed click the controller presses itself, the point is
  taken on what the screen shows of the element (also through a frame that runs off the screen, or one CSS draws
  at another size), and the element and its frames are asked again where the press goes down: the element where
  its own document saw the pointer arrive, which the browser gives through every border, padding and turn of the
  frames around it (a frame of another process that is turned, bordered or padded is handled exactly while it
  stays so), and a frame inside another at a point carried by its boxes (there too at most eight documents are
  asked, and a target eight or more frames down counts as found, the frames above left to Playwright's hover).
  Where the element's box has moved or
  changed its size since the click was placed (a page that moves the frame once the pointer has arrived, or
  scales one that runs in the page's process), that point is no longer the pointer's, and the click ends as
  `target_moved` with nothing pressed; so does a scroll of the element's own document then, even where the element
  is still under the pointer. Not caught: a page whose own script, or a style in motion, turns or
  reshapes the frame as the pointer arrives and leaves the element's box as Playwright counts it, which in a
  frame of another process is as if the frame were not turned or scaled and had no border or padding (a half
  turn, a scale about the frame's top-left corner, its padding grown inside the same border box): the click then
  presses what the change put under the pointer. Three limits stay, with more of their kind that
  `docs/production-hardening.md` lists (a frame nested in a bordered or padded frame of another process among them,
  where a button half off the inner frame's edge is pressed by no way of clicking). Playwright does
  not look through a frame that CSS transforms, or that stands inside anything CSS transforms (a dialog centred
  with a transform is one), so its own click, which a click that is not read still is, presses what is at the
  point it picks and ends as done: what the page has put over such a frame, or has beside it where the element
  is larger than the frame shows or the frame is another site's and scaled. In a frame of another process that
  has a border or padding, an element less than twice as wide or as high as the two together is not pressed:
  the click ends when its time does, as Playwright's own does from a pixel smaller. Both are older than this
  release. And a point carried by boxes holds for a frame that is moved or scaled, and leaves out the border and
  padding of a frame of another process. Such a point is asked of a frame inside another, of the element in a
  document that runs no script (a frame sandboxed without `allow-scripts`), and of a frame inside the element (a
  video in a card) where the element's document saw no move: a read click that has to be placed there can end as
  `target_moved`, or when its time runs out, with nothing over its target, and a frame the page puts under the
  pointer once Playwright's hover has passed, within that much of a frame inside the element, can be pressed, as
  can what a document that runs no script shows under the pointer on hover (CSS can), short of that point. In a
  frame CSS turns such a click can end so as well. Before, that press went down unchecked at the middle of the box.
- **A selector click has one time limit for all its waits for its target.** The scroll into view, the read of the
  element's box,
  the checks, the question what the pointer finds and the click Playwright places each waited up to
  `ACTION_TIMEOUT_MS` of their own. A target that left the page once the checks had passed held its session for
  7 seconds under a limit of 3, and one that kept every step waiting could hold it for several limits. The
  waits now share the one limit, counted from where the click begins, as the steps of Playwright's own click
  share its timeout: the same target ends the click after 3.3 seconds. Older than this release. The limit is
  on the click's waits for its target. A page that stops answering holds a click still: the pointer's moves,
  and the questions asked of the target once it is found, wait for the page. A page busy for 6 seconds once the
  checks had passed held a click for 7 seconds under a limit of 3, and the click then ended as a timeout with
  nothing pressed; one busy for 7 seconds from the mouse going down held it for 8, and the click pressed. Where a read
  click was placed, the page is asked once more, within a second, whether the pointer finds the target: a page
  that did not answer was taken to say no, and with the click's time not spent the click ended as `target_moved`
  (409, "the pointer does not find the target") where a page busy one step earlier ended it as the timeout it is
  (`browser_action_failed`, 400). It now ends as that timeout too. Both are retryable.
- **A type by selector goes in on a page that has an element named `activeElement`.** The check that focus is in
  the field a selector names runs in the page's own world, and read `activeElement` as a property of the document,
  which an element of that name stands in for there (an `<img name="activeElement">`). The image was then the
  focused element whatever had focus, and a `type` by selector into a field beside it ended as `focus_lost`
  ("Keyboard focus would not stay in the target field, so nothing was typed"), since 1.9.0 (by its code; the
  probe ran on this release's). The focused element is now read through the prototypes' getters, a document's and
  a shadow root's, as the other DOM reads of that check are. A type by `element_id` went in before too: its check
  runs in a world where no element stands in for it.
- **A tab in a long typed text goes in as text, as it does in a short one.** Human-like typing inserts the rest of
  a text as plain text once its 20 seconds are used up, and pressed a tab in that rest as the Tab key, since 1.15.0
  (whose notes say so): focus moved to the next field, and what followed the tab was inserted there. The same text
  typed in time stays in its field with the tab a character of it, since Playwright's `keyboard.type` has no key
  for a tab and inserts it. A tab past the time is now inserted with the text around it; a newline or a carriage
  return there is still pressed as Enter.
- **A type by selector now checks, through its clear, that focus stays in its field.** A
  type clears its field first unless `clear_first` is false: it presses select-all, then Delete, then types. By
  `element_id` it has checked since 1.11.1 that focus is still in its element after each of the two keys; by
  selector it checked neither, since 0.1.0 (by its code; the probe ran on this release's). A page whose select-all
  handler moved focus to a second field had that field emptied by the Delete, and the text typed into it; so had
  one whose handler moved focus as the Delete went in. Both now end as `focus_lost` (retryable) with nothing
  typed, as by `element_id`, where the second field is in the same document: focus in a frame inside the named
  element still counts as focus in it by selector (not by `element_id`), so a field in that frame can still be
  emptied and typed into, and the type keeps no preview (its hold refuses a frame). The answer is "Keyboard focus
  would not stay in the target field after select-all (nothing was cleared), so nothing was typed", or "...
  through the clear, so nothing was typed", where the field the Delete's handler moved to has been emptied by that
  key (the limit `docs/llm-adapters.md` gives). The checks are asked of the element the selector named once the
  type had focused it, found once and then held for the text's preview too: a selector looked up again at each
  check names whatever the page has made it match by then. So a page that puts another node in the field's place
  as it is cleared is refused too, where the text went into whatever had focus before; a second type finds that
  node. A type by selector that clears its field is refused the same way where the element is not found again, or
  does not answer, within a second: before, the text was typed. With `clear_first` false nothing changes.
- **A call into a page's isolated world no longer fails with an `AttributeError` when another call drops the page's
  session under it.** A call that read the page's frame tree again (after a "No frame for given id found") kept the
  frame it read where another call on the same page had run out of time meanwhile and dropped the session: the world
  was left with a frame and no session, and the call failed with `'NoneType' object has no attribute 'send'`, no
  error code, where a read whose session went away is sent again on a new one. Older than this release. The read of
  a fast-profile click's target (STORE-42) runs beside the session's other calls, and failed so: the click went on
  as labelled, unclassified, and a "Delete account" button labelled `read` asked for no approval, where it reads as
  `destructive`. Such a call now fails as one whose session went away does, and that read, on its first try, is made
  again on a new session.
- **A navigation onto a bot challenge asks for one takeover.** A `navigate` probed its page for a challenge and asked
  for a takeover itself, and the pipeline then probed the page again, as after every action, asked for a second
  takeover and failed the action with `captcha_detected`: each record of the takeover (its `actions.jsonl` line, its
  `takeover_requested` audit event, its receipt) was written twice, and every navigation probed its page twice. A
  challenge that passed between the two probes (an interstitial that clears by itself) left a takeover asked for
  under a navigation reported done. Older than this release. The pipeline's probe and takeover are now the only ones,
  as for every other action, and the two WARNING lines that only `navigate`'s own probe wrote go with it:
  `bot challenge detected after navigation`, and the one for a takeover request that failed. The challenge is still
  in the action's `captcha_detected` error and in the takeover's records.
- **`resources/read` refuses a URI that is not a non-empty string.** A number, a list, an object or `null` raised an
  unhandled `AttributeError`, so the client got a `500`, and an empty or missing URI was answered as a resource not
  found. Each is now `-32602`, in the same words `resources/subscribe` uses. (MCP-09)
- **The MCP resource docs say which events notify which URI.** They said a subscriber is notified whenever a
  resource changes. `browser://sessions` is notified by every browser event, and a session's resources only by its
  observe, action, session and approval events, as listed in `examples/mcp-resources.md`: a console message or a
  network request the page makes by itself notifies nobody until one of those follows. `browser://audit/events` is
  never notified, and subscribing to it is now refused (see the upgrade note). (MCP-10)
- **`resources/read` no longer reports every failure as a missing resource.** `-32002` now means only that the URI
  names no resource or the session is not there (another operator's session reads exactly the same); anything else
  that goes wrong is `-32603`, with a fixed message that names the URI and never the exception's text, which can
  hold a page URL with a token in it. The controller logs each one at WARNING with the URI, quoted and cut at 200
  characters, and the exception's class, where it was a debug line. A resource whose content cannot be encoded as
  JSON (not a page's lone surrogate, which goes out as U+FFFD: see below) is `-32603` too. (MCP-35)
- **A lone surrogate from a page no longer fails a JSON response.** A page can hand one over (a JSON escape decodes to
  one), and UTF-8 cannot carry it, so a response holding one raised after its handler had run: `tools/call` and any
  REST route returning page text answered `500`, whatever the tool had done by then. What a route returns, the MCP
  responses and the REST error answers (a `404`, a `BrowserActionError`, an `HTTPException`'s detail, a `422` quoting
  what was sent) now carry U+FFFD in its place, as the controller's records already do: a strict JSON parser refuses a
  lone surrogate's own escape, and a page should not break a client's parser. The replay page,
  `GET /sessions/{id}/replay`, is HTML and not JSON, and still answers `500` for a page title holding one, as in
  1.17.0. A URI holding one answers `-32002`, not `500`. `GET /sessions/{id}/events` sent a page title holding one as
  that escape, and now sends U+FFFD too.
- **A REST answer holding a NaN or an infinity now carries `null` in its place.** Neither is JSON, and the answer
  raised after its handler had run: a route with no declared return type (`GET /sessions/{id}/network/requests` is
  one) and a `BrowserActionError` whose details held one answered `500`. A tool result already sent `null` for one,
  and a REST answer now goes through the same walk. So does an `HTTPException` whose detail holds one, which
  answered `500` in place of its own status. The writer of `GET /sessions/{id}/events` wrote the bare `NaN` or
  `Infinity`, which a strict parser (a browser's `JSON.parse`) refuses with the whole event, and writes `null` too:
  no event the controller sends today carries a number read from a page, so this one is a guard.
- **A NaN or an infinity in a request body is refused naming its field, but in a field that takes any JSON value (a
  task contract's `metadata`).** The controller's JSON reader takes the bare
  words `NaN`, `Infinity` and `-Infinity`, and a number too large for a float (`1e999`), as numbers. The `422` that
  refuses a body quotes each value it refused, and with such a number in one the answer itself failed: a `500`, for
  `{"limit": NaN}` sent to `POST /sessions/{id}/observe`, and as much for one in a field of another type, in an
  unknown field, or in a body that was no object. That `422` is now sent, with `null` where the number was. A
  coordinate or a scroll distance (`x`, `y`, `delta_x`, `delta_y`, and `browser.drag_drop`'s four) took one and
  handed it to the browser library, which refused it: the caller was told `browser_action_failed`, `retryable`
  (`browser_error` from `browser.drag_drop`). Those fields now refuse it before any action is tried: `422` over REST,
  and `Invalid arguments for <tool>: <field>: Input should be a finite number` from a tool. One in a field its
  action never read (`x` beside a selector, `delta_y` on a click), in a call or in a model's reply, did nothing
  before and the action ran: that is refused now too.
- **A stop with a client listening on an event stream now reaches the cleanup.** On SIGTERM uvicorn waits for the
  responses in flight before it runs the controller's shutdown, with no limit unless it is given one, and the image
  gave none. An open `GET /mcp` stream, or `GET /sessions/{id}/events`, never ends by itself, so the maintenance
  loop, the cron scheduler, the job queue and the sessions were never shut down: `docker compose stop` and `restart`
  waited out the 60-second grace and Docker killed the controller, with sessions, browser containers and tunnels
  left as they were. The image's command and the Glama entrypoint now pass `--timeout-graceful-shutdown 5` (in the
  Glama inspection image for parity only: a stop there signals the stdio bridge and never uvicorn, so the flag
  changes nothing in it). At the limit uvicorn cancels an open stream, and the controller finishes the stream's
  body and logs one INFO line for it, where uvicorn would log `Exception in ASGI application` with a traceback for
  each. A stream whose body had already ended is sent nothing more, and its line says so. One whose client had gone
  by then is no error either: the controller's own streams end by themselves when their client goes and leave no
  line, and uvicorn's `send` writes nothing to a connection that is lost and raises nothing, so a stream still open
  there is logged as ended. A client that is connected and no longer reads is sent the end of its body while its
  buffers have room; once they are full it is waited for up to one second more, its stream is left unfinished,
  and uvicorn asks the transport to close (and logs `ASGI callable returned without completing response.` at
  ERROR, with no traceback, where it writes that line). See the upgrade note.
- **A lone surrogate no longer costs a change its record.** The audit store raised on one in any string of an event,
  after the change the event records had been made, so the change went unrecorded. The audit store now writes U+FFFD
  in its place, in both backends, as the witness chain and `actions.jsonl` already did. The session store and the
  agent job store had the same fault and write U+FFFD too: a session whose page title held one could not have its
  record saved, at its close included, and an agent run that finished with one in its result was recorded `failed`
  with no result, though its steps had run. A tool write that was made and whose record still cannot be written (a
  full disk) is now logged at ERROR with the tool and the session, whatever error the store raised (a cancellation
  during that write is not logged so); the record of a write that failed, when it cannot be written either, is logged
  at WARNING with the tool and not the session. `browser.set_cookies` also refuses a cookie with a lone surrogate in
  any of its strings before anything reaches the browser, as `browser.set_local_storage` refuses one in its key or
  value: Chromium stored such a cookie with U+FFFD in the surrogate's place, and a good cookie sent in the same call
  with it. Two keys of one object that differ only in a lone surrogate take one name once it is replaced, and one of
  their values was dropped from the audit event, the witness receipt or the answer that held them. Both are now kept:
  the key whose name is taken gets ` (2)` appended (` (3)` and so on), and a key that needed no replacement keeps its
  name.
- **A harness run no longer fails on a lone surrogate.** `harness.start_convergence` takes two values its input does
  not type, the contract's `metadata` and `mock_final_observation`. A lone surrogate in a metadata value failed the
  call with the serializer's error and left the run's empty directory behind. One in the mock observation, or in an
  accessible name a live attempt observed (the accessibility outline decodes the escapes Chromium's snapshot writes),
  had the attempt recorded as failed, and a live attempt's trace then held nothing of what it had done. The same call
  under `workflow_profile=governed` answered `utf-8`, before any approval was asked. The harness now writes U+FFFD in
  the surrogate's place before it hashes or writes the contract and the trace, and the digest that binds a governed
  call to its approval takes a lone surrogate as it is, so the approval is asked and covers that call alone. One in
  a key is refused, whichever the profile: a key of either value was already (the input types it), and a key of a
  dict inside one now is too, with `contract.metadata must not hold a lone surrogate (half of a UTF-16 pair) in a
  key` (or `mock_final_observation must not hold ...`, naming the value that holds the key). The call with such a
  key ran under `fast`, and under `governed` was still answered `utf-8`. A reply of the Universal Verifier
  (`HARNESS_UV_COMMAND`) can hold one too, written as its JSON escape. In a value the result
  keeps as it came, the run's record could not be written: the call raised, and `run.json` read `running` until the
  next start. In the notes or a postcondition's name the verdict was dropped as an invalid reply, and in a key the
  run failed. The reply now gets U+FFFD in its place, keys included, so the verdict stands, and `run.json` is
  written as the other stores write a record.
- **`browser://<id>/dom` is capped, and says when it was cut.** The whole page was returned however long it was. A
  read now returns at most 1,000,000 characters, the most `max_chars` accepts, so a normal page is unaffected,
  and a longer page ends in an HTML comment, counted in that limit, that names the cap, the page's length and
  `browser.get_html`, which pages through the rest. A screenshot read stays a fresh, redacted, page-checked capture.
  (MCP-35)
- **An MCP session now has one live `GET /mcp` stream, and a stream ends with its session.** Every `GET` opened
  another stream and another subscription to every browser event for the same session, and `DELETE` or an eviction
  left them all running for a session that no longer existed. A new `GET` now ends the session's previous stream, and
  `DELETE` or an eviction past the session caps ends it, while it waits for an event at once rather than at its next
  15-second keepalive, and a stopped stream sends no further notification or keepalive. A stream looking up an event's
  owner ends when that
  returns; one blocked sending to a client that has stopped reading, which 1.17.0 could not stop either, ends when
  that send returns or the connection goes. Its event queue is released however the stream ends. Among the sessions a
  cap covers (one operator's, or the whole table), eviction now takes every session without a live stream before any
  session with one, least recently used first within each, so a client that only listens outlasts a flood of
  `initialize` requests and goes only when nothing but listeners remain under that cap; a client initializing into a
  table full of listeners keeps its new session, but only until the next `initialize` under that cap if it opens no
  stream of its own, as no stdio bridge does: that session is then the one without a stream, and goes first, however
  recently it was used (the bridge initializes again at its next call). An open stream still counts as use, as a
  request does, in the last-used time a restart goes by. (MCP-11)
- **`DELETE /mcp` checks `MCP-Protocol-Version`, as every other request after `initialize` does.** It ignored the
  header and deleted the session whatever the header said. A version other than the session's is now `400`, and
  the session stays: `-32602` for one the controller does not speak, `-32600` for one it does. A matching or
  absent header still deletes it, the session's own version whatever it is (`2025-03-26` for a session restored
  at it).
- **A screenshot that a tool result could not carry now says why.** `browser.screenshot` and observe's `fast` preset
  dropped the inline image without a word when the screenshot was too large, outside the artifact root, of an
  unsupported type or could not be read. The result now carries `image_omitted`, in its text and in
  `structuredContent` alike, with one of `too_large`, `outside_artifact_root`, `unsupported_type`, `unreadable` or
  `no_artifact_root`; a result that carries its image, or was never meant to, has no such key. (MCP-26)
- **`tools/list` now shows the governed approval arguments.** Every tool with a governed kind accepts
  `workflow_profile` and `approval_id`, but the advertised schema of all but two named neither, so a client could not
  find the approval retry flow from it (`browser.execute_action`'s and `browser.eval_js`'s named only `approval_id`,
  and `browser.eval_js` described the flow). Both are now optional properties on
  exactly those tools. `browser.queue_agent_run` and `browser.queue_agent_step` have no governed kind and act on
  `workflow_profile` all the same (`governed` overrides the request's own), and their schema, which allows no
  property it does not name, left it out: it now shows `workflow_profile`, described as what it does there, and no
  `approval_id`. (MCP-20)
- **A drag that fails on a hung page no longer leaves that page's world session cached.** Removing the drag's scroll
  watch had only its 2-second outer bound, so a hung setup was cancelled there and the world's CDP session stayed
  cached for the next call to hang on. The removal now has a setup budget below that bound: a hung setup ends there,
  its session dropped and detached as the read tools' bounds do, and the drag's own error is still what is
  reported. (N7)
- **`page_not_responding` names the whole setup budget.** A call whose setup messages share one budget named what
  was left of it, so a retry after the budget was spent read "did not answer within 0 ms". The message now names
  the budget, and `waited_ms`, beside `code` in the error, says what that message itself waited. The wait for a
  session that another call is opening had no bound at all; it now comes out of the same budget, and past it only
  the call that waited gives up, with a message of its own under the same code: another call was still opening the
  session, and this one sent the page nothing more. That one is retryable, where a page that did not answer is
  not. (N7)
- **`harness.check_drift` and `harness.check_all_drifts` no longer claim to be read-only.** They re-verify a staged
  candidate and write `drift.json`, and their annotations said `readOnlyHint: true`. Both now say false. (MCP-21)
- **`browser.get_local_storage` passes a key as an argument, not spliced into the script.** A key went into the
  script as a Python repr, which is not a JavaScript string: a non-printable character past the BMP (U+10FFFF, say)
  was written as `\U0010ffff`, which JavaScript reads as other text, so the read looked up another key. The key is
  now the evaluate's argument, as `browser.set_local_storage`'s always was. (MCP-34)
- **`browser.set_viewport` runs under the session lock and a bound, as a read does.** A viewport change could land
  under another call's coordinates, and a hung renderer could hold the call for good. The call now waits for the
  session as a read does and answers `The session is busy with another call. Try again.` after 10 seconds, a page on
  a host `ALLOWED_HOSTS` refuses is refused before the viewport changes, and a page that does not answer ends the
  call after 30 seconds. (MCP-23)
- **`/readyz` answers from a three-second cache, so a flood of it costs one browser check, not one a request.** The
  route needs no token and is exempt from the rate limit, and each hit asked the browser again, for up to five seconds
  in an outage. An answer now stands for three seconds from when its probe finished, a failing one as long as a
  passing one, and callers that miss together share one probe, which a caller that disconnects cannot cancel. A
  readiness change can show up to three seconds late. (AUTH-26)
- **The `Authorization` scheme is read as HTTP defines it, and a missing credential is told before a missing
  operator header.** `bearer <token>` was refused with `401` and only `Bearer <token>` passed; any case of the scheme
  now passes,
  while the token stays an exact comparison, and both spellings share one rate-limit bucket. With
  `REQUIRE_OPERATOR_ID` on and a token configured, a request with no valid credential and no operator header now
  answers the token's `401` instead of `400` naming the operator header. (AUTH-38)
- **A `?session_id=` on a route that needs no token no longer tells a caller which ids exist.** Under named
  `API_BEARER_TOKENS`, a route the token gate lets through (`/healthz`, `/readyz`, `/version`, `/dashboard`,
  `/mesh/receive`, `/share/...`) still ran the session ownership check on a `?session_id=` it does not read, so a
  caller without a token got a `404` for an unknown or another operator's id and the normal answer for an ownerless
  one. Those routes no longer look a session up, and the token gate and that check read the same list. (R5C-2)
- **A `limit` of zero or less returns nothing on the audit and witness lists.** `GET /audit/events` answered one event
  for it, and on the SQLite backend `GET /sessions/{id}/audit` with a negative `limit` returned every row, because
  SQLite reads a negative `LIMIT` as no limit. Those routes, `/sessions/{id}/witness`,
  `GET /sessions/{id}/network/requests` and `GET /sessions/{id}/network-log` (where a negative one kept all but the
  oldest entries) now answer an empty list for a limit at or below zero, and the SQLite store itself returns none
  for one. (AUTH-28)
- **A `RuntimeError` behind a `409 Conflict` from `POST /sessions` or a fork is logged.** The answer stays `409`
  `Conflict`; its cause, which nothing recorded, now goes in the log as a route's hidden cause: a WARNING with the
  error's class and text, its three frames nearest the raise and the errors it was raised from, and no Python
  traceback. (AUTH-21)
- **More routes that call the browser manager answer its errors as the others do.** `GET /sessions`, `GET` of a
  session, the screenshot routes, the tab routes but the list (`GET /sessions/{id}/tabs` already answered them as
  the rest do), the session auth-state route, `GET /auth-profiles/{name}` and
  `POST /sessions/{id}/auth-profiles` (the profile list, `GET /auth-profiles`, is not one of them), `/remote-access`,
  `/audit/events`, the approval reads, `/pii-scrubber` and the agent and job routes let a `PermissionError`, a
  `ValueError` or a `FileNotFoundError` reach the client as a bare `500`. They now answer as the rest do: a typed
  error keeps its status and `code`, a refusal is a generic `403`, a bad value `400`, a missing file `404`, and
  anything else a logged `500`. What a route answered on purpose (a tab another tab refused, a job's own `400`, a
  run's `503`) is unchanged. (AUTH-10)
- **A route's fixed `400`, `403` or `404` now leaves its cause in the log.** A route answers the manager's
  `ValueError`, `PermissionError` or `FileNotFoundError` with a fixed text and logged nothing, and a server-side
  fault raises the same errors: an audit file whose last line a kill cut short inside a character of more than one
  byte no longer decodes, which is a `ValueError`, so `GET /audit/events` (one of the routes the entry above adds to
  those) would have answered `Invalid request` with nothing in the log (a line cut anywhere else is skipped, with a
  WARNING of its own, and the other events are answered). Each is now logged at WARNING before it is answered: the
  route's message, the error's class and text, and the last three frames it was raised through, a line each (the file,
  the line and the function). So is a route's own fixed answer for one of the three: the `409` `Conflict` of an
  approval's approve, reject or execute and of `POST /proxy-personas`, the `403` of a page or a tab `ALLOWED_HOSTS`
  refuses (observe, screenshot, screenshot compare, the network log, tab activation), the `400` and `403` of the cron
  routes and of `POST /sessions/{id}/share`, and the `409` of a cron trigger whose run is refused. Not logged: a
  refusal a route answers in that refusal's own words (a tab another tab refused, a busy session), and a refused page
  at `GET /share/{token}/observe`, which the shared page asks for every five seconds. A caller's own mistake is logged
  the same way: an ordinary bad request, a refused navigation or a webhook trigger with a wrong key writes one WARNING
  of at most four lines, as often as the request rate limit lets it be sent, which is worth knowing before alerting on
  WARNING. The error's text and the route's arguments can be the caller's, so each is written escaped and cut at 200
  characters (the line says when the text was cut); a request model's refusal is written as its fields and the kind of
  each refusal, never the values (the trigger's body holds the webhook key); and the frames are part of the message,
  written by the controller and not as a Python prints a traceback, which is longer on a newer one. The `400` of a
  refused shadow browse (off by default, and refused before the route opens the session; under `API_BEARER_TOKENS` the
  app-wide session check answers `404` first for an id the caller may not use) had a line of its own that wrote the
  session id as the caller sent it, a line break included: it is written as the others are. One refusal's text held
  the caller's whole URL, with its userinfo and query: that of a navigation, a session or a fork whose URL has no host
  name. It now says `The https URL has no host name`, to a tool's caller too. And the refusal of a host that
  `ALLOWED_HOSTS` does not allow (`Host '...' is not allowlisted`) named the host whole, as long as the URL was: it
  names its first 200 characters now, to a tool's caller too, and so does the refusal of a scheme that is not http(s)
  (`URL scheme '...' is not allowed`), though a request refuses such a scheme before that check: only a cron job's
  stored `start_url` (a store edited by hand) hands it a long one today.
- **An unknown approval id no longer writes a traceback to the log, and no `404` repeats a long id whole.** A REST
  route that maps no answer of its own for a `KeyError` gets the app's `404` `Not found: <key>` and its
  `unmapped KeyError` warning, which is there to tell a bug from an unknown id. The five approval routes by id
  (`GET /approvals/{id}` and its `/arguments`, `POST` `/approve`, `/reject` and `/execute`) mapped none for an id no
  approval answers to, so a caller's typo wrote that warning with a traceback of some forty lines. They answer the
  same `404` now and write nothing. The warning carried the path whole and the error by its traceback, which quotes
  the key whole, and the `404` repeated the key: at 1.17.0 an id of 60,000 characters wrote a record of 123,242
  characters and came back in a body of 60,024. The warning now holds the method, the path, the error's class and text
  and the last three frames it was raised through, the caller's texts escaped and cut at 200 characters as in the
  entry above, and the `404` cuts the key at 200 characters, on the approval routes as well.
  `GET /auth-profiles/{name}`, `GET /crons/{id}` and `GET /sessions/{id}/auth-state` reached that handler the same way
  for an id they do not know, and `POST /sessions/{id}/actions/execute` and `/actions/upload` for an `approval_id` no
  record answers to (or another operator's): each answers the `404` it answered and writes nothing now.
  `GET /agent/jobs/{id}` still writes the warning for an id it does not know. Eight routes answer an id they do not
  know with a `404` in words of their own, and those words repeated it whole: `DELETE /proxy-personas/{name}`,
  `DELETE /crons/{id}`, the four `/sessions/{id}/network` routes and the two `/sessions/{id}/cdp` routes, for a
  session with no inspector or no CDP session. Each says what it said, with the id cut at 200 characters. So do the
  MCP transport's `404` `Unknown MCP session` (`-32001`), which repeated the `Mcp-Session-Id` header whole, and its
  `403` `Forbidden Origin header` (`-32000`), the `Origin` header, and its answers that repeated a caller's text
  whole: `Unknown MCP method` (`-32601`), the method; `Resource not found` (`-32002`) of a read or a subscribe, the
  URI, which the new `Could not read resource` (`-32603`) cuts too; and the `data.requested` of
  `Unsupported MCP protocol version` (`400`, `-32602`), the `MCP-Protocol-Version` header. So does the `Unknown tool:`
  error of a tool call (MCP `tools/call`, `POST /mcp/tools/call`), the tool's name. The message of a session id that
  names no live session, which is the `detail` of every route's `404` for it (`unknown_session`, `session_closed`,
  `session_interrupted`, `session_not_live`, the app-wide session check's included) and the text of an MCP tool's
  error, named the id whole: an id of 60,000 characters came back in a `detail` of 60,079. It names the id cut at 200
  characters, with the same `code`, `reason` and words.
- **A file the operating system refuses is no longer answered as a conflict or as a refused page.** The approve,
  reject and execute routes of an approval and `POST /proxy-personas` answered `409` `Conflict`, and observe,
  screenshot, screenshot compare and tab activation answered that the page or tab is on a host `ALLOWED_HOSTS` does
  not allow, for every `PermissionError`: one the operating system raised too (an approval or artifact directory the
  process may not write), with nothing logged. Such an error now answers the generic `403` `Not permitted` there,
  and is logged; at `GET /share/{token}/observe` it answers a logged `500`. The network log
  now answers it with that generic `403` too, where it was a bare `500` (its refused-page `403` is new in this
  release). The controller's own refusals are answered as before. `POST /approvals/{id}/approve` and
  `.../reject` and `POST /proxy-personas` now answer every other error as the rest of the routes do, where they
  let it reach the client as a bare `500`: a bad value `400`, a missing file `404`, anything else a logged `500`
  `Internal error`.
- **Repeated refused calls to `GET /sessions/{id}/takeover-link` no longer write an audit event each.** The first
  refusal from a source (the verified operator, else the client host) audits as before; later ones in the next 60
  seconds are only counted, until an event reports them. It is the source's first refusal after that, whose
  `details.count` says how many were held back; or, when no refusal has come, the event of the last of them, with
  the others as its `details.count`, written when the source next reads the link with the right token (before that
  read's own event), at the first maintenance sweep after the 60 seconds (`CLEANUP_INTERVAL_SECONDS`, an hour by
  default; with `0` no sweep runs) and at a clean shutdown. Either way each refusal is one event or one of an
  event's count, so the two add up to the refusals while the source is remembered. They can add up to more: a
  write that a shutdown cuts short, or that the audit store reports as failed, can have landed all the same, and
  what it reported (its own refusal and its whole count) is then written again by the next event, so a refusal
  can be reported twice. An event written late names the operator who was refused, and
  its time is when it was written. `details.counted_other_sessions` is `true` when some of the refusals an event
  counts named another session than the event does. An event that cannot be written opens no window: the next
  refusal, read, sweep or shutdown writes one, carrying what it lost, while its source is remembered. A refusal
  still answers `403` (`500`, as before, when its audit write fails, and so does a read whose source's held refusals
  cannot be written), `takeover_link_viewed` is written every time, and at most 1024 sources are remembered: the
  oldest is forgotten first, with its count, which no event then reports, and a failed write whose source has been
  forgotten by then is lost, the source's next refusal auditing as new. A controller that is killed loses what it had
  only counted. See the upgrade note. (R5C-6)
- **A start that races another for the mesh or Witness key no longer trips over the other's files.** The loser of
  the race raised `FileExistsError`, which failed that start; it now loads the key the other start made, retrying
  for up to 2 seconds while the file is still being written, and the public key and `node_meta.json` are published
  whole, so a reader never sees part of one. A key still unreadable when the wait ends is treated as before, and
  the error names the file and the wait (`node_private.pem could not be read after 2 s`), which the text of the
  library that parses the key does not. The
  publish of those two files has the same 2 seconds: on Windows a rename onto a file another start has open is
  refused, and with eight starts at once one of them failed there. A try that finds the file published by then
  leaves it. Each of the four steps of a start (the key's read, the two publishes, the read of `node_meta.json`)
  has those 2 seconds to itself, and they bound its retries, not one try. A directory that takes no new file is
  refused at once, before a publish is tried: on Windows under Python 3.11 or 3.12 a start with a file to publish
  there did not end, as Python tries 2,147,483,647 temp-file names in such a directory before it gives up.
  A loose key's mode is put right, or its warning written, once, however often its read is retried.
  The temp file a publish keeps beside a file until it is whole (`.node_public.pem.<random>.tmp`), another start's
  or one a killed start left, is one of the identity's own files: it no longer makes a group- or world-accessible
  identity directory read as holding other files, which left its mode as it was. Only a regular file is such a
  temp file: a directory or a link under that name is still another's entry. A start that is killed during a
  publish leaves its temp file there (`.node_public.pem.*.tmp` or `.node_meta.json.*.tmp`), and nothing removes
  or names it, as with the cron store's `.crons.json.*.tmp`; unlike that one it holds nothing secret (the public
  key, or the node id beside it) and can be deleted. (R5C-8)
- **The session replay page's URL line now shows, and links only an http(s) URL.** The page read a key a session
  summary and a stored record do not have (`url`, not `current_url`), so its URL line never rendered. It now shows
  the session's URL, as a link with no opener or referrer when it is http(s), and as plain text otherwise. (AUTH-37)
- **The auth profile list no longer fails for a stray directory in the profiles folder.** A directory there whose
  name is no profile name (a file manager's `.Trash-1000`, `lost+found`) made `GET /auth-profiles` answer `500`,
  and `browser.list_auth_profiles` an error, for every profile beside it. Such a directory is now skipped.
- **The REST cron routes answer an auth profile the caller cannot use, where they answered `500`.** `POST /crons`
  naming another operator's auth profile now answers `403` `Not permitted` and creates nothing. With the right key,
  `POST /crons/{id}/trigger` now answers `409` when the job's auth profile does not exist or has become another
  operator's since the job was made, in one fixed text for both that names no profile, path or owner; 1.17.0
  answered `403` for a profile that had become another operator's, and `500` for a missing one. A profile whose
  `profile.json` no longer parses answers that `409` too: it answered `403`, which the upgrade note reads as a
  refused key. A file the operating system will not let the controller read answered that `403` as well, and is now
  a `500`, the server's fault, as it is at `POST /crons`.
- **With its key proved, a cron trigger whose run cannot start no longer answers as a refused key.**
  `POST /crons/{id}/trigger` answered `403` `Not permitted`, which the upgrade note reads as a refused key, when the
  run's session was refused: for an auth state older than `AUTH_STATE_MAX_AGE_HOURS` (72 by default, so a job whose
  saved login was not saved again answered every webhook `403` from the fourth day), for one not encrypted under
  `REQUIRE_AUTH_STATE_ENCRYPTION`, and for a `start_url` whose host `ALLOWED_HOSTS` no longer lists or whose scheme
  is refused. A stored job with no `goal` answered `404` `Not found`, and one the run's request model refuses `400`
  `Invalid request`. Each now answers `409` in one fixed text that names nothing of the cause, since the caller
  holds a webhook key and not the operator's token: the cause is in the server log, one WARNING for each such
  trigger. Only an unknown job, a job with no key, a wrong key and a job whose stored key cannot be read (below)
  answer `403`, and only a request the route refuses `400`: its body, or a job id in the path that is blank or longer
  than 50 characters. A body nested past what the JSON reader goes down is refused so too, with its WARNING, where it
  was an unhandled `500`. A job whose stored key cannot be read (a lone surrogate in the key or its hash, a record
  that is no JSON object: a store edited by hand) proves no key, and answers that `403` to every key with a WARNING
  that names the class of what was raised and that the stored key cannot be read, and nothing of the key, where it
  answered `400` or `500`. Every other reader of such a job takes it as one with no key: `GET /crons` (for every job)
  and `GET /crons/{id}`, which answered `500` where the lone surrogate reached the answer (in the key's first 8
  characters, its `webhook_key_preview`, or in a field handed out whole), and this release's
  `DELETE /crons/{id}/webhook-key` (`revoked: false`) and rotate, which replaces it. A record that is no JSON object
  is answered as no job, and `GET /crons` leaves it out: `DELETE /crons/{id}` answers it `404`, as an unknown job,
  where it answered `500`, and `browser.delete_cron_job` `deleted: false`; a fire refused for its owner's credential
  (a refusal new in this release), and the record of that refusal, raise nothing on one edited meanwhile; and a
  scheduled fire of one edited since it was registered runs nothing and logs nothing, where it logged an ERROR at each
  fire. A start leaves such a job as it is, with one WARNING that names the job (1.17.0's start read no key, and
  stopped at a record that is no JSON object, whatever key it held); a readable key held so beside a hash that cannot
  be read is removed from the store, as the start removes every other such key, and the WARNING says so.
  `browser.trigger_cron_job`, which takes no key, is unchanged but for a record that is no JSON object, which it
  answers as an unknown job (`Cron job not found: <id>`) where it answered `Tool execution failed`.
- **With its key proved, a cron trigger no longer passes on what the run's session answers its own caller, nor
  answers `500` for a stored job a run cannot take.** `POST /crons/{id}/trigger` answered `403`
  `browser_action_blocked`, with the refused host in its text, for a `start_url` whose load the pre-request gate
  stopped (one that redirects to a host `ALLOWED_HOSTS` does not list); `400` `browser_action_failed` for one that
  did not load (a name that does not resolve, a timeout); and `503` in words that name `PRE_REQUEST_BLOCKING` or
  `ALLOWED_HOSTS` for a browser whose pre-request gate or window watcher was not attached. The first now answers
  the fixed `409` of a run the controller refuses. The others answer `503` in one fixed text of their own, which
  names no host and no setting and says that the key was accepted and to try again: a webhook's sender tries a
  `5xx` again and not a `4xx`, and the page may answer next time. A stored job that holds, where a run reads text
  or a number, a value that is neither (`max_steps` a string or a list, `start_url` or `auth_profile` a number or
  a list, `proxy_persona` a list: a store edited by hand), or whose `id` is a list or an object, was an unhandled
  `500` and now answers that `409` (a `max_steps` of `true` is no such value: it runs as 1, as it did). Each writes
  its WARNING with the cause. For such a job `browser.trigger_cron_job`
  now answers an error that names the field, where it answered `Tool execution failed`, and a scheduled fire logs
  the same. An empty value in one of the first four (`null`, `false`, `0`, `0.0`, `""`, an empty list or object) is
  no value, as it was, and the run's session is now created with none there: a `proxy_persona` of `false`, `0`,
  `0.0`, `[]` or `{}` reached the session's record, which refused it after the browser context had opened, and the
  run failed.
- **A cron trigger whose run is queued now answers `triggered: true` even when the store fails afterwards.** The job
  store could fail (an unreadable file, a full disk) just after the run was queued, and the trigger then answered an
  error for a run that had started. The failure is now logged and the run's metadata is left as it was. An audit
  write that fails when the run has already ended is logged too, and the answer stays `triggered: true`, where the
  agent job's record says the run is over; where that record cannot be read either (the agent job store failing
  with the audit), the trigger answers `500` for a run that ran, and a webhook's sender tries it again. A stored
  `run_count` that is `null`, a string, a list or an object (a store edited by hand) answered an unhandled `500`
  there with the run queued, so that a webhook's sender, which tries a `5xx` again, ran the job again: a try while
  the run still held the job's slot was answered `previous_run_active`, and each one after it ended queued another
  run. Such a count, and one that is `true`, `false` or a number written as a float (`2.5`, and `3.0` too), is now
  counted from 0 again, with a WARNING that names the job. A record that is no JSON object by then, and a store
  holding a value nested deeper than the JSON writer goes, are left as they are and logged, there and where the
  run's end is saved. (D7-6)
- **Every save of a cron store its JSON writer cannot write back now fails with an error its caller handles.** The
  JSON reader takes what the writer cannot write: a value nested deeper than the writer goes (the reader of Python
  3.12 and later goes deeper than the writer), or a `run_count` of 4,300 nines, which a run makes one digit longer
  than Python prints. The save raised `RecursionError` or `ValueError`: in 1.17.0 `POST /crons` and
  `DELETE /crons/{id}` answered an unhandled `500` for a value nested too deep, and a trigger whose run was queued
  answered `400` `Invalid request` for the long `run_count`, its run queued all the same; this release's key
  migration at the start, the key's rotate and revoke, and the refusal of a fire for its owner's credential met the
  same raise. Now the start goes on, and logs that the keys are still in plaintext; a route
  answers `503` with a fixed text, which says the store holds a value the controller cannot write back, and an MCP
  tool answers the same text; the refused fire is answered as refused; and the trigger answers `triggered: true`.
  Each such save writes one ERROR line that names the store's path and what the writer raised, and leaves the store
  as it was: a value nested too deep fails every save until it is fixed in the file, and a long `run_count` the save
  of each run that adds one to it.
- **A cron job's `last_status` now says how its last run ended.** It stayed `queued` after the run was over. The agent
  job's final status (`completed`, `failed`, `cancelled`, `interrupted` or `discarded`) now replaces it, or `unknown`
  when the job's record cannot say, also for a run that finishes while its trigger is still answering. `completed`
  is the job record's status, so it means the run ended without an error, not that it reached its goal: a run that
  stopped at its step limit, or to wait for an approval or a takeover, reads `completed` too, and the agent job's
  `result.status` says which. A run that is
  no longer the job's latest leaves the newer run's status alone, and a store that cannot be read or saved at that
  moment is logged and the session is still closed. A run the controller loses before it can report the end (a crash,
  or a run still waiting in the queue at a restart) keeps `queued`. (STORE-15)
- **Deleting or updating a cron job that is not on the scheduler no longer logs a warning.** A job with no schedule
  (a webhook-only job) or a disabled one was never registered, and each delete or update asked the scheduler to
  remove it and logged `failed to remove cron job ...: 'No job by the id of ... was found'`. Only a registered job
  is removed now, and a removal that fails is still logged.
- **A resumed agent run gets the step budget of the run it resumes, and not its approval.** A resume with no
  `max_steps` queued a run of the steps the first had left, which could be one, too few to finish anything, and the
  new run kept the `approval_id` the first was queued with, so each of its steps presented an approval given for
  another run. The resumed run now gets the `max_steps` of the run it resumes unless the caller gives one, and no
  `approval_id`.
  See the upgrade note. (STORE-23)
- **Cancelling an agent job whose run is already over no longer cuts short the close of its session.** A run whose
  end could not be written (a full disk) still read `running` while its worker ran the finish callback that closes
  the session a cron fire opened for it. `POST /agent/jobs/{id}/cancel` or `browser.cancel_agent_job` then cancelled
  the worker inside that callback, and a close cut short there left the session open with nothing else to close it.
  The cancel now leaves the callback to finish and settles the record as `interrupted`, as it does for a running
  record no worker holds. (NODE-cancel-job-finish-callback)
- **A cron run cancelled or discarded while it waits in the queue gives back its session and its slot at once.**
  The record ended at the call, but the session the fire opened was closed and the cron job's slot freed only when
  a worker took the run off the queue: behind a long run, with one worker (`AGENT_JOB_WORKER_COUNT`), the session
  stayed open and counted toward `MAX_SESSIONS`, and the job's next fires answered `previous_run_active`, for as
  long as the run ahead took. The cancel or the discard now does that itself, once, when no worker holds the run; it
  waits up to 5 seconds for the close, which goes on if the caller gives up, and `last_status` then reads
  `cancelled` or `discarded` (1.17.0 left it `queued` for good: the final status is new, see the entry above).
- **Queuing an agent job at a full queue answers `503`, where it answered `500`.** With 100 jobs already waiting,
  `POST /sessions/{id}/agent/jobs/run` and `POST /sessions/{id}/agent/jobs/step` refused the new job and the request
  answered `500`. Both now answer `503` `Service unavailable`, as
  `POST /agent/jobs/{id}/resume` does at a full queue: try again later. The refused job is recorded `failed`, as
  before, and `browser.queue_agent_run` and `browser.queue_agent_step` already answered with the queue's own message.
  Only the full queue is answered so. The resume route answered every `RuntimeError` as `503` with nothing logged, so
  a fault after the job was queued read as "try again later" with the job left queued: on all three routes an OS
  `PermissionError` now answers `403` `Not permitted`, a `FileNotFoundError` `404` `Not found` and, on the two
  queuing routes, a `ValueError` `400`, where 1.17.0 answered each `500`, and any other fault `500` `Internal error`,
  logged at ERROR (the resume route still answers `404` for a job that is not there and `400` for one that cannot be
  resumed). A full queue's `503` is logged as well, on all three: one
  warning that names the session, or the job for a resume, with no traceback. `POST /crons/{id}/trigger` answered
  `500` when the queue refused its run, and now answers the same `503` with the same warning, naming the cron job;
  the session the run was given is closed, as it was.
- **One approval record with a time that cannot be read no longer stops the others.** A rejected tool call keeps its
  arguments until the rejection is older than the approval TTL, and the pass that removes them runs at every start
  and inside every request for an approval. It read the record's `decided_at` with nothing caught, so one record whose
  `decided_at` is not a time (or has no offset and lies before 1970, on Windows) failed the start of the approval
  store, and every request for an approval, for as long as the record existed. Such a record now keeps its arguments
  and is named once in the log, and the pass goes on. A start also compares SQLite's record of a rejection with the
  file store's by their `updated_at`: one that cannot be read ended the comparison for every record, the controller
  ran on the file records alone (logged as a fallback), and that approval read as its file record had it, approved
  where SQLite held the rejection. The rejection now stands, the log names the record, and SQLite stays in use.
  An approve, a reject, the give-back of a claim, and a type asked for again whose field read changed, each on a
  record whose `updated_at` cannot be read, now stamp it with their own time. The first three failed on that one
  record, so a pending approval of the kind could be decided by no one while the retention kept it. An
  `approved_expires_at` that cannot be read still fails a call that presents it.
- **A tool call that names an approval id the controller does not know is told so.** A governed tool call with an
  `approval_id` no record answers to, and `browser.execute_approval`, `browser.approve_approval` (with
  `AUTONOMOUS_APPROVALS` on) and `browser.reject_approval` for such an id, answered an error whose whole text was
  the id. The retention now deletes decided approvals (`APPROVAL_RETENTION_DAYS`), so an agent that kept an old id
  meets this with no mistake of its own. The error now says that the controller holds no approval of that id the
  call can use, which argument held the id (`approval_id` or `governed_approval_id`), that the retention may have
  deleted it (where the retention is on), and to repeat the call that needed the approval without that id to ask
  for a new one. It does not say the approval never existed, which the controller cannot know. An id sent to one
  of the three approval tools with white space round it (a pasted id with a line break after it) is told the same.
  It is an error as before (`isError`), the call does not run and nothing of it is recorded (a call that names no
  session, with none live, can have opened one by then), an approval the caller may not use
  and a record that no longer validates read the same as one that does not exist, and the REST routes answer `404`
  as they did. Another operator's approval reads so where a call presents its id in a session of the caller's own
  as well: that call was told `approval <id> does not belong to session <session>` (a REST action `403`), which
  said that the id is an approval's, as the listing and the three approval tools do not. It is told what an unknown
  id is told (a REST action `404`). A caller who may use the approval is still told that it is another session's.
- **A network hook whose `url_pattern` is not a string is refused.** `POST /sessions/{id}/network/hooks` stored a
  number or a boolean as the pattern. Matching then raised for every request of the session that finished or
  failed (one DEBUG line each), so no hook registered after it was called again, and
  `DELETE /sessions/{id}/network/hooks/{pattern}`, whose pattern is text, could not remove it. A list or an object
  that is not empty answered `500`. Each now answers `422` and nothing is stored, and is refused before the session
  is looked for: with a session the controller does not know it answers `422` where it answered `404` (with no
  token or the shared one; under `API_BEARER_TOKENS` the app-wide session check comes first, and it answers `404`,
  as it did). A missing, an empty or a `null` pattern answers `422` `url_pattern required` as before. A `false`, a
  `0`, an empty list or an empty object was answered so too, and stored nothing: it is now refused as a `true` or a
  `5` is, so the `detail` of its `422` is a list that names `body.url_pattern` where it was that text.
- **One MCP `initialize` can no longer stop every later one.** The transport keeps the `clientInfo` and the
  `capabilities` of each MCP session, and writes all its sessions to one file at every `initialize`. A lone
  surrogate in either (JSON's `"\ud800"` reads as one) could not be written as UTF-8: the caller was answered
  `500`, the session stayed in memory, and every later write of the file failed the same way. Each `initialize` by
  any client then answered `500`, as did `notifications/initialized` and `DELETE /mcp` for a session made before,
  until a restart, or until the table's cap (500 sessions, or 100 of one token-verified operator's own) pushed
  that session out as the least recently used, some 500 failed writes later at most. Any client that may call
  `POST /mcp` could send one, and a client that decodes its own name with `surrogateescape` sends one by accident.
  Capabilities nested some hundreds of objects deep did the same. Nothing bounded the
  size of either, and the file is written whole at every write of it by anybody. A lone surrogate is now stored as
  U+FFFD, and that `initialize` is answered as any other. An `initialize` whose `clientInfo` or `capabilities`
  object is nested deeper than 32 levels (the object itself is the first, and a list is a level as an object is) or
  takes more than 64 KiB written compactly as JSON in UTF-8, as it is kept, is refused with JSON-RPC error `-32602`,
  whose message names the field and the bound and nothing of the value: no session is made and nothing is
  written. What is kept can be longer than what was sent, and it is what the next start measures: keys that differ
  only in a lone surrogate meet once it is replaced, and all but one of them are numbered (`" (2)"`, `" (3)"`, ...).
  The file is now written compactly, as the bound measures each field: written indented, a session at the bounds
  took some 35 times what is bounded with fields of numbers in lists 32 levels deep (4.44 MiB a session, 2.17 GiB
  at the cap), and 52 times with lists of one element down to the 32nd level (6.47 MiB, 3.16 GiB). It is still written
  whole at every write of it, on the event loop: at the table's cap of 500 sessions,
  with both fields of each at 64 KiB, it is 62.6 MiB whatever the fields hold. Each session's two fields are now
  written out once, when the session is made or read back at a start, and a write joins that text with the
  session's other fields, written out at the write, where each write copied every session and wrote it out whole.
  On the host it was measured on (Windows, Python 3.12, a host other work shared), with fields of small numbers in
  a list, the worst shape measured, one write of the table at the cap now holds the event loop for about 0.3 s,
  where 1.17.0's, written indented, held it for 40 to 47 s and wrote 375 MiB; a small `initialize` and
  a `DELETE /mcp` at the cap take as long, as each writes the table. A `notifications/initialized` for a session
  already initialized no longer writes it, where each one did: the last use it marks, which eviction goes by, is
  saved with the next write of the table, as any other request's is, so a restart before that write reads back the
  last use saved before it. One whose write fails (a full disk) is answered `500` and leaves the session not
  initialized, so that a retry writes it. A start reads such a table back before the controller answers anything, with
  Python's cyclic garbage collector off, measures each field by the text it writes out of it once, and keeps that
  text alone, so that all the read made is freed as the read ends. On that host, at the cap, for fields of small
  numbers and of lists nested 30 deep side by side, the start takes 8.8 to 18.6 s with Python 3.12 and 8.1 to 17.7 s
  with 3.11, the image's (1.8 to 3.5 s and 1.5 to 3.5 s with 100 sessions, the most one token-verified operator
  keeps), and the collections that follow it, up to the first full one, under 0.1 s more: that is the time the table
  adds before the controller answers. With the collector on, 3.11 collected again and again during the read of the
  second shape, each time through the tens of millions of lists the read had made, none of which it could free: the
  one start measured so took 59 s, 44 s of it in collections, beside 49 s for its read alone in that run; in eleven
  runs that read alone took 48 to 68 s, and 3.4 to 3.5 s with the collector off. Each session kept its fields as
  they were read, some 30 million lists for that shape at the cap, and the collections that followed the read went
  through them all: 23 to 26 s more on 3.11 and 3.12 alike, up to the first full collection (4.7 to 5.2 s with 100
  sessions). A float is now counted at the length it is written
  at, so a value of floats that this count puts past the bound is refused without being written out to be measured.
  A session an older version stored past either bound is dropped when the file is read, with one WARNING that counts
  them and quotes none, and the file is then written once without them, so that the next start does not read and
  measure them again; a write that fails is a WARNING of its own, and the start goes on with the file as it was.
  That write leaves out the records the start passed over as malformed too, as every write of the table does: a
  start that drops no session past a bound writes nothing, and leaves them in the file until the table is next
  written (by an `initialize`, for one). A
  field that holds a lone surrogate, which only a file edited by hand can, is kept as an `initialize` keeps it, with
  U+FFFD, and measured as it is kept: kept as it was read, it failed every later write of the file. A record whose
  other text holds one is passed over, as a malformed record is. See the upgrade note. A `POST /mcp` body nested past
  what the JSON reader goes down answers `400` `-32700`, as a body that is no JSON does, where it was an unhandled
  `500`. A session whose first write fails (a full disk) is dropped before the error is answered: `500`, for that
  request alone. With the table at its cap, the session it would have put out stays, and its event stream with it:
  sessions past a cap now go once the table is written without them, where they went before the write.
- **A refused value nested more than 100 levels deep is answered without it, where some hundreds of levels answered
  `500`.** A REST route whose body is read into a request model (`POST /sessions`, `POST /crons` and the others)
  answers a field it refuses with `422` and each error's `input`, the value as it was sent, and MCP `tools/call`
  answers params it refuses with `-32602` `Invalid tools/call params` and the same errors in its `data`. Each walk
  of such an answer goes down the value by recursion: the encoder a call a level, and the walks that write a lone
  surrogate as U+FFFD and a `NaN`, an infinity or `1e999` as `null` two frames a level on Python 3.11. The last two
  are this release's (1.17.0 had neither: a refused value that held a lone surrogate, `NaN` or `1e999` was an
  unhandled `500` at any depth, see the entries above), and a value nested deep enough would make them give up, from
  about 490 levels on 3.11, the image's Python. In 1.17.0 a plain value was a `500` too from about 990 levels for
  `POST /sessions` on 3.12, while `tools/call` repeated one of 1,500. An error whose `input` is nested more than 100
  levels deep (the value itself the first) now leaves its `input` out and keeps its `type`, `loc`, `msg` and the
  rest; a shallower `input` is repeated as it was. A body nested past what the JSON reader goes down is still the
  reader's `400`.
- **An MCP request whose JSON-RPC `id` is no string, finite number or `null` is refused, where one that held `NaN` or
  a lone surrogate answered `500`.** An answer of `POST /mcp` repeats the request's `id` whole (all but the refusals
  of an `Origin`, of a body that is no JSON, of a batch, of a body that is no object and of an `id` refused below,
  which answer `"id": null`).
  In 1.17.0 an `id` that held `NaN`, an infinity, `1e999` or a lone surrogate, bare or nested in lists, was an
  unhandled `500` whatever the request was (a `tools/call`, a `ping`, and the refusals of a body that is not JSON-RPC
  2.0 or names no method), and the walks this release adds to an answer go down an `id` by recursion. JSON-RPC 2.0
  allows a string, a number or `null` (MCP a string or an integer); any other `id` (a list, an object, `true` or
  `false`) is now answered `400` with `-32600` and `"id": null`, before its `jsonrpc`, its method or its session is
  looked at, with the message `JSON-RPC id must be a string (with no lone surrogate), a finite number or null`. So is
  an `id` an answer could not repeat as it was sent, which ran its request and was then answered an unhandled `500` in
  1.17.0: `NaN`, `Infinity`, `-Infinity` and a number too large for a float such as `1e999`, which the JSON reader
  takes and which are no JSON numbers, and a string that holds a lone surrogate (`"\ud800"`). An `initialize` with one
  made a session, and its `500` carried no session header. Any other string, number or `null` is answered as before.
- **A tool call whose two profile arguments disagree is governed.** `policy_profile` is a second name for
  `workflow_profile`, and it was read first: `{"workflow_profile": "governed", "policy_profile": "fast"}` ran as
  `fast`. A governed tool then ran without the approval one of the two arguments asked for,
  `browser.create_cron_job` created its job at once and stored it `fast`, and a run queued by
  `browser.queue_agent_run` kept the profile its request named (with `FORCE_GOVERNED_APPROVALS` off, the default;
  with it on, a governed tool's call waited for an approval all the same, and the cron job was still stored `fast`). A
  call is now `governed` when either argument says `governed`; a value that is neither `fast` nor `governed` is
  refused in either, by a governed tool and by the two queue tools (a refusal new in this release, above; any other
  tool reads neither), and a `null` is none: it reads as an argument left out.
- **A window-birth watcher that is lost is attached again when its first re-attach fails.** When the watcher's
  browser session dies while the browser lives and has a watched session, a replacement's attach is started at once
  (behind another browser's attach in progress), and until it is up every popup of that browser's sessions is refused
  as unjudged. That attach was tried once. If it
  failed, the watcher stayed lost: `/readiness` went on reporting `lost`, and the popups stayed refused, until a
  new session was created on the browser, even where the browser could be attached to again a moment later. The
  attach is now tried three more times, each about 2 seconds after the one before (a little longer than the attach
  backoff, so that it reaches the browser), while the browser still has that lost watcher and a watched session.
  Releasing the browser starts no more of them, as the controller's shutdown does (an attach already in flight can
  finish, and the release removes what it attached), and they stop where a new
  session's own attach has replaced the watcher or the browser's last watched session is gone. After the last of
  them the watcher stays lost until the next session is created there, as before. The first attach is now made on
  the same terms. A watcher lost on a browser with no watched session is not replaced until a session is created
  there, and `/readiness` reports `lost` meanwhile: before, a watcher that watched nothing was attached. And the
  loss of a watcher its browser's release is removing starts no attach (a re-attach already in flight may finish,
  and the release removes what it attached, unless the release is itself cancelled first): before, that attach
  could be made once the release had ended, and `/readiness` then reported a watcher, or a failed attach, on a browser
  the controller no longer used.
- **An MCP call that names an agent job or an auth profile the controller does not hold is told what is missing.**
  `browser.get_agent_job`, `browser.resume_agent_job`, `browser.discard_agent_job`, `browser.cancel_agent_job` and
  `browser.get_auth_profile` answered an id no record answers to with the id alone (`nope123`), the text of the
  lookup's `KeyError`. They now answer in the wording of an unknown session id:
  `No agent job with id nope123. List agent jobs to find one.` and
  `No auth profile named nope123. List auth profiles to find one.` A job in a session the caller may not use reads as
  one that never was, as before, and so now does another operator's auth profile (see Security; 1.17.0 answered it
  `not_permitted`, naming its owner). The REST routes' `404`s are unchanged.
- **A provider CLI is stopped whole, and its output is read with a cap.** `claude`, `codex` and `gemini` were started
  in the controller's own process group, and a timeout or a cancelled job killed only that process, then waited for
  its pipes with no limit (a cancel did so on Python 3.11, the image's; on 3.14 it returned at once and left the
  helper running): a helper it had started that kept them open held the call, the worker and the job for as
  long as it lived, and whatever the CLI printed was buffered whole. The CLI now leads a process group of its own
  (where there are none, as on Windows, only the CLI itself is killed), and a timeout, a cancel or too much output
  kills the group. The call then waits for the pipes at most 5 seconds before it gives up on them, with a warning.
  Stdout past 1 MiB fails the step as a provider's failure a retry will not mend (`502`, `Provider request failed`;
  the step's line in the log says `CLI output exceeded 1048576 bytes`). Of stderr only the first 16 KiB is kept: a
  CLI that exits with an error fails the step the same way, and its line in the log carries the start of
  that stderr (the error's text is cut at 200 characters there). A prompt that cannot be encoded (a
  page's lone surrogate) now fails before the CLI is started: it was started first, and then given up on without
  being stopped or reaped. One cancel is still the old one: a cancel that lands in the few milliseconds while the
  CLI is being started is handled by asyncio, which kills the CLI alone, so a helper it had already started goes
  on, and on Python 3.11 that cancel returns only when the helper closes the CLI's stderr. (STORE-34)
- **Under `OPENAI_AUTH_MODE=cli`, a working directory that cannot be made raises one error with no path.** Each Codex
  call works in a directory made under the CLI home. When that failed (a full disk, a home the controller may not
  write) the OS error, with the path in its text, was what the call raised. It now raises the error the CLI home's own
  failures raise, and the path and the cause are in the log, on a line of their own. The step says `Agent step failed`
  either way (STORE-27), and the step's line in the log now says to set `CLI_HOME` to a writable directory. (D1-7)
- **A private CLI home that cannot be used is logged once per process, not on every provider call.** With
  `CLI_HOME` unset, or a `CLI_HOME` that cannot be made, a CLI provider checks its private home on each call, and a
  home that stayed unusable wrote its warning and its error each time. Each warning and the final error are now
  written once, and the check goes on without a word, so the call still fails with the same error each time. A private
  home that fails for another reason is logged when it does; a configured `CLI_HOME` that cannot be made is warned
  about once per path, whatever the reason, as before. (D1-8)
- **`POST /sessions/{id}/agent/step` and `/agent/run` log the error behind a `503`.** Both answered every
  `RuntimeError` that left the orchestrator as `503 Service unavailable` and wrote nothing, so a fault read as "try
  again later" with no trace of what it was. The answer is the same fixed text. The route now also logs one warning
  that names the session and the error's class and text, quoted and cut, as the other routes log a cause they hide.
  A step that failed inside (the provider's failure, or any other) is not among these: it ends as an error result,
  which `/agent/step` answers with its `error_code` (`502` where it has none) and `/agent/run` with `200` and the
  run.
- **`POST /sessions/{id}/agent/step` and `/agent/run` refuse an `approval_id` that no record holds with `404`,
  before the first step, and write nothing.** An id the approval store did not hold (a typo, one the retention has
  removed, or another operator's, which the store answers the same way) was refused only by a step whose action
  needed an approval. There, `/agent/step` answered `502` (`Agent step failed: KeyError: '<id>'`) and `/agent/run`
  answered `200` with a run that ended in that step, each with an ERROR and its traceback in the log. A step whose
  action needed none ran: a `fast` click, type or navigation whose label and target ask for none, any read, or
  `done`. The route now looks the id up before any step and answers `404` `Not found: <id>`, the answer
  `POST /sessions/{id}/actions/execute` and `/actions/upload` give such an id, so another operator's id and an
  unknown one read alike. Those two routes refuse it only for an action that needs an approval; these refuse it
  whatever their steps would do. A session the controller does not know is still `404` `Unknown session`, with an
  id the store holds or with none: with an unknown id too, the id's `404` comes first, but under `API_BEARER_TOKENS`,
  where the app-wide session check answers first. A job queued with such an id
  is not looked up: a step of it that needs the approval fails when it runs, as before, and one that needs none
  runs. See the upgrade note.
- **A resume whose own audit event cannot be written answers `queued`, where it failed while its job ran.**
  `POST /agent/jobs/{id}/resume` and `browser.resume_agent_job` queue the resumed job and then write
  `agent_job_resumed`. When that write failed (a full disk) the call failed, `500` over REST, with the job queued and
  running, and a caller who tried the resume again ran the run twice. The failure is now logged and the resume
  answers as it does when the write succeeds.
- **A job whose queuing cannot be audited is taken back for every caller, and no longer runs while its caller is
  told it failed.** `agent_job_enqueued` is the write that admits a job. When it failed, or the caller was cancelled
  while it was written, only a cron run's job was withdrawn. The REST routes that queue a step or a run, the two MCP
  queue tools and a resume (`POST /agent/jobs/{id}/resume`, `browser.resume_agent_job`) raised, `500` over REST, and
  left the job queued, and it ran, so a caller who tried again ran it twice. The job is now recorded `interrupted`,
  as a shutdown records one, and stopped if a worker had begun it, and the caller is told as before. A job a worker
  had already run to its end (`completed` or `failed`) is answered as queued, with a line in the log, since only the
  audit failed. One an operator cancelled or discarded meanwhile stays so for every caller: a REST, MCP or resume
  caller is told of the failed audit, and a cron run is answered as queued once a worker has taken the job off the
  queue or stopped it, its job's record saying what became of it. Two limits stay. Where the withdrawal itself cannot
  be written (the job store failing with the audit), the job
  is logged by id as not withdrawn and can still run. And where a job ran while its admission audit was pending and
  the write of its own end failed too (the same full disk), its record stays `running`, and a caller with no finish
  callback (all but a cron run) is told of the failure although the job ran.
- **`GET /healthz/deep` no longer warns of a missing fixture at every probe.** The probe read its page from
  `evals/fixtures/deep_health.html`, which the controller image does not hold, so every probe there logged a warning
  that named the path and then rendered the page the controller carries. It now always renders that page: no file is
  read, no warning is written, and `checks[0].details.source` in the answer is always `embedded`, where a controller
  run from a checkout answered `fixture`. The file is removed from `evals/fixtures/`. (AUTH-12)
- **A browser context that `GET /healthz/deep` created just as its probe was cancelled is closed.** The probe closes
  a context that Chromium creates after the probe's total has run out, but it arranged that only while the creation
  was unfinished. A cancel that landed in the turn of the event loop in which Chromium answered found the creation
  done, so nothing closed the context and it stayed open in the browser. It is closed in that case too. (D6-2)
- **`GET /healthz/deep` logs a cancelled close of its context as cut short, not as one that took too long.** When the
  probe was cancelled while it closed its browser context (its total ran out, or its request ended), the warning
  said the close `took over 2.0s`, the line of a close that outlasts its two seconds. It now says the close was cut
  short when the probe was cancelled and is left to finish. A close that had ended in the same turn of the event
  loop as the cancel is not logged, where it too was reported as left to finish. (D6-3)
- **The dashboard opens a session's replay page.** `GET /sessions/{id}/replay` and the `/artifacts` screenshots it
  shows need the API token, which a browser sends neither for a page it navigates to nor for an `<img>`: the page
  could not be opened in a browser, its screenshots were 401s, and nothing in the dashboard led to it. Each row of
  the Sessions table now has an "Open replay" button. The dashboard reads the page and each screenshot with the
  token and opens a copy that holds them, in a window that has no copy of the dashboard's tokens, under a policy
  that lets the copy run no script, load nothing, submit no form and take no `<base>`; the page's `http-equiv`
  tags, a refresh among them, are left out of it, and so are its `<noscript>`, `<template>` and `<math>` elements,
  whose content the window can read as tags where the copy read text, and its `<svg>`. The copy's markup is read
  again before it is opened, and one that then holds any of these, its own policy aside, is not: markup no parser
  writes can read otherwise the second time. A screenshot that cannot be read says so in its place, and a page that
  cannot be read, or whose copy, read again, holds one of these besides its own policy, closes the window and says
  why on the dashboard. The dashboard keeps the last copy it opened: an earlier one's window keeps what it shows and
  cannot be reloaded. The route and its page are as they were. (AUTH-27)
- **The network inspector gives up on a response body that does not end.** Playwright's `response.body()` waits
  for the end of a response, and the inspector left out only `text/event-stream` and `multipart/x-mixed-replace`,
  so any other response a page kept open, a chunked `application/x-ndjson` or a long poll, held the read and its
  task for as long as the page did. A read is now given 10 seconds, and then cancelled, which Playwright's driver
  answers at once. Such an entry keeps no body and says why in a new field, `response_body_not_captured`, as
  `"timed_out"`; a text body over `NETWORK_INSPECTOR_BODY_MAX_BYTES`, whether its length was declared or read, now
  says `"too_large"` there. Every other entry has no such field, and the two streaming types are still never read.
  (N9)
- **The release audit runs the client's and the LangChain integration's tests as CI does.** `scripts/release_audit.py`
  ran only the controller's suite, so a release could pass it with either package's tests failing or under their
  coverage gate. Each suite now runs from its package's directory with CI's gate (85% for the client, 90% for the
  integration), in a fresh environment the audit makes for it, where `uv` installs the package editable with CI's
  extras, taking no release from the last 72 hours; so the audit now needs `uv`. Like CI's jobs, a suite is given no
  `PYTHONPATH` of the host's (the client's is `.`, as there) and no `AUTO_BROWSER_*` setting, which the client reads
  as its defaults. A step that fails now ends the audit with its command, its directory and its exit status, where it
  ended in a traceback. (HARN-31)
- **The release audit's secret scan knows more token shapes.** It found OpenAI and Google API keys, GitHub personal
  access tokens and Slack tokens only; it now also finds Anthropic keys (`sk-ant-`), OpenAI project keys
  (`sk-proj-`), AWS access key IDs (`AKIA`, `ASIA`), GitLab tokens (`glpat-`) and GitHub's other tokens (`gho_`,
  `ghs_`, `ghu_`, `ghr_`). One value is let through, and only as itself: AWS's documented example key ID, which the
  PII scrubber's tests use; a match in a binary file fails the audit whatever the file's name holds. A match is named
  by its file and line alone, a file whose name holds a token without that name, a match in a binary file by neither,
  and a scan git cannot run by its exit status, where the scan printed the whole line, token and all. A scan in
  which git writes to its error stream, as it does for a file it cannot read, fails the audit without git's words,
  where such a file read as one with no match. The scan now runs before the advisory check and the steps after it,
  where it ran last, so that a token is found before ruff's diagnostics, pytest's tracebacks or compileall's syntax
  errors can print its line; and it reads untracked files too, except those git ignores and those inside another
  repository in the tree (a submodule or a clone), where it read tracked files only. The scan, and the advisory
  check's reading of the origin remote, run git without the shell's `GIT_*` settings, which could point it at another
  repository or add exclude rules, so that a token passed the scan or another repository's advisories were checked.
  (HARN-32)
- **The release audit's advisory check reads the advisory list in one shape, whatever the gh version.**
  `scripts/check_open_advisories.py` read the output of `gh api --paginate` as one JSON document, which it is not
  from a gh that prints each page as an array of its own, once the list runs past one page. It now passes `--slurp`
  and reads every advisory on every page; a reply that is not a list of pages fails the check, as does a gh that
  does not know `--slurp`, with gh's error. (HARN-33)
- **The release audit's advisory check reads gh's output as UTF-8 on Windows.** It decoded it in the ANSI code page
  (cp1252), so an advisory of any state whose text held a `”`, an `Á` or a Cyrillic letter ended the check with a
  `TypeError`, and other text read garbled. A triage advisory's summary that the output's encoding cannot hold (that
  code page, on a pipe) is now printed with those characters escaped, where it ended the check with a
  `UnicodeEncodeError` before its verdict.
- **A release tag without its CHANGELOG section stops before anything is published to PyPI.** The release workflow
  read the section as the GitHub release's notes only after the three packages were on PyPI, so a tag with no section
  of its own, or an empty one, published them and then failed. Its build job now checks for the section before it
  builds. The image workflow, which publishes on the same tag, does not check it. (HARN-34)
- **The version parity check holds the MCP metapackage's client floor to the version.** `bump_version.py` moved the
  `auto-browser-client>=` floor in `packaging/auto-browser-mcp/pyproject.toml` with the nine version strings, but
  `scripts/check_version_parity.py` did not read it, so a hand edit or a missed bump could leave the metapackage
  requiring an older client unnoticed. It is now the tenth location: one that differs fails the check, which names the
  file with the floor and the version the others agree on. (HARN-35)
- **The Playwright pin check reads what is installed and refuses a range.** `scripts/check_playwright_pins.py`
  compared `controller/requirements.txt` with `browser-node/package.json` only, and stripped a range operator there,
  so `^1.64.1` passed while npm could take another 1.x. It now also reads `controller/constraints.txt`, which the
  image installs under, and the `playwright` and `playwright-core` versions in `browser-node/package-lock.json`, which
  `npm ci` installs, and fails unless all five agree; and it fails when `package.json` names anything but an exact
  version. (HARN-36)
- **The client, LangChain and MCP packages carry the license text.** Their metadata said MIT, but the MIT license
  asks for its text to go with the software, and none of the three wheels or sdists held it: the only `LICENSE` was
  at the repository's root, outside every package. Each package directory now has a copy, which the build puts in
  the sdist and in the wheel's `.dist-info/licenses/`. A test fails when a copy differs from the root's, and the
  release audit fails when a built wheel lacks it. (MCP-17)
- **`SECURITY.md` no longer says the advisory check is guaranteed to run before a release.** The check that blocks a
  release while a privately reported advisory waits in triage runs in the release audit, which is run by hand; no
  workflow runs it, as listing private advisories needs a token secret the workflows do not have. `SECURITY.md` and
  the script's own text now say so. (INFRA-40)
- **The release audit's Python dependency audit checks what the image installs, from any host.** It handed
  `controller/constraints.txt` to pip-audit, which reads each line's markers for the machine it runs on: on Windows
  it skipped `uvloop` and audited `pywin32`, `colorama` and `tzdata`, and on Python 3.12 or later it audited pyee
  14.0.0 where the image runs 13.0.1. The audit now reads the markers for the image's platform (Linux, CPython 3.11)
  and hands pip-audit the pins that hold there, without their markers, so it audits what CI's dependency audit, on
  Linux and Python 3.11, audits. (N3)

### Changed

- **Cron schedules are read in one zone, `CRON_TIMEZONE`, and a late fire still runs.** Schedules and the scheduler
  used the zone the controller's process saw (UTC in the shipped image, the machine's zone for a controller run
  straight on a host). `CRON_TIMEZONE` (default `UTC`, an IANA name, checked at startup) now sets it for both: see
  the upgrade note. The scheduler also runs a fire it reaches up to five minutes late, where one more than a second
  late used to be skipped. (STORE-18)
- **MCP protocol `2025-03-26` is no longer negotiated.** That version allows JSON-RPC batches, and the controller
  refuses them, so a client on it was promised what the server would not do. `2025-11-25` and `2025-06-18` remain.
  (MCP-15)
- **A garbled reply from `browser.find_by_vision`'s model is now an error, where most were `found: false`.** A
  reply that was not a JSON object, a `found` that was missing or neither true nor false, or a `found: true` reply
  whose `x`, `y` or `confidence` was not a finite number (a boolean is not one) or whose point fell outside the
  screenshot read as a normal not-found, failed with a raw Python error (`Tool execution failed`, or a `ValueError`'s
  own text for an `"x": NaN`), or was answered as found, with the point: one whose numbers were quoted (`"x": "640"`)
  or booleans (`"x": true` read as 1), one whose `found` was truthy but not `true` (`"found": "true"`, `"found": 1`),
  and one whose point fell outside the screenshot. Each is now a tool error with a fixed message that does not quote
  the reply; `found: false` stays a normal answer, its coordinates are not read, and its `confidence` is always 0.0,
  where the reply's own was passed through. The reply is no longer logged whole or returned as `raw_response`: only
  its length and the failure's class are logged, as a reply is model output about a page. A `confidence` left out
  still reads as 0.0. (STORE-32)
- **`browser.find_elements` refuses the classic catastrophic regular expressions.** With `regex=true`, a pattern with
  a group that repeats without bound and either holds an unbounded repeat of its own (`(a+)+$`, `(.*)*`) or has
  overlapping alternatives, its own or those of a group inside it at any depth (`(a|aa)+`, `((a|aa))+`), now fails
  validation, with a message naming the group and why. It used to reach the page, where it could hang the page's
  JavaScript thread after the controller's 10-second bound had stopped waiting for it. The check reads the pattern's
  own syntax, folds case as the page's case-insensitive RegExp does (for an escape, a class or a nested group used
  as an alternative it compares the text as written, so `(a|(a))+` passes; and it does not read a group's inline
  modifiers, `(?-i:...)`, folding its letters as the whole pattern's), and stops only these shapes; that bound stays
  for the rest. It does not tell a pattern that hangs from
  an everyday one of the same shape: `\d+(\.\d+)*` and `\w+(\s+\w+)*` are refused, and
  `\$\d+(,\d{3})*(\.\d{2})?`, whose inner repeat is bounded, passes. A repeat with an upper bound is not counted,
  around the group or inside it: `(a{1,50})+$`, `(a+){1,50}$` and `(a|aa){1,50}$` pass and backtrack as the patterns
  they bound do, and in Chromium the first left a page of forty letters answering nothing for more than a minute
  after the 10-second bound had ended the call. So the message offers a bound (`{1,50}` in place of `+`, `{0,50}` in
  place of `*`) only for a group that cannot match the same text in two ways, as with a separator between its
  repeats, and says that one which can stays as slow with it. Selectors are not covered: a
  Playwright selector can carry a regular expression of its own (`text=/(a+)+$/`, `:text-matches("(a+)+$")`,
  `role=button[name=/(a+)+$/]`), and one given to an action or to `browser.wait_for_selector` reaches the page as
  written, where such a pattern can still hang the page. (MCP-24)
- **`GET /sessions/{id}/trace` no longer names `trace_path`.** The field held the trace file's absolute path on the
  controller, which a client has no use for; `trace_url` and `viewer_command` already name the file. A client that
  read `trace_path` should use `trace_url`. (AUTH-35)
- **Decided approvals are deleted after `APPROVAL_RETENTION_DAYS`.** Every approval was kept in both stores for good,
  and each `GET /approvals` read them all. At startup and in each maintenance sweep (`CLEANUP_INTERVAL_SECONDS`,
  `POST /maintenance/cleanup`), one decided, approved or rejected, more than `APPROVAL_RETENTION_DAYS` (default 30,
  `0` keeps them) ago is now deleted from both stores with its arguments, and one `approvals_pruned` audit event
  carries the count. The days count from the decision, not from the run of an approval spent since. Kept whatever
  its age: a pending approval, one an action holds, one approved and not expired, an operator's rejection in
  controller scope or in a session still open (it refuses an agent's approval of the same action there), and one
  whose decision time cannot be read, which is logged once. An operator's rejection of a tool call kept under a key
  file the controller no longer holds refuses nothing, and is deleted as any other decided approval is, there too,
  unless this start could not use the key file and keyed with a key of its own: the rejection may be under the
  file's key, and is kept. So the pass removes decided approvals only, and the
  stores still grow with approvals nobody decides. Nothing is deleted while SQLite is configured and unavailable; an
  approval whose record or arguments cannot be removed is logged and stays in both stores for the next pass, and a
  pass that fails is logged and leaves the rest for the next: one whose SQLite delete fails has removed those
  approvals' files already, and the next pass removes their SQLite records. See the upgrade note. (AUTH-33)
- **`upload_approved` on the agent step and run requests is deprecated and ignored.** The orchestrator
  took the field and handed it down to a function that never looked at it. The request models still accept it, so a
  client that sends it is not refused, and the schema (the OpenAPI document and the `request` of
  `browser.queue_agent_step` and `browser.queue_agent_run`) marks it deprecated and says it is ignored. A request that
  sets it to `true` logs one warning per process. An upload that needs an approval gets one through the approval
  queue: pass its `approval_id`. (STORE-26)
- **A provider's reply that holds several different decisions is refused as soon as a second one is found.** The
  parser collected every decision in the reply before it refused it, and its error (the controller log keeps it) gave
  the full count. It now stops at the second different decision and says `at least 2 different decisions`, where the
  decisions are separate JSON values in the reply; those inside one JSON value (an array, a wrapper object) are still
  all read before the second is refused. A reply with one decision, or with the same decision more than once, is
  read as before. (D1-12)

## [1.17.0] — 2026-11-08

A security and correctness release over 1.16.0, from the review findings 1.16.0 left open and from reviews of this
release's own changes. The controller image now installs its whole Python dependency tree from a lock pinned at
releases at least 72 hours old. A restricted witness receipt withholds secrets at any depth; the MCP bridges, the
Python client and the LangChain tools no longer show the bearer token or a secret of the controller URL in an error; a
screenshot that is to be PII-redacted is no longer served before its redaction is done, and a download read with
`browser.read_download` is PII-scrubbed; and `browser.get_html` with `text_only` and `browser.find_elements` now read
the page in the controller's isolated world, so a page's own scripts cannot change what they see. Read the upgrade
note first: a `MESH_TIMESTAMP_WINDOW` above 250 seconds, or at or below 0, now stops startup. The controller image and
the client and LangChain packages change, and the MCP bridge package now requires this client; the browser-node image
changes only in version.

### Upgrade notes

- **A `MESH_TIMESTAMP_WINDOW` above 250 seconds, or at or below 0, now stops startup.** Set it inside those limits
  (the default is 30), on a controller with the mesh off too. With the mesh on, lowering it needs the wait that
  `docs/mesh.md` describes for any lowering: the startup check assumes the last process ran with no larger window, so
  start this release only once the old window has passed since the old controller last accepted an envelope (stop it,
  then wait that long).

### Security

- **The controller image now installs its whole Python dependency tree from `controller/constraints.txt`, pinned at
  releases at least 72 hours old, and CI's Python test installs take no younger release.** `requirements.txt` and
  `requirements-dev.txt` pin only the packages the controller names, so every build took the newest release of each
  package below them, however new: the 1.15.0 image carried pydantic-core 2.50.4, uploaded under 72 hours before it
  was built. The file is uv's universal resolution of both files for Python 3.11 and later, with its command and
  cutoff in its header. The host tests and the devcontainer install under it too, and CI's host tests hold what it
  does not pin, the build backend of the editable install, to releases at least 72 hours old. The dependency audits
  read the file as it is, where they resolved the top-level pins afresh: CI's, on Linux and Python 3.11 as the image
  is, checks the versions the image installs, and `scripts/release_audit.py`'s the versions the file gives the
  platform and Python it runs on. A requirements file moved to a release the file pins at another fails CI's install
  until the file is generated again. The client and LangChain tests still take the newest release of each package, as
  those libraries' users do, but only one at least 72 hours old, their build backends included. Dependabot holds
  version updates three days, as its configuration now says. (R5C-14)
- **A restricted witness receipt now withholds secrets at any depth, and in its metadata and approval reason too.** A
  receipt in restricted evidence mode (a confidential session, or a sensitive, high-risk or auth-material action)
  blanked five top-level target keys (`text`, `text_preview`, `file_path`, `password`, `totp_secret`) and what a
  select_option chose, and kept its metadata and its approval's reason as given. It now withholds, at any depth of the
  target and the metadata, those keys, every key whose name holds a word the run trace redacts by (`authorization`,
  `cookie`, `api-key`, `api_key`, `token`, `password`, `secret`), and the free text an agent or a tool call wrote: a
  `reason` key, and the approval's reason, which for a governed tool call previews its arguments, and an operator's
  `comment` on an approval decision. Each URL there (a `url` key's) now has its query and fragment scrubbed as the run
  trace scrubs a URL's, by the PII scrubber (so not with `PII_SCRUB_ENABLED` or `PII_SCRUB_NETWORK` off): a navigate's
  kept an OAuth code or a token in full. Receipts recorded without a policy outcome were standard, and kept the reason
  in full, in the approval and again in the metadata: an approval's receipts (its request, decision and execution) now
  take the evidence mode of the action it approves, as the approval describes it, so those of an action marked
  sensitive, a high-risk one or one that moves auth material are restricted as that action's own receipt is, in a
  normal session too (a field an action finds sensitive only as it runs restricts that action's own receipt, not its
  approval's, whose reason can quote what the action was given: mark the action sensitive to restrict those too); and
  every approval receipt of a confidential session, like a human takeover's receipt there, is restricted. The approval
  store still keeps an approval's reason and its decision's comment, and the audit log a takeover's reason and the
  comment. A hosted Witness service and an exported bundle receive the receipt as recorded.
- **The MCP bridges no longer show the agent a character or a byte of a token they cannot send.** A bearer token
  holding a character outside latin-1 (from `--bearer-token`, `AUTO_BROWSER_BEARER_TOKEN` or the token file), which an
  HTTP header cannot carry, was answered as an unexpected bridge failure quoting http.client's encoding error, which
  names that character and its position in the token. Such a token is now not sent, as one holding a line break has
  not been since 1.16.0, and a `401`'s answer says which source holds it; a token inside latin-1 is still sent. A
  token file that is not UTF-8 text is now named as such in a `401`'s answer, which quoted the decode error, naming
  one of the token's bytes and its position.
- **The MCP bridges' answers no longer show the bearer token, a query value, or a secret of the URL quoted another
  way.** 1.16.0's answers replaced the base URL's userinfo, password, query and fragment, each whole, as written or
  percent-decoded. A server's error detail that quoted the token, a query value alone (`bad key ...`, or FastAPI's
  `422` shape), or one of those as `repr()` or `json.dumps()` writes it (a structured detail went through `str()`,
  which doubles a backslash) was shown as it came, and a JSON-RPC error the bridges forwarded from a proxy, an MCP
  gateway or the controller was not redacted at all. The answers now also replace the token the request carried and
  each query value of 8 or more characters, in each of those forms; a structured detail is shown as JSON after its
  strings are redacted; a forwarded JSON-RPC error's message and its data are redacted, the data keeping its shape (a
  result is never rewritten); and the line a bridge prints on stderr for an unexpected failure is redacted as its
  answer is. A list or an object nested more than 100 deep in a detail or the data is replaced by
  `[redacted: nested too deep]`, not walked, since a walk that deep would run out of stack and end the bridge with no
  answer. A response body nested too deep for Python's `json` to parse (`RecursionError`) is answered as an unreadable
  one is, with its HTTP status, not as an unexpected bridge failure. An answer `json` parsed but cannot write back (on
  Python 3.14 the two limits differ) is answered with a JSON-RPC error for its request, with a null id if the id is
  not a string or a number, and a line from the client too deep to parse, or holding an integer of more than 4300
  digits, with `-32700`, where the `RecursionError` or `ValueError` ended the bridge with no answer. A short secret is
  no longer replaced again inside an earlier `[redacted]`, and a path's `@` (`/a@b/mcp`) is no longer read as a
  userinfo and dropped.
- **The Python client's and the LangChain tools' errors no longer show the bearer token or a secret of the controller
  URL.** The client's `AutoBrowserError` quoted a server's error detail as it came, so a proxy's or gateway's detail
  that echoed the base URL (its password, a token in its query) or the bearer token was shown whole; its `detail` and
  its message now leave them out as the MCP bridges' answers do, any other `user@` run included, and keep the detail's
  shape. The LangChain tool, `AutoBrowserTool.list_tools` and `AutoBrowserNode` raised httpx's `HTTPStatusError` for
  an answer that was not 2xx, whose message names the request URL whole, password, query and fragment included; it now
  names the URL without them (the path is kept), in httpx's words otherwise, and leaves them out of the server's
  reason phrase too. httpx's own errors (a connection or protocol failure), which both let through, are now raised
  with them left out as well, their type and request kept: the one for an answer httpx cannot read quotes what the
  server sent, which can echo the request line or a header. The URL's secrets count there, and in a server's detail,
  as httpx sends them too, percent-encoded where the URL held a space or a character outside ASCII, and the query as
  httpx writes it again for the parameters it now goes as (a space as `+`), in the client's each of its `name=value`
  pairs alone too (a request's own parameter replaces one of the same name, so the query is then not sent whole), and
  so do the `Authorization: Basic` credentials httpx sends for the URL's user name and password (their base64); the
  MCP bridges, which share the client's redaction, send no such header. httpx itself still logs every request at INFO
  on its `httpx` logger, naming the URL as sent (userinfo and query included) and the server's reason phrase: the
  packages do not own that logger, and a filter added at import would change the logging of everything else in the
  process, so they leave it alone, and their READMEs now say to keep a secret in the token, not in the base URL. A
  tool's own error (`isError`), which the LangChain tool returns and `AutoBrowserNode` raises, is passed on as the
  controller sent it, as the MCP bridges pass on a tool call's result. A token httpx cannot send in a header (one
  holding a line break, a NUL, a vertical tab, a form feed or a character outside ASCII) failed the first request with
  httpx's error, which quoted the whole header for the first four and named a character outside ASCII and its
  position; the client and the LangChain tools now refuse it, and a token holding any other control character but a
  tab (httpx sent those as they were), with a `ValueError` naming `token`, `bearer_token` or the token file, never the
  token; a token file that is not UTF-8 text, whose `UnicodeDecodeError` named one of its bytes and its position, now
  raises a `ValueError` naming the file and saying so, as the MCP bridges' answer does. The client refuses an
  `Authorization` header given in `headers` the same way, and leaves its credentials out of its errors as it leaves
  the token out. It refuses more than one (`headers` can hold one per case of the name, and httpx sends each), and a
  token from `token` or `token_file` now replaces every one of them, where one whose name differed in case from
  `Authorization` was sent beside the token's.
- **A screenshot that is to be PII-redacted is no longer served before its redaction is done.** With
  `PII_SCRUB_SCREENSHOT` on, a capture was written straight to the name `/artifacts` serves it under, and OCR and the
  redaction then ran on that file, so the raw image was one request away for as long as OCR took; and the redacted
  bytes were written over it in place, so a write cut short left a partly written image there. A capture, an
  observation's screenshot, an action's before and after snapshots, a share frame and the copies the compare tool
  redacts are now written under a hidden name beside their published one, redacted there (the redacted bytes through a
  temporary file and `os.replace`), and only then moved onto the published name with `os.replace`; one with nothing to
  redact, or that could not be scrubbed (which its result says, though a share frame's does not), is moved there as it
  is. A redaction that does not finish (a strict-mode refusal, an error, a cancel) leaves nothing at the published
  name, and its hidden file goes too, after any write to it a worker thread had begun, which a cancel (a shutdown's
  too) does not stop. A staged screenshot becomes the one that vision targeting (`take_screenshot=false`) and the
  compare tool reuse only once it is published; until then they reuse the one before it. A screenshot that is not to
  be redacted (scrubbing off, or an action snapshot with `PII_SCRUB_ACTION_SCREENSHOTS=false`) is still written
  straight to its name.
- **A download read with `browser.read_download` is now PII-scrubbed.** Its text came back as the file held it, so a
  CSV export of customers gave the agent every email address and SSN in it, while console messages and network bodies
  were scrubbed. Under `PII_SCRUB_ENABLED` the text is now scrubbed by the MIME type its file name maps to in Python's
  built-in table, as a network body is by its content type (a JSON or JavaScript type, which on the image's Python
  3.11 is `.json`, `.js`, `.mjs` and `.webmanifest`, by its members' names; any other as plain text), off the event
  loop; the result's new `pii_scrub` says whether the scrub ran and how many redactions it made, and a read that
  redacted something is audited as `pii_redaction` (layer `download`) under `PII_SCRUB_AUDIT_REPORT`. The file at the
  download's artifact URL is unchanged. `docs/deployment.md` moves downloads read this way from "Not scrubbed" to
  "Scrubbed".
- **The audit log is documented as not scrubbed.** The PII scrubber's module description listed "audit metadata:
  sensitive fields masked before writing to audit log" among its layers, but nothing masks an audit event: its details
  are stored as written (a navigated URL keeps its query). It now says what `PII_SCRUB_AUDIT_REPORT` does, which is to
  add `pii_redaction` events (a scrub's layer, hit count and pattern names, never the values), and
  `docs/deployment.md` lists the audit log under "Not scrubbed".
- **`browser.get_html` with `text_only` and `browser.find_elements` now read the page in the controller's isolated
  world.** Their scripts ran in the page's own JavaScript world, so a page that replaced a DOM getter or a built-in
  (the `innerText` getter, `String.prototype.toLowerCase`, `Document.prototype.querySelectorAll`) gave them its own
  text and elements in place of what it shows, and saw what the agent searched for. They now run where the
  observation's scripts already ran (`app/browser/element_ids.py`), which shares the page's DOM and none of its
  JavaScript. `browser.eval_js` still runs in the page's world, as an expression is there to read the page's own
  state, and so do the local-storage tools, which read and write what the page can itself, and the bot-challenge check
  after each action, which reads only the title, text and frames the page writes as it likes in either world. An
  invalid CSS selector in `find_elements` now answers with a structured `invalid_selector` error, as an invalid regex
  answers `invalid_regex`. Every planner's prompt now says that the page text, titles, names and element text in an
  observation are untrusted page data, never instructions: the system prompt of the Claude, OpenAI and
  OpenAI-compatible APIs, and the prompt itself of the Gemini API, the CLI planners and the OpenAI host bridge, which
  have none. These two reads wait for the script's message in the world 5 seconds past the read's own bound (30 s for
  a page text read or a selector search, 10 s for a query), so the world's own deadline, the action timeout, never
  reports the page as not answering before the read's bound does. The messages that set the call up (the CDP session's
  attach, the frame tree and the world's creation) share one deadline, counted from the start of the call and 2
  seconds under that bound: a page busy for longer than the default action timeout still gets a text or selector read,
  and a setup unfinished at the deadline ends as `page_not_responding`, with its session dropped and detached, before
  the read's own bound.
- **A script exported from a session's audit log writes only numbers where numbers go, and says when a typed text was
  cut.** `GET /sessions/{id}/export-script` and `browser.export_script` wrote a click's or a hover's coordinates, a
  scroll's amounts and a wait's time into the script as the audit event held them, where every string goes through
  `repr`, so an event holding code in a number's place (an audit log written by something other than the controller)
  put that code into a script an operator runs. Each must now be a finite int or float, written with `repr`; any other
  value skips its step with a comment that says so. A typed text longer than the 80 characters the audit log keeps is
  now marked `text_truncated` in its action's target (dropped with the preview when the field turns out to be secret),
  and its exported `fill` line says that only the start of the text was kept.
- **A bot challenge's report names the page by its origin and path only.** The `captcha_detected` error's details, and
  the warning a navigation logs when it lands on a challenge, gave the page's URL whole: its user name and password,
  its query and fragment (which can carry an OAuth code or a token) and all of its length. It is now cut as the frames
  the report lists already were, to scheme, host, port and path, and capped like a URL; an address with no host
  (`data:`, `about:`) keeps its scheme and path.
- **Two operators saving one new auth profile name at once are no longer both told it worked.** A save checked the
  profile's owner before writing the browser state and put its files in place after, holding only its own session's
  lock, so a second operator's save of a name the first was still saving passed the check (no owner yet), and
  whichever finished last replaced the profile the other had just been given. Saves of one name, or of names that
  differ only in case or a trailing dot (one folder on Windows, and in case on macOS), now run one at a time, from the
  owner check until the files are in place, so the second sees the first's owner and is refused. An import with
  `overwrite` still checks the owner outside that lock.
- **The scripts refuse a controller address with an empty bracketed host.** 1.16.0's check refused a base URL whose
  host is empty (`http://:8000/`) but passed one whose host is an empty pair of brackets, `http://[]:8000/`,
  `http://[]/` or `http://[/`, and left it to curl, which refuses the first two and reads the third as a glob. The
  scripts now refuse all three before curl runs, as a host that is not a plain host name or address.
- **The raw CDP route checks what it is sent, and a DOM read no longer returns a typed password.**
  `POST /sessions/{id}/cdp/raw` took its `method` and `params` as they came: a `method` that was a list raised a
  `TypeError` in the allowlist check (a 500), and `params` went to the browser whatever their names and types. A
  `method` that is not a string, or `params` that are neither an object nor `null`, now get 422, and each allowed
  command takes only its own parameters, by name and type; any other gets 422 with the reason. `DOM.getDocument` with
  `"pierce": true` returned each input's user-agent shadow text, which is what was typed into it, so a password typed
  into a page came back in plain text; a `DOM.*` read now blanks that text and the `value` attribute of any element
  whose `type` attribute is `password`, and `GET /sessions/{id}/cdp/element`, which reads an element's attributes
  itself, blanks that `value` attribute too. `docs/deployment.md` says what is still returned: what was typed into a
  field of any other type.

### Fixed

- **One session's witness receipts no longer wait for another's, and a hosted Witness service no longer slows
  actions.** Every receipt append took one recorder-wide lock, so each session's receipts queued behind every other
  session's file writes; an append now takes a lock per scope and per chain file. A receipt for the hosted Witness
  service (`WITNESS_REMOTE_URL`) was sent inline, under the session's lock, so a slow or unreachable service delayed
  each action by up to its timeout. The receipt still goes to the local chain first; the hosted copy now goes from a
  background queue (first in, first out, up to 1,000 receipts), and the session's `witness_remote` state shows how the
  newest receipt's delivery went once it lands or fails. A delivery that never reached the service (no connection was
  made) is tried up to three times with backoff; any other failure, a 429 or 503 answer included, is not sent again,
  since the payload carries no id the service could tell a second copy by. A full queue fails that receipt's delivery
  (`witness_remote.last_error` says so), not the action. A close waits up to a second for its session's receipts
  before it saves the closed record, and saves it again when one still on its way lands or fails, even when its own
  save failed. Shutdown waits up to three seconds for the queue, logs what is left and fails its delivery (as it does
  what a delivery worker that died left queued, and the receipt it died on), then waits up to three seconds more for
  those closed records to be saved. The hosted Witness preflight before a confidential session's actions is unchanged.
- **A witness bundle's receipts and its chain check now come from one read of the chain.** The export
  (`GET /sessions/{session_id}/witness/bundle`, `browser.export_witness_bundle`) read the receipts, then read the
  chain again to check it, so a receipt recorded in between gave a bundle whose `head_hash` and chain check described
  a receipt its `receipts` did not hold, which `scripts/verify_witness_bundle.py` failed as "receipts missing". The
  export now reads the chain once, under a file lock that an append to that chain waits for (shared on POSIX, which
  its read-only handle can take on an NFS mount too, and exclusive on Windows). The chain check
  (`GET /sessions/{session_id}/witness/verify`, `browser.verify_witness`) does the same: it walked the hashes of one
  read and checked the signatures of another, so one verdict could describe two chains.
- **A witness receipt listing now says when it skipped a torn tail, and the bundle verifier explains one.**
  `GET /sessions/{session_id}/witness` skipped a torn tail (bytes after the chain's last newline: an append cut short,
  never a receipt) without saying so, where a bundle says `torn_tail: true`; the listing now has a `torn_tail` field
  too. `scripts/verify_witness_bundle.py` adds a note when a bundle left one out: the bundle's own chain check fails
  on it until the controller's next append sets it aside, so export again after one.
- **A cancelled isolated-session create no longer leaves its browser container and network running.** With
  `SESSION_ISOLATION_MODE=docker_ephemeral`, a create cancelled (its caller gave up, or shutdown) while the controller
  was creating the session's container and network let that work finish and dropped what it made, so the container
  ran, holding the session's profile, until the next controller start swept it. The cancelled create now waits up to
  ten seconds for that work and releases what it made (the container, the session network, the profile and downloads),
  also when the work had just finished and a shutdown's cancel dropped its result on the way back; work that takes
  longer releases what it made itself when it ends, even when a shutdown has ended the controller's event loop by
  then. With `ISOLATED_BROWSER_KEEP_CONTAINERS=true` the container is stopped and kept with its network, profile and
  downloads, as a close keeps them.
- **With `ISOLATED_BROWSER_KEEP_CONTAINERS=true`, a session whose browser container did not stop now closes as a
  partial teardown.** Nothing removes a kept container, and a failed stop was logged at debug level only, so the close
  reported `teardown: complete` while the container could still be running. The failed stop is now a warning with the
  daemon's reason, and the close reports `teardown: partial` with `release isolated runtime` in its `failed_steps`.
- **An isolated session's release now names the browser container's own failure when the Docker daemon fails midway.**
  A container lookup that failed (an unreachable daemon) escaped as the daemon's bare error before the session network
  was touched, and a failed removal followed by a failed network lookup was logged as the network's error. The release
  now still leaves the session network (and removes it when it can), logs each of the daemon's errors as a warning,
  and fails with `browser container <name> could not be looked up` (or `could not be removed`), caused by the daemon's
  error; the session's profile and downloads stay, as before.
- **With Redis as the session store (`REDIS_URL`), a close whose Redis write failed no longer leaves the session
  reading as active.** The closed record reached the durable file copy while Redis kept the record from before the
  close, which reads and listings prefer; a later write was refused by the closed guard, nothing repaired Redis, and
  the controller's next start marked the session `interrupted` there. A closed file copy (written first, so the
  newest) now wins over the Redis copy in reads and listings, a closed one too when it missed a later save of the
  record (its hosted Witness delivery state), and the next start gives Redis the closed record in place of an active
  one. The close itself still fails, and drops the stale Redis copy when Redis answers; a write the closed guard
  refuses gives Redis the closed record too.
- **With Redis as the session store, a session record's file copy deleted out of band no longer lets a late write
  reopen the session.** The closed guard read only the file copy, and a missing one meant "not closed", so a late
  write after the close replaced the closed record Redis still held. For a record this controller process wrote (it
  remembers the 10,000 most recent), a missing file copy now defers to Redis: a closed record there refuses the write,
  and a Redis that cannot be read skips it until the next write. A new session's first write still asks nothing of
  Redis.
- **A failed shadow browse now runs its whole rollback and reports its own error, and a close always records itself.**
  Marking a session-owned browser's pre-request gate before its close, and releasing the gate and the window-birth
  watcher after it, could raise, and nothing caught it: the rollback of a failed `enable_shadow_browse` stopped there,
  leaving the shadow session's directories and the active record its persist had written, and its caller got that
  error instead of the one that failed the shadow; the rollback of a failed isolated create stopped before releasing
  the isolated runtime; and a close of such a session skipped its audit event, witness receipt and closed record.
  Those steps are now bounded and logged as the other teardown steps are, the rest runs, and a shadow browse's
  rollback that still fails is logged while the original error is raised.
- **A teardown step cancelled on its own no longer ends a rollback or a close.** A step whose own future was cancelled
  (a context or browser close, or a hook, cancelled independently) while the task running it was not raised a
  `CancelledError` through a failed create's or shadow browse's rollback, or a close: the isolated runtime was not
  released, the record not closed, and a caller that was never cancelled got a `CancelledError`. Such a step is now a
  failed step, logged, and the rest runs; a cancel of the task itself is still raised. No path in the controller is
  known to cancel a step's future that way. The session-closed hook of the controller's extensions now runs as a
  teardown step too, bounded at 30 seconds: one that never returned held the close, and its record, for ever.
- **A failed create's rollback now names a dangling symlink it leaves at a session path.** On Linux, `shutil.rmtree`
  reports a dangling symlink at a session's artifact, auth or upload path as not found and leaves it, and the check
  after it follows links, so the rollback said nothing about the link it left. It is now logged as not removed, as a
  link to an existing directory already was; the rollback removes neither, and never goes through one.
- **A converging harness run no longer holds up the controller while retention removes an old skill candidate.** A
  converged run built and placed its candidate on the event loop, and placing it waits for the staging lock, which the
  `HARNESS_RETENTION_DAYS` prune holds while it removes a candidate, so every request waited for that removal. The
  candidate is now built and signed in a worker thread, and placed once the lock is free, which the event loop no
  longer waits for, and the candidate a re-stage replaces is removed in a worker thread too; a run cancelled meanwhile
  waits for that work, and its record names the candidate it staged. A shutdown that cancels the staging before the
  candidate is placed places nothing, and the next start marks that run failed.
- **A staged skill candidate that `HARNESS_RETENTION_DAYS` is removing no longer reads as tampered with.** The
  retention prune removed an aged candidate's files in a worker thread while `harness.get_candidate`,
  `harness.list_candidates` and the drift checks read candidates without a lock, so a read in between found some of
  its files gone: a signed candidate was refused as "not the one it was signed with" (listing logged it as
  unverifiable), and a drift check failed with that error or reported the candidate degraded. The prune now renames
  the candidate to a hidden name before it removes it there, under the staging lock that those reads now hold too, so
  a read finds the whole candidate or none; a removal cut short leaves the hidden name, which the next start removes.
- **A drift check no longer writes its result beside another candidate, or brings back a removed one.**
  `harness.check_drift` and `harness.check_all_drifts` read a candidate, waited for the verifier, then wrote
  `drift.json` into whatever the candidate's directory held by then: a candidate re-staged meanwhile (a later run of
  its contract) got the old one's result, and one retention removed got its directory back, holding only `drift.json`.
  The result is now written only while the directory still holds the candidate that was checked; otherwise it is
  returned with a note saying `drift.json` was not written.
- **An OCR run that never finishes no longer holds its session for ever.** OCR ran tesseract with no timeout, under
  the session's lock (an observation, a screenshot and, with screenshots redacted, every action's before and after
  snapshots), so a tesseract that hung held the session until it exited. A run is now stopped after
  `OCR_TIMEOUT_SECONDS` (new, default 20; a value at or below 0 stops startup), logged as a warning naming the
  setting, and counted as a failed OCR run (`ocr_extraction_failed`): a screenshot to be redacted then goes out
  unscrubbed, saying so, or is withheld under `PII_SCRUB_SCREENSHOT_STRICT`. `.env.example` lists the setting. One
  launch is still unbounded: the `tesseract --version` that pytesseract runs before the first OCR of each controller
  process, and again until one succeeds, has no timeout, so a tesseract that hangs on it still holds that session.
- **An element's accessible name in an observation is capped at 200 characters.** The accessibility outline kept each
  node's name whole, and decoded the whole quoted name first, so a page that gave an element a megabyte `aria-label`
  put that megabyte into every observation and action snapshot that listed it or found it focused. A name is now cut
  to 200 characters, as an element's text is, and only as much of it as gives those is decoded.
- **A page summary whose script fails no longer leaves its accessibility snapshot reading the page.** The summary that
  every observation but a `fast` one and every action's before and after snapshot take ran its script and Playwright's
  ARIA snapshot together and gave up at the first error, so the snapshot went on reading the page after the caller had
  let go of the session's lock; it now waits for both, as the observation's other paired reads do, then raises the
  error.
- **A screenshot capture cut off by a shutdown, or whose write fails, no longer leaves its image behind.** A capture
  whose read was cancelled has its file removed once the capture ends, since nothing checked what it shows; but a
  shutdown cancels the capture itself, which then ended before Playwright's write of the file (in a thread of
  Playwright's own) did, so the image was written after its removal and stayed in the session's artifact directory.
  The controller now writes the image Playwright returns, in a worker thread that removes the file itself when it ends
  after its capture was cancelled. A capture whose write failed partway (a full disk) left the part it wrote, at its
  published name; that part is now removed before the error goes on.
- **A click or key press that opens a tab is verified by it, and its result names the tab.** Observations and actions
  stay on the active tab, which a tab a page opens does not become, so a click on a link that opened a new tab changed
  nothing the action's verification compared and could read `verified: false`: an agent that retried opened a second
  tab. An action's before snapshot now counts the session's tabs (`tab_count`), its verification reports
  `tabs_changed` when the observation after it lists another number, which verifies a click or a key press, and its
  result carries `new_tab` (the tab's `index` and how to move to it) when it opened one that is not the active tab.
  Tabs are counted, not told apart: an action that opens one tab and closes another leaves the count, and so its
  verification, as they were, and `new_tab` names only the newest of several.
- **A download's record no longer names the file's path on the server, and its URL works for any file name.** Every
  download record (the session's list, an observation's `recent_downloads`, `downloads.jsonl`) carried `path`, a saved
  file's absolute path on the controller's disk. It is gone: `browser.read_download` finds the file by its name in the
  session's downloads directory, and a stopped session's stored record leaves it out of the records it saved before,
  wherever it is returned (its downloads list, `GET /sessions/{session_id}` and the session listing). A
  `downloads.jsonl` written before keeps it on disk. A file name holding `#` or `%` gave a `url` that named another
  path or none (`#` starts a fragment); the name is now quoted in it. A save that failed was recorded as
  `download_save_failed` with nothing logged; it is now logged as a warning naming the session.
- **A memory profile file that is no profile no longer breaks the others, or shows its content.**
  `browser.list_memory_profiles` failed as a whole on a file in `MEMORY_ROOT` that held a JSON list, or a
  `completed_steps` with no length (a number), listed objects that no get could load (`{}`, or steps given as a
  string, counted by its characters), and skipped a file that did not parse without saying so. It now lists only the
  files that load as a profile, as getting one does, and logs each other as a warning naming the file (and the error's
  type, not its text). Getting, saving or deleting a profile whose file is not a valid profile failed with the
  parser's error, which quoted the file (another operator's too); it now fails with "memory profile '<name>' cannot be
  read", and the file stays for its operator to fix or remove. A delete now waits for a save in progress, as saves
  wait for each other, so a save's write no longer brings back a profile a delete just removed, nor a delete's unlink
  removes one a save just wrote; a save or delete cancelled, once or more, holds the others off until its write or
  unlink has landed.
- **An audit event written to SQLite now survives a power loss once committed.** With `STATE_DB_PATH` set, audit
  events go to SQLite, whose connections ran WAL with `synchronous=NORMAL`, under which the last commits can roll back
  after a power loss or an OS crash. The audit store's connections now run `synchronous=FULL`, a sync of the WAL per
  event; approvals and harness traces keep `NORMAL`. A database whose journal mode stays out of WAL was logged at
  debug level; it is now a warning. A connection whose configuration raised was left open, holding its file; it is now
  closed before the error goes on.
- **The network inspector caps a request body by its bytes, and never reads a `text/event-stream` or
  `multipart/x-mixed-replace` response.** A request body was kept when its characters, not its UTF-8 bytes, fit
  `NETWORK_INSPECTOR_BODY_MAX_BYTES`, so one of multibyte text was kept at up to four times the cap; it is now
  measured in bytes, as a response body is. A `text/event-stream` response counted as text and its body was read, and
  Playwright's `response.body()` waits for the end of a response, which an event stream need not reach, so the read
  stayed pending for as long as the page kept the stream open. A response of either streaming type,
  `text/event-stream` or `multipart/x-mixed-replace`, is now never read; its entry keeps no body.
- **A browser action, tab change, takeover request or auth save that took effect is no longer reported as failed when
  its session's record cannot be saved.** Once an action had taken effect and been recorded (its `actions.jsonl` line,
  audit entry and witness receipt), saving the session's record could still fail (a full disk, or Redis failing the
  write), and that error reached the caller as the action's, so an agent that retried made the change twice. Opening,
  switching to or closing a tab, a human takeover request, and saving a session's auth state or an auth profile from
  it did the same, so an agent that retried a tab's close closed another tab. The failure is now logged with the
  session id and the result is returned; the stored record catches up at the session's next save.
- **One mesh peer flooding the replay cache no longer locks every other peer out.** A registered peer that got 10,000
  signed envelopes through inside a timestamp window filled the 10,000-nonce replay cache, and every peer was refused
  (`503`) until those nonces expired. Each peer now holds at most 1,000 of them: one at its share is refused with the
  same `503` while the others' envelopes still pass. An envelope whose request does not decode is refused before its
  nonce is recorded, since it can run nothing, and a replay of one that runs still meets its seen nonce.
  `docs/mesh.md` says so.
- **An isolated-session create that gives up on its tunnel no longer waits for ever on an autossh that never exits.**
  With `ISOLATED_TUNNEL_ENABLED`, a create cancelled (or failing) while its autossh started killed autossh and waited
  for it with no bound, so one stuck in uninterruptible I/O held the create until it exited. That wait is now bounded
  at five seconds, as a release's has been since 1.16.0, and then logged as a warning naming the session and the pid.
  A second cancel during that wait also left autossh's log open and its metadata (which names the bastion and its
  user) on disk; both now go whatever ends the wait.
- **A token file whose mode cannot be read, and whose descriptor then fails to close, is reported for the read.** When
  the mode check of `TAKEOVER_TOKEN_FILE` or `API_TOKEN_FILE` failed to read the file's mode (an I/O error) and
  closing the file failed too, the close's error replaced the read's, so the takeover token's warning gave the generic
  "its mode could not be tightened" cause. The read's error is now the one raised, and the failed close is logged as a
  warning of its own.
- **A controller serving without a token now rate-limits each client address, whatever headers a request carries.**
  Under `API_ALLOW_TOKENLESS_LOOPBACK` with no credential, every request counted as authenticated, so the request rate
  limit keyed it by its `Authorization` header, else its `X-Operator-Id` header: values a sender mints at will, so one
  that varied either was never limited, churned the limiter's buckets, and could fill the mesh replay cache from one
  address. Such requests are now keyed by client address, as unauthenticated requests are, so clients behind one
  address that each sent their own `X-Operator-Id` or `Authorization` now share that address's limit
  (`REQUEST_RATE_LIMIT_REQUESTS`, 120 a minute by default); paths exempt from the limiter stay exempt in that mode.
  `docs/mesh.md` says so.
- **The MCP bridges no longer answer a notification the controller never got.** A notification (a message with no
  `id`, such as `notifications/initialized`) sent while the controller was unreachable, with an invalid controller
  URL, or meeting an unexpected bridge failure got an error answer with `"id": null`, which a notification must never
  get and which matches no request the client sent. It now gets none, as when the controller answers it, and the error
  goes to the bridge's stderr. A notification the controller refused with an HTTP error (a `401` for a bad token, a
  `5xx`), which was dropped without a word, is now reported on stderr the same way, redacted as an answer is; it still
  gets no answer.
- **The MCP bridges and `scripts/agent_eval.py` refuse a controller URL http.client cannot send, as an invalid one.**
  A base URL whose path or query holds a character outside ASCII, or whose fragment holds a space, a control character
  or a character outside ASCII (urllib puts the fragment into the request line it sends an environment proxy), failed
  only once a connection was chosen, and the bridges answered it as an unexpected bridge failure quoting http.client's
  error. It is now refused before anything is sent, with a fixed reason, as a path or query holding a space or a
  control character has been since 1.16.0; such a fragment is refused for a loopback controller too, which urllib
  reached directly without sending the fragment, so a URL like that which worked must drop or percent-encode it. Both
  also refuse a host or userinfo holding a character http.client cannot send (outside ASCII in the request line an
  environment proxy gets, outside latin-1 in the `Host` header), which the bridges answered as that failure, naming
  the character and its position, and agent_eval failed on with http.client's error. The bridges' openers now handle
  only `http://` and `https://`: urllib's default handlers, which they kept, answer a `file:`, `data:` or `ftp:`
  request from a local file, the URL itself or an FTP server, and an environment proxy of such a scheme turns a
  request into one. Nor do they take an environment proxy for another scheme any more: with `ftp_proxy` set, urllib
  sent an `ftp://` URL handed to such an opener to that proxy as an HTTP request, bearer token included, and took its
  answer as the controller's. The bridges' `urlopen` itself now refuses a URL that is not `http://` or `https://` with
  a host, as an invalid controller URL, before an opener is chosen, as their own requests have been refused since
  1.16.0. agent_eval built openers of its own with urllib's `build_opener`, which kept all of those handlers and that
  proxy (its `--execute` sent an `ftp://` base URL's requests, token included, to an `ftp_proxy`); it now opens
  through the bridges' `urlopen`, so it follows each of these rules, and a base URL that is not `http://` or
  `https://` with a host (`localhost:8000`), which failed with urllib's "unknown url type" error, is refused as an
  invalid controller URL too.
- **The Python client and the LangChain tools no longer send a base URL's user name and password in place of the
  token.** Given a token, a base URL holding a user name or a password (`http://user:pass@host`) made httpx send them
  as `Authorization: Basic` credentials, which replaced the token's header, so the controller got no token and the
  caller was not told. `AutoBrowserClient` (with `token`, `token_file` or an `Authorization` header in `headers`),
  `AutoBrowserTool` and `AutoBrowserTool.list_tools` (with `bearer_token` or `token_file`) and `AutoBrowserNode` now
  refuse that combination when built, with a `ValueError` that names the parts, never their values. Without a token,
  the user name and password still go as Basic credentials.
- **The Python client and the LangChain tools now send a base URL's query with every request, at the request's own
  path.** httpx joined a request's path after the base URL's query (`http://host/?key=value` sent
  `POST /?key=value/sessions`, the path inside the query), and a GET with parameters of its own sent neither that
  query nor the request's path (`GET /?limit=5`); the client's `stream_events` also put its path after a base URL's
  fragment, so it asked for the base path alone. The query now goes as the parameters of every request, beside a
  request's own (one of the same name replaces it), as the MCP bridges send the query of their URL, written as httpx
  writes parameters (a space as `+`, a key with no value as `key=`); the fragment is never sent.
- **With `STEALTH_ENABLED`, exporting a canvas no longer stops it taking a WebGL context, and the canvas patches read
  as native code.** The stealth script's `toDataURL` asked the canvas for its 2d context to add its noise, which gives
  a canvas that has no context yet a 2d one, so a page that exported a fresh canvas and then asked it for
  `getContext('webgl')` or `getContext('bitmaprenderer')` got `null`. The noise now goes only on a canvas the page
  gave a 2d context, which a wrapped `getContext` records; any other canvas is exported as it is. The patched
  `toDataURL` and `getContext`, and the `Function.prototype.toString` that masks them, now read as native code
  (`function toDataURL() { [native code] }`) with the native name and length; the script's WebGL `getParameter` and
  permissions patches, and the `getImageData` wrapper `STEALTH_PROFILE=light` adds, still show their source. A `type`
  whose `toString` throws now throws before any export is made and leaves the canvas as it was, where the noise stayed
  on its first pixel and the export was tried a second time, running the `toString` again. The `type` is converted
  once before the canvas is touched, so what its `toString` draws is kept (the export shows it), where the restored
  pixel erased it; a Symbol `type` is the native's `TypeError` and leaves the canvas alone; a canvas with a `width` or
  `height` accessor of its own that throws is still exported, as the native export reads neither; and a receiver that
  is not a canvas is refused before anything is converted.
- **With `STEALTH_PROFILE=light`, a canvas read is noised per pixel and per colour channel.** The noise `getImageData`
  adds came from the session's seed and the byte index, which is a multiple of 4 at every red byte, so every pixel got
  the same shift, on red only, and a canvas read one of two ways in all, whatever the session. Each of a pixel's R, G
  and B now goes one up or one down by a hash of the pixel's place on the canvas and the session's seed (alpha is left
  alone), so the noise holds for the session and a pixel reads the same in any rectangle. A read of float values
  (`getImageData` with `pixelFormat: "rgba-float16"`) is now left as it is: a shift of one there is the whole 0-1
  range, so a grey of 0.5 read as 0 or 1.5. The wrapper also checks its receiver before it converts a coordinate, as
  the native does: `getImageData.call({}, ...)` is a `TypeError` that calls no `valueOf`. And it converts the
  coordinates one at a time and stops at the first the native refuses (not finite, or out of a `long`'s range): the
  native's `TypeError` comes at that coordinate and no later `valueOf` runs. A BigInt or a Symbol coordinate goes to
  the native as it is, so its `TypeError` is the native's own message, and the wrapper calls the `Math.trunc` it
  captured at init, not the page's.
- **On Windows, the tests that run the repo's shell scripts no longer run them with a bash that cannot.** Some ran the
  first `bash` on PATH, which can be WSL's launcher (`WindowsApps\bash.exe`), failing before the script ran; the rest
  ran Git's `bin\bash.exe` wrapper, found beside `git`, which puts `/usr/bin` ahead of a test's stubs. They now use a
  `bash.exe` in a `usr\bin` folder (Git's or MSYS2's), the first on PATH or else the one beside `git`, or the bash
  `AUTO_BROWSER_TEST_BASH` names (`controller/tests/_bash.py`), and skip when there is none; on other systems, the
  bash on PATH as before. On Windows what a script runs by name (`bash`, a stub's `#!/usr/bin/env bash`, and the tools
  beside bash, such as `rm`) is found beside that bash, after the test's stubs.

### Changed

- **A `wait` or `reload` action now reports `verified: null` in its verification, not `true`.** Both read `true`
  whatever the page did: a wait has nothing to verify, and a reload of a page that did not change leaves nothing to
  compare. Its `signals` still say what changed. A caller that tests `verified` for truth now reads both as not
  verified; the agent loop's no-progress check, which acts on `false` and otherwise compares the page before and
  after, judges them as before.
- **`MESH_TIMESTAMP_WINDOW` is now bounded: more than 0, and at most 250 seconds.** Any other value stops startup with
  "MESH_TIMESTAMP_WINDOW must be more than 0 and at most 250 seconds", as an unparseable one already did, with the
  mesh off too. The window had no limit, and a nonce is kept for up to two windows, so at the default request rate
  limit one address could fill the 10,000-nonce replay cache from a window of about 2,500 seconds, and a wider window
  keeps a captured envelope replayable longer to a controller restarted with its clock set back. At 250 seconds one
  address holds at most about 1,000 nonces at the default limit, one peer's share of the cache, and that only when it
  stamps its envelopes about a window ahead of this node's clock; one whose clock agrees holds about half as many.
  `docs/mesh.md` and `.env.example` say so.
- **A `typing_timeout` is no longer retryable.** It stops typing part way, and its message already said that part of
  the text may have been entered and to check the field first, but it carried `retryable: true`, so a client that
  retries on that flag could type the part already entered a second time. It now carries `retryable: false`; the code,
  the status (504) and the message are unchanged.

## [1.16.0] — 2026-11-06

A security and correctness release over 1.15.0 (GHSA-gmvj-rj2h-7528), from the open findings of the review behind
1.15.0 and from reviews of this release's own changes. The model no longer receives an isolated session's noVNC
password: the full takeover link now comes from a route that also demands a takeover token, which agents are not
given. Codex behind the host bridge no longer gets the whole environment of the bridge's shell; Playwright's driver,
Tesseract and the controller's other helper processes get an allowlisted environment too (a Docker credential helper,
when one is configured, is a known limit); and on Linux the controller and the bridge make themselves non-dumpable, so
a process of the same user cannot read their environment through `/proc`. The Python client, the LangChain tools, the
MCP bridges and the repo's scripts no longer send their tokens through an environment proxy to a controller on the
same machine. Read the upgrade notes first: a person opens an isolated session's takeover link from the dashboard or
`scripts/takeover_link.sh` with the takeover token, an approval webhook on a private name or address needs
`APPROVAL_WEBHOOK_ALLOW_PRIVATE_TARGETS=true`, a Codex setup behind the bridge that needs another variable passes it
with `--pass-env`, and a controller rolled back to 1.15.0 cannot read the harness runs this version saved. The
controller image and the client and LangChain packages change, and the MCP bridge package now requires this client;
the browser-node image changes only in version.

### Upgrade notes

- **An isolated session's full takeover link now needs the new takeover token.** An agent that handed a person the
  takeover link of an isolated (`docker_ephemeral`) session now hands over a link without the noVNC password. The
  person opens the full link from the dashboard ("Open noVNC") or prints it with
  `scripts/takeover_link.sh <session_id>`; a link opened without the password makes noVNC ask for it. Both need the
  new takeover token (`TAKEOVER_TOKEN`, else the token the controller generates in `TAKEOVER_TOKEN_FILE`,
  `./data/takeover-token` with the shipped compose): the dashboard asks for it on the first "Open noVNC" of an
  isolated session in a tab, before it opens the window (Chrome and Edge show no prompt in a tab that is not in
  front), and again on the click after a refusal, and `scripts/takeover_link.sh` reads it from `TAKEOVER_TOKEN` (the
  shell or `.env`) or `data/takeover-token`. A script or integration that took the password from `POST /sessions`,
  `GET /sessions/{id}`, `GET /remote-access` or the takeover result now calls
  `GET /sessions/{session_id}/takeover-link` with the `X-Takeover-Token` header.
- **An approval webhook on a private name or address now needs `APPROVAL_WEBHOOK_ALLOW_PRIVATE_TARGETS=true`.** An
  approval webhook whose host is a private name (a service on the compose network, a LAN host) was reachable by name
  before and is now refused, as is one at a shared address (`100.64.0.0/10`, such as a Tailscale node): every address
  that is not global is. Set the new `APPROVAL_WEBHOOK_ALLOW_PRIVATE_TARGETS=true` to allow it. The flag lifts the
  name and address checks, so loopback (`localhost`, `127.0.0.1`) and every private range are allowed too; cloud
  metadata stays refused whatever it says: `169.254.0.0/16`, `100.100.100.200`, `fe80::/10`, `fd00:ec2::254`,
  `fd20:ce::254` (GCP), `fd00:c1::a9fe:a9fe` (OCI) and the names `metadata` and `metadata.google.internal`, and an
  IPv6 address that spells a metadata address: mapped, translated, compatible, NAT64's well-known `64:ff9b::/96`, the
  local-use `64:ff9b:1::/48` read at every RFC 6052 position (`/32` to `/96`), 6to4, Teredo (the client's address) or
  an ISATAP interface id (`0:5efe` or `200:5efe`, then the IPv4 address) after any prefix. Without the flag such an
  address is refused, too, when the IPv4 address it spells is not global. A network-specific NAT64 prefix (one an
  operator chose elsewhere) cannot be recognised. Behind a proxy (`HTTPS_PROXY` and the like) the controller must
  still be able to resolve the webhook host itself: it checks the addresses before it posts by name through the proxy,
  and a name it cannot resolve is not posted to.
- **Codex behind the host bridge gets only allowlisted variables; pass any other it needs with `--pass-env`.** The
  Codex host bridge now gives Codex only an allowlisted environment: a Codex setup that needs another variable from
  the bridge's shell passes it with `--pass-env NAME` (repeatable), which hands that value to Codex and to every
  command Codex runs. `docs/deployment.md` lists every name that already passes. Two setups that need it: a sign-in
  kept in the desktop keyring (`DBUS_SESSION_BUS_ADDRESS` or `XDG_RUNTIME_DIR`, where the bus is not at its default
  path) and a node version manager with a non-default home (`VOLTA_HOME`, `ASDF_DATA_DIR`, `MISE_DATA_DIR`).
- **The `HARNESS_UV_COMMAND` verifier now gets a fixed environment.** A `HARNESS_UV_COMMAND` that needs a variable
  outside the provider CLIs' base names (`CLI_BASE_ENV_NAMES` and `LC_*`, listed in docs/deployment.md), such as its
  own key or setting, names it in the new `HARNESS_UV_ENV_PASSTHROUGH` (comma-separated).
- **An empty `ISOLATED_TUNNEL_REMOTE_BIND_ADDRESS` now stops startup.** For a controller that reads
  `ISOLATED_TUNNEL_REMOTE_BIND_ADDRESS` itself (outside compose: `docker-compose.isolation.yml` passes
  `${ISOLATED_TUNNEL_REMOTE_BIND_ADDRESS:-127.0.0.1}`, so there an empty value reached the controller as `127.0.0.1`),
  an empty value, which under `ISOLATED_TUNNEL_ACCESS_MODE=unsafe-public` asked the bastion to bind the tunnel on
  every interface, now stops startup. Set `*` for every interface (IPv4 and IPv6) or `0.0.0.0` for IPv4 only; both
  need `unsafe-public`, and the bastion's `GatewayPorts` still decides.
- **Model names are now checked against a pattern.** A `provider_model` outside the model-name pattern (below) is
  refused with a 422, and an agent job saved before the upgrade with such a model fails when it runs and cannot be
  resumed.
- **After a rollback to 1.15.0, the harness runs this version saved cannot be read.** A controller rolled back to
  1.15.0 cannot read a harness run this version has saved (each run now records the `generation` of the process that
  created it, and each attempt a `trace_hash`, fields 1.15.0 rejects), including an older run this version's startup
  rewrote: one an earlier process left `running` (now `interrupted`) or `converged` with no candidate (now `failed`,
  or, for a run this version recorded, given the candidate it had staged). Such runs drop out of `harness.list_runs`,
  and `harness.get_status` fails on them.

### Security

- **The model no longer receives an isolated session's noVNC password.** `create_session`, `get_session`,
  `get_remote_access` and `request_human_takeover` (REST and MCP) carried it in the takeover URL's fragment, which
  over MCP reached the calling model, and with a session tunnel up the URL was the public one. No MCP tool result, and
  no response of a route the agent-facing packages (the Python client, the MCP package, the LangChain integration)
  call, carries it now; an isolated session's `remote_access` block and takeover result carry a fixed `takeover_note`
  instead. The full link comes from the new `GET /sessions/{session_id}/takeover-link`, which no MCP tool and no
  agent-facing package calls and the dashboard and the new `scripts/takeover_link.sh` read. Beside the bearer token,
  which agents hold, it demands a second secret agents are not given: the takeover token, in the `X-Takeover-Token`
  header, compared in constant time and required in every scope, `API_ALLOW_TOKENLESS_LOOPBACK` included. A malformed
  session id is a 400; then, on a controller that loaded no takeover token, every request is a 503; otherwise a
  missing or wrong token is a 403, checked before the session lookup (so before a 404 for an unknown, closed or, under
  `API_BEARER_TOKENS`, another operator's session: the route is exempt from the app-wide session check) and audited as
  `takeover_link_refused` without a token or the URL; a read is `Cache-Control: no-store` and audited as
  `takeover_link_viewed` without the URL or the password. The token is `TAKEOVER_TOKEN` when set; else the controller
  reads it from `TAKEOVER_TOKEN_FILE` (default `/data/takeover-token`, which `docker-compose.yml` pins, as it pins
  `API_TOKEN_FILE`, and passes a `TAKEOVER_TOKEN` from the shell or `.env`) or generates one there (mode 0600) on
  first start, and logs only a sha256 fingerprint. A `TAKEOVER_TOKEN` shorter than 32 characters, outside printable
  ASCII or containing a space (the token file's rule, so the variable and the file accept the same tokens and every
  client sends one unchanged: curl sends a UTF-8 `.env` value that Starlette reads as latin-1) or equal to an API
  credential refuses startup, and so, while `TAKEOVER_TOKEN` is unset, does a `TAKEOVER_TOKEN_FILE` in one of eight
  directories: `ARTIFACT_ROOT` (served under `/artifacts`), `UPLOAD_ROOT` (uploadable into a page) and `AUTH_ROOT`
  (its profiles exported as archives), all three swept by maintenance, and the five mounted into a container:
  `browser-profile` and `downloads` in browser-node and `tunnels` and `ssh` in reverse-ssh, which compose mounts, and
  `browser-sessions`, whose `<id>/profile` and `<id>/downloads` directories the controller binds into each isolated
  session. The check looks for those five under the parent of `ARTIFACT_ROOT`, which is where compose's `./data` lands
  in the image (`/data`); with `ARTIFACT_ROOT` moved elsewhere, compose's mounts stay under `./data` and the check no
  longer covers them, so keep `TAKEOVER_TOKEN_FILE` out of them. The other data roots are read by names the controller
  builds (a fixed name, or an id or profile name with a fixed suffix), so no route hands a token there to an agent
  (the `cli` providers can still read it, as they can `data/takeover-token`, below), and one of them set to `/data`
  itself (`MESH_IDENTITY_DIR`, say) leaves the default `/data/takeover-token` usable. Spaces and tabs around the
  presented header are not part of the token. A token file that cannot be read or written, holds an unusable token, or
  stays readable beyond its owner because its mode cannot be tightened (a root-owned 0444 mount), or cannot be opened
  or read for that mode check, before or after its chmod (it vanished or turned unreadable since the read, or an I/O
  error), logs a warning naming that cause and the endpoint answers 503. A token file (either one) on a filesystem
  that accepts a chmod and keeps the mode (a repository on a Windows drive under Docker Desktop, some FUSE or SMB
  mounts) is used with a warning that the mode did not hold, instead of a log line saying it was changed to 0600, and
  one the controller has just generated there gets that warning on the same start, not only the next; the line
  announcing a generated token file says "mode 0600" only when the mode found is exactly 0600, else the mode found
  (another owner-only mode, such as 0400, without a warning), or that its mode could not be checked after the write,
  which also gets a warning naming the setting and path, the token still used. A symlinked token file (a Kubernetes
  secret mount, 0644 by default), whether `TAKEOVER_TOKEN_FILE` or `API_TOKEN_FILE`, is used as it is, its target's
  mode untouched, with one warning naming the path and mode when that target is readable beyond its owner, or that its
  mode could not be checked when the target cannot be opened for that check (it vanished or turned unreadable since
  the read). The takeover token stops only agents without file access to the controller's host: one running as the
  host user that owns `./data` (a local MCP setup) can read `data/takeover-token`, and so can the controller's own
  `cli` providers, which run as its uid (or anything that reads the session container's own copy of the password).
  Open the dashboard and the link in a browser no agent drives: such an agent can read the dashboard's sessionStorage.
  The `takeover_note` names no script. The shared browser-node keeps the operator's `VNC_PASSWORD` and a password-free
  link.
- **The Codex host bridge no longer hands Codex the whole environment of the shell that started it.** The Codex host
  bridge (`scripts/codex_host_bridge.py`, `OPENAI_AUTH_MODE=host_bridge`) now starts Codex with an allowlisted
  environment instead of the whole environment of the shell it was started from, which Codex, and every command a
  prompt-injected Codex ran under `-s read-only`, received: the names the controller gives its own provider CLIs
  (`CLI_BASE_ENV_NAMES` and `LC_*`) plus `OPENAI_API_KEY`, `OPENAI_BASE_URL`, `CODEX_HOME`, `CODEX_API_KEY` and
  `CODEX_CA_CERTIFICATE` (the PEM bundle Codex reads before `SSL_CERT_FILE`, which the controller's own `cli`-mode
  Codex now gets too), and each name given with the new `--pass-env NAME` (a bad name exits 2 at startup).
- **The processes the controller starts get only the environment they need, and on Linux cannot read the
  controller's.** On Linux the controller makes itself non-dumpable at startup (`prctl(PR_SET_DUMPABLE, 0)`, first in
  its lifespan), and so does the Codex host bridge: a process of the same uid, such as an unsandboxed child, could
  read either's whole environment through `/proc/PID/environ`, around the allowlisted one it was given. Where the call
  fails the process logs one warning and goes on. The Universal Verifier command and autossh now get the provider
  CLIs' base names (`CLI_BASE_ENV_NAMES` and `LC_*`) instead of the controller's whole environment (the Universal
  Verifier command also gets the names in the new `HARNESS_UV_ENV_PASSTHROUGH`, and autossh keeps its own `AUTOSSH_*`
  tuning, such as `AUTOSSH_POLL`), and the regex worker gets only `SYSTEMROOT`, on Windows (the base names are listed
  in docs/deployment.md). Playwright's node driver, and every browser it launches (shadow browse's headed Chromium
  among them), get those base names plus Playwright's own `PW_*` and `PLAYWRIGHT_*`, `DEBUG`, `DEBUG_FILE` and the
  display and session-bus names (`DISPLAY`, `WAYLAND_DISPLAY`, `XAUTHORITY`, `XDG_RUNTIME_DIR`,
  `DBUS_SESSION_BUS_ADDRESS`): until now the driver got the controller's whole environment and stayed readable at
  `/proc/PID/environ` by any process of its uid. The controller confines it before each Playwright start and fails to
  start if the installed Playwright no longer has the function it confines. Tesseract, which screenshot redaction's
  OCR starts through pytesseract, gets the same base names plus `TESSDATA_PREFIX` and `OMP_*`: until now it too got
  the controller's whole environment (the provider keys among it, and the API token when it is set as
  `API_BEARER_TOKEN` or `API_BEARER_TOKENS`), readable at `/proc/PID/environ` by any process of its uid while it ran.
  The controller confines it at startup, before anything can run OCR, and fails to start if the installed pytesseract
  no longer has the module-level `environ` it replaces. Known limit: such a child still runs as the controller's uid
  and can read its files (`data/api-token`, `data/takeover-token`, the mesh and witness keys); the `cli` providers are
  such children, the bridge's Codex runs as the host user who started the bridge (who can read those files where it
  owns `./data`), and page content can prompt-inject them. The driver and the browsers it launches, like the provider
  CLIs, are ordinary processes of the controller's user: their environment holds none of the controller's own tokens
  or keys (a proxy setting that carries credentials excepted), but their memory holds page content and what is typed
  into pages, which a command one of them runs could read where the host lets a process ptrace another of the same
  user (`kernel.yama.ptrace_scope` 0). A provider CLI's key is readable by the commands it runs and by those another
  CLI runs at the same time (`/proc/PID/environ` of a dumpable process of the same user). On macOS and Windows the
  controller and the bridge do not change this, and whether a process of the same user can read their environment
  depends on the system. A Docker credential helper configured for the controller's user (`credsStore` or
  `credHelpers` in its Docker config) is run by the Docker SDK with the controller's whole environment when the
  controller pulls a session image the daemon does not have: build or pull that image ahead (compose builds it) and
  configure no credential helper for that user.
- **The repo's scripts keep their tokens out of `bash -x` output and away from proxies for a local controller.** The
  scripts' `.env` loader runs with xtrace off and restores the caller's setting, so `bash -x` no longer prints every
  `.env` value as a script loads them, and `bash -x scripts/takeover_link.sh` prints neither `TAKEOVER_TOKEN` nor
  `API_BEARER_TOKEN` (a value a script expands after loading still shows in its trace); the isolated smokes pipe the
  takeover-link response to Python instead of holding it in a variable `bash -x` would print. `bearer_curl`,
  `takeover_curl` and `doctor.sh`'s token-carrying API calls pass curl `--noproxy` for `localhost`, `127.0.0.1`, `::1`
  and the scripts' base URL host when it is another loopback address or `0.0.0.0` (`127.0.0.2`, say; `bearer_curl` and
  `takeover_curl` refuse, before any token is sent, a base URL whose host is not a plain host name or address: an IPv4
  address written another way than four dotted decimals, such as `127.2`, `0x7f.0.0.2`, `2130706434` or `0177.0.0.1`,
  a host holding anything but ASCII letters, digits, `.` and `-` (such as `%31%32%37.0.0.2`) or ending in `.`, and a
  bracketed IPv6 host other than `[::1]` that holds anything but hex digits and `:` (a zone id, or a dotted tail such
  as `[64:ff9b::127.0.0.2]`) or whose first group is empty or all zeros, which covers every IPv4-mapped form such as
  `[::ffff:127.0.0.2]`; curl normalises a host before it matches `--noproxy`, so a spelling of another loopback
  address missed the list, while a spelling of `127.0.0.1` itself was normalised to it; the host is read as curl reads
  it, a scheme only at the start of the URL and the authority ending at the first `/`, `?` or `#`, and they also
  refuse a set base URL that starts with a scheme, a colon and a slash but not with that scheme, `//` and a host, such
  as `http:///127.0.0.2:8000/` or `http:/127.0.0.2:8000/`, which curl reads as `127.0.0.2`, and one whose host is
  empty, such as `http://:8000/` (an empty bracketed host, as in `http://[]:8000/`, passes these checks and is left to
  curl); a scheme-less `localhost:8000` is still accepted), then the environment's own `no_proxy`, else `NO_PROXY`, as
  curl reads them (one that is `*` is passed alone, so every host still goes direct), the reverse-SSH smoke's bastion
  curl passes it for the bastion's own loopback names, and `scripts/smoke_download.py` sends its controller requests
  with no proxy, so a request to a loopback controller no longer hands its tokens to an `HTTP_PROXY` or `ALL_PROXY`.
  `scripts/takeover_link.sh` warns when it finds no takeover token and says what a 403 means.
- **A `.curlrc` or a proxy set in `.env` can no longer redirect the scripts' token-bearing requests.** `bearer_curl`
  and `takeover_curl` (scripts/load_env.sh), `doctor.sh`'s token-carrying API calls and the reverse-SSH smoke's
  bastion curl now run `curl -q`, so a `.curlrc` cannot add a proxy or header to a request that carries the token (the
  tokenless readiness waits still run plain `curl`), and the scripts' `.env` loader also refuses `CURL_HOME`,
  `XDG_CONFIG_HOME`, `PERL5*`, `PERLLIB`, `LANG`, `LC_*` and the proxy variables (`HTTP_PROXY`, `HTTPS_PROXY`,
  `ALL_PROXY`, `NO_PROXY` and their lower-case forms). Before, only `LC_ALL`, `LC_CTYPE`, `PERL5OPT` and `PERL5LIB` of
  these were refused. A proxy set in `.env` for the scripts must now be exported in your shell instead.
- **The Python client, the LangChain tools, the MCP bridges and `agent_eval.py` reach a controller at `localhost`, a
  loopback address or `0.0.0.0` directly, never through an environment proxy.** The Python senders of the bearer token
  no longer send it to an environment proxy when the base URL's host is `localhost` (also as `localhost.`), a loopback
  IP literal or `0.0.0.0` or `::`: the MCP stdio bridges (the `auto-browser-mcp` console script of the
  `auto-browser-client` package and the controller's `app.mcp_stdio`), `AutoBrowserClient`'s sync and async HTTP
  clients and its event stream (`stream_events`), the LangChain package's `AutoBrowserTool` (calls and `list_tools`)
  and `AutoBrowserNode`, and `scripts/agent_eval.py --execute`. urllib skips a proxy for `localhost` only when
  `no_proxy` names it, and httpx follows `HTTP_PROXY`, `http_proxy` and `ALL_PROXY` to a loopback host the same way,
  so with a proxy set and no `NO_PROXY` the `Authorization` header went to the proxy. One rule now decides for all of
  them: a host that, after one trailing dot is stripped from a name, is `localhost`, or an address that is loopback or
  unspecified (`0.0.0.0` and `::`, which a server's startup line prints and which reach this host on Linux and macOS),
  an IPv4-mapped IPv6 address such as `[::ffff:127.0.0.2]` counting as the IPv4 address it maps, is reached directly
  (the httpx clients get a transport of their own, which still reads `SSL_CERT_FILE` and `SSL_CERT_DIR`). The address
  is the IP literal, or what the platform's numeric parser (`getaddrinfo` with `AI_NUMERICHOST`, which never queries
  DNS) reads the host as, so `127.2`, `2130706434` and `0x7f000002` count as `127.0.0.2`, as they do for the socket
  layer, and a name is compared as the socket layer resolves it, after the `idna` encoding `getaddrinfo` applies and
  lowercased (`local%C2%ADhost`, with a soft hyphen, is `localhost` to the bridges); the bridges and
  `scripts/agent_eval.py` go direct when the host http.client connects to is local (an unbracketed `::1:8000` is
  `::1`, and urllib percent-decodes `%31%32%37.0.0.2` to `127.0.0.2`). They refuse the base URL as an invalid
  controller URL, before any opener is chosen and with the request sent nowhere, when another reading finds a local
  host http.client would not connect to (urllib's decoded host read as an authority, which finds `127.0.0.2` in
  `127.0.0.2%23.bad`; the host of the URL as written, which urllib sends a proxy for an `http://` URL, `127.0.0.1` in
  `x%2f@127.0.0.1`; urllib's decoded host after its last `@`, `::1` in an unbracketed `::1` without a port, which
  http.client reads as host `:`, and in `user@::1`; or the host http.client reads from that part, `::1` in
  `user@::1:8000`, whose connect host is `user@::1`), when a reading cannot parse the host (`x%5b@127.0.0.1`), or when
  the port http.client reads is not a number from 0 to 65535 (it reads `:99999` as 99999, which the socket layer can
  wrap to another port). Any other host, a `*.localhost` name included, still goes through the proxy the environment
  names. `scripts/check_sandbox_gate.py`, which only talks to `127.0.0.1`, never uses a proxy. The bridges refuse a
  URL urllib cannot read or that is not an `http://` or `https://` URL with a host (1.15.0 answered a `data:` or
  `file:` URL from the URL or the file, as if a controller had answered), and they and `scripts/agent_eval.py` one
  whose path or query holds a space or a control character, as an invalid controller URL with the request sent
  nowhere; that answer gives the reason in the bridges' own words and does not name the URL. Their answer that no
  controller is reachable names it without its userinfo, query or fragment; the error text their answers show has the
  URL's userinfo, password, query and fragment, each whole, as written or percent-decoded, replaced with `[redacted]`
  and any other `user:password@` removed (a server's error detail that quotes one another way, such as a query value
  alone, is shown as it came); a 429's `Retry-After` is shown only as a number of seconds; and the bridges no longer
  send a token holding a line break, which http.client's header error quoted whole. 1.15.0's answers echoed them all.
  `scripts/agent_eval.py --execute`, `scripts/check_sandbox_gate.py` and `scripts/smoke_download.py` now also refuse
  redirects, as the bridges do, direct or proxied: urllib's default handler copied the `Authorization` header onto a
  redirect to any origin, and a 3xx is now reported as the HTTP error each script already reports.
- **On a host shared with other users,** keep `./data` closed to them: mode 0700, or 0750 with a group only the
  operators are in. browser-node's endpoint file there (`./data/browser-profile/browser-ws-endpoint.txt`) holds the
  `ws://` URL that connects to the shared browser, and it cannot be private to one uid, since browser-node writes it
  and the controller, another uid, reads it. docs/deployment.md has the details.
- **The approval webhook can no longer be pointed at an internal address through DNS.** The approval webhook target is
  now checked after DNS: a host a browser would read as another one is refused whatever address it spells, even with
  `APPROVAL_WEBHOOK_ALLOW_PRIVATE_TARGETS` on (an IPv4 address other than four plain dotted decimals, such as
  `2130706433`, `0x7f.1`, `127.1`, `0177.0.0.1` or `0x08080808`; a percent-encoded name, or a non-ASCII one a browser
  (UTS 46) maps beyond case folding and composition, refuses, or reads differently from urllib; a backslash or a
  control character, U+0000 to U+001F); the host is then resolved (an IP literal is checked as written) and, unless
  `APPROVAL_WEBHOOK_ALLOW_PRIVATE_TARGETS` is on, refused when any answer is not a global address (loopback, private,
  link-local, unspecified, multicast, reserved and the shared `100.64.0.0/10` space among them) or is an IPv6 address
  that spells one; the request is then sent to the addresses that were checked, in the resolver's order and moving to
  the next only when one cannot be connected to, with the name kept as the `Host` header and the TLS server name, so a
  second lookup cannot return a different one. A non-ASCII host (`bücher.example`) is looked up, sent as `Host` and
  named for TLS in its IDNA form (`xn--bcher-kva.example`), as 1.15.0 did when it posted by name; a lookup that cannot
  encode the name counts as one that did not resolve. When a proxy from the environment applies to the URL
  (`HTTPS_PROXY`, `HTTP_PROXY` or `ALL_PROXY`, less `NO_PROXY`), the answers are still checked, but the request goes
  by name through the proxy, which then owns resolution: the proxy resolves the name, so its own rules decide which
  addresses the request can reach. Logs carry only `scheme://host`, never the path, query or credentials: httpx's own
  INFO line for each request, which named the whole URL, is no longer logged (the controller sets the `httpx` logger
  to WARNING, or to `LOG_LEVEL` if higher). A name that does not resolve is not posted to. A cloud metadata address
  stays refused, even with `APPROVAL_WEBHOOK_ALLOW_PRIVATE_TARGETS` on, when an IPv6 answer spells it: mapped,
  translated, compatible, NAT64's well-known `64:ff9b::/96` (its last 32 bits), the local-use `64:ff9b:1::/48` read at
  every RFC 6052 position (`/32` to `/96`), 6to4, Teredo (the client address), or an ISATAP interface id (`0:5efe` or
  `200:5efe`, then the IPv4 address) after any prefix. That check fails closed: a local-use NAT64 target whose address
  another RFC 6052 layout than the operator's reads as `169.254.x.x` is refused even with the opt-in (behind a prefix
  such as `64:ff9b:1:a9fe::/64`, every address).
- **A CDP URL's credentials no longer reach the logs, the audit or the caller, and an unreachable browser answers
  503.** `browser.cdp_attach` now logs, audits and returns the Chrome it attached to as `scheme://host:port` only. A
  CDP URL's userinfo, query and `/devtools/browser/<id>` path can be the credential for that Chrome; the attach itself
  still uses the full URL. The startup log line for `CDP_CONNECT_URL` shows it the same way. Why a connect failed (the
  first line of Playwright's error) is in the controller's log and the startup error, with the Chrome shown as
  `scheme://host:port` and any URL in that line cut the same way, never the full URL, which Playwright's error repeats
  whole in its call log; the caller of the tool or a route gets the fixed text below, not the reason. A request that
  meets a browser that cannot be reached (Chrome over CDP, the shared browser-node, or an isolated session's own
  browser) at `POST /sessions`, a fork or `POST /crons/{job_id}/trigger` answers 503 with the fixed detail "the
  browser could not be reached" instead of a 500 (CDP, or any browser at the cron trigger) or a 409 Conflict (a
  browser-node at `POST /sessions` or a fork), and an MCP call (`browser.cdp_attach`, a session it creates) answers
  the same text with the code `browser_unreachable`. A `CDP_CONNECT_URL` in which a browser could read another host
  than that log shows (a backslash or a control character, U+0000 to U+001F, anywhere in it, or a host written in a
  form a browser maps to another) now stops startup, as the tool's `cdp_url` already was refused. Whitespace around
  `CDP_CONNECT_URL` (any surrounding whitespace, Unicode spaces too, such as a trailing CR or LF from a quoted `.env`
  value or the process environment) is stripped first, so it does not stop startup, and a value of only whitespace now
  counts as unset, as an empty one does.
- **A model name can no longer be read as a CLI flag.** `provider_model` on the agent step and run requests, and the
  model the Codex host bridge passes to `codex --model`, must now match one pattern (letters, digits, `.`, `_`, `:`,
  `/`, `@`, `-`; 1 to 128 characters; starting with a letter or digit; no `..`), which a Vertex-style id such as
  `claude-3-5-sonnet@20240620` passes. The bridge answers 400 otherwise, so a model can no longer be read as a CLI
  flag. The Gemini adapter, and the curator for `CURATOR_MODEL`, also URL-quote the model they put in the request
  path.
- **A harness run id can no longer name a directory outside the runs root.** A harness `run_id` must now look like the
  ids the harness generates (1 to 120 letters, digits, `.`, `_` or `-`, starting with a letter or digit), at the tool
  boundary and again in the run store, so an id cannot name a directory outside the harness runs root.
- **The Codex path-compatibility shim now links only under the CLI home or `/home/<user>/.codex`.** The Codex
  path-compatibility shim (which links a `.codex` home named in the CLI home's `config.toml` to the real one) now
  creates a link only under the CLI home or at `/home/<user>/.codex`, never makes parent directories anywhere else,
  logs each path it refuses, leaves a path that already exists (a dangling link included) as it is, and reads the
  config and makes its links once per adapter, on the first CLI call that finds a `config.toml` it can parse, instead
  of on every CLI call. It checks where a path is before it looks at it, so a refused one such as `/root/.codex` is
  never read (for a non-root controller on Python 3.11 and 3.12 that read raised and ended the call), and a path it
  cannot check or link (a parent it may not create, a NUL byte) is logged and skipped.
- **`git add` no longer picks up secrets under `data/` or in `.env.*` files.** `.gitignore` now ignores everything
  under `data/` except the `.gitkeep` in each directory directly under it (it listed directories one by one and missed
  `data/memory`, `data/mesh` with the node identity key, `data/harness`, the proxy and cron stores), and ignores
  `.env.*` except `.env.example`.
- **The mesh and witness key and its directory are created private, and tightened when an earlier release left them
  open.** The mesh and witness private key is now created with mode 0600 from the first byte (`O_EXCL`, no
  write-then-chmod window) in an identity directory created at 0700, and on POSIX a key that is readable by group or
  others is changed to 0600 on load, through the descriptor it was opened with and with a warning, as the token files
  are (one that cannot be tightened is still loaded, with a warning that it stays readable). An identity directory an
  earlier release left open to group or others is tightened to 0700 on load when the controller owns it and it holds
  only the identity files, with one warning, and reported with a warning when it holds anything else (a
  `MESH_IDENTITY_DIR` pointed at `/data/mesh` or `/data`, whose other readers a chmod would lock out), belongs to
  another user or keeps its mode after the chmod (a mount that does not keep modes). The witness signer's key
  directory goes through the same check.
- **A logged `Settings` object no longer carries secrets.** Every secret `Settings` field (the auth-state encryption
  key, the witness remote key, every provider API key, the approval webhook secret, the default proxy password, the
  share-link secret) is now left out of `repr()`, so a logged `Settings` object no longer carries it. So are the URL
  fields that can carry a credential in their userinfo, path or query: `APPROVAL_WEBHOOK_URL`, `REDIS_URL`,
  `CDP_CONNECT_URL`, `BROWSER_WS_ENDPOINT`, `DEFAULT_PROXY_SERVER`, `TAKEOVER_URL`, `WITNESS_REMOTE_URL` and every
  provider's `*_BASE_URL`.
- **Shadow browse is refused when sessions are isolated.** `browser.enable_shadow_browse` is now refused under
  `SESSION_ISOLATION_MODE=docker_ephemeral`: its headed Chromium runs in the controller's own process tree, outside
  the per-session container isolation. It is still started without the `MAX_SESSIONS` check, but an open shadow
  session counts toward the limit, so it takes a slot from later creates and forks.
- **A session tunnel no longer leaves the bastion's details on disk or in session summaries.** A session tunnel's
  metadata (`<session>.json`) and autossh log (`<session>.log`) under `ISOLATED_TUNNEL_INFO_ROOT` are now deleted when
  it is released, and when its provision gives up (autossh did not start, exited early, was cancelled, or no port was
  left; also when a metadata write (the first, or the one that marks the tunnel active) or the log open fails, or the
  error-status write does, which is then logged while the original error is raised: on an early exit autossh's own
  message, or its exit code when it printed nothing); the metadata named the bastion and its user, and the log (whose
  tail the metadata's `error` also carried) holds autossh's and ssh's own messages, which can name the key path. The
  tunnel block in `remote_access.session_tunnel` (a session's `remote_access` in its summary) no longer carries
  `ssh_host`, `ssh_port`, `ssh_user`, `info_path` or `log_path` (a session the controller no longer holds is answered
  from its stored record, so one recorded before the upgrade still shows them), and its `error` is a short code
  (`autossh_exited`, `autossh_start_failed`, `provision_cancelled`, `provision_failed`) instead of autossh's stderr,
  which is logged by the controller.
- **The takeover URL no longer goes into a session's action log.** `browser.request_human_takeover` no longer writes
  the takeover URL and the remote-access block to the session's `actions.jsonl` (served under `/artifacts` to the
  session's users): the line keeps the reason and the session, without `takeover_url` or `remote_access`. The tool's
  own result still carries them, as before.
- **The remote-access report passes on only the tunnel fields it validated.** The `tunnel` block of the remote-access
  report (`GET /remote-access`, a session's `remote_access.tunnel`, or `remote_access.shared_tunnel` for an isolated
  session) now carries only `status`, `updated_at`, `public_takeover_url`, `public_api_url` and `stale_after_seconds`
  from the reverse-ssh sidecar file, not the whole file (the bastion, its port and user, the access mode, the bind
  address and the remote ports); a session the controller no longer holds is answered from its stored record, so one
  recorded before the upgrade still shows the whole file's fields. A file that is not a JSON object is reported as
  unreadable, a `stale_after_seconds` that does not read as a positive finite number (a numeric string such as `"90"`
  reads as one, a boolean does not; one too large for a float included) falls back to
  `REMOTE_ACCESS_STALE_AFTER_SECONDS` (1.15.0 raised on a non-numeric string, a list or object, or an integer too
  large for a float, took `true` as one second, and used NaN, an infinity or a negative number as read), an
  `updated_at` that cannot be read or converted to UTC (`0001-01-01T00:00:00+01:00`) falls back to the file's
  modification time, and a public URL that is not a string is ignored. The `tunnel` block passes the file's fields
  only as validated: the `stale_after_seconds` in use, `updated_at` only when it reads as a timestamp (then in UTC),
  and `status` and a public URL only when they are a non-empty string, so a `status` or `updated_at` that is NaN, a
  list or an object is now left out of the block (before, `GET /remote-access` and `browser.get_remote_access` passed
  a list or object on as it was and wrote a NaN as `null`; neither answered a 500).
- **The unauthenticated mesh endpoint caps the body it reads.** `POST /mesh/receive`, which takes no bearer token, now
  reads at most `MESH_MAX_BODY_BYTES` (new, default 1 MiB): a body with no `Content-Length` (however small: a peer
  must send one, and the `413` says so), a larger one, or one that streams past the cap gets `413` before anything is
  parsed, and an uninitialised mesh answers `503` before the body is read. A malformed envelope is `422` as before.

### Fixed

- **Closing a session finishes its teardown even when the caller goes away, and says which steps failed.**
  `close_session` (`DELETE /sessions/{id}`) now runs its whole teardown as one task that a cancelled caller does not
  stop, from the wait for a busy session's lock (which can close its browser context) to the last record (a shutdown,
  or a cancel of the task that awaited the close, used to leave the audit event, the witness receipt and the stored
  record unwritten), and says when a step failed: the answer's `closed` stays true (the session is unregistered either
  way, so its `MAX_SESSIONS` slot is free), the new `teardown` is `partial` (`complete` when every step succeeded),
  `failed_steps` names the steps that failed (trace stop, tunnel release, browser context, isolated browser, isolated
  runtime), and the `session_closed` audit event and witness receipt carry status `partial` and those names instead of
  `ok`.
- **A closed session can no longer be recorded as active again.** A late background write of a session's record can no
  longer put a closed session back to active: the active write is skipped when the session is no longer registered
  (checked before and after the summary is built), and the session store refuses to overwrite a stored `closed` record
  with any other status (an `interrupted` write replaced it and lost its `close_reason`), a guard that reads the file
  copy, which every write updates first; a stored record it cannot parse (a corrupt file) is replaced by the next
  write, unless Redis is the primary store and holds a readable `closed` copy (then the write is refused, and a Redis
  read that fails otherwise, such as a lost connection, skips it), and one it cannot read (an I/O error, which could
  hide a closed record) skips that non-closed write for the next one to retry, each logged with the session id;
  neither fails the action whose state the write mirrors, the check never refuses a `closed` write, and a close (or a
  failed create's rollback) writes its `closed` record over one it cannot parse. The store makes one write at a time
  per session, from that check through the file and Redis copies, and a cancelled write finishes before the next one
  for that session starts, so the guard holds within one controller process; two processes sharing a store are not
  covered. Writes for different sessions do not wait for each other.
- **A failed session create cleans up after itself.** A `create_session` that fails no longer leaves its artifact,
  auth and upload directories behind or an `active` record in the session store: the directories are made only after
  the checks that need no browser (the arguments, the start URL, the session cap, the proxy persona, the auth profile
  or state and the memory profile), removed again by the rollback (in a worker thread, so a large tree does not stall
  other requests, and each on its own: one whose removal or check fails is logged with its error, the rest of its tree
  is still removed, and the rest of the rollback goes on), and a record the create had already written is marked
  `closed` (reason `create_failed`). The whole rollback (the tunnel and isolated runtime releases, the context and
  browser closes, the directories and the record) runs to completion when the task awaiting it is cancelled during it,
  then the cancel is raised. The create-failed hook, the tunnel release, the context close, the isolated browser's
  close and the runtime release are each bounded as `close_session`'s teardown steps are (30 seconds, then logged and
  passed), so a context close or runtime release that never returns no longer holds the rest of the rollback or its
  caller; the directory removal and the record close are not bounded. When the controller itself stops, every task
  left is cancelled, the rollback's own included, and the next start marks such a record `interrupted`.
- **A session tunnel's release no longer hangs on an autossh that never exits.** Releasing an isolated session's
  tunnel (a close, or a failed create's rollback) now waits at most 5 seconds for autossh to exit after `SIGKILL`, as
  it already did after the terminate, then logs a warning naming the session and the process id and finishes the
  teardown: an autossh that never exited (stuck in uninterruptible I/O) held the close or the rollback for ever. An
  autossh already gone when it is terminated or killed (it exited while the first wait timed out, so `kill()` raised
  `ProcessLookupError`) no longer stops the teardown before it frees the remote port, forgets the tunnel, closes its
  log and removes its files, and a log close that fails (a flush on a full disk) is logged with the session id while
  both files are still removed.
- **A failed or cancelled shadow browse cleans up after itself.** A shadow browse that fails or is cancelled after its
  Chromium started no longer leaves that browser running, the shadow's artifact, auth and upload directories on disk,
  or an `active` record in the session store (a record already written is marked `closed` with reason `create_failed`,
  as a failed `create_session`'s is): the rollback now also runs on a cancel, and runs to completion when the caller
  is cancelled during it, as `create_session`'s does, and the directories are made only once the browser is up.
- **`MAX_SESSIONS` now holds when two creates race.** Two session creates that both passed the `MAX_SESSIONS` check
  while one was still reading its storage state or memory profile no longer both start: the limit is checked again
  right before a create reserves its slot, with no await in between.
- **A session on a blank, `data:` or browser error page can be forked.** Forking a session that sits on `about:blank`
  or a `data:` page no longer fails with a 403, nor one on Chrome's error page (`chrome-error://chromewebdata/`) with
  a 400 asking for `start_url`: with no `start_url` named, the fork starts on a blank page with the source's cookies,
  and the audit records no start URL. Such a page is still judged first when no `start_url` is named: one the page
  checks refuse (a refused page, or one that could not be judged) answers the 403, a refused about:blank page
  included.
- **A fork keeps its source's proxy persona, User-Agent, protection mode and TOTP settings.** A forked session now
  keeps the source's proxy persona, User-Agent, protection mode and TOTP secret and hosts, as `create_session` would
  have set them (the fork used the deployment defaults before). `POST /sessions/{id}/fork` and `browser.fork_session`
  take optional `proxy_persona`, `user_agent` and `protection_mode`; a value named there wins. A source created with a
  raw request proxy (`proxy_server`) stored no proxy to carry, so its fork gets the default. The User-Agent carried is
  the one the source's context was built with, so under `STEALTH_ENABLED=true` a source created without one gives its
  fork the same pool entry it drew instead of a second random draw. A fork whose proxy persona file cannot be read
  answers 503 with the fixed text, as `POST /sessions` does (it answered 409 Conflict).
- **An auth state that cannot be decrypted answers 422 with a fixed text.** `POST /sessions` with an auth profile or
  `storage_state_path` that cannot be decrypted (wrong or missing `AUTH_STATE_ENCRYPTION_KEY`, or a corrupt file) now
  answers 422 "wrong or missing AUTH_STATE_ENCRYPTION_KEY, or the file is corrupt" instead of a 409 Conflict (no key),
  a 500 (a wrong key, a damaged ciphertext, or JSON of another shape), or a 400 or 404 (a file that is not JSON, or
  JSON with no ciphertext). `POST /sessions/{session_id}/fork` answers the same 422 when the fork's own stored state
  cannot be read back, where 1.15.0 answered as `POST /sessions` did (409 Conflict with no key, otherwise a 500, 400
  or 404).
- **The cron trigger answers the session cap with 409 and an unreadable auth state with 422, not 500.**
  `POST /crons/{job_id}/trigger` answers a run whose session meets the session cap with 409 and an unreadable
  encrypted auth state with 422, as `POST /sessions` does; both were a bare 500 there (an auth state file that is not
  JSON, or JSON with no ciphertext, was a 400 or a 404). The 422 carries the same detail; the 409's is a fixed text
  that names no session, since the cap's own text (the one `POST /sessions` answers with) would name the job owner's
  live session ids, and the trigger checks only the job's webhook key, which another operator may hold.
- **Encrypting auth state no longer leaves the plaintext copy behind.** An encrypted auth-state save now removes the
  plaintext state file it replaces (best-effort: one that cannot be removed, a directory or a Windows lock, logs a
  warning naming it and the save still succeeds), and loading a plaintext state while `AUTH_STATE_ENCRYPTION_KEY` is
  set logs a warning.
- **Closing the active tab no longer moves the session to a refused tab.** When the active tab closes, the session no
  longer moves to a tab that `ALLOWED_HOSTS` refuses while an allowed one is left: `browser.close_tab` takes the
  allowed tab nearest the closed one (the earlier of two equally near), a page that closes itself leaves the session
  on the last allowed tab, and only when every remaining tab is refused does the old choice stand.
- **A `nan` or infinite float setting now stops startup.** A `nan` or infinite value in any float setting
  (`ARTIFACT_RETENTION_HOURS=nan` swept every artifact outside a live session's directories, however new, on the next
  cleanup) now stops startup with an error naming the setting. Zero and negative retention still mean "keep forever".
- **An isolated session's files are kept when its container may still be running.** Releasing an isolated session no
  longer takes an unreachable Docker daemon (or any Docker error other than "not found") for a gone container, and no
  longer goes on as if released after a container removal that failed (any error but "not found", which means gone):
  after a failed removal it still releases the session network (force-disconnecting that container from it); either
  way it then fails: `close_session` reports it in `failed_steps` (the audit event and receipt say partial), and the
  session's profile and downloads directories are kept instead of being deleted under a container that may still be
  running (after a failed removal, with a warning naming the directory that holds them). A provision that fails before
  it returns (the container did not start, the session network could not be joined) does the same: when its rollback
  cannot remove the container, or cannot look it up (an unreachable daemon: whether one was created is then unknown),
  the directories stay, with a warning that says which, instead of being emptied; both failures are now warnings with
  the daemon's reason (1.15.0 logged a failed lookup not at all, reading it as no container, and a failed removal only
  at DEBUG). A rollback that releases after a failed provision or connect logs a failed release and raises the
  original error.
- **The sandbox refusal no longer claims the container was removed.** The `BROWSER_SANDBOX=on` refusal of an isolated
  session no longer ends "Its container was removed.": it was written before the rollback ran, so it was wrong when
  that removal failed and under `ISOLATED_BROWSER_KEEP_CONTAINERS`, which only stops the container.
- **Isolated sessions created at once check the Docker API version once.** Two isolated sessions created at once now
  read the Docker daemon's API version once and log the "GwPriority is not honoured" warning once; both were
  unsynchronised across the provisioning threads.
- **Local-only takeover URLs are recognised everywhere, and the tunnel's bind address is checked strictly.** One
  helper (`is_local_only_host`, next to `is_loopback_host`) now decides whether a takeover URL names only this
  machine, for both the per-session remote-access report and the production "TAKEOVER_URL is still local-only"
  warning. Before, each kept its own literal list that missed `127.0.0.2`, `*.localhost` and `[::ffff:127.0.0.1]`, so
  a session on such a URL was not offered an isolated tunnel and the startup warning was skipped. The isolated
  tunnel's remote bind address (`ISOLATED_TUNNEL_REMOTE_BIND_ADDRESS`) has its own strict check: a bare host or IP
  only, `localhost` or any address that reads as loopback (another loopback address such as `127.0.0.2` included);
  `0.0.0.0` stays refused there without `unsafe-public`. A value with a port or surrounding spaces (`localhost:22`,
  `[::1]:22`, ` 127.0.0.1 `) went into the `-R` spec as it was, which ssh then refused or read as another bind, and an
  empty one binds every interface: each now stops startup with a clear error. An IPv6 literal, bare (`::1`) or in
  ssh's brackets without a port (`[::1]`), is accepted and goes into the spec in brackets, as ssh needs
  (`[::1]:16181:127.0.0.1:6080`; the bare `::1:16181:...` is a spec ssh refuses). Any other bare host in brackets
  (`[127.0.0.1]`, `[localhost]`, `[203.0.113.5]`, which ssh parses too) is unbracketed and judged as its bare
  spelling.
- **A session tunnel that cannot start now fails at once instead of trying every port.** An isolated session tunnel
  whose autossh exits early for a reason other than a taken remote port (a refused key, an unreachable bastion) now
  fails the provision at once with that message instead of retrying every port in
  `ISOLATED_TUNNEL_REMOTE_PORT_START`..`END`, each after a full `ISOLATED_TUNNEL_STARTUP_GRACE_SECONDS`; "remote port
  forwarding failed" and "address already in use" still move on to the next port.
- **noVNC now accepts the takeover URL an isolated session hands out through its tunnel.** With
  `ISOLATED_TUNNEL_ENABLED=true`, an isolated session's noVNC now also admits the tunnel's public host
  (`ISOLATED_TUNNEL_PUBLIC_HOST`, else `ISOLATED_TUNNEL_HOST`) as a page host: its `NOVNC_ALLOWED_HOSTS` held only
  `ISOLATED_TAKEOVER_HOST`, so the takeover URL a session hands out through its tunnel was refused by noVNC's own
  Origin/Host guard.
- **A run with `max_attempts` below the contract's budget can now converge.** A convergence run started with
  `max_attempts` below the contract's budget now needs that many consecutive passes at most: the threshold followed
  the contract's budget, so `max_attempts=1` on a budget of 5 could never converge.
- **A timeout inside an attempt no longer reads as a spent wall-clock budget.** A convergence run is `over_budget`
  only when `max_wall_seconds` actually ran out: a `TimeoutError` raised inside an attempt or the verifier (an
  orchestrator or verifier-command timeout) with budget left now ends the run as `failed` (the note reads "Harness
  attempt failed: TimeoutError" and the decision reason "attempt <n> failed"), instead of claiming the wall-clock
  budget was spent.
- **Real harness attempts are no longer marked simulated.** A harness attempt driven by a real orchestrator session no
  longer records its `model_decision` event as `simulated: true`; only the mock attempt does.
- **Cancelled, crashed and interrupted harness runs no longer stay `running`.** A convergence run that is cancelled
  (or crashes) is no longer left `running` forever: it is saved as `cancelled` (or `failed`) with a note. At startup,
  before requests are served, every run an earlier process left `running` is marked `interrupted`, told apart by a
  generation id each process writes on the runs it creates (not by a start time, which a clock stepped back across the
  restart defeated); a run the current process is driving is never touched, and a record that cannot be rewritten is
  logged and left as it is rather than stopping the harness from starting. `harness.list_runs` accepts both states as
  its `status` filter.
- **Staging a skill candidate is atomic, and a kill mid-stage is settled at the next start.** Staging a harness skill
  candidate now builds and signs it in a `.tmp-*` directory beside the final one and renames it into place, so a
  signer failure no longer leaves unsigned `SKILL.md`, `helper.py` and `test_skill.py` files behind, and the run is
  saved as `failed` with the reason instead of staying `converged` with no candidate. Re-staging over an earlier
  candidate takes two renames (the old one aside, the new one in); a kill between them, or during a build, is settled
  at the next start, before the prune: the earlier candidate is renamed back when nothing replaced it, unplaced builds
  are removed, and a run left `converged` with no candidate gets the candidate staged for its contract and last
  attempt's trace (a kill after the build was in place, before the run was saved), or is marked `failed` when none
  matches. An aside a kill left half removed (its `candidate.json` gone), which cannot be restored, is removed when
  its `envelope.json` (a signed one's payload included) or `provenance.json` names a candidate that is in place, or
  when it holds nothing but a staged candidate's files (empty included), instead of being warned about at every start;
  one holding anything else is still left, with a warning.
- **A contract can no longer change the `SKILL.md` a reviewer reads.** A staged skill's `SKILL.md` renders the
  contract's goal, precondition and postcondition values and the verifier notes as single-line code spans (with a
  fence longer than any backtick run inside), so a goal holding a heading, HTML, a link or a code fence can no longer
  change the document a reviewer reads before promotion.
- **A pathological `url_matches` pattern is refused as invalid.** A `url_matches` condition whose pattern is nested
  too deeply or repeats too many times (`RecursionError` or `OverflowError` from `re.compile`) is now refused as an
  invalid regex like any other, instead of escaping the contract validator as an unhandled error.
- **An attempt trace edited on disk is refused.** `harness.get_trace` now refuses a stored attempt trace whose
  observation, network entries or extracted data were edited on disk (`TraceIntegrityError`): each attempt records the
  trace's hash when it is written, and the read compares it. The hash chain alone covered only the events. A run
  recorded before this release has no hash and is read as before.
- **The harness's disk use can now be bounded.** The convergence harness can now be bounded: `HARNESS_RETENTION_DAYS`
  removes run directories and staged candidates not touched for that long, at startup and in each maintenance sweep
  (never a run the process is driving, and never a candidate re-staged between the age check and the removal: the two
  hold one lock against staging's rename, taken for staged entries only, so removing a run directory does not hold up
  a stage; listing runs skips one removed while it sorts, and one it cannot stat, with a warning naming it; the prune,
  too, warns about an entry it cannot read, its type included, and goes on to the rest). The default, `0`, keeps
  everything, so an upgrade deletes nothing (staging holds a candidate's only copy); 30 suits a shared or long-running
  controller. `HARNESS_MAX_RUNS_PER_OPERATOR` (default `0`, no cap; set it when several operators share one
  controller) refuses a new run once the verified operator has that many stored or starting (admissions run one at a
  time; the stored runs are read in a worker thread holding no lock, so neither the event loop nor a run ending waits
  for the scan, and a start cancelled during it holds no place); runs with no verified operator share one count.
- **The harness's forbidden-state checks look at where the browser is and match whole words.** The harness's
  `login_redirect` forbidden state now looks at where the browser is, not what the page says: a URL path segment, in
  any case, of `login`, `log-in`, `log_in`, `logon`, `signin`, `sign-in`, `sign_in`, `auth`, `authorize`, `wp-login`
  (WordPress), `ServiceLogin` (Google), `login-actions` (Keycloak) or `signin-oidc` (ASP.NET Core) (path parameters
  such as `;jsessionid=...` aside, and an app's hash route such as `#/login` read as a path; `payment_screen` reads
  paths the same way), a host whose first label is one of those or `sso` (`login.microsoftonline.com`,
  `sso.example.com`), a 401 or 403 in an observation's `status_code`, `http_status` or `status` (the controller's own
  observations carry none, so in a live run a 401 or 403 page counts only by its URL), or the caller's value inside
  the URL. A marketing page that offers "sign in" or mentions "authenticate" no longer fails a run. `payment_screen`
  and `captcha_screen` match their built-in words and phrases whole (`credit card`, `card number`, `payment method`,
  ...; the bare word `payment` no longer counts, a `/payment` path does), so "accredit cards" or "captchaless" are not
  hits; a `-` ends a word for both, and for `captcha_screen` a `_` or a camelCase hump does too, so names in page code
  such as `captcha_image`, `captchaToken` or `reCaptcha` count, as do the widgets' `grecaptcha` and `hcaptcha`. The
  caller's own `value` still matches as a case-insensitive substring, as before, so a path such as `/billing` does.
  These are heuristics with known false hits: a page-code flag such as `captcha_enabled`, and an API path such as
  `/payments/1/authorize` (read as a login page).
- **The uv verifier's output is capped, and a kill reaches the processes it started.** The harness's
  `HARNESS_UV_COMMAND` verifier reads its stdout with a 1 MiB cap (it used to buffer all of it): a command that writes
  more is killed and the verification is `unverified`. Its stderr keeps the first 4 KiB, even when one read crosses
  that, so a failure's notes still carry the start of the command's own message. On POSIX the command now runs in its
  own process group, and a kill (past the cap, at its timeout, or when the caller gives up) reaches the processes it
  started, not only the command itself (on Windows only the command itself is killed); its pipes are then drained,
  discarding, for at most 5 seconds instead of read to their end with no cap or timeout, which a descendant holding
  one could hang. A descendant that calls `setsid` leaves the group and is not killed. The docs now say that during a
  run the command receives the full contract and the attempt's trace on stdin, its final observation as the page gave
  it (only secret-named keys, and a `text` or `text_preview` beside a truthy `sensitive` or `text_redacted` flag,
  redacted; not the PII and URL-token scrubbing of what is stored), and that a drift check (`harness.check_drift`,
  `harness.check_all_drifts`) sends it the candidate's stored trace, which is scrubbed, with the contract's expected
  text scrubbed to match.
- **A failing scrubber can no longer make a drift check pass.** A drift check whose expected-text scrubber fails keeps
  a `url_contains` expectation as written: a failing URL scrubber hands back the value up to its first `?` or `#`, the
  empty string for a `url_contains` value that starts with `?` or `#` and `/` for one that starts with `/?` or `/#`,
  and every URL contains the first, every `http://` or `https://` URL the second. A scrubber that raises is reported
  `unverified` with the exception type instead of failing the call. A URL inside a `text_contains` or `dom_contains`
  expectation whose query or fragment a failing scrub dropped is kept as written too, instead of shrinking to its
  path; one inside a `network_response_shape` or `extracted_data_schema` value still shrinks to its path.
- **The harness trace no longer hides a site's own data.** The harness trace no longer blanks the `value`, `label` and
  `username` of a dict in page data (an observation or extracted data) just because the site's own data carries a
  `sensitive` or `text_redacted` key: that hiding applies to an action's own event payload only, and stops at the page
  data the action event carries (its `observation` and the execution's `before` and `after`), so a row there keeps
  what the same row keeps in `final_observation`. A sensitive `select_option`'s execution `target` still hides its
  `value` and `label`; its `index`, like the decision's, is kept. A `text` or `text_preview` beside such a key is
  still hidden everywhere.
- **Scrubbing a quoted URL keeps the closing quote.** A URL the harness trace scrubs out of quoted text now ends
  before the closing quote when `.`, `!` or `?` and then a space or the end follow it
  (`see 'https://site/a?token=...'.` lost its quote and full stop); an apostrophe inside a URL (`?q=o'neil`) is still
  part of it.
- **The most specific mesh grant wins.** A mesh peer's most specific matching grant now applies, not the first one in
  `peers.json`: an exact capability beats a wildcard, a longer wildcard prefix beats a shorter one, and ties go to the
  entry listed first. A broad `tool:*` listed early no longer shadows a stricter grant for one tool listed later.
  `docs/mesh.md` also states that `url_allowlist` covers the request's URL arguments only, not redirects or later
  navigation.
- **Mesh replay protection no longer forgets a nonce early, after a restart or when its cache is full.** Mesh replay
  protection no longer depends on a size-evicted, memory-only nonce cache alone: a nonce now expires once the highest
  wall time seen is more than `MESH_TIMESTAMP_WINDOW` past its envelope's timestamp (a clock stepped back does not
  free it), and `/mesh/receive` refuses an envelope stamped before the controller started or within one window after
  it, since the last process accepted envelopes stamped up to one window ahead (so one it could have run cannot be
  replayed after a restart, unless the clock stepped back across it: by more than a window, those the last process ran
  stamped later than the step minus one window before the restart (all of them once the step reaches how long it ran,
  or, after an upgrade from 1.15.0, which refused nothing at startup, how long it ran plus two windows); by less,
  those it accepted stamped more than the window minus the step after the restart; the high-water mark below is kept
  in memory only). After lowering `MESH_TIMESTAMP_WINDOW`, a restart is safe once the old window has passed since the
  last envelope was accepted (or restart first with the old value and lower it after that long): the check assumes the
  last process ran with no larger window. The cost is about one window, 30 s by default, of `403` refusals after each
  start, which a sender's retry with a new envelope passes once that window is over. The timestamp window is checked
  against that same high-water mark, not the raw clock, so an envelope whose nonce has expired cannot come back inside
  the window when the clock steps back; a peer's reply to this node's own delegation request is checked the same way,
  and a reply whose request id is not the request's is refused. The cost: after a large backward step of the clock,
  fresh envelopes are refused until it catches up (for about the step minus the window). The 10,000-nonce cap no
  longer evicts a nonce still inside its window (an envelope accepted, then 10,000 others inside its window, and it
  ran again): at the cap every expired nonce goes, and if none has, the new envelope is refused with `503` ("mesh
  replay cache is full; retry later") and not recorded, so the cap bounds how many nonces are remembered at once, and
  nothing remembered is dropped before it expires; a reply that finds the cache full fails the delegation. The limit:
  a nonce is recorded once the envelope's signature checks out, before the request is decoded or granted, so
  registered peers that get 10,000 signed envelopes through inside a window fill the cache, and every peer is refused
  (`503`) until they expire (`/mesh/receive` takes no bearer token, so the request rate limit, on by default at 120
  requests a minute, counts it per client address; since a nonce is kept for up to two windows, one address can hold
  about four times as many nonces as the window has seconds (120 at the default 30-second `MESH_TIMESTAMP_WINDOW`), so
  alone it cannot fill the cache unless that limit is raised or off or the window is about 2,500 seconds or more; when
  the controller serves without a token (`API_ALLOW_TOKENLESS_LOOPBACK`), the limit counts each `Authorization` or
  `X-Operator-Id` value apart, so a sender that varies one is not limited).
- **The Codex host bridge can no longer be tied up by slow clients or runaway Codex runs.** The Codex host bridge
  reads a request body within 60 seconds in total (a client trickling a byte every 29 s used to hold a handler thread
  indefinitely; it now gets 408) and the request line and headers within 30 seconds in total (past that it closes the
  connection; a request line cut off that way no longer ends in a broken-pipe traceback), runs at most two Codex
  decisions at once (a third waits 2 s, then gets 503), serves at most 32 connections at once (one more is answered
  503 and closed at once; each held a thread, with no limit), and on a Codex timeout kills Codex's whole process
  group, not only the direct child, then drains its pipes for at most 3 s and waits at most 3 s more (a descendant
  that left the group with `setsid` and kept stdout open used to hold the request, and its decision slot, for as long
  as it ran; the reply stays 504). Stopping the bridge (Ctrl+C or SIGTERM) kills the Codex runs still in flight the
  same way, skipping only a run the handler has already reaped (a Codex that exited while its children hold its pipes
  is still signalled, so they are killed too). Codex now runs in its own session, so the terminal's Ctrl+C no longer
  reaches it and the shutdown sweep kills it instead (in 1.15.0 a SIGTERM to the bridge left it running, orphaned).
- **The Codex host bridge answers errors with fixed texts and logs the detail itself.** The Codex host bridge answers
  a request body that is not UTF-8 with 400 and a fixed message instead of a 500 carrying the exception text, answers
  any other unexpected error with a fixed `internal error` and logs the detail on the bridge side, and no longer
  returns Codex's stderr to the controller on success (it logs it instead; the controller never read that field). A
  Codex run that exits nonzero is answered 502 with the fixed message `codex exited with <code>; see the bridge log`
  instead of up to 4,000 characters of Codex's stderr or stdout (host paths, possibly a token); the bridge logs that
  output (stderr, or stdout when stderr is empty), or the exit code when Codex printed nothing.
- **The Codex host bridge no longer deletes what it finds at its socket path.** The Codex host bridge now removes only
  a stale socket at `--socket-path`: a regular file, directory or symlink there stops it with a message instead of
  being deleted, as does a socket another bridge is listening on (it connects first, and removes the socket only when
  the connection is refused; any other connect failure but a timeout or a full backlog, such as another uid's 0600
  socket, stops it with "cannot tell whether a bridge is listening on <path>"), a path too long for a unix socket is
  refused with its length, and the socket is set to 0600 explicitly after binding. On POSIX each bridge holds an
  exclusive lock on `<socket-path>.lock` (created 0600, left in place) for its whole life, taken before that check, so
  a second bridge on the same path stops at startup with "another bridge is running on <path>" instead of racing the
  first one's probe, a lock file it cannot open (a symlink, or another uid's) or cannot lock (`ENOLCK`, or a
  filesystem without locks) stops it with a message naming that file, and at shutdown a bridge checks, just before
  removing the socket, that the path still names the one it bound, which keeps it from removing a socket a later
  bridge bound there, but not one a process that ignores the lock puts there between the check and the removal.
- **Loading a large multi-line `.env` value is no longer quadratic.** The scripts' `.env` loader no longer re-parses a
  whole multi-line quoted value for every added line: only a line that holds the opening quote character can close it,
  so a PEM-sized value is no longer re-parsed on every line.
- **`.env` no longer overrides a variable a script declared.** The scripts' `.env` loader no longer overwrites a
  variable the calling script declared without a value (`local x`, `declare x`): it read such a name as unset and let
  `.env` set it.
- **`bootstrap_cli_auth.sh` refuses a `CLI_HOME` that climbs out with `..`.** `scripts/bootstrap_cli_auth.sh` now
  refuses a `CLI_HOME` with a `..` component (`/data/../etc` matched `/data/*`).
- **`agent_eval.py` takes its token from the environment, not the command line.** `scripts/agent_eval.py --execute`
  reads the controller token from `AUTO_BROWSER_TOKEN`; `--bearer-token` still works but is deprecated, warns, and is
  documented as visible to every local user in the process list.

### Changed

- **Mesh and curator settings are read like every other setting, and a bad value stops startup.** `MESH_ENABLED`,
  `MESH_IDENTITY_DIR`, `MESH_PEERS_PATH`, `MESH_TIMESTAMP_WINDOW`, `CURATOR_PROVIDER` and `CURATOR_MODEL` are now
  `Settings` fields, read from the controller's settings rather than from `os.environ` at startup. The names and
  defaults are unchanged; `MESH_ENABLED` now takes any boolean spelling pydantic accepts (not only `true`), and an
  unparseable `MESH_ENABLED` or `MESH_TIMESTAMP_WINDOW`, an empty one included (`MESH_ENABLED=`), stops startup
  (before, any `MESH_ENABLED` other than `true`, in any letter case, meant off). The harness settings lost their
  redundant environment fallbacks.
- **Logs no longer carry the full URL of every outgoing request.** httpx's per-request `HTTP Request:` INFO lines are
  no longer logged, at any `LOG_LEVEL` and for every client (the approval webhook, the providers, the curator): each
  named its URL whole, userinfo, path and query included. httpx's warnings and errors still are.
- **The GwPriority warning comes once, at the first isolated provision, and says what goes wrong.** The GwPriority
  warning, now starting "GwPriority is not honoured", is logged once at the first isolated provision on a daemon
  without GwPriority support (not at startup), whatever the network names: its check compares names only, and the
  gateway and the published port can move anyway. When the session network's name sorts before the controller's, it
  also names that order problem. It also covers a client that speaks an API version below 1.48.
- **The drift tools say what they check.** `harness.check_drift` and `harness.check_all_drifts` now say what they do:
  they re-verify a staged candidate's stored contract and trace and cannot detect a site change.
  `docs/convergence-harness.md` says the same.
- **`node_meta.json` is a consistency check, not a tamper check.** The mesh identity's `node_meta.json` check no
  longer claims to detect tampering: the file sits beside the key, so anyone who can replace the key can replace it.
  It stays as a consistency check, and a mismatch now says "stored node_id does not match the key (corrupt or mixed
  identity directory)".
- **Mesh `require_approval` is deprecated.** No approval handler is wired, so a grant that sets it always answered
  `approval_required` and its capability could never run. Loading such a grant now logs a `mesh.peers:` warning saying
  so, the field is still parsed (an existing peers file stays valid), and the docs example no longer shows it.
- **`TYPING_DELAY_MS` is gone; nothing read it.** `TYPING_DELAY_MS` is removed from the settings, `.env.example` and
  `docker-compose.yml`: no release ever read it (typing pacing is `HUMAN_TYPING_MIN_DELAY_MS` and
  `HUMAN_TYPING_MAX_DELAY_MS`). An old env file that still sets it is ignored.
- **Known limit: a `takeover` step the agent loop guard adds shows the page before the last action.** The `takeover`
  step the agent loop guard appends to an agent run carries the previous step's observation (the page as it was before
  that step's action), not a fresh one; the harness trace ignores it when it picks the run's final observation.
- **The controller pins pydantic 2.14.2 and typing-inspection 0.4.4.** `pydantic` is pinned to 2.14.2 (which pins
  `pydantic-core` 2.50.2), `typing-inspection` to 0.4.4 and `click`, which uvicorn needs, to 8.5.0. Their newer
  releases (pydantic 2.14.3, pydantic-core 2.50.4 and typing-inspection 0.4.5, which the 1.15.0 image carried, and
  click 8.5.1) were uploaded on November 4, 5 and 6, under 72 hours before this release was built; pydantic 2.14.2 is
  outside the affected range of every pydantic advisory, and OSV lists none for click 8.5.0.

## [1.15.0] — 2026-11-05

A security and correctness release over 1.14.1, from an internal review of the whole controller and of this release's
own fixes. Read the upgrade notes first: provider CLIs now get a fixed environment and need a usable `CLI_HOME`, a
misspelled `SESSION_ISOLATION_MODE` stops startup, an unreadable proxy persona file or cron store answers 503, and the
repo's scripts read `.env` literally. On Linux with per-session networks, the fix that keeps the controller's
published port in place when it joins a session network needs Docker Engine 28 or later (older engines get a warning).
The controller and browser-node images change; the LangChain package's `crewai` extra now installs `langchain-core`;
the client and the MCP bridge packages change only in version.

### Upgrade notes

- **A misspelled `SESSION_ISOLATION_MODE` now stops the controller from starting.** It used to fall back to the shared
  browser without a word. Only `shared_browser_node` and `docker_ephemeral` are accepted; surrounding spaces and
  capital letters are forgiven, but `docker-ephemeral` or `dockerephemeral` are errors.
- **A provider CLI (`claude`, `codex`, `gemini`) now gets only a fixed set of environment variables.** If your CLI
  needs one that is not in the set, name it in the new `CLI_PROVIDER_ENV_PASSTHROUGH` setting (comma-separated
  variable names, empty by default). The set is the operating-system basics (`PATH`, `HOME`, `TEMP`, `LANG`, `LC_*`,
  proxy and certificate variables) plus that provider's own key, endpoint and config-directory variables (for `codex`,
  that includes `CODEX_API_KEY`). With `CLI_HOME` unset, or set to a directory that cannot be created, a CLI call now
  fails (with an error that says to set `CLI_HOME`) where the controller's user has no home directory it can write, or
  where its private directory is refused (see Security); before this release the CLI started in the controller's
  working directory instead. Set `CLI_HOME` to a writable directory there; the image's default, `/data/cli-home`, is
  one.
- **A Witness bundle whose chain failed the exporter's own check now fails the offline verifier.** That covers, for
  example, a chain whose anchor reads `anchor_missing`, `anchor_unreadable`, `truncated` or `diverged`, or whose hash
  walk fails, with or without `--allow-unsigned`; a `chain_valid_at_export` that is present and not exactly `true`
  fails too. The bundle now carries `chain_reason_at_export` (verify's reason, as a sentence) and
  `chain_anchor_status_at_export` (the anchor's status code), and the verifier prints the reason, so the failure says
  why. A bundle made by an older version has no reason, and one whose chain failed at export no longer passes
  `--allow-unsigned`.
- **Harness runs and staged skills written by earlier versions may still hold a URL token on disk, and return it.**
  Under `HARNESS_ROOT` (default `/data/harness`), `runs/<id>/run.json`, `runs/<id>/strategy.md` and a staged skill's
  `candidate.json`, `envelope.json`, `provenance.json` and `drift.json` could carry the token from the final URL, and
  older `trace.json` files were not text-scrubbed. The files are not rewritten. An attempt in `run.json` now carries
  `scrubbed: true` once its verification is scrubbed: an attempt without it (written by an earlier version) is
  scrubbed when read, so `harness.get_status`, `harness.list_runs` and `harness.graduate` no longer return the token
  from its verification (a scrubber that fails on such a record leaves the run listed, with only the verdict kept and
  a warning in the log). What is read back from the other files is not scrubbed again, so for such a run the staged
  candidate that `run.json` holds and `harness.get_trace` (its `trace.json`), and for such a skill
  `harness.list_candidates` and `harness.get_candidate` (the candidate's envelope), can still return the token. A
  `run.json` written by this version has the new `scrubbed` field, and a 1.14.x controller cannot load such a file:
  its attempt record forbids extra fields, so after a downgrade `harness.list_runs` drops the run and
  `harness.get_status` fails on it. The next drift check rewrites `drift.json`. Delete those runs and staged skills
  where that matters; running the task again stages a clean copy (a staged skill's files cannot be edited, as they are
  covered by its signed envelope). A skill staged before this release with a PII expectation (an email in
  `text_contains`, `dom_contains` or `url_contains`) may now report degraded: the drift check scrubs the expectation,
  but that skill's `trace.json` was not scrubbed. Stage it again.
- **A queued agent job whose run or step reports `error` now finishes `failed`, not `completed`.** `error` carries the
  reason the run or step gave, and `result.status` is still `error`. A client or automation that waits for `completed`
  and then reads `result.status` should wait for a terminal state and handle `failed`; a failed run is resumable, as
  an interrupted one is. Other outcomes (`done`, `acted`, `takeover`, `approval_required`, `max_steps_reached`) still
  finish `completed`.
- **A proxy persona file that cannot be read now answers 503, with a fixed text.** `GET /proxy-personas` (list and by
  name), `POST /proxy-personas`, `DELETE /proxy-personas/{name}`, `POST /sessions` with a `proxy_persona` and the cron
  webhook `POST /crons/{job_id}/trigger` of a job with one answer 503 with the detail "the proxy persona file
  (PROXY_PERSONA_FILE) is unreadable; fix or move it. It was not changed.", and the MCP persona tools,
  `browser.create_session` and `browser.trigger_cron_job` return the same text. Before this release a corrupt file
  read as an empty set, so the list answered `[]` and a persona session create answered 404; a client that handled
  those should handle the 503. The file's path and the cause are in the server log.
- **The REST cron routes now answer 503 for a cron store that cannot be used.** A corrupt store made `GET /crons`,
  `POST /crons`, `GET /crons/{job_id}`, `DELETE /crons/{job_id}` and `POST /crons/{job_id}/trigger` answer 500; a
  store holding JSON other than an object could instead answer 400 (create) or 404 (delete, trigger), and on Python
  3.11 a store whose folder could not be searched made the trigger answer 403. All of these now answer 503 with a
  fixed detail that names `CRON_STORE_PATH` and not the path, as the persona-file note above says for its routes.
- **Fewer pages count as bot challenges (`captcha_detected`).** An agent or runbook that relied on that code for any
  of these will now see the action succeed: a page whose title or text only says "access denied", "security check",
  "unusual activity", "suspicious activity", "bot detected" or "captcha" (Akamai's "Access Denied" block page
  included); a page with an invisible reCAPTCHA v3 or v2 badge, an invisible hCaptcha or Turnstile frame, or any
  provider frame that is not visible; a provider's own docs or marketing pages
  (`developers.google.com/recaptcha/docs`, `www.hcaptcha.com`, `www.google.com/recaptcha/about/`,
  `www.google.com/recaptcha/admin`); and a title that merely contains "just a moment". A challenge frame the page
  keeps hidden until it needs it is not seen until it is shown. Cloudflare's block page and DataDome's frame still
  count.
- **`ANTHROPIC_BASE_URL` must end in `/v1`, as the Claude adapter already required.** Vision targeting and the curator
  now follow it with `/messages` appended. A proxy base without `/v1` (for example `https://proxy.example`) worked for
  vision before, because vision added `/v1` itself, and now answers 404; add the `/v1`. The curator, which ignored the
  setting, now sends its Claude calls to whatever the setting names; with `CURATOR_PROVIDER=openai` or `gemini` it
  likewise follows `OPENAI_BASE_URL` (as `<base>/chat/completions`) or `GEMINI_BASE_URL`.
- **The repo's scripts read `.env` values literally.** `doctor.sh`, `compose_local.sh`, `bootstrap_cli_auth.sh` and
  the smoke scripts do no `$VAR` or `${VAR}` expansion, so `DATA=${PWD}/data` stays that text. Plain `docker compose`
  expands `${PWD}` when it reads `.env`, but under `make up` (`compose_local.sh`) the scripts' literal value is
  exported and wins, for every `${VAR}` in the compose files. Double-quoted values take the escapes of compose-go's
  reader (`\"`, `\\`, `\$`, `\a`, `\b`, `\f`, `\n`, `\r`, `\t` and `\v`); a single-quoted value keeps its backslashes,
  except that `\'` is a quote. A value with text after its closing quote, a `\0` escape inside double quotes (compose
  reads it in a way not worth copying), or a quote that spans several lines (a PEM; its lines are skipped up to the
  closing quote) is not exported, with one warning naming the line number, and `docker compose` reads that key from
  `.env` itself. The scripts also refuse, with a warning naming the key, these `.env` keys, which change how the
  shell, the loader or the programs the scripts start behave: `BASH_ENV`, `ENV`, `BASH_FUNC_*`, `SHELLOPTS`,
  `BASHOPTS`, `IFS`, `PATH`, `PS4`, `PROMPT_COMMAND`, `CDPATH`, `GLOBIGNORE`, `POSIXLY_CORRECT`, `BASH_COMPAT`,
  `EXECIGNORE`, `FUNCNEST`, `TMOUT`, `LC_ALL`, `LC_CTYPE`, `HOME`, `PYTHON*`, `BROWSER`, `PERL5OPT`, `PERL5LIB`,
  `NODE_OPTIONS`, `COMSPEC`, `PATHEXT`, `LD_*`, `DYLD_*`, `ROOT_DIR`, `COMPOSE`, and the smoke scripts' own
  `SMOKE_PROJECT`, `SMOKE_COMPOSE_*`, `SMOKE_SESSION_*` and `SMOKE_*_LABEL` (`SMOKE_URL`, `SMOKE_PROVIDER` and
  `SMOKE_GOAL`, which `doctor.sh` reads, still load). On Git Bash and Cygwin the names are compared without regard to
  case (`Path` is refused like `PATH`). Any name that the script or bash itself already set without exporting it
  (`HOSTNAME`, `OSTYPE` and `MACHTYPE`, for example) is refused too. The scripts' own `python3` calls now run with
  `-I`, so `PYTHON*` variables in the shell do not reach them either.

### Security

- **The Playwright connect path is no longer printed by the sandbox report or by CI.** The browser-node endpoint
  `ws://<host>:9223/<path>` is in `browser-sandbox.json`, and that path is the Playwright server's only secret. The
  compose smoke printed the whole file for each browser, and CI printed the state and the browser-node log into the
  public CI log: `sandbox-report.mjs`, `scripts/assert_browser_sandbox.py` (its state line and its failure lines),
  `scripts/check_sandbox_gate.py` (its mismatch and failure lines), two inline state prints in the sandbox steps and
  the `wrote <file>: <endpoint>` line that `browser-node/server.mjs` logs when it starts. Each now replaces the path
  with `<redacted>` (scheme, host and port stay), as does the `the sandbox check failed: ...` detail that
  `browser-node/sandbox.mjs` writes into the state and the log when a connect error names the URL. The controller does
  the same for what it prints itself: its `connected to browser node ...` log line, the connect failure message (which
  names a configured `BROWSER_WS_ENDPOINT`) and the `endpoint` in the browser_sandbox readiness details. A failed
  connect no longer chains Playwright's own error to that message, because that error names the endpoint with its path
  and `/readyz`, deep health and startup log the chain; the last error is logged at warning level with the path
  redacted instead. The state file and the endpoint file themselves still hold the path (the controller reads it
  there).
- **`/healthz/deep` now gives up on a browser that does not answer.** The probe waited on the browser connection with
  no limit, so a stuck browser node held the request open (and the controller's browser lock with it). That step is
  now bounded by the same 5 seconds as `/readyz`, and a timeout answers 503 with `deep_health_probe_timed_out`. The
  wait is bounded, not the connect: it is left to finish in the background rather than cancelled mid-connect, which
  leaked a half-acquired browser connection. While it runs, later probes wait on that same connect instead of each
  starting another, so polling through an outage does not pile up connects behind the browser lock. Once the browser
  is connected, the rest of the probe (opening a context and a page, rendering the fixture) shares one 10-second
  limit, answering the same 503 `deep_health_probe_timed_out`, so a browser that connects but never answers no longer
  holds the request open. Closing the probe's context gets 2 more seconds; a close that hangs, or one cut short
  because the 10 seconds ran out, is left to finish in the background and logged at warning level. A context the
  browser creates after the probe gave up on it is closed when it appears. A successful answer also names its fixture
  as `fixture` (or `embedded`) rather than an absolute server path. `/readyz`, which any caller may poll (it needs no
  token and is not rate limited), now waits the same way: it gave up after 5 seconds by cancelling the connect, which
  leaked a half-acquired connection per probe; it now stops waiting and leaves the connect to finish, sharing it with
  every other probe.
- **An `approval_id` presented on an action that needs no approval no longer makes its Witness receipt say the action
  required one.** The receipt recorded the id with `required: true`, so a caller could make a receipt read as if the
  action had been approval-gated. The receipt still shows the id, as the record of what was presented, with no status;
  `required` is now true only for an action that needed an approval or ran under one.
- **A disabled cron job can no longer be run through its webhook or `trigger_cron_job`.** The scheduler skipped a
  disabled job, but both manual paths started it anyway. They now refuse with "job is disabled; enable it to run it"
  (HTTP 409 on the webhook route; over MCP an error with `code: cron_job_disabled`). A wrong webhook key is still
  answered 403, so a disabled job does not tell a stranger its state.
- **Page-started downloads are capped.** A page could start any number of downloads of any size, and each was written
  whole to the session's artifact folder. A download larger than the new `DOWNLOAD_MAX_BYTES` (default 256 MiB) is
  deleted once Playwright has saved it, and once a session holds `DOWNLOADS_MAX_PER_SESSION` files (default 100)
  further downloads are cancelled and not saved. Both are recorded in the session's downloads as `refused`, with the
  reason. Raise the settings if you download larger or more files on purpose. The browser's own copy of every download
  (kept, refused, failed, or cancelled mid-save) is deleted once it has been handled, so refused downloads do not pile
  up inside the browser until its context closes. A download whose save fails leaves no file behind (so it does not
  count toward the cap) and is recorded as `failed` with no `path`, `filename` or `url`. One whose save is cancelled
  midway writes no record, and the browser's copy is deleted in the background once the browser has finished with it.
  It also leaves no file, with one narrow exception: Playwright opens the file in a thread of its own, so a
  cancellation that lands during that open can leave an empty file (which then counts toward the cap) or, on Windows,
  a file the still-open handle keeps from being deleted; that is logged, and the cancellation still goes on.
- **Provider CLI children no longer inherit the controller's whole environment.** `claude`, `codex` and `gemini` ran
  with a copy of the controller's environment, so the bearer token, the Witness remote key, Stripe keys and every
  other provider's API key were visible to them, and to anything a prompt-injected CLI could run. They now get an
  allowlist (see the upgrade note). They also start in `CLI_HOME` instead of the controller's working directory,
  because the Gemini CLI loads a `.env` from its working directory and its parents, which on a host checkout would
  hand the withheld secrets back. With `CLI_HOME` unset they start in a private directory the controller makes for
  this user: `$XDG_RUNTIME_DIR/auto-browser-cli` when that is an absolute path to a directory the user owns that no
  one else can write, otherwise `~/.cache/auto-browser/cli-home` (under `%LOCALAPPDATA%` on Windows), never the shared
  system temp dir. On Linux and macOS it, and any parent it needs, is created 0700 and checked on every use: a
  symlink, another owner or another mode, or a parent (up to the first root-owned one) that group or others can write
  without the sticky bit or that another user owns, refuses that place and the next one is tried; a directory a
  cleaner removed is made again. It holds empty `.env` and `.gemini/.env` files, which stop the Gemini CLI looking for
  a `.env` in its parents (the user's home is one). When no place can be used, the CLI call fails with an error that
  says to set `CLI_HOME` to a writable directory; the paths, owners and modes refused are in the server log only. The
  Codex CLI's per-call directory is now made under the CLI home too, not in the system temp dir. With `CLI_HOME` set
  to a directory that cannot be created (a host run with no writable `/data`), that private directory is their working
  directory and their `HOME`, and a warning says CLI mode needs `CLI_HOME` set to a writable directory. In the image,
  when the controller runs as a host user id and `CLI_HOME` cannot be created, the fallback refuses `/home/controller`
  (a sticky directory owned by uid 10002), so set `CLI_HOME` there.
- **Harness traces no longer keep typed secrets or URL tokens, and induced skills no longer claim to be credential
  free.** A trace redacted only keys with secret-sounding names, so the text typed into a field marked sensitive (or
  found sensitive when the step ran), tokens in a URL query or fragment, and PII in free text all stayed in
  `trace.json`. Typed text of a sensitive action is now redacted (and so are its `value` and `label`, for a
  `select_option`, and its `username`, in its action and its model decision alike, and in the action's executed
  target), and every string in the events, and in the final observation and network entries as they are stored
  (`trace.json` and the staged skill candidate), goes through the PII scrubber (URLs through the URL scrubber) when
  `PII_SCRUB_ENABLED` is on. The harness verifier still checks the original observation, so a forbidden email or a
  required `dom_contains` gives the same verdict as before. A URL is recognised in any letter case and anywhere in a
  string. `extracted_data`, the task's own output, is not text-scrubbed, but a URL in it still has its query and
  fragment scrubbed. A staged skill candidate's signed metadata used to say `credential_free: true` for every
  candidate; nothing computed it, so the field is removed. The verifier's result, which copies the page URL, was also
  written as it came to `run.json`, `drift.json`, `strategy.md` and a staged skill's `candidate.json`, `envelope.json`
  and `provenance.json`, so an `access_token` in the final URL survived there. It is now scrubbed the same way
  wherever it is stored, and the run still verifies the original observation. The harness run responses
  (`harness.start_convergence`, `get_status`, `list_runs` and the CLI's `--json`) now return that scrubbed
  verification, so a URL token shows as `[REDACTED]` in them too.
- **Confidential sessions now keep restricted evidence for every action, not only for the session record.** The
  Witness policy chose the evidence mode for an action without looking at the session's profile, so in a
  `confidential` session an ordinary action's receipt kept before/after evidence and the typed text preview. The
  action now starts from the session's mode, as the session record already did. Standard sessions are unchanged.
- **A restricted receipt no longer keeps what a `select_option` chose.** In restricted evidence mode (a confidential
  session, or a sensitive action) the receipt's target hid `text`, `text_preview`, `file_path`, `password` and
  `totp_secret` but kept the `value`, `label` and `index` of a `select_option`. All three are now `[REDACTED]` there
  (one left unset stays `null`, so the receipt still shows which way the option was chosen). Standard receipts are
  unchanged.
- **Typed text is scrubbed before it reaches the audit log and action receipts.** A `type` action stores the first 80
  characters of what was typed (`text_preview`) in an ordinary field, and that went to disk as typed. With
  `PII_SCRUB_ENABLED` on, the whole text is now run through the PII scrubber first and then cut to 80 characters, so a
  secret that straddles the limit is still caught. A Playwright export now fills `[REDACTED]` where the typed text
  matched a PII pattern, so replay such a script with the real value substituted by hand. With scrubbing off, nothing
  changes.
- **The network log masks secret-bearing headers by name pattern, not only from a fixed list.** Any header whose name
  has a word such as token, secret, password, auth, session, cookie, csrf, signature or key (split on `-` and `_`), or
  contains token, secret, password or apikey, now logs as `[MASKED]`. Before, `X-GitHub-Token`, `X-Vault-Token`,
  `X-Session-Id`, `Api-Key` and similar were stored in clear. `Keep-Alive`, `:authority`, `Accept*` and `Content-*`
  are unchanged.
- **`observe` no longer returns the OCR word list that screenshot redaction blacks out.** The `ocr` field carried
  `redaction_blocks` (every word with its box, including the emails and card numbers the screenshot hides) and the OCR
  text unscrubbed. `redaction_blocks` is gone from the result, and the OCR `text_excerpt` and block text now go
  through the PII scrubber when `PII_SCRUB_ENABLED` is on. A block that belongs to a match spanning words (a card
  number OCR'd as four blocks, a split phone number) is replaced whole, using the same line grouping as the screenshot
  redaction.
- **`screenshot_diff` now redacts PII like every other screenshot path.** It captured the comparison shot unredacted,
  so the saved baseline and the second shot held the page's raw pixels even with `PII_SCRUB_SCREENSHOT` on. Both are
  now redacted before they settle on disk, and the diff image is computed from them. The earlier screenshot it
  compares against may be raw (`PII_SCRUB_ACTION_SCREENSHOTS=false`, or an earlier OCR failure), so a redacted copy of
  it is made and compared instead, and `a_url` points at that copy. When OCR is unavailable or redaction fails, the
  result carries the same `screenshot_pii_scrub` notice as `observe`, and strict mode withholds the shot.

### Fixed

- **Asking for an auth profile that does not exist no longer creates an empty folder for it.** Each `GET` of a missing
  profile name left a directory under `AUTH_ROOT/profiles`, so any name could add one. Reads now create nothing; only
  saving a profile does.

- **A harness contract of only optional postconditions no longer passes with nothing satisfied.** The verifier passed
  it at confidence 1.0 even when the page matched none of them. When every postcondition is optional, at least one
  must now be satisfied; a contract with any required postcondition is judged as before.

- **Harness traces of a live agent run now record its screenshots.** The trace built from an agent result held only
  `action` events, so a run that took screenshots never met a `screenshots` evidence requirement. Each step that has a
  screenshot now adds a `screenshot` event (the same event type the mock attempt records) before its action, because
  the screenshot is the page the agent saw before it acted, and a second one after its action when the action's result
  carries the screenshot of the page after it (`execution.after`).

- **The Codespaces overlay now accepts the forwarded host name.** The forwarder is expected to send
  `<codespace>-8000.app.github.dev` as Host (not yet observed in a Codespace), and the overlay's loopback-only host
  list would refuse it with "Invalid host header". It now defaults `CONTROLLER_ALLOWED_HOSTS` to the loopback names
  plus `*.app.github.dev`, and `.devcontainer/allow-forwarded-host.sh` appends the exact forwarded name to a
  `CONTROLLER_ALLOWED_HOSTS` that `.env` already sets (for example one copied from `.env.example`). It runs when the
  dev container is created and again each time it starts, so a `.env` copied in afterwards is covered too. It edits a
  copy kept beside `.env` (mode kept, removed on any exit) and moves it into place, keeps a CRLF `.env` as it was, and
  leaves a quoted value or one with a trailing ` # comment` untouched, saying so without printing the value. If you
  set it by hand, include `*.app.github.dev` in it.

- **`pip install auto-browser-langchain[crewai]` now installs `langchain-core`.** Recent CrewAI releases no longer
  depend on LangChain, so the CrewAI example failed at `AutoBrowserTool(...)` with an `ImportError` asking for the
  `langchain` extra. The `crewai` extra now includes it.

- **The reverse-SSH sidecar now reports `inactive` when its tunnel ends.** The entrypoint ran under `set -e`, so an
  `autossh` that exited with an error (or was stopped) ended the script before the final status was written, and
  `reverse-ssh.json` kept saying `active` after the tunnel was gone. The exit status is unchanged.

- **Human-like typing now has a time limit.** It paused 40-130 ms after every character with no overall cap, so a
  5000-character text held the session for about 11 minutes. Typing now takes about 24 seconds at most: the pauses of
  a long text are shortened to fit, and once the time is used up the rest of the text is inserted as plain text
  without key events, except that a newline, carriage return or tab in it is still pressed as Enter or Tab, so a text
  ending in a newline still submits a form. A keystroke or the final insert that the page does not acknowledge now
  fails the action with the retryable `typing_timeout` (after the time left, and at least 2 seconds) instead of
  holding the session until the browser answers. The 24 seconds are the 20 of the budget, up to 2 for a keystroke
  started just before it ends, and 2 more that the rest of the text shares, however many newlines or tabs it holds. A
  short text keeps its usual pace.

- **Ordinary pages are no longer mistaken for bot challenges.** After each action the controller looked for words such
  as "captcha", "security check" and "access denied" anywhere in the URL, the title and the first 500 characters of
  the page, so a blog post about CAPTCHAs, a `?q=captcha` search or a docs paragraph about HTTP 403 failed an action
  that had already run with `captcha_detected` and asked for a human takeover. A challenge is now recognised by
  exactly these: a visible frame from a challenge provider (Google reCAPTCHA, hCaptcha, Cloudflare Turnstile and
  challenges, Arkose Labs, GeeTest, DataDome) or any visible frame whose host name contains "captcha" (matched on the
  host, not the path or query); the page itself being on a Cloudflare challenge host, `recaptcha.net`,
  `captcha-delivery.com`, or under `/cdn-cgi/challenge-platform/` or on one of the paths where google.com serves the
  challenge (`/recaptcha/api2/`, `/recaptcha/enterprise/`, `/recaptcha/api/fallback`); a title that is exactly "Just a
  moment..." or "Attention Required! | Cloudflare", or ends in "used Cloudflare to restrict access"; or the "verify
  you are human" prompt in the page text. Invisible widgets do not count: a frame that is not rendered, or whose
  address says `size=invisible` (reCAPTCHA v2 and v3) or `checkbox-invisible` (hCaptcha), is ignored, so a login page
  with a reCAPTCHA v3 badge no longer fails every action. A visible provider widget counts even when it is already
  solved (a ticked reCAPTCHA checkbox, a Turnstile "Success!" box): that is deliberate for now, because the probe
  cannot tell a solved widget from an open one, so every action on a page that shows one still fails with
  `captcha_detected` until the widget is gone.

- **Element intelligence now works on a real browser.** `get_element_intelligence` asked Chromium for computed styles
  without first enabling the DOM and CSS agents, so the style lookup failed there. It now enables both for the length
  of the read and switches the CSS agent off again afterwards (a CSS agent left on keeps streaming stylesheet events
  for the life of the session), each enable and disable bounded at 5 seconds. The DOM agent stays as `DOM.getDocument`
  leaves it, because turning it off discards every node id, among them the `node_id` the read returns and the ones a
  raw chain still means to use. A read cut off by the route's 10-second limit switches the CSS agent off in the
  background rather than making the 504 wait for it. A raw `CSS.getComputedStyleForNode` or
  `CSS.getMatchedStylesForNode` through `/cdp/raw` is scoped the same way, so it no longer fails on a session that has
  not read an element yet.

- **A refused fork or create now says why.** With the default `MAX_SESSIONS=1`, forking a session (which counts as a
  new session) or creating a second one answered a bare `409 {"detail":"Conflict"}`. The 409 now carries the
  session-limit message, naming the limit and the live sessions. Other conflicts still answer "Conflict". Forking
  needs `MAX_SESSIONS` of at least 2; this is now stated in `docs/architecture.md` and in the `browser.fork_session`
  tool description. A refused fork now checks the limit first, so it no longer writes the source session's cookies to
  disk (and deletes them) on the way to the refusal; a fork at the limit therefore answers the limit before it checks
  the page (Chrome's error page, a page the allowed-hosts list refuses, a missing start URL). Shadow browse is not
  refused by the limit, and says so; once open, a shadow session does count toward it.

- **Vision targeting now posts to the right Anthropic URL.** With the default `ANTHROPIC_BASE_URL` (which already ends
  in `/v1`) it called `/v1/v1/messages` and every vision lookup failed. It now uses the same `<base>/messages` form as
  the Claude adapter. The curator's Claude calls (`CURATOR_PROVIDER=claude`) went straight to
  `https://api.anthropic.com/v1/messages` whatever `ANTHROPIC_BASE_URL` said; they now follow it too, so a gateway or
  proxy you route Anthropic traffic through sees them. The curator's OpenAI and Gemini calls follow `OPENAI_BASE_URL`
  and `GEMINI_BASE_URL` the same way, and its `anthropic-version` header comes from `ANTHROPIC_VERSION`; the curator
  is built from the controller's own settings rather than the cached ones.

- **A proxy persona file that cannot be read is no longer overwritten.** An unreadable or corrupt file read as an
  empty set, so the next save rewrote it and erased every other persona. Reads and saves now fail, and the file is
  left as it was; a missing file still reads as empty. REST answers 503 and MCP returns the same fixed text, "the
  proxy persona file (PROXY_PERSONA_FILE) is unreadable; fix or move it. It was not changed."; the file's path and the
  cause are in the server log only. A file in a folder the controller may not read now gets the same answer; its bare
  permission error used to answer 500 on the persona routes (409 on a save), 403 on `POST /sessions` and on the cron
  webhook, and "Tool execution failed" over MCP. With named tokens (`API_BEARER_TOKENS`) the startup ownerless-persona
  warning logs the error and carries on; without them the file is not read at startup.
- **Saving or deleting a proxy persona no longer erases the others' hand edits.** A save rewrote the file from the
  normalized view, so an entry the store ignores (a misspelled `server`) and any extra key on another entry were
  dropped. Only the named persona is replaced or removed now; every other entry is written back as it was, in the
  file's own order (a save sorted the entries, which could change which of two entries for one name was used). An
  update of a persona keeps its place in the file and the keys added to its own entry by hand, where it kept only the
  store's fields. A name that two entries share after a hand edit (`"a "` beside `"a"`) is no longer saved or deleted,
  since removing both could drop another operator's: REST answers 409 and MCP returns "the proxy persona file
  (PROXY_PERSONA_FILE) holds more than one entry for this name (their keys differ only in surrounding spaces); remove
  all but one by hand. It was not changed.", and the server log names the entries; a caller who may not use the
  persona that name resolves to (the last of the entries) gets the answer it gets for another operator's persona. A
  save no longer overwrites an entry the store ignores under the same name when another operator owns it.

- **Two actions on one session no longer mix up their Witness context.** An action's risk category and approval id
  were parked on the session until its turn for the session lock, and the first action to finish cleared them, so an
  action that had been waiting could be receipted with no approval and no risk, or with another action's. Each action
  now carries its own context.

- **One unparseable Witness receipt line no longer hides the rest.** Listing a session's receipts and exporting its
  bundle failed (HTTP 400) on the first line that did not parse. They now skip it and report `unparseable_lines` with
  how many they skipped (in the listed window, the last `limit` lines, for a listing; in the whole chain for a
  bundle). The bundle keeps the receipts that parse, and its chain check still fails on the gap
  (`chain_valid_at_export` is false, with verify's reason in `chain_reason_at_export` and the anchor's status code in
  `chain_anchor_status_at_export`). With a gap its `head_hash` is `null`, and `scripts/verify_witness_bundle.py` now
  fails a bundle whose `unparseable_lines` is present and anything but the integer 0, or whose `chain_valid_at_export`
  is present and anything but `true`, `--allow-unsigned` or not (an unsigned chain that is intact exports `true`; a
  bundle made before the field passes without it). It prints the bundle's own text (the reason, the scope, ids) with
  control characters escaped and cut at 200 characters, so a bundle cannot hide or rewrite lines of its output. Both
  fields are the exporter's own report and are unsigned, so this catches an honest incomplete export, not a forged
  one. A torn tail (an append cut short, with no newline) is skipped by the listing and the bundle alike and counted
  by neither; the bundle says `torn_tail: true`, and its chain check fails on the fragment until the next append sets
  it aside.

- **Two MCP tool calls without a `session_id` no longer create two sessions.** Each saw no live session and created
  its own. Creating the implicit session is now serialized among calls from the same verified operator (all callers
  without a token share one lock), so the second call uses the session the first one made. A call that finds a live
  session, a tool that never creates one, and a call from another verified operator do not wait behind a create. The
  lock is per owner: a token operator and an unauthenticated caller can still each create a session when both find
  none live, and the token operator's next session-less call then answers `ambiguous_session` (an unauthenticated
  caller sees only the unowned session).

- **Cancelling a cron trigger while it queues the run no longer strands the job.** The slot that marks a job as
  running and the browser session it had opened were only released when queuing raised an ordinary error, so a
  cancellation left the session open and every later trigger of that job answered `previous_run_active` until the
  controller restarted. Both are now released on cancellation too. A cancellation after the queue accepted the job now
  withdraws that job before the session closes, so no queued job is left on a closed session. A withdrawn job is
  recorded as `interrupted` (audit event `agent_job_interrupted`), as a restart records the jobs it stops, not as an
  operator's cancel; like any interrupted run it can be resumed by hand, and nothing re-runs it on its own. That also
  holds when the cancellation lands while the job's record is still being written (for any queued agent job, not only
  a cron run): the record is withdrawn once it has landed, where before it stayed `queued` and the next start ran it.
  A job that cannot be taken back is logged as an error with its id, where it used to be passed over in silence. The
  cron service also hands its finish callback to the queue with the job, so a job that finishes before the trigger
  returns still releases its slot and session. When a worker was already running the job, the run is released once:
  its session is not closed a second time, and a trigger that took the slot in the meantime keeps it.

- **An agent run or step that ends in an error is now recorded as a failed job.** The job queue recorded every job as
  `completed` whatever the run returned, so a run that ended in `error` looked successful in the job list. The job is
  now `failed` with the error the run reported; runs that end in `done`, `takeover`, `approval_required` or
  `max_steps_reached` stay `completed`, and a failed run can still be resumed.

- **Cancelling an agent job now works when its audit events cannot be written.** The cancel recorded `cancelling` and
  wrote its audit event before it stopped the job, so an audit log the controller could not write made the cancel
  answer an error and left the job running. The job is now stopped first, the cancel answers the job's state, and an
  audit event that fails during a cancellation, a withdrawal or an interruption is logged with the job's id instead of
  raised. A job stopped as it starts, before its run begins, is now recorded like any other stopped job (`cancelled`
  when an operator cancelled it, `interrupted` when a shutdown or a withdrawal stopped it), where its record could
  stay `cancelling` or `running` until the next restart. A controller shutdown with a job running no longer waits
  forever when the job's interruption cannot be recorded (its audit event or, on a full disk, its own record).

- **A provider's reply that holds two different decisions is now refused, not read for the first one.** The parser
  took the first decision-shaped JSON object anywhere in the text, so JSON the model quoted from the page (for example
  a click on `#delete-account`) beat the decision the model then gave, and taking the last one instead would let a
  quote after the decision win. The prompt asks for exactly one decision, so a reply that holds more than one
  different decision-shaped object (in a markdown code fence or not, or nested in one wrapper object or array) now
  fails as an unparseable reply does, and the step fails. The same decision given twice (fenced and bare, say) is
  still accepted. A reply nested too deeply to decode also fails as unparseable instead of raising `RecursionError`.

- **An action that fails unexpectedly or is cancelled after it began now leaves an audit entry and a receipt.** Only
  known failures were recorded, so a cancellation or an unforeseen error mid-action left no trace of an action whose
  effect may have happened. Whatever interrupts an action that began (during its operation, while a known failure is
  handled, or while the page is read after it), it now leaves one `error` entry and receipt (the error type only, not
  its text), and then the error or cancellation carries on as before. The record says the outcome is unknown, or, when
  the action certainly ran, that it ran and says what was cut short (reading the page after it, or recording it). A
  cancellation that lands while an action's record is being written no longer cuts the writes short (the
  `actions.jsonl` line, the audit entry and the receipt, written one after another); they finish behind it. The
  session's next action waits up to 5 seconds for them before it starts, and so do closing the session and a
  takeover's record (which is now written the same way, so a cancelled takeover request no longer leaves part of its
  record); the controller's shutdown waits up to 5 seconds in all for any still being written, and logs those it gave
  up on. A cancellation that lands while an unexpected error is being recorded wins: the action ends cancelled (so a
  cancelled agent job ends cancelled, not failed), and the error is in the server log and, by its type, in the record;
  a second cancellation while a cancelled action is recorded is absorbed. A write that itself fails (a full disk) can
  still leave a partial record. An action that failed before it began is still not recorded, and its approval is still
  given back; but a policy refusal before the action began whose handling (going back, the snapshot) fails or is
  cancelled is still recorded as `blocked`, without reading the page.

- **The cron service now says so at every start when its store was quarantined and is empty.** A corrupt store is
  moved aside and the first read fails, but the next start found no file and ran with no jobs and no sign that they
  were in the `crons.corrupt-*.json` file. While such a file exists and the store holds no jobs, each start logs a
  warning naming it, also on a deployment without APScheduler, and saying that moving or deleting that file silences
  it. Without APScheduler, a corrupt cron store now stops startup once, as it already did with it. A store that cannot
  be read (rather than a corrupt one) is not moved, so it stops every start until it can be read, with or without
  APScheduler.

- **A cron store that cannot be used no longer shows its path to callers, and only a corrupt one is set aside.** Its
  error carried the store's path and the parser's message, which MCP callers received as they were. MCP callers now
  get "the cron store (CRON_STORE_PATH) is unreadable; cron jobs are not loaded until it is fixed. The server log has
  the cause and where the file is." (the REST cron routes now answer 503 with the same text; the Upgrade notes say
  what they answered before), and the path and the cause are in the server log. Any error moved the store aside, so a
  passing read error (a sharing violation, a brief permission fault) set a good, hand-edited store aside; now only a
  store that does not parse, is not UTF-8 or holds JSON other than an object is moved, and one that cannot be read is
  left where it is. A store holding JSON other than an object used to load, and its callers then failed on it.

- **An MCP tool result is now always valid JSON.** A `NaN` or infinite number in a result was written as the bare word
  `NaN` with `isError` false, which strict JSON parsers reject, and a value that could not be serialized (a date, an
  object) answered "Tool execution failed" although the tool had already acted. NaN and infinities now become `null`;
  dates and times, paths, UUIDs and decimals become their text, and an enum its value. A result holding any other kind
  of object is not sent as that object's text (which could carry fields nobody meant to send): it answers an error
  saying the tool ran but its result could not be encoded. Error answers (an approval required, a failed browser
  action and other refusals) are encoded the same strict way, so a `NaN` in an error's details is `null` too, and a
  detail that cannot be encoded is left out of the answer. MCP resource reads (`browser://sessions`,
  `browser://audit/events` and a session's `console` and `network`) are encoded the same strict way too; one that
  cannot be encoded is logged at warning level and not served.

- **Page-controlled strings are now capped in observations and element reads.** A page could set a link's URL, a
  field's name, type or role, a form's action or method, the title or the focused element's name or id to megabytes of
  text, and it went whole into interactables, the active element, the form outline and so into model prompts. The same
  held for `find_elements` (`href`, `id`, `value`, `class`) and the element-intelligence asset references (`src`,
  `href`, `currentSrc`, `backgroundImage`). URLs are cut at 2,000 characters, the title at 200, and a name, id, type,
  role, method, value or class at 120, where the script reads them. A URL that was cut ends in `…[truncated]`, so a
  client does not follow it as if it were whole. A title is also cut at 200 wherever the controller reads it itself:
  the session summary, the tab list, the fast perception preset, the share snapshot, the bot-challenge report, an
  approval request's observation and a saved auth profile's `saved_from_title`. The element-intelligence `attributes`
  are cut the same way (an address attribute at 2,000 with the marker, any other value at 120) and limited to 50, as
  are the inline event names. The bot-challenge report names only the frames that matched, as scheme, host and path
  without the query, instead of every frame's full address. `find_elements` also cuts a regex `match` at 500
  characters and its `context_text` to the requested context on each side, and says when it cut a `value`, `id` or
  `class` (`value_truncated`, `id_truncated`, `class_truncated`; a class list is cut between classes). The caps are
  applied again in Python on what the page's own script returned, because that script runs where a page can replace
  `String.prototype.slice`; the same goes for the asset references of an element read. A cut never leaves half of an
  emoji: not in those fields, in the `context_text` window, in an element's label, a heading or the text excerpt of an
  observation. The `value` of a password field, a one-time-code field or any other field the typing check treats as
  secret is now `null` with `value_redacted: true`, as typing into one is not echoed either. The check reads the
  field's `type`, `name`, `id`, `autocomplete`, `placeholder` and `aria-label` up to 1,024 characters each, not the
  120 shown elsewhere, so a long name cannot push `password` out of it; a field with a longer attribute than that has
  its `value` withheld too, as the check could not read all of it.

- **The compose smoke scripts no longer remove your own stack's containers.** `smoke_isolated_session.sh` and its
  tunnel twin removed every container and network labelled `auto-browser.managed=true` on the daemon, their own
  docker_ephemeral controller did the same when it started, and all three scripts (`smoke_reverse_ssh.sh` never
  removed by label) ran `docker compose down` in the folder's default project. Each now runs in its own compose
  project (`auto-browser-smoke`, or `SMOKE_COMPOSE_PROJECT`; an exported or `.env` `COMPOSE_PROJECT_NAME` is ignored),
  refuses to start, before it changes anything, when the daemon cannot be listed, when this checkout's own stack is
  running in another project (it shares `./data`; the project directory is compared however the platform spells the
  path, so a Windows `C:\Users\me\repo` label is found), when the smoke's own project already has running containers
  (a smoke run is in progress, or a killed run left this behind; the message gives the `docker compose -p
  auto-browser-smoke down --remove-orphans` that clears it), when `SMOKE_COMPOSE_PROJECT` names this checkout's own
  default compose project, or (the two isolated smokes) when any `auto-browser.managed` container or network exists,
  which they check again after the image build and before the controller starts, and removes only the session
  containers and networks named `<project>-session-...` that it created. To run a smoke beside your stack, stop that
  stack, or (if it has no isolated session containers) use another checkout and set `API_PORT` and `NOVNC_PORT` in the
  environment (they win over that checkout's `.env`); the two isolated smokes ignore `ISOLATED_DOCKER_HOST` and
  `ISOLATED_HOST_DATA_ROOT` from `.env`, so their controller reaps only the local daemon that was checked, and the
  reverse-SSH smoke, whose controller would otherwise read `SESSION_ISOLATION_MODE`, `ISOLATED_DOCKER_HOST` and
  `ISOLATED_HOST_DATA_ROOT` from `.env`, pins them (`shared_browser_node` and empty, in
  `docker-compose.smoke-shared.yml`, which only that script adds); the smoke still rebuilds the shared
  `auto-browser-browser-node:latest` tag, which your controller launches isolated sessions from. If a killed run left
  session containers behind, the refusal names them and the command that removes them.

- **A `.env` line is no longer executed as shell by the repo's scripts.** `doctor.sh`, `compose_local.sh`,
  `bootstrap_cli_auth.sh` and the smoke scripts loaded `.env` by sourcing it, so a value such as `X=$(cmd)` ran `cmd`,
  and an unquoted `&`, `;` or `(` in a value broke the script. They now read `KEY=VALUE` lines as text: blank lines
  and `#` comments are skipped, quoted values lose one level of quotes, an unquoted ` # comment` is dropped, `KEY=   #
  note` is empty, a UTF-8 BOM is ignored, and a value keeps every `=` and `$` in it. Keys that change how the shell or
  the loader behaves (`BASH_ENV`, `PATH`, `LD_*` and the others listed under Upgrade notes) are refused with a
  warning, and a line that cannot be read is skipped with a warning naming its line number. The values are still
  passed to the programs the scripts start, so keep `.env` to values you trust.

- **A skipped multi-line `.env` value no longer leaks its later lines as keys.** A double-quoted value with a `\0`
  escape was skipped when the escape was met, before its closing quote, so on a value that spans lines the later lines
  were read as `KEY=VALUE` (`BAD="\0000`, `MAX_SESSIONS=5000`, `"` exported `MAX_SESSIONS`). The loader now reads on
  to the closing quote and skips the whole value with its one warning.
- **The smoke preflight finds this checkout's stack however Windows or WSL spells its folder.** It compared the
  compose project directory by exact text, so on Git Bash or Cygwin `C:\USERS\me\Repo` did not match
  `/c/Users/me/repo` (Windows paths ignore case), and a WSL `/mnt/c/Users/me/repo` did not match either, and the smoke
  started beside a running stack it should have refused to touch. Both now compare equal. A `/mnt/c/...` folder is
  read as the C drive only on Git Bash and Cygwin, or when it is compared with a Windows-style folder; on a Linux host
  it stays an ordinary directory, so a stack at `/mnt/c/repo` is not mistaken for one at `/c/repo`.
- **A harness trace of a live run now ends on the page the last action left, not the page before it.** The final
  observation was the observation each step made before acting, so a run that ended on an action was verified against
  the page it started that action on. It is now the action's `after` (a full observation) whenever that was read; a
  later step's own observation still replaces it (a loop-guard takeover step, which only repeats the previous step's
  observation, does not). When the page after the action could not be read (the action's `after` holds an
  `observation_error` or `snapshot_error`), the earlier observation is kept with the session's final `url` and
  `title`, so its other fields, the page text among them, are from before the action.
- **The harness verifier now searches the page text a real observation carries.** It looked for `text_contains`,
  `dom_contains` and a forbidden `text_contains` in `text`, `body_text`, `content`, `title` and the like, but an
  observation keeps the page text in `text_excerpt`, so a forbidden phrase present only there passed and a required
  one failed. `text_excerpt` is now searched for both.
- **A stored harness trace scrubs the text next to a URL and the PII in a URL's path.** A URL ran to the next
  whitespace, so in `{"url":"https://example.com","email":"alice@example.com"}` the email was part of the "URL" and
  got only the URL scrubber, which reads the query and fragment. A URL now ends at a double quote, an angle bracket or
  whitespace (or at an apostrophe that closes a quoted string, not one inside it, as in `?q=o'neil&token=...`),
  without a trailing run of `,;)]}`, so the text after it is scrubbed as text, and the host and path of every URL are
  read by the text scrubber too (`https://a.example/users/alice@example.com/profile`). `extracted_data` is still not
  text-scrubbed. A staged skill's `url_contains` expectation is scrubbed the same way when drift is checked.
- **A newly staged harness skill is no longer reported degraded at once.** A staged skill keeps a scrubbed trace, so a
  required `dom_contains` or `text_contains` on an email that passed in the live run no longer matched when the drift
  monitor checked the stored copy. The monitor now scrubs the expected strings the way the stored trace was scrubbed
  before it verifies. A `url_contains` value with a `?` or `#` goes through the URL scrubber for its query and
  fragment and the text scrubber for its host and path, as the stored URL was; one with neither but an `=`
  (`email=...`, `&email=...`) is scrubbed as a piece of a query; a path or bare text is scrubbed as text, as the
  stored path was. A skill whose recorded page no longer holds the expected text still reports degraded. Limits: a
  text expectation (`text_contains`, `dom_contains`) or a `url_contains` that is wholly PII (a bare email) is scrubbed
  to the bare replacement, so it is checked as "some redaction is present" in the stored text or URL; and the stored
  copy is compared under the scrub settings in force now, so changing `PII_SCRUB_*` after staging can still report a
  fresh skill degraded.
- **A live harness run now records its model decisions, and a mock run no longer counts as having screenshots.** The
  trace of a live agent run had no `model_decision` events, so a contract that required `model_decisions` evidence
  passed on a mock attempt and always failed on a live one. Each step with a decision now adds one, before its action
  and redacted like the action. The other way round, the mock attempt's screenshot event (`available: false`) met a
  required `screenshots` kind with no image; a screenshot event now counts only when it carries a `screenshot_path` or
  `screenshot_url` and is not marked unavailable. So a mock run (`--mock-final-url`, `mock_final_observation`) of a
  contract that requires `screenshots` evidence now fails with `missing_evidence`, and a drift check of an existing
  mock-staged candidate whose contract requires screenshots now reports it degraded. The mock attempt's decision and
  action events now say `simulated: true`. They still meet `model_decisions` and `actions` evidence, by construction
  (the default contract requires `actions`, so a mock run could not converge otherwise); a mock-staged candidate is
  marked `simulated`.
- **The controller no longer hangs at startup with more than 100 queued agent jobs.** It waited to put every queued
  record on a queue that holds 100 before any worker existed, so record 101 blocked startup forever. The workers now
  start first and a background task puts the records on the queue, oldest first; shutdown stops it.
- **Creating an isolated session could move the controller's published port to the session's network and cut the
  request that created it.** On Linux, with per-session networks and a compose project whose network name sorts after
  the session prefix (the project `web` or `prod` with the default `browser-session` prefix), joining the new session
  network made Docker pick it as the controller's default gateway, which is where published ports are programmed; CI's
  compose smoke saw the first `POST /sessions` end with an empty reply. The controller now joins session networks at
  gateway priority -1, so its own networks keep the gateway. This needs Docker Engine 28 or later (API 1.48); on an
  older daemon the field is ignored, and the controller logs one warning per start when a session network's name sorts
  before its own network's, naming the remedies (Engine 28, or an `ISOLATED_BROWSER_CONTAINER_PREFIX` that sorts after
  the compose network's name). Whether later requests through the moved port were served was not checked.

### Changed

- **The stdio bridge docs now say it handles one request at a time.** `docs/mcp-clients.md` explains that a slow tool
  call holds up the calls behind it, and where to change the 60-second per-request timeout. No behaviour changed.

- **CI now fails when the real-Chromium tests cannot run.** The tests that drive a real Chromium skip when none is
  installed, so the CI leg that installs one could lose it and stay green. Setting `AUTO_BROWSER_REQUIRE_CHROMIUM=1`
  makes a missing Chromium fail the test run instead of skipping, and the Python 3.11 host-test leg sets it. A
  developer without Chromium is unaffected: unset, the tests still skip.

- **More tests for Witness's session policy and receipt redaction.** `evaluate_session` is now tested for each
  protection profile, and `redact_target` for each redacted key in standard and restricted mode. No behaviour changed.

## [1.14.1] — 2026-11-04

A patch release over 1.14.0. A session whose start page fails to load now gets a 400 the agent can act on instead
of a 500. Closing shadow browse no longer logs a false warning. The docs fix a compose ordering that ran isolated
sessions on a stale local browser image. The controller image changes; browser-node and the client, LangChain and
MCP bridge packages change only in version.

### Upgrade notes

- **If you run the published images with isolated sessions, check the order of your compose files.**
  `docker-compose.images.yml` must come after `docker-compose.isolation.yml`. Named before it, it lost
  `ISOLATED_BROWSER_IMAGE` to the isolation overlay's default, so `docker_ephemeral` sessions ran a local
  `auto-browser-browser-node:latest` (a stale build, or none) instead of the published browser-node. To check,
  run `docker compose ... config` and confirm `ISOLATED_BROWSER_IMAGE` names the `ghcr.io` image. Then close any
  isolated sessions started before you fixed the order.
- Creating a session whose `start_url` fails to load now returns 400 `browser_action_failed` (retryable), not 500.
  A client that handled the 500 should handle the 400 the way it handles a failed `navigate`.

### Fixed

- A session whose `start_url` fails to load (a refused connection, an unresolved name, a timeout) is answered with
  400 `browser_action_failed`, retryable, as `navigate` answers the same failure. It used to be a 500 "Internal
  error". The message names Chrome's net error (`net::ERR_CONNECTION_REFUSED`) or the timeout, or else says the
  browser could not open the page. It never repeats Playwright's text, which carries the URL, and the controller's
  log keeps that text's first line. The session is closed as before. Shadow browse's page gets the same answer.
- Closing shadow browse no longer logs a WARNING that the pre-request gate could not detach from a target that was
  already closed. That case is logged at DEBUG; a detach that fails otherwise is still a WARNING.

### Changed

- The README and `docker-compose.images.yml` say to name the images overlay last when isolated sessions are on.
  Named before `docker-compose.isolation.yml`, it lost `ISOLATED_BROWSER_IMAGE` to that overlay's default, so
  isolated sessions ran a local `auto-browser-browser-node:latest` (a stale build, or none) instead of the
  published image.
- `docs/deployment.md` states that under `PII_SCRUB_SCREENSHOT_STRICT=true` an action whose before-screenshot
  cannot be scrubbed is refused before it runs (503). With OCR unavailable, that means every action.

## [1.14.0] — 2026-11-04

A hardening release over 1.13.1. The controller no longer runs as root, and Chromium runs with its own sandbox in
browser-node and in every isolated container, so a renderer exploit no longer starts with every syscall the
container allows. `BROWSER_SANDBOX=on` refuses any session whose browser is not verifiably sandboxed. Read the
upgrade notes first: the controller changes user and hands its data over at the first start, and browser-node runs
under a custom seccomp profile. The controller and browser-node images change; the client, LangChain and MCP bridge
packages change only in version.

### Upgrade notes

- **A default compose install now runs browser-node under a custom seccomp profile that lets the container create
  user namespaces.** Chromium's own sandbox needs them, and Docker's default profile refuses them to a container
  without CAP_SYS_ADMIN. The profile is moby's default plus `chroot`, `clone` and `unshare`
  (`controller/app/browser/seccomp/`); `docker_ephemeral` containers get it too. It exposes the kernel's
  user-namespace code to code in the container, and in exchange every renderer runs sandboxed. That is the better
  trade for a browser that renders arbitrary pages: a renderer exploit no longer starts with every syscall the
  container allows. To keep the old setup under compose, set both `BROWSER_SANDBOX=off` and
  `BROWSER_SECCOMP_PROFILE=builtin` (docs/deployment.md, "Chromium's sandbox"). On a host whose Docker daemon sets
  its own `seccomp-profile`, 1.14.0's profile replaces that one, and `builtin` means moby's built-in profile, not the
  daemon's: point `BROWSER_SECCOMP_PROFILE` and `ISOLATED_BROWSER_SECCOMP_PROFILE` at your profile plus the
  auto-browser entry to keep it.
- **The controller now runs as the owner of your data directory, or as uid 10002, not as root.** A Linux checkout
  whose `./data` belongs to you runs it as you; Docker Desktop and named volumes run it as uid 10002 (never
  browser-node's 10001). It holds no capabilities and runs with no_new_privs. At start, the
  root-owned files earlier releases left in the controller's own `/data` subtrees are handed to that user, and
  `data/api-token` stays readable by its owner. `CONTROLLER_RUN_AS=root` restores the root controller; it is not
  recommended, and readiness warns while it is set. With the isolation overlay on Docker Desktop, the controller
  joins group 0 to use the Docker socket.
- **`BROWSER_SANDBOX=on` now also gates shared mode**: every session is refused, and readiness fails, while the
  shared browser-node's connect-time state is not a verified `on`, including a browser-node image older than 1.14.0.
  Under `on`, `browser.cdp_attach` is refused; a `CDP_CONNECT_URL` Chrome is the operator's own and is reported as
  attached, not checked.
- **Rolling back**: after running an older release on the same data, delete `data/.auto-browser-owner` before
  starting 1.14 again, so the files the older release created as root are handed over. A container without
  DAC_OVERRIDE or DAC_READ_SEARCH cannot look inside its own unreadable directories: chown `./data` by hand then.
- **A capability-less uid 0 still owns the image**: under `cap_drop: [SETUID]` or `[SETGID]`, or a `cap_add` set
  without SETUID or SETGID, a compromised controller could rewrite the image and regain the container's capabilities
  on a restart. The entrypoint names them; prefer `cap_drop: [ALL]`, `user: "10002:10002"`, or `read_only: true`
  with a tmpfs for `/tmp`, which screenshot OCR needs (docs/deployment.md).
- **A controller that cannot switch users** (`cap_drop: [ALL]`, `cap_drop: [SETUID]` or `[SETGID]`, or `cap_add`
  without SETUID or SETGID) starts as a uid 0 with no capabilities at all, and refuses to start, in one line, when
  it cannot enter the API token's directory or read the token the controller would read. A directory it cannot see,
  not there yet or under one it cannot search, is left to the controller, which creates it or says why it cannot.
  Run it as `user: "10002:10002"`, or add `cap_add: [CHOWN, DAC_READ_SEARCH, SETUID, SETGID]` (docs/deployment.md).
  Data owned by 65534 (root-squashed NFS) runs as 65534.

### Security

- **Chromium runs with its own sandbox in browser-node and every isolated container** (`BROWSER_SANDBOX=auto`, the
  default). It launched with the sandbox off, so a renderer exploit ran with every syscall the container allowed.
  browser-node now checks in `/proc` that renderers really are sandboxed; where a host refuses the user namespace
  (Ubuntu 23.10 and later restrict it with AppArmor), `auto` runs Chromium unsandboxed with a WARNING that names the
  cause, `on` refuses to start, and `off` keeps the old behaviour. Readiness reports every browser's state.
- **The controller no longer runs as root** (see the upgrade notes).
- **A closed isolated session's profile and downloads are removed.** A controller that is not root could not delete
  the browser user's files, and the error was ignored, so the session's cookies stayed on disk; they are now emptied
  as the browser user, and anything left is a WARNING with its path.
- **The controller reads the browsers' endpoint files without following links,** and no error quotes their
  content: a link planted at a Playwright endpoint file could have put a file the controller can read, its API token
  included, into its log. An endpoint is a short ws:// or wss:// URL in printable ASCII, or it is refused.

### Fixed

- **When screenshot PII scrubbing cannot run, the WARNING (and the error, under `PII_SCRUB_SCREENSHOT_STRICT=true`)
  says what its reason needs.** Both said to run the Docker image, which ships tesseract, even when the controller
  already ran it and its OCR run failed, for example for want of a writable temporary directory under
  `read_only: true`. A failed OCR run now names that check, `OCR_ENABLED=false` names the setting, and the cause of
  the failure is logged at DEBUG.

### Added

- A weekly CI check (`scripts/check_chromium_freshness.py`) fails when Chrome stable for Linux is a major ahead of the
  Chromium the pinned Playwright bundles, when a newer Playwright bundles a newer Chromium, or when moby's default
  seccomp profile has moved away from the one the sandbox profile is built from.

### Changed

- CI's compose-smoke prints each browser's measured sandbox state, and checks that the controller runs as the owner
  of `./data`.

## [1.13.1] — 2026-11-04

A security release over 1.13.0 (GHSA-q9w4-3w52-f9f2). A page on a host `ALLOWED_HOSTS` refuses could open a window that
reached the agent anyway, and with `docker_ephemeral` isolation the controller answered API requests from a session's
own Docker network. 1.13.1 judges every window when it is created, refuses requests from session networks, and runs
shadow browsing's Chromium with its sandbox on. Only the controller image changes: the browser-node image and the
client, LangChain and MCP bridge packages change only in version.

### Upgrade notes

- **With `ALLOWED_HOSTS` refusing any host, each browser gets a window-birth watcher** (one browser-level CDP
  session). A browser it cannot attach to gets no session: creating one answers `window_birth_watcher_unavailable`
  (503, retryable), as the pre-request gate's own failure does, and `/readiness` reports the watcher. With
  `ALLOWED_HOSTS` empty or `*` nothing changes.
- **A popup becomes readable one CDP round trip after it is reported.** `activate_tab` waits for its verdict, at most
  10 seconds, rather than refuse it. A popup a clean tab opens within 2 seconds of a refused tab closing is refused:
  open it again after those 2 seconds.
- **Requests from a `docker_ephemeral` session network are refused (403).** Nothing in the shipped setup calls the
  controller from a session's browser container.
- **Shadow browsing launches its headed Chromium sandboxed,** and a controller running as root refuses it. On Linux
  the sandbox needs unprivileged user namespaces.

### Security

- **A window that a refused page opened could reach the agent.** The controller judged a popup by its opener
  when Playwright reported it, and Playwright reports a window only once its first navigation commits. A window
  whose first navigation committed nothing was reported after the agent's next navigate had cleared the opener,
  so it was judged clean and read. The controller now judges every window when its CDP target is created, by its
  opener, and closes a refused page's window that Playwright never reports once nothing justifies it. It fails
  closed: a browser it cannot watch gets no session (`window_birth_watcher_unavailable`, 503, retryable), and
  `/readiness` reports the watcher. With `ALLOWED_HOSTS` empty or `*` nothing changes and nothing attaches.
  What changes for legitimate popups:
  - a reported popup becomes readable one CDP round trip later than before (`activate_tab` waits for it, at most
    10 seconds), and what it logged meanwhile reaches the agent once it is judged clean, except for a popup that
    closes before its target id is read (within milliseconds of loading, longer on a busy browser), which is
    left unjudged and loses what it logged;
  - with the watcher attached and its reads succeeding, the one new refusal is a popup opened within 2 seconds of
    a refused tab closing;
  - a window the controller cannot judge (its target id cannot be read, or it opened while the watcher was down)
    is refused as unjudged, and the refusal says so and how to open it again;
  - each reported popup and open-tab tab keeps one page-level CDP session for its life: reading its target id
    opens it, and detaching it lost the failed-request and download events of the windows that page opens.

  The rarer fail-closed cases are listed in [`docs/deployment.md`](./docs/deployment.md#when-a-page-is-refused).
- **The controller refuses requests from `docker_ephemeral` session networks.** It joins each session's network to
  reach that browser, so in 1.13.0 code that broke out of a session's browser could still reach the API at the
  controller's address there, with only the token in its way. Browser containers never call the
  controller, so it now answers 403 to any request whose direct peer is on a live session network, before the Host
  check, the rate limiter and the token check. Forwarded-for headers are ignored. A session network that reports no
  subnet is not used: the session fails to start rather than run unfenced. On Docker Desktop a session container can
  still reach the API port published on `127.0.0.1` through `host.docker.internal`, where the controller sees the
  host's own address; the Host allowlist and the token refuse it there.
- **Shadow browsing runs its headed Chromium with Chromium's sandbox on.** It launched with `--no-sandbox`, and since
  the shipped controller image has no browser for it, that meant host runs, where the sandbox works. A controller
  running as root, where Chromium cannot start sandboxed, now refuses shadow browsing. When the sandboxed launch
  fails (on Linux it needs unprivileged user namespaces), the error says so, and the controller log has Chromium's
  own message.
- **`/docs` and `/redoc` load pinned Swagger UI (5.34.0) and ReDoc (2.5.4) with Subresource Integrity hashes,** and
  a Content-Security-Policy that admits nothing else from another origin (no Google Fonts, no third-party favicon,
  no ReDoc logo from cdn.redoc.ly). Swagger's Authorize box takes the API token, and the pages loaded a floating
  major version from a CDN with no integrity check.
- **The smoke and doctor scripts no longer put the API token on curl's command line,** where every local user could
  read it in the process list. It reaches curl as a config on stdin, and stays out of `bash -x` traces.

### Fixed

- **A browser container that could not be removed no longer keeps its session network** (and its address-pool slot)
  until the next start: it is disconnected first.
- **A foreign Docker network holding a session network's name** gives an error naming it and what to do, instead of
  Docker's bare conflict.
- **The shadow-browse route logs why it refused** (disabled, a root controller, no sandbox); callers still get a
  generic 400.

### Changed

- CI's compose-smoke runs with a `VNC_PASSWORD` on the shared browser-node, so its VNC-authentication checks run.

## [1.13.0] — 2026-11-03

A security release over 1.12.4 (GHSA-4c52-f6vr-xrrf). A browser container that a page compromised could take over
other sessions' browsers and desktops and, on a controller without a token, the controller's API. 1.13.0 isolates each
`docker_ephemeral` session on its own network with its own noVNC password, makes a local controller generate and
require a token, and drops the browser containers' Linux capabilities. **It changes a default that clients rely on:
read the upgrade notes first.** Update your checkout (its compose files carry the container hardening), the
controller and browser-node images, and the client, LangChain and MCP bridge packages, together.

### Upgrade notes

- **A controller with no `API_BEARER_TOKEN` now requires a token it generates.** On first start, a loopback controller
  with no configured credential writes a random token to `API_TOKEN_FILE` (`/data/api-token`, which is
  `./data/api-token` in your checkout with the shipped compose, which pins that path). It then demands that token on
  every API and MCP request; health checks, `/version`, the dashboard page and, on loopback, the API docs are exempt.
  Deployments that already set `API_BEARER_TOKEN` or `API_BEARER_TOKENS` keep using their token, and the file is
  ignored. Point each client at the token:
  - **stdio MCP clients** (Claude Desktop, Cursor): set `AUTO_BROWSER_TOKEN_FILE` to the absolute path of
    `data/api-token` in your checkout, and use this release's bridge (`uvx auto-browser-mcp@latest`). An older bridge
    ignores that setting, so set `AUTO_BROWSER_BEARER_TOKEN` to the file's contents instead. The repo's own wrapper
    (`make stdio-bridge`, `scripts/mcp_stdio_bridge.py`) finds the file itself for a loopback URL.
  - **HTTP MCP clients:** send `Authorization: Bearer <token>`. For Claude Code, run this from the auto-browser folder:

    ```bash
    claude mcp add --transport http --scope user auto-browser http://127.0.0.1:8000/mcp \
      --header "Authorization: Bearer $(cat data/api-token)"
    ```

    [`docs/mcp-clients.md`](./docs/mcp-clients.md) covers Codex, Cursor, VS Code and Antigravity.
  - **The Python SDK and LangChain:** pass `token_file="data/api-token"` to `AutoBrowserClient`, `AutoBrowserTool`,
    `AutoBrowserTool.list_tools` and `AutoBrowserNode`. A relative path resolves against the working directory. The
    client reads the file when it is constructed; the LangChain tools and the bridge read it on every call.
  - **The dashboard** asks for the token once per tab, or takes it in the URL as `/dashboard#token=<token>`.
  - **Curl and scripts** send the header.
  - **A Prometheus scrape of `/metrics`** uses `authorization: { type: Bearer, credentials_file: <path> }`. The
    controller resets `data/api-token` to mode 0600 at every start, so a Prometheus running as another user needs its
    own readable copy, or set `API_BEARER_TOKEN` and give it that.
  - **Pages a browser opens directly,** such as `GET /sessions/{id}/replay` and `/artifacts/...` links, cannot send
    the header. They now need the token, as they already did on token deployments. For an agent run, the dashboard's
    replay panel (which takes the job id) works; a session's `/replay` page has no tokenless replacement.
  - **Update your checkout as well as the images.** This release's `.gitignore` covers `data/api-token`. On an older
    checkout, add `data/api-token` to `.gitignore` yourself, or `git add -A` can commit it.
  - **Host runs** (not Docker): a loopback controller with no token that cannot write `API_TOKEN_FILE` (default
    `/data/api-token`, rarely writable outside a container) now refuses to start. Set `API_TOKEN_FILE` to a path
    under your user, or set `API_BEARER_TOKEN`. On Windows the default resolves to `C:\data\api-token` on the
    current drive, whose inherited permissions let other local users read and replace it, so set it there too.
  - **A token you place in `API_TOKEN_FILE` yourself** must be at least 32 printable characters, or the controller
    refuses to start. It is used in every scope, so a mounted secret works for an exposed deployment too.
  - **`API_ALLOW_TOKENLESS_LOOPBACK=true` restores the tokenless loopback API.** It is ignored in production, and it
    reopens the hole: any container on the compose network can drive that controller.
- **Each `docker_ephemeral` session gets its own Docker network** (`ISOLATED_BROWSER_NETWORK_MODE=per_session`, the
  new default). The controller joins that network for the session's life.
  - An isolated browser no longer reaches compose-network services by name or container address: browser-node's
    Playwright server, or a proxy sidecar named in `DEFAULT_PROXY_SERVER` or a proxy persona. Ports published on the
    host stay reachable, browser-node's noVNC included, and so does the controller. Publish such a proxy another way,
    or use `ISOLATED_BROWSER_NETWORK_MODE=shared`.
  - `ISOLATED_BROWSER_NETWORK` now applies only with `ISOLATED_BROWSER_NETWORK_MODE=shared`. With `per_session` it
    is ignored, with a warning.
  - `per_session` needs the controller to run as a container on the isolation Docker daemon. A controller run on the
    host needs `shared`, and so does one that reaches another daemon through `ISOLATED_DOCKER_HOST`. A
    docker-socket-proxy needs `NETWORKS=1` as well as `CONTAINERS=1` and `POST=1`.
  - Session networks are named `<container>-net`. At startup the controller removes leftover session networks along
    with leftover containers, so run one isolation controller per Docker daemon.
  - Docker's default address pools allow about 30 bridge networks per daemon, shared with the default bridge, the
    compose network and other projects. Above roughly 25 concurrent sessions, widen `default-address-pools` in the
    daemon's `daemon.json`.
- **Each isolated session's noVNC has its own random password, and isolated containers no longer receive the
  operator's `VNC_PASSWORD`.**
  - The takeover URL in a session's own record carries the password in its URL fragment, so noVNC connects without
    asking. That record is what creating or getting a session, remote access and the takeover request return, over
    REST and MCP, so over MCP it reaches the calling model. Treat that URL as a secret.
  - The password is 8 characters, the most VNC authentication uses, and that authentication can be cracked offline by
    anyone who watches the connection. Use the HTTPS tunnel modes when the takeover leaves the machine.
  - Lists, observations and stored records keep the password-free URL.
  - `VNC_PASSWORD` now guards only the shared browser-node. Set it in `docker_ephemeral` deployments; readiness warns
    when it is missing.
- **Browser containers keep only five Linux capabilities** (`CHOWN`, `DAC_OVERRIDE`, `KILL`, `SETGID`, `SETUID`),
  with `no-new-privileges`; browser-node also gets `pids_limit: 2048`, which counts threads. The controller runs with
  `no-new-privileges`. With the isolation overlay, IP forwarding is also off in the controller. A custom image built
  on browser-node that needs more capabilities has to add them to the compose service's `cap_add`; isolated session
  containers always get these five, and no setting widens them.
- **`/docs`, `/redoc` and `/openapi.json` answer without a token on a loopback deployment only,** so a browser can
  open them, with or without a configured token. Swagger's Authorize button takes the token, and the OpenAPI schema
  now declares a global `bearerAuth` scheme, which changes generated clients. An exposed deployment still requires
  the token there.

### Security

- **A local controller generates and requires its own token.**
  - Before, a controller with no `API_BEARER_TOKEN` (the default compose setup) answered unauthenticated requests
    whose Host header named a loopback host. Native code in any container on the compose network can send that
    header, and it reached stored-login export, approvals and agent runs on the operator's provider keys.
  - A wrong-token guess at `/metrics` or `/artifacts` now counts against the per-IP rate limit.
  - The escape hatch never applies in production.
  - The controller logs a startup warning when a loopback `API_BEARER_TOKEN` or `API_BEARER_TOKENS` entry is shorter
    than 32 characters.
- **`docker_ephemeral` sessions no longer share a network.** Every session's browser container used to join the
  controller's network, as did browser-node. Each one's Playwright server answered `GET /json` with its WebSocket
  path and checked neither Host nor Origin. Code in one session's container could therefore drive every other
  session's browser.
- **Each isolated session's noVNC has its own password.** A published noVNC port was reachable from other sessions'
  containers: by container address, and on Docker Desktop through `host.docker.internal`. Native code can forge the
  Host and Origin headers noVNC checks, so without a password the session's desktop was open to it. A shared
  `VNC_PASSWORD` did not help, because each container held a copy its browser user could read.
- **Browser containers drop every Linux capability except the five their entrypoint uses.** Browser-node, the isolated
  browser containers and the controller run with `no-new-privileges`. Chromium runs without its own sandbox in these
  containers, so this narrows what a renderer exploit gets.
- **The isolation controller no longer forwards IP traffic** between the session networks it joins
  (`net.ipv4.ip_forward=0`).
- **The stdio bridge never follows a redirect.** Python's urllib re-sent a request answered 301, 302 or 303 as a GET
  to the redirect's target with the same headers, so a redirecting endpoint received the bridge's token, on any host.
  MCP never redirects, and the bridge now reports a redirect as an HTTP error.

### Added

- `API_TOKEN_FILE` and `API_ALLOW_TOKENLESS_LOOPBACK` (above).
- `--token-file` / `AUTO_BROWSER_TOKEN_FILE` for the stdio bridge, read on every request, and `token_file` for the
  Python SDK and LangChain.
- `ISOLATED_BROWSER_NETWORK_MODE` (`per_session` or `shared`).

### Fixed

- **Stealth sessions sent half a user agent.** The `USER_AGENT_POOL` default was joined and split on commas, and every
  Chrome UA contains `(KHTML, like Gecko)`. So each context with `STEALTH_ENABLED=true` got a fragment such as
  `like Gecko) Chrome/149.0.0.0 Safari/537.36` as its user agent, which is a stronger bot signal than the default.
  Entries are now separated by `|` or newlines. A value with neither is one user agent, commas included, so a
  `USER_AGENT_POOL` naming a single UA now works too.
- **The stealth UA pool claims Chrome 156 and 155, and Edge 156,** to match the Chromium 156 that 1.12.4's
  browser-node ships. It claimed Chrome 148 and 149, while the browser's Client Hints (`Sec-CH-UA`,
  `navigator.userAgentData`) report Chromium 156.
- **Attach modes on Chrome 155 and later: the documented switch names a second feature.** While the pre-request
  gate is attached (`CDP_CONNECT_URL`, `browser.cdp_attach`), Chrome 155+ aborts a credentialed cross-origin request
  that needed a CORS preflight once it is redirected (a `fetch` with `credentials: "include"` and a custom header,
  answered 302 to another origin), in every tab, the operator's own included (Playwright #43242). Start that Chrome
  with `--disable-features=BlockOriginHeaderModificationOnRedirect,AvoidCorsURLLoaderRestartOnRedirect`. The
  readiness check, the gate's explanation and the docs name both. `browser-node` and every browser the controller
  launches are not affected: Playwright 1.64 disables the feature there.
- **The stdio bridge on Windows spoke the console's code page, not UTF-8.** A client that launches it with pipes
  (Claude Desktop, Cursor) handed it cp1252. `tools/list` went out as invalid UTF-8, and observing a page with text
  outside cp1252 crashed the bridge and left its browser session open. It now reads and writes UTF-8 on every
  platform.
- **`docker_ephemeral` on Docker Desktop for Windows:** every isolated session failed to start ("too many colons"),
  because the controller turned the Windows path behind `/data` into a Linux one. It now passes the Windows path
  through.
- **The dashboard's replay screenshots load again on a controller with a token.** They were bare image links, which
  cannot send a token. The session list's noVNC link now opens the session's own record, which carries its noVNC
  password.

## [1.12.4] — 2026-11-03

A browser update over 1.12.3. The browser-node image moves from Chromium 151 to Chromium 156, which has the fixes
for two V8 bugs that were exploited in the wild. Update the browser-node and controller images together. The client,
LangChain and MCP bridge packages change only in version; updating them alone does not deploy the fix.

### Upgrade notes

- **Update the controller and browser-node together.** Both run Playwright 1.64.1, and Playwright's client and
  server must match. If `ISOLATED_BROWSER_IMAGE` names an image explicitly, point it at the new browser-node image,
  and close isolated sessions started before the upgrade.
- **Running the controller from a checkout** rather than the image: after installing the new requirements, run
  `python -m playwright install chromium`, so that Playwright's own Chromium is the new one too.

### Security

- **Chromium 156.0.8078.4, up from 151.0.7922.34: Playwright 1.64.1 on the pip and npm sides together, up from
  1.62.0.** The browser that renders pages, in browser-node and in every `docker_ephemeral` session container, now
  includes the fixes for:
  - CVE-2026-85046, a V8 type confusion fixed in Chrome 152.0.7977.82;
  - CVE-2026-87491, a V8 out-of-bounds write fixed in Chrome 153.0.8010.36;
  - the other security fixes Chrome shipped from 152 to 156.

  Google reported both V8 bugs exploited in the wild, and both are on CISA's Known Exploited Vulnerabilities list.
  Playwright's build trails Chrome stable, which was 156.0.8078.79 on 2026-10-29, so a few of the latest Chrome 156
  fixes are not in it yet.

### Changed

- Playwright 1.64's default `--disable-features` list:
  - adds `AvoidCorsURLLoaderRestartOnRedirect`, `NetworkTimeServiceQuerying` and `AimEnabled`;
  - drops `BoundaryEventDispatchTracksNodeRemoval`.

  The copy browser-node and the controller pass, which keeps storage partitioning on, follows it.
- A top-level navigation answered 204 no longer shows up in a session's request failures. Playwright 1.64 reports
  it as finished, not failed with `net::ERR_ABORTED`. Under `ALLOWED_HOSTS` it still ends the refused navigation it
  belongs to, as before.

## [1.12.3] — 2026-11-03

A patch release over 1.12.2. Whitespace around the controller's bearer token and the skills curator's API key no longer
matters, and one security fix: an `API_BEARER_TOKEN` made only of whitespace worked as a credential. Update the
controller (its image, or your source checkout) to get the fixes. The client, LangChain and MCP bridge packages change
too: they strip the token they send. If your token has spaces or tabs around it, update the controller before the
clients (Upgrade notes).

### Upgrade notes

- The 32-character floor for `API_BEARER_TOKEN` (production, or reachable off the box) now measures the token without
  its surrounding whitespace. A token that cleared it only because of padding is refused at startup; replace it with a
  longer one.
- If your `API_BEARER_TOKEN` has spaces or tabs around it, update the controller before the clients. The new clients
  send the token stripped, which an older controller compares with the padded value and refuses; the new controller
  accepts both.

### Security

- **An `API_BEARER_TOKEN` made only of whitespace is no longer a credential (#252).** It was compared like any other
  token, so `Bearer` followed by the same whitespace authenticated under uvicorn's default HTTP parser, and a run of 32
  or more spaces even cleared the production length floor at startup. It now counts as unset, as an empty
  `API_BEARER_TOKEN=` already did. Without named `API_BEARER_TOKENS`, a controller reachable off the box or running with
  `APP_ENV=production` refuses to start ("API_BEARER_TOKEN is required"), and one on loopback otherwise runs as the
  documented no-token default and logs the existing warning. Exploiting it needed an operator to have set such a token;
  nothing ships one.

### Fixed

- **Whitespace around the bearer token no longer matters (#252).** The controller compared the whole `Authorization`
  header with `Bearer <API_BEARER_TOKEN>`, byte for byte, so a token pasted with a space or newline around it matched
  only a client that sent the same whitespace, and a trailing newline (common in secret files) matched nothing the HTTP
  parser would pass through. The controller now strips `API_BEARER_TOKEN` and `WITNESS_REMOTE_API_KEY` (named
  `API_BEARER_TOKENS` were already stripped), and ignores spaces and tabs around the token in the header it receives
  (`Bearer` must still be followed by a space), so curl, the repo's shell helpers and third-party MCP clients that send
  a padded token still match. The rate limiter keys on the same normalized header, so every spelling of one token shares
  its bucket. The first-party senders strip the token before sending: the MCP stdio bridge (`--bearer-token`,
  `AUTO_BROWSER_BEARER_TOKEN`), the Python SDK client, the LangChain `AutoBrowserTool` and `AutoBrowserNode`, the eval
  client behind `scripts/agent_eval.py`, and the dashboard. A client given a whitespace-only token sends no
  `Authorization` header. Padding the HTTP library refused (a newline after the bridge's token, a space before the
  witness key) used to put the whole value in the bridge's error reply and in the controller's witness-delivery warning;
  it is stripped before sending now.
- **The skills curator's API key is stripped too (#251).** 1.12.2 strips whitespace around the eight provider keys in
  the controller's settings, but the curator (`CURATOR_ENABLED`) reads `ANTHROPIC_API_KEY`, `OPENAI_API_KEY` or
  `GEMINI_API_KEY` from the environment itself, so a key with a space or newline around it still went out as-is and the
  provider refused it. The curator now strips it as well, and a key that is only whitespace counts as unset.

## [1.12.2] — 2026-11-02

A controller patch release over 1.12.1. The OpenAI-compatible providers now work on models that refuse a named
`tool_choice`, a provider API key pasted with whitespace around it works, and the controller's dependencies are
updated. The client, LangChain and MCP bridge packages change only in version; update the controller image to get it.

### Changed

- Controller dependencies: FastAPI 0.162 (`>=0.162.0,<0.163`, up from `>=0.143.2,<0.144`; #235), and starlette
  1.10.0, pydantic-settings 2.16.1 and idna 3.20 (#239). Building the controller from source now needs setuptools
  84.2.1 or later (#234); pip's isolated build fetches it. Dev: ruff 0.17.3 (#239).
- CI and release actions: `actions/setup-python` 7.1.0, `docker/login-action` 4.7.0, and
  `pypa/gh-action-pypi-publish` 1.14.3 (#236). The last is the step that publishes to PyPI: 1.14.3 drops the revoked
  emSign root CA from the trust store it uses for Trusted Publishing and attestations
  ([GHSA-5xjx-3w67-w9x9](https://github.com/advisories/GHSA-5xjx-3w67-w9x9), critical).

### Fixed

- **OpenAI-compatible providers no longer stop at a 400 on `tool_choice` (#244, #246).** Every request named the
  `browser_action` tool with `tool_choice`, and some models refuse a named choice with a 400: Claude Opus 5.5, Sonnet
  5.5 and Fable 5.1 through `openrouter` (checked live on 2026-11-02), and, as DeepSeek documents, DeepSeek with
  thinking on (`deepseek-flash` and `deepseek-v4-pro`, set as `DEEPSEEK_MODEL` or `provider_model`). A 400 is not
  retried, so on these models `/agent/step` answered 400 and `/agent/run` ended with `status: "error"` at its first
  step, whose `error_code` was 400: the agent never acted. When the endpoint answers 400 and the error mentions
  `tool_choice`, the request is now sent once more without `tool_choice`. Both the message and the whole JSON error
  body are searched, because OpenRouter can carry the upstream text only in `error.metadata`. If the endpoint accepts
  that request, later requests from that provider to that base URL and model go without `tool_choice` from the start,
  until the controller restarts, and the controller logs the switch at `INFO`; if it refuses it, its error is raised
  and nothing is remembered. Endpoints that honour the named choice are unchanged: it is still sent first, and any
  other error is handled as before. The cost is one extra rejected request per model per controller process, or one
  per request already in flight when the first refusal comes back. An endpoint that refuses the request without
  `tool_choice` too, such as vLLM 0.14 and later started without `--enable-auto-tool-choice` and `--tool-call-parser`,
  is not helped, and pays the extra request on every step.
- **A provider API key with a space or newline around it now works (#248).** The eight provider keys
  (`OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, `OPENROUTER_API_KEY`, `XAI_API_KEY`, `DEEPSEEK_API_KEY`,
  `MINIMAX_API_KEY` and `OPENAI_COMPATIBLE_API_KEY`) were sent exactly as set. On OpenRouter, a key pasted with a
  leading space made every request a 401 ("Missing Authentication header") while `/agent/providers` still showed the
  provider as configured. Surrounding whitespace is now stripped, and a key that is only whitespace counts as unset.

## [1.12.1] — 2026-10-30

A controller patch release over 1.12.0. Most of its fixes concern the page a navigation the gate stopped leaves
behind, Chrome's error page (`chrome-error://chromewebdata/`). One closes a DevTools session leak that any page could
hit. The client, LangChain and MCP bridge packages change only in version; update the controller image to get it.

### Upgrade notes

- **Status codes that changed.** Over REST, a fork without `start_url` and a shadow browse from Chrome's error page
  answer 400 (1.12.0: 403 and 500). Over MCP, both answer a fixed `error` with no `code` (1.12.0:
  `not_permitted`). A shadow browse from a refused, `data:` or `blob:` page answers 403 (1.12.0: 500).
- **A new key, absent unless a navigation was stopped.** `blocked_navigation` can now appear on observe,
  `browser.get_html` and an action result's `after` observation, beside the tab list's.

### Fixed

- **Fork and shadow browse from Chrome's error page.** A session whose last navigation the gate stopped, or that
  failed, sits on `chrome-error://chromewebdata/`. `POST /sessions/{id}/fork` without `start_url`, and
  `POST /sessions/{id}/shadow-browse`, now answer 400 before exporting any state, and `detail` says the page is
  Chrome's error page for a navigation that was stopped or failed; for fork, it says to pass `start_url`, which
  works as before. In 1.12.0, fork exported the session's state and then answered 403 "Not permitted", and shadow
  browse answered an unhandled 500: a REST client that branches on the status now sees 400 where it saw 403 or
  500. Over MCP, `browser.fork_session` and `browser.enable_shadow_browse` answered
  `{"error": "URL scheme 'chrome-error' is not allowed; only http and https are", "code": "not_permitted"}`; they
  now answer the fixed text as `error`, with no `code`.
- **Shadow browse over REST from a refused, `data:` or `blob:` page** answered an unhandled 500 with a traceback.
  It answers 403, as fork does: a page `ALLOWED_HOSTS` refuses gets the page routes' detail, any other refusal
  "Not permitted".
- **The built-in agent loop saw no label.** `/agent/step`, `/agent/run` and the queued and cron runs prompt the
  model with a compact observation that dropped `blocked_navigation`, so on Chrome's error page the model saw the
  page with no word on what was stopped. The compact observation keeps it.
- **A DevTools session left attached after a slow target lookup.** The read of a page's target id is bounded. When
  the bound fired while the browser was still opening the session the read uses, the session it then opened stayed
  attached for the life of the page. It is now detached once it opens.

### Changed

- **The error page says what was stopped.** While a session's page is Chrome's error page for a navigation the gate
  stopped, `observe` (`GET` and `POST /sessions/{id}/observe`, MCP `browser.observe`), `browser.get_html` and an
  action result's `after` observation (so the `actions.jsonl` record and the witness receipt built from it) carry
  `blocked_navigation`: the origin of the stopped request, the reason and an explanation, as the tab list did in
  1.12.0. The error page's own DOM is returned as before; it carries the refused URL in full, path and query
  included, since the page chose that URL. The label goes once a later request of the page continues, whatever
  became of it. The tab list decides it on the URL it lists, as 1.12.0 did, so a tab listed as allowed never
  carries one; observe takes the active tab's, so the two agree and the block is looked up once per observation.

## [1.12.0] — 2026-10-29

A controller feature release over 1.11.2: pre-request blocking. A top-level navigation to a host `ALLOWED_HOSTS`
refuses is now stopped before Chromium sends it, rather than refused after the page loads. The client, LangChain and
MCP bridge packages change only in version; update the controller and browser-node images to get it.

### Upgrade notes

- **On by default.** `PRE_REQUEST_BLOCKING` defaults to true. The gate runs whenever `ALLOWED_HOSTS` refuses
  something: not when it is empty or contains `*`. `PRE_REQUEST_BLOCKING=false` restores 1.11.2's behaviour.
- **What a stopped navigation answers.** It answers `browser_action_blocked` (REST 403, `retryable: false`), with a
  message and `url` that name only the refused origin. That covers:
  - `navigate`;
  - a session's `start_url`, including one that leaves for a refused host while it settles;
  - a tab opened onto a URL;
  - a shadow browse.

  In 1.11.2 a refused `navigate` already answered `browser_action_blocked` ("Action blocked by policy"). A
  `start_url` or a new tab's URL answered `not_permitted` (REST 403 `{"detail": "Not permitted"}`), and still does
  when the page is refused only after it commits. A URL refused as written is refused before anything is sent, as
  before. A click whose navigation was stopped succeeds and reports `target.blocked_navigations`.
- **Two new answers.**
  - A browser the gate cannot attach to gets no sessions: `pre_request_gate_unavailable` (503, retryable).
  - If the gate detaches from a browser that is still running, a replacement attaches and that browser's sessions
    are closed. The next call on one answers `session_closed` with `reason: "request_gate_lost"`, over REST and MCP.
- **Attach modes** (`CDP_CONNECT_URL`, `browser.cdp_attach`).
  - **The switch.** Start that Chrome with `--disable-features=BlockOriginHeaderModificationOnRedirect` and set
    `CDP_BLOCK_ORIGIN_ON_REDIRECT_DISABLED=true`. Without the switch, the controller stops cross-origin 307/308 POST
    redirects in its own sessions, and Chrome fails the same redirects in the operator's own tabs while the
    controller is attached.
  - **The operator's tabs.** Every navigation in that Chrome, the operator's included, waits on the gate's reply
    (about 13 ms). Rarely, a navigation to a refused host fails closed in a tab whose frame the gate cannot
    classify.
- **Saved auth profiles.** Third-party storage partitioning is back on in the browsers the controller launches, as
  in Chrome. A third-party iframe's `localStorage` is now keyed to the top-level site, so a saved auth profile no
  longer carries it. Cookies and first-party logins are still carried.

### Added

- **Pre-request blocking.** One browser-level DevTools Fetch session per browser fails the main-frame request of a
  controller session's page when `ALLOWED_HOSTS` refuses its URL, every redirect hop and a popup's first request
  included. Iframes, contexts the controller did not create (an attached Chrome's own tabs) and allowed URLs go
  through.

  The guard that refuses a page after it commits stays on behind the gate, and still catches what the gate cannot
  see:
  - speculation-rules prefetch and bfcache restores in attach modes, and prefetch in a launched browser where it
    could not be turned off (`/readiness` warns);
  - a same-site refused iframe's service worker serving a popup's first navigation, or one the popup makes before
    its bypass is set;
  - `blob:` navigations a refused iframe makes;
  - requests held when the gate detaches, or started before its replacement attaches.

  Iframes and subresources of other hosts are still not filtered. See
  [`docs/deployment.md`](./docs/deployment.md#stopped-before-the-request-is-sent).
- **Audit and tabs.** Stopped navigations are audited as `navigation_blocked` with `source: "request"`, and the tab
  list marks a stopped tab with `blocked_navigation`.
- **Readiness.** `/readiness` and MCP `browser.readiness_check` report a `pre_request_gate` check. It warns at worst;
  it never fails readiness.
- **`CDP_BLOCK_ORIGIN_ON_REDIRECT_DISABLED`,** for an attached Chrome started with
  `--disable-features=BlockOriginHeaderModificationOnRedirect`.

### Changed

- **Prefetch.** While pre-request blocking is on, the browsers the controller launches turn speculation-rules
  prefetch off when they are acquired.
  - A runtime preference, read back and reported by `/readiness`, is the verified control.
  - The browser-node image also carries the `NetworkPredictionOptions` managed policy as a second layer. It is
    installed at both policy paths, because which one that Chromium build reads is unverified.
- **Service workers.** While pre-request blocking is on, pages the controller owns bypass them.
- **Storage partitioning.** Third-party storage partitioning is back on in the browsers the controller and
  browser-node launch, whatever the setting. Playwright turns it off by default.

## [1.11.2] — 2026-10-29

A security release over 1.11.1, with four advisories:

- GHSA-3pv7-p7w6-q93q (high): a web page could reach the browser desktop through VNC on port 5900,
  bypassing noVNC's Origin check.
- GHSA-9wxr-2vcc-9x6c (moderate): governed approvals could be forged for a tool call, reused after their
  action started, or skipped by the cron tools.
- GHSA-j5hf-3vw7-g4cp (moderate): content of a page outside `ALLOWED_HOSTS` reached the agent through
  popups, logs, downloads, cookies and the pages it chose.
- GHSA-xq9j-p4rw-q2cq (moderate): a page could stop a session's witness receipts; each later action ran,
  then reported an error.

Two more security fixes, to witness verification and to staged skill candidates, have no advisory of
their own, and Fixed lists the rest, among them three that keep operators under named credentials out
of each other's MCP sessions, session ids and files.

To deploy the fixes:
- **update the controller**: its image, or your source checkout followed by
  `pip install -r controller/requirements.txt`, which now pins `idna`;
- **update the browser-node image**, which carries the VNC fix, and take the new `docker-compose.yml`,
  which no longer publishes 5900;
- if `ISOLATED_BROWSER_IMAGE` names an image explicitly, point it at the 1.11.2 browser-node image;
- close isolated sessions started before the upgrade, and recreate the containers.

The client, LangChain and MCP bridge packages change only in version; updating them alone does not
deploy the fixes.

Upgrade notes:
- **A VNC viewer pointed at port 5900 no longer connects.** Open noVNC on 6080 instead
  (`http://127.0.0.1:6080/vnc.html?autoconnect=true&resize=scale`, or the session's `takeover_url`),
  which asks for `VNC_PASSWORD` when you set one. `VNC_PORT` is removed from `.env.example`, the compose
  file and `make doctor`, and a new isolated session's `runtime` object has no `vnc_port` (the stored
  record of an earlier session keeps it). See `docs/deployment.md`, "Gateway recommendations".
- **Ask again for a governed tool call that was pending or approved when you upgraded.** An approval
  stored before 1.11.2 counts as a browser action's, which no tool call can spend: the agent repeats the
  call without its old `approval_id` (an approved one once you know it did not already take effect), and
  an operator approves the new request. A pending one left from before shows in the queue as a
  `request_human_takeover` action: reject it. With `AUTONOMOUS_APPROVALS=true`, that rejection stops the
  agent approving its repeated call itself only for a call that names no session: a session's rejection
  binds only within that session, which the upgrade's restart ends, so the agent approves the repeat in
  its new session unless you turn `AUTONOMOUS_APPROVALS` off.
- **An approval is spent when a call claims it, before its action runs.** If the action then fails,
  retryable refusals such as `element_not_stable` included, the same `approval_id` is refused, where
  1.11.1 let it run the action again: "was spent when its action started (...), so the action may have
  taken effect: observe the page, or check the outcome, before acting again. Only to do it again, repeat
  the call without approval_id, which asks an operator for a new approval". A spent approval does not
  mean its action failed: check what it did before you approve a repeat. Only a browser action that ends
  before it begins gives its approval back (its session closing, or an upload's file going, after the
  claim included), and the answer then carries `approval_given_back`: retry an `approved` one with the
  same `approval_id` once the cause is gone, except when the note says its session has closed: nothing
  can run it then, so repeat the call in a live session without `approval_id`. Which endings give back,
  and the REST status of each refusal, are in `docs/mcp-clients.md`, "When an approval is spent, and
  when it is given back".
- **A reject sent after a browser action claimed its approval, but before the action began,** stops
  the action (`approval_rejected`) and answers 200 with the record, still `executed`; the approval then
  becomes `rejected`. Once the action has begun, a reject is refused (a 409 over REST). A decision
  sent to another worker or replica while an action holds the approval is refused with a 409 ("has
  already been spent"), where 1.11.1 accepted a reject. See `docs/mcp-clients.md`, "Rejecting or
  approving while an action holds its approval", which also covers Windows hosts with the default file
  store.
- **A governed upload's file is checked before anyone is asked to approve it**, in
  `browser.execute_action` and the agent loop: a missing file is refused (`not_found` over MCP) and
  queues nothing. `browser.execute_approval` and `POST /approvals/{id}/execute` check it before they
  claim the approval, so a file gone since the approval leaves it approved.
- **An agent can no longer ask for approval of a `request_human_takeover` or `done` action, or run
  one**: it is refused with a 400 before anything is queued. `POST /approvals/{id}/execute` answers a
  409, without spending the approval, for a tool call's approval and for a `done` or a takeover approved
  before 1.11.2, each of which 1.11.1 answered there with a 400 ("Unsupported action" over MCP).
- **Approval webhooks and SSE approval events carry `origin`, a server-written `action_summary` and,
  for a tool call, `arguments_size`**, and their `reason` goes out on one line: a newline as `\n`, a
  tab or another control as its code point (`[U+0009]`). A sensitive `type` reads "text hidden at the
  agent's request (sensitive)" in the queue, the confirm dialog, the webhook and the SSE summary, where
  the dashboard read "(sensitive text hidden)": the agent can mark any typed text sensitive.
- **A governed tool call's arguments are kept whole beside its approval** (`<id>.arguments` in
  `APPROVAL_ROOT`, credentials left out), for `GET /approvals/{id}/arguments` and the queue's "View all
  N characters". The file goes when the call that spends the approval ends, or at the next start if the
  controller stopped during that call. A rejected one's goes once the rejection is older than
  `APPROVAL_TTL_MINUTES` (at the next approval request or start), and until then an operator can still
  approve it. One left pending, or approved and never run, keeps it until a call spends it, and nothing
  else sweeps it. See `docs/mcp-clients.md`, "What the operator is shown".
- **An approval an earlier version stored whose action 1.11.2 refuses is left out** (a navigate to a URL
  whose host a browser reads otherwise, below): listings leave it out, and fetching or executing it
  answers as an unknown id, so nothing can execute it, and the agent asks again. Fetching or listing it,
  from either store, logs a warning that names it and where it fails, never what it holds (a navigate
  URL's query can carry a token).
- **The cron tools ask for approval under governed approvals.** An agent that creates, triggers or
  deletes cron jobs with `workflow_profile=governed`, or on a controller with
  `FORCE_GOVERNED_APPROVALS=true`, now gets `approval_required`, and repeats the call with the
  `approval_id` once an operator approves; REST `POST /crons` and `POST /crons/{id}/trigger`, which need
  the bearer token, never ask. A job created by an earlier version keeps running as `fast`, and jobs
  cannot be edited: to govern one, delete it and create it again from a governed caller, or through
  `POST /crons` with `"workflow_profile": "governed"`, or turn on `FORCE_GOVERNED_APPROVALS`, which
  forces every run to `governed`. A governed job's run cannot continue past an action that needs an
  operator's approval: it stops there, and its session closes with the run, so that approval, once
  approved, can no longer be executed: it stays `approved`, and triggering the job again asks for a new
  approval in a new session. With `AUTONOMOUS_APPROVALS=true` the agent approves such an action itself
  and the run carries on. Run work that needs an operator's approval in an interactive session, or keep
  the job `fast` under a reviewed script. See `docs/mcp-clients.md`, "Cron jobs and
  FORCE_GOVERNED_APPROVALS".
- **A page `ALLOWED_HOSTS` refuses is read again only after the agent navigates it to an allowed URL, or
  a blocked action's rollback brings it back.** Until then observe, screenshots, the page-reading MCP
  tools and actions other than navigation refuse it (REST: 403), also after the controller has sent it
  back to `about:blank`, where they used to read the blank page, and after it has loaded an allowed URL
  on its own. A popup or blank window a refused page opened is refused with it. `go_back` leaves a
  refused page refused, where 1.10.0 through 1.11.1 let it leave a disallowed page; `reload` and
  `go_forward` are refused there, as before. A refused tab that is not the active one cannot be
  activated: close it, or open a new tab. See `docs/deployment.md`, "Reading a refused page again".
- **While a tab of the session can run a refused host's code, and for 2 seconds after it closes, the
  other tabs' own navigations are refused too.** Such a tab was refused for where it went, a refused
  host's redirect or its opener, is navigating through a refused host, or, refused only because of
  another tab or still waiting for its opener, is on a `blob:` or `data:` page or a blank one the
  controller did not send it to. A tab that loads a page on its own meanwhile (a link the agent clicks
  while the refused tab is open, a redirect, a script, a reload) is sent back to `about:blank`, and
  whatever it had loaded, a form in progress included, is lost. Close the refused tab if it is still
  open, then navigate the other one: the refusal says so. Each of the agent's actions on the session (a
  navigate, a click, typing, a key press), and opening a tab onto a URL, first waits out what is left of
  those 2 seconds, for at most 2 seconds from the call, and not while a refused tab is still open; the
  wait comes before the action begins, so a call cancelled meanwhile gives a claimed approval back. A
  tab refused this way that is not the active one cannot be activated, also once the refused tab is
  closed ("That tab loaded while another tab of this session was refused, or within 2 seconds after a
  refused tab closed, ..."): close it, or open a new tab. See `docs/deployment.md`, "Other tabs while
  one is refused".
- **A navigation to a URL that names another host to a browser than it shows is refused**, in every
  profile: a `navigate` action, `POST /sessions/{id}/actions/navigate`, `POST /sessions/{id}/tabs/open`,
  and a new session's or a fork's `start_url`. That is a backslash in its authority
  (`https://evil.example\@bank.example/`), a URL written without the `//` after its scheme or with extra
  slashes (`https:u:p@host/`), a percent-encoded host, an IPv4 address not written as a dotted quad
  (`http://127.1/`), a host a browser maps to another name beyond case folding and composition (one in
  full-width digits, say), or a control character (U+0000 to U+001F, a tab or a newline among them) in
  its scheme or host, which a browser drops. A backslash or a control in the path or the query is
  accepted. Each run of a cron job an earlier version stored with such a `start_url` fails before a
  browser opens, and the controller logs why: delete the job and create it again. See
  `docs/mcp-clients.md`, "What the operator is shown".
- **Downloads and `browser.get_cookies` follow `ALLOWED_HOSTS`.** A download must come from a host on
  the list, through no off-list host on its redirects, and from a page on one, or it is cancelled and
  recorded as `blocked`. The host checked is the file's after its redirects, so a file an allowed host
  redirects to (a CDN, a file host) is refused unless that host is listed too, and listing it also lets
  pages navigate there; a link that passes an unlisted redirector (a tracking link, say) is refused even
  when the file's host is listed. A file a page generates (`blob:`, `data:`) is judged by the page that
  reports it. `browser.get_cookies` returns only cookies a listed host would receive; with
  `ALLOWED_HOSTS` empty or `*`, it filters nothing. See `docs/deployment.md`, "Refused downloads" and
  "Cookies an allowed host would receive".
- **The page-reading MCP tools and the REST CDP routes take the session lock, and are bounded.**
  `browser.eval_js`, `browser.get_html`, `browser.find_elements`, the storage tools, `browser.drag_drop`
  and the `browser://<session>/dom` resource wait up to 10 seconds for a session another call holds and
  then fail, and give up on a page that does not answer within 30 seconds (a `browser.find_elements`
  text query within 10, `query_timeout`; `browser.eval_js` takes a `timeout_ms` of up to 60000 instead;
  a drag adds `ACTION_TIMEOUT_MS` for each end named by a selector or `element_id`, then holds the
  session up to 7 seconds more to remove its scroll watch and release the mouse; giving up does not stop
  the page's script). `browser.wait_for_selector` does not take the lock, and is refused if its page
  became refused, closed or not the active tab while it waited. The REST CDP routes (`GET
  /sessions/{id}/cdp/element`, `POST /sessions/{id}/cdp/raw`) answer 409 when they cannot get the
  session within 10 seconds, 403 for a page `ALLOWED_HOSTS` refuses, 503 when they cannot attach to the
  active tab, where 1.11.1 used the tab they were attached to before, and 504 when the browser does not
  answer, attach or detach within 10 seconds. See `docs/deployment.md`, "Reads and the page tools".
- **Witness verification fails on missing evidence, where it used to pass it.** The first start after
  upgrading anchors every chain that has no anchor yet, as the chain stands, and marks the witness root
  (`.anchors-migrated`); no later start does. That includes a chain whose anchor was deleted on 1.11.1
  or earlier, so if its evidence matters, check the chains without a `<id>.jsonl.anchor.json` before
  that start. With `WITNESS_ENABLED=false`, a session with no receipts now verifies `false` ("no
  receipts recorded for this scope"), and the `anchor.status` value `unanchored` is gone. See
  `docs/deployment.md`, "Witness receipts: what a signature proves".
- **Skill candidates staged by an earlier version are refused** when read or registered ("... induce it
  again"), and `harness.list_candidates` leaves them out, logging a warning for each: run the
  convergence again to stage them afresh. This only matters on a controller with a mesh identity, where
  candidates are signed.
- **Under named credentials, a subfolder of `UPLOAD_ROOT` named like a session id** (12 lowercase
  hexadecimal characters, so a 12-digit timestamp too) is treated as that session's directory, even if
  you made it yourself. An upload refused for that reason says so: rename the folder.

### Security

- **Raw VNC is gone: x11vnc listens on no TCP port, and noVNC on 6080 is the only way to the desktop.**
  x11vnc served the browser-node display on TCP 5900, with no password unless `VNC_PASSWORD` was set,
  and its VNC library accepts WebSocket connections there, checking only that an `Origin` header is
  present. So a web page in a browser on the same host could reach the desktop around noVNC's Origin
  check, through the base compose file's `127.0.0.1:5900` publish or the host port each isolated session
  container published at `ISOLATED_BROWSER_BIND_HOST`, wherever that browser lets pages connect to local
  addresses without asking. The agent's own Chromium shares the container's network and needed no
  publish. In images from 1.5.1 on, which install it with Playwright 1.62, it is expected to ask before
  a public page connects to a loopback address (not tested); older images install an older Chromium,
  which may not ask. A page that got through had full view and control of a browser holding stored
  logins. Every release through 1.11.1 is affected. x11vnc now serves RFB only on a unix socket, in a
  directory only the browser user can enter, and the IPv6 port its library opened on 5900 by itself is
  closed too; websockify forwards noVNC to that socket, and nothing exposes or publishes 5900.
  Unchanged: noVNC has no password by default, and a program that is not a browser can send any Origin
  it likes, so anything on the host or the Docker network that can reach 6080 can still take over the
  desktop. Set `VNC_PASSWORD` wherever that matters.

Governed approvals:

- **An approval for a governed tool call can no longer be minted as a browser action, or spent as the
  wrong one.** A governed tool call that is not a browser action (`browser.eval_js`,
  `browser.set_cookies`, ...) is approved through a stand-in `request_human_takeover` action whose text
  names the tool and a digest of its arguments, and approvals were matched on field values alone. An
  agent could ask for that stand-in through `browser.execute_action`, with a reason that previewed other
  arguments, which the dashboard showed as that tool call, and once an operator approved it, spend it on
  the arguments the digest named. Every release from 1.0.5 through 1.11.1 is affected (before 1.8.0 the
  stand-in carried no digest, so such an approval covered any governed tool call with the same risk
  category in its session). An approval now records its origin, `action` or `tool_call`, set only by the
  gateway: one origin's approval is refused for the other, a pending one is reused only within its
  origin, and the dashboard names a tool call only for `origin: tool_call`. An operator's rejection
  counts whatever the origin, so one made before the upgrade still holds where it binds (upgrade notes),
  unless it was made before 1.8.0, on a stand-in with no digest, which matches no current call. Still
  the case: the agent writes an approval's reason, so read the action as well as the reason.
- **An approval that let its action start is spent, whatever fails after.** An approval was consumed
  only once its action had returned, so an action that went through and then failed (the settle after a
  click, the observation, a captcha), or a controller restart while it ran, left it approved, and the
  same `approval_id` ran the action again: a second payment click or upload. So did a governed upload
  with `REQUIRE_APPROVAL_FOR_UPLOADS=false`, and an upload whose file went in while Playwright's call
  raised. Every release through 1.11.1 is affected. The claim now spends it, only a browser action that
  ends before it began gives it back, and an action approval covers one operation. With `STATE_DB_PATH`
  set, an approval spent while SQLite was unavailable could also run again once SQLite was back. At a
  start on SQLite, SQLite's spent record now always wins over the file store's, and an operator's
  rejection over a file record not updated after it; SQLite takes the rest of what it missed, and the
  record it keeps is written back to the file store, so a later start whose SQLite fails cannot claim
  the approval again. If that write fails, SQLite stays primary, and if SQLite then cannot take the rest
  either, the controller refuses to start rather than run on a file store that could claim a spent
  approval. Every record write lands whole under the store's lock, and one whose SQLite half fails puts
  the file record back before it reports the failure, so the next start does not revive what the caller
  was told failed. A give-back reported as failed stays failed even when putting the file back fails
  too, since SQLite's spend wins. Not covered: two controller processes sharing one approval store (file
  or SQLite) can still both claim an approval, since the claim is atomic only within a process; several
  workers or replicas are not supported. The details, the approval guard's error codes and witness
  receipts included, are in `docs/mcp-clients.md`, "When an approval is spent, and when it is given
  back".
- **An approval whose session has no record follows the operator who asked for it.** Who may use an
  approval follows its session's owner, and a session with no record (lost while the approval stayed)
  read as unowned, so under named credentials any operator could read, list, decide and execute another
  operator's approval, its reason included, which previews a tool call's arguments (credential fields
  left out). Such an approval now belongs to the operator its record names, and one that names nobody is
  refused under named credentials, as such a session id is (Fixed, below); a known session that nobody
  owns stays open to every operator.
- **What an operator is shown for an approval says what it covers.** The webhook and the SSE event
  carried neither the origin nor the action, so a coordinate click whose reason copied a tool call's
  read the same as that tool call's approval. The queue showed a coordinate click as a bare `click`, an
  option pick without its value, and a selector where an element id beside it was what ran, and cut
  typed text at 200 characters without saying so. A tool call's preview hid every value under a key
  named `value`, `password`, `token` or `secret`, which hid a harness run's start URL and conditions,
  and its URL fields were accepted even where a browser reads another host in them than the controller
  does. Now the queue, the summary, the webhook and the SSE event list every field an action approval
  binds and mark one that does not act, nothing is cut without saying so, and characters that hide or
  reorder text (bidi overrides, zero-width marks, controls) are shown as their code point (`[U+202E]`).
  A tool call's preview leaves out credentials by tool and path, among them the userinfo and
  credential-named query values of five URL fields: `browser.cdp_attach`'s URL, a cookie's URL, a
  harness run's start URL and mock final page URL, and a cron job's `start_url`. Those five are refused
  where a browser could read another host in them than the controller: a backslash or a control
  character (U+0000 to U+001F) anywhere, a percent-encoded host, one UTS 46 maps to another name beyond
  case folding and composition, an IPv4 address not written as a dotted quad, or a URL written without
  the `//` after its scheme or with extra slashes. A navigate's `url` is refused by its host alone
  (upgrade notes), and the queue and the summary show it with its host as a browser sends it (`xn--`),
  the host as written beside it. Witness receipts and audit entries carry an approval's origin and, for
  a tool call, the tool, where they named only the stand-in; the audit log stays operator-wide, so under
  named credentials every operator reads these. Still the case: letters that look alike across scripts,
  and right-to-left letters, are shown as they are; a credential in a navigate's URL is shown, and so is
  one in a URL's fragment, in a query parameter of another name, or anywhere but those paths; and with
  `AUTONOMOUS_APPROVALS=true` the agent approves its own calls, and an operator's rejection stops it
  approving the same request only within that session (in controller scope, for the same operator). The
  full rules are in `docs/mcp-clients.md`, "What the operator is shown" and "Controller-scope approvals
  and the audit log".
- **The cron tools now ask for approval under governed approvals.** `browser.create_cron_job`,
  `browser.trigger_cron_job` and `browser.delete_cron_job` were never gated, and every run of a job
  started as `fast` unless `FORCE_GOVERNED_APPROVALS` (1.10.0 and later) was on, so a governed agent
  could plant a job that ran its writes without approval. Every release from 1.0.5 through 1.11.1 is
  affected, for an agent served the cron tools (only the `full` profile has them, unless
  `MCP_TOOL_PACKS` adds the `cron` pack). The first two are now `write` and the third `destructive`, and
  every run of a job starts under the `workflow_profile` of the call that created it. A run or step
  queued by a governed `browser.queue_agent_run` or `browser.queue_agent_step` call now runs governed
  too, whatever its request names, where it ran under the request's own profile, `fast` included. `POST
  /crons` stores the `workflow_profile` its body names (`fast` by default). The full tool profile now
  has 19 tools with a governed kind, not 16. Still the case: tools without one are not governed, the
  proxy persona tools among them, and `browser.create_session`, `browser.fork_session` and each run of a
  cron job, scheduled or triggered, open a `start_url` with no approval, though creating or triggering a
  job through the MCP cron tools asks for one (REST `POST /crons` and `POST /crons/{id}/trigger` never
  do). See `docs/mcp-clients.md`, "Cron jobs and FORCE_GOVERNED_APPROVALS".

`ALLOWED_HOSTS`:

- **A popup onto a host off `ALLOWED_HOSTS` is sent back to `about:blank`, and a page is refused for
  where it came from.** Playwright reports a popup only once its first navigation has committed, so the
  listener that holds a page to the list came too late. A popup opened straight onto a disallowed host
  (by `window.open`, a `target=_blank` link, or a page timer) stayed there, kept running, wrote no
  `navigation_blocked` event, and fed its console messages and page errors into every observation and
  the console tools; shadow-browse sessions attached no listeners to their popups until their tabs were
  next listed. A blank window a refused page opened is same-origin with it and scriptable by it, so
  whatever the page had it log, fetch, title or download passed every URL check, and the agent could
  switch to it and observe it. Every release through 1.11.1 is affected: the guard that missed these
  arrived in 1.10.0, and before it no popup was sent back at all. The controller now checks the URL a
  page is already on when it attaches its listeners, to every popup in shadow-browse too, and drops a
  refused page's console messages and page errors. A page is also refused while it is tainted: it
  committed a refused URL, came through a refused host's redirect, loaded a page on its own while
  another page of the session was refused or within 2 seconds of its closing, or is a popup of a refused
  page. The TOTP autofill skips a refused page, also on a host in `totp_hosts`. The full rule is in
  `docs/deployment.md`, "When a page is refused".
- **The network log and request failures withhold what a refused page asks for.** A request made by a
  page `ALLOWED_HOSTS` refuses, or one that navigates a top-level page to a refused host, was logged
  whole, the page's HTML included, and so were a service worker's requests after the refused page that
  registered it was blanked; `request_failures` kept the full URL of each failed request such a page
  made. Such requests are now recorded as `"withheld": "page off ALLOWED_HOSTS"`, cut to their origin,
  with no headers or bodies, and so are a popup's first navigation, a top-level navigation that
  starts while a page of the session is refused, and a request the controller cannot attribute. A
  refused page's failed requests are left out of `request_failures`. Iframes and subresources an
  allowed page loads from other hosts are logged as before. See `docs/deployment.md`, "Logs of a
  refused page".
- **A download from a host off `ALLOWED_HOSTS`, or one a refused page starts, is cancelled, and
  `browser.get_cookies` returns only what a listed host would receive.** Such a download, a file a
  refused page generated itself included, was saved and readable through `browser.read_download` and its
  artifact URL, and `browser.get_cookies` returned the cookies a page off the list set before it was
  blanked. A download's final URL, any off-list host its navigation passed, and the page it is reported
  on are now checked; nothing of a refused one is saved, and it is recorded as `blocked`, with its
  source's origin only, and a `download_blocked` audit event. `browser.get_cookies` judges host-only,
  domain and partitioned cookies as the browser sends them. See `docs/deployment.md`, "Refused
  downloads" and "Cookies an allowed host would receive".
- **A read is refused when its page went refused, closed or stopped being the active tab while it was
  read, and a refused page's URL is shown by its origin only.** Reads checked the page's URL before
  they read it, and some again after, so a page that went to a refused host and came back, or an active
  tab that closed and handed the session to another, passed both checks and was read. The REST CDP
  routes read the active page whatever its host, and tab listings, session summaries, the snapshots an
  action returns, approval requests and the `navigation_blocked` event showed a refused page's URL
  whole. Each read now notes the active page and its count of refused commits first, and refuses
  afterwards if either changed, the page closed, or the page is refused now; the CDP routes also take
  the session lock and answer 403 as observe does, and those places now show a refused page's URL
  as `scheme://host:port`. The 1.10.0 note that raw CDP passthrough is unchanged no longer holds. See
  `docs/deployment.md`, "Reads and the page tools".
- **What a page `ALLOWED_HOSTS` refuses still does.** Its request has already gone out when it is
  refused, with whatever the page put in its URL, and the page runs, sets cookies and shows in the
  takeover (noVNC) view until it is blanked, which waits for any call in flight on the session. A
  service worker it registered keeps running after that. What an allowed origin's own scripts do with
  what a refused redirect or a refused opener put in its URL is not tracked. A refused page can set a
  cookie on a parent domain that an allowed host receives, and `browser.get_cookies` returns it. A
  withheld network entry keeps the host's labels, which the page chooses. Playwright traces
  (`ENABLE_TRACING`, off by default) record the refused page too, and a storage-state export holds every
  host's cookies. Iframes and subresources from other hosts on an allowed page are not filtered, by
  design. As before, an internationalized host matches `ALLOWED_HOSTS` only in its `xn--` form: list it
  that way and navigate to its `xn--` URL (the Unicode form fails closed: the page is refused, not
  read). The full list is in `docs/deployment.md`, "What a refused page still does".

Witness receipts and skill candidates:

- **A page can no longer stop a session's witness chain from recording.** Two faults ended recording,
  both since 1.7.0. The tail read that finds the last receipt decoded bytes from an offset as text, so
  once a chain passed 64 KiB and that window began inside a multi-byte character (a Japanese page, a
  euro sign), every later append failed. And a receipt holding U+2028, U+2029 or U+0085, which a page
  can put in its title, was cut in two by the line splitting, so every later append failed at any chain
  size, and verify, the receipt list and the bundle export failed too. Each later action ran, then
  reported an error, and its receipt was never recorded, so a caller that retried could repeat a click
  or a submit. The tail is now read as bytes and chains are split on newlines only; a chain stuck this
  way verifies, lists and exports again with no repair, but the upgrade's restart ends its session, and
  the receipts that were never written cannot be recovered.
- **Witness verification no longer reports missing evidence as valid.** Anyone who could write the
  witness directory could remove receipts and still read `valid: true`: a missing or corrupt anchor
  read as `unanchored`, which passed, so cutting a chain's tail and deleting its anchor hid the cut,
  and so did the next receipt, which moved the anchor to the shortened chain. Now `valid` is `false`
  when the chain is gone or empty or its anchor is missing or unreadable, the chain must match the
  anchor exactly, and a later receipt no longer moves the anchor over a chain it does not describe.
  Still the case: someone with write access to the witness directory can make a cut chain verify, by
  rewriting the anchor, by deleting the chain with its anchor (the next receipt starts a new chain that
  verifies), or by deleting `.anchors-migrated` before a restart (which anchors a cut chain whose
  anchor is missing as it stands). For evidence that must survive that, pin a head hash somewhere the
  controller host cannot write. See `docs/deployment.md`, "Witness receipts: what a signature proves".
- **A staged skill candidate can no longer be edited, or copied to another directory, and still read as
  verified.** On a controller with a mesh identity, where candidates are signed, someone who could write
  to the staging directory could change fields of `candidate.json` (`safety_class`, `verifier_backend`,
  `name`, ...), or copy a genuine `candidate.json` next to altered files, and the registry served it as
  verified. The signature now covers every field of `candidate.json` but the envelope itself and the
  `files` map, which is built from the directory the candidate was read from; that directory must be
  named for the candidate's `skill_id` and stay inside the staging directory. Still the case: no check
  covers the review files (`contract.json` and `trace.json` are never compared with the contract and
  trace hashes the envelope signs, and `provenance.json` and `envelope.json` are not hashed). See
  `docs/convergence-harness.md`, "Mesh Boundary".

### Fixed

- **The session-limit error names only the sessions the caller may use.** Under named credentials
  (`API_BEARER_TOKENS`), the error `browser.create_session` (and an observe or act tool that creates a
  session) returns at `MAX_SESSIONS` listed every live session id, other operators' included. It now
  lists the caller's own and unowned sessions, and counts the rest.
- **An MCP session (`MCP-Session-Id`) belongs to the operator who initialized it.** Under named
  credentials, another operator holding the id could ping it, subscribe it to resources and
  `DELETE /mcp` it, though tool calls always ran as the caller's own operator. Any other operator now
  gets `-32001` "Unknown MCP session". MCP session ids created before this release, or by a client
  that initialized without a named credential, stay usable by any operator until they are deleted or
  evicted. The `browser://sessions` update no longer reaches other operators' subscribers when an owned
  session closes. The session table keeps 500 sessions and evicts the least recently used, so one
  operator initializing many evicted another's idle session; an operator now keeps at most 100, and
  past that loses its own least recently used first. Unowned sessions are bounded by the 500 alone.
- **Under named credentials, a session id with no live session and no record is refused like another
  operator's.** The routes and MCP tools that read a session's files by id (replay, audit, witness)
  served an orphaned id's files and events to every operator, and other routes answered it in words that
  told another operator's session from none. Routes and tools that name the session id now answer `404`
  `unknown_session` before anything else. The chain of the auth-profile receipts (`auth-profiles`),
  which has no session record, is refused the same way: its witness routes and tools answer `404` to
  every operator. Its agent jobs, and its approvals that name no operator, are left out of listings and
  answer as if they did not exist, and an upload from its directory under `UPLOAD_ROOT` is refused
  (upgrade notes); other subfolders stay shared with every operator. Deployments without named
  credentials are unchanged.
- **Tab listings, the `fast` observe preset and the bot-challenge check no longer wait without end for
  a page stuck in a script.** All three run under the session lock, so one tab whose renderer never
  answered stalled every call on the session. A tab's title now waits at most 2 seconds (the tab is
  listed without one), the `fast` preset's title at most 30 seconds (observe fails), and the
  bot-challenge probe that runs after every action at most 30 seconds (the page is then checked by its
  URL alone).
- **An auth-profile save that fails before its files are in place leaves the profile as it was, unless
  putting the previous state back fails too.** A save wrote the state file first and then read the
  page's title for the profile's metadata, so when that read or write failed the new state stayed in
  place, on a first save with no metadata and so no owner. The title is now read first, and the new
  state and metadata are put in place together; a failure after that (recording the save, say) is
  reported as an error, and the new profile stays. A process killed during a save can still leave the
  new state beside the previous metadata, or the new metadata beside the previous state, and hidden
  files whose names start with `.state.json` or `..state.json`, holding the previous login and the new
  one. A first save, and a named operator's re-save of a profile whose metadata names no owner (saved
  under the shared token or before owners), now puts its metadata, which names the owner, in place
  before its state: one killed between the two leaves at most that metadata beside no state or the
  previous one, and one whose state cannot be put back keeps the new metadata beside the new state, so
  neither leaves a new login with no owner that every operator could open under named credentials. See
  `docs/deployment.md`, "Auth profiles".
- **A policy block after a `go_back` or a `reload` is no longer rolled back with another `go_back`,**
  which went one page further back, or to the page before the reloaded one. The page stays where the
  action left it, and one `ALLOWED_HOSTS` refuses is sent to `about:blank`.
- **The audit log's trim no longer drops an event whose text holds a Unicode line separator.** It split
  the log at U+2028, U+2029 and U+0085 as well as at newlines, so such an event came back as fragments
  that no longer parse, and listings left it out for good. Text a page chooses reaches the log, a
  download's file name among them. The trim now splits on newlines only, and so does the convergence
  harness's trace, where an event holding one failed the run.
- **A navigate to a host `ALLOWED_HOSTS` refuses is refused before an approval is asked for.** An
  operator was asked to approve a navigation that could never run, since `navigate` checked the list
  only once it ran. A host that leaves the list after the approve is refused when the approval is
  executed, and the approval is given back.
- **An action whose observation hits a permission error on a file reports it without the server's
  path.** The OS error, path included, was returned as the action's `observation_error` (`EACCES` or
  `EPERM`: a screenshot in an artifact directory the controller may not write, say). It is now a fixed
  text, and the OS error is logged.

## [1.11.1] — 2026-10-26

A security release over 1.11.0, with one advisory: GHSA-wrg7-3hw9-f5wj (a page could choose which
element an `element_id` acted on). **Update the controller** (its image, or your checkout of
`controller/` if you run it from source). The client, LangChain and MCP bridge packages change only
in version; updating them alone does not deploy the fix.

Upgrade notes:
- **Observe again after updating.** Ids from observations made before 1.11.1 (`op-` and up to 8
  characters) are refused as `invalid_element_id`, and so are their `selector_hint`s passed as a
  `selector`.
- **`browser.find_elements` and `browser.wait_for_selector` refuse a `selector_hint`**
  (`selector_hint_not_a_selector`). Pass the `element_id` to the action tools instead, or a CSS
  selector of your own.
- **Some actions that used to run are now refused**, below: a click or hover by `element_id` whose
  point lands on an embedded frame inside the element, and a hover by `element_id` on an element
  something covers (1.11.0 moved the pointer there anyway), both `element_covered`; a selection by a
  `<select>`'s own `element_id` while it never stops moving (`element_not_stable`); and a drag to or
  from a CSS end with no box (`drag_end_not_visible`). A click on an input that a label for it
  covers, such as the hidden input of a custom checkbox, failed on 1.11.0 too, after
  `ACTION_TIMEOUT_MS`; it is now refused at once, with the way out.
- **New error codes** a caller may see: `invalid_element_id`, `stale_element_id`,
  `unknown_element_id`, `element_not_visible`, `element_disabled`, `element_not_stable`,
  `element_not_in_view`, `element_covered`, `option_not_found`, `option_disabled`,
  `element_not_a_select`, `element_not_a_file_input`, `element_target_moved`, `change_unconfirmed`,
  `page_not_responding` (HTTP 504 over REST), `drag_ends_not_in_view`, `drag_page_scrolled`,
  `drag_end_not_visible` and `selector_hint_not_a_selector`. Of these, the refusals from
  `element_not_visible` to `element_not_a_file_input`, and `stale_element_id` and
  `unknown_element_id`, are marked retryable: observe again before retrying. The rest are not.
- **An upload whose file went in is reported as done.** By `element_id`, read `target.delivery` and
  `verification.verified` to see whether the input was confirmed to hold the file, rather than
  retrying; by selector, `verification.verified` means only that the transfer returned.

### Security

- **A page can no longer choose which element an `element_id` acts on.** Observe wrote each id into the page
  as a `data-operator-id` attribute, kept any such id the page had set itself, and an action found its element
  again with an unescaped `[data-operator-id="<id>"]` selector, as did a `selector_hint` passed as a selector.
  A page could give a hidden "Pay now" button the id of a visible "Cancel", copy an id once observe had
  written it, or be named by a crafted id carrying selectors of its own, and the action ran on an element the
  agent never chose. Every release from 0.1.0 through 1.11.0 is affected. The ids now live in an isolated
  JavaScript world the controller creates for each page, which page scripts can neither read nor change, and
  observe no longer writes element-id attributes. An `element_id` must be in the form observe issues (`op-`
  and 24 lowercase hex digits) or it is refused (`invalid_element_id`). An id from an earlier document (after
  a navigation to a new document, or a reload), or for an element the page removed or moved into another
  document (a same-origin frame's), is refused as `stale_element_id`, and one the tab was never given as
  `unknown_element_id`; past the last 10,000 ids a tab was issued, telling the two apart is best-effort.
  Observe again and use an id from the new observation. Ids from observations made before the update no longer
  work.
- **An action by `element_id` acts on that element, not on one the page points it at.** Click, hover, type and
  select now find and check the registered element itself in the isolated world, and aim the mouse or the keys
  at it; they add no attribute or node to the page. The element is scrolled into view and waited on until it
  is visible and stable (the same box in two consecutive animation frames, as Playwright requires; on a page
  that draws no frame at all for 1 s, such as a hidden tab, two checks 50 ms apart count instead, and a wait
  whose frames stop partway is refused as `element_not_stable` at its deadline), for click, hover and type
  until it is inside the viewport, and for click, type and select until it is enabled: up to
  `ACTION_TIMEOUT_MS`, except that type waits up to 1 s and then focuses the field directly. The pointer goes
  to within 2.5 px, in each direction, of the centre of the element's first client rect inside the viewport
  (Playwright's clickable point; a hover goes to the centre itself), and an element covered there is scrolled
  again with another alignment, as Playwright retries; the hit test right before the mouse is pressed (for a
  hover, while it waits) accepts only the element or something inside it, so a label for it, an embedded frame
  in the document or its open shadow roots (inside the element too), or anything over it, is refused
  (`element_covered`, naming what covers it) rather than clicked or hovered (type focuses a covered field
  directly instead); keyboard focus is checked on the element before the text goes out, between select-all and
  delete, and after the clear (`focus_lost`; focus in a frame inside the element, its open shadow roots
  included, does not count, since keys would go to the frame's document). A selection follows Playwright's
  matching rules, and, as Playwright's does, one by the `element_id` of a label, or of an element in a label
  that is not a control itself (Playwright's 'follow-label' rule), is made in the `<select>` the label is for,
  the one found when the action starts, which is the one checked as well. An element that never becomes ready
  is refused with `element_not_visible`, `element_disabled`, `element_not_stable`, `element_not_in_view` or
  `element_covered`; a select with no matching or only a disabled option with `option_not_found` or
  `option_disabled`. Upload still uses Playwright's file transfer. It marks the file input (the element, or,
  as Playwright's transfer does, the control of a label it names by the same rule; anything else is refused as
  `element_not_a_file_input`) with a one-time attribute for that one action, checks before the upload that the
  marked input is the only element marked (`element_target_moved` otherwise), and removes the marker in the
  document and its open shadow roots, and from the input itself. A change sent to the isolated world (a focus,
  a selection, the upload's marker) is never sent twice: when its answer is lost after it was sent, the action
  fails as `change_unconfirmed` (not retryable), since the change may have been made.
- **What an `element_id` guarantees, and what it does not.** The page cannot choose, forge or copy which
  element an id names. It can still redirect an action in the gaps between the checks and the input, as it
  always could with its own scripts: the few milliseconds between the last hit test and the press, and the
  20–80 ms between mouse down and up; focus is not checked between keystrokes, and a keydown handler can move
  focus within the key it handles, the clear's Delete included: the check after the clear then reports
  `focus_lost` after the field it moved to was emptied; hover is not hit-tested once the pointer arrives; a
  drag's destination is not hit-tested (drag libraries put the dragged element under the pointer), and its
  check of a coordinate end compares scroll positions, so a page can still change what is under that point (by
  scrolling a box no element end is drawn inside while stopping its scroll events or inside a shadow root, by
  scrolling back to where it was, or by replacing content), and a scroller an element end is slotted into
  through a closed shadow root is not seen; the hit test and the focus check do not see into closed shadow
  roots, so an embedded frame behind one inside the element takes the click, as it does with Playwright and a
  human click, and focus in such a frame reads as focus on the element, so typed text goes to the frame; and
  between the check before Playwright resolves the marked file input and the check after it, a page script can
  move the marker to another file input of its own document, so that the upload goes there, and then put it
  back. The upload's check afterwards is best-effort (below).
- **No MCP tool or browser action matches a `selector_hint` against the page any more.** `browser.drag_drop`
  takes the registered element for a hint (refusing unknown, stale and malformed ids); `browser.find_elements`
  and `browser.wait_for_selector` refuse a hint (`selector_hint_not_a_selector`) instead of matching an
  attribute only the page could have written. A hint passed as a `selector` to the action tools still names
  its element.
- **A crashed or hung tab no longer hangs observe's element scan or an action's element checks.** Every
  message to the isolated world has a deadline: `ACTION_TIMEOUT_MS`, plus its own wait for a script that waits
  on the element. It bounds each message, not the whole action. A page that does not answer in time fails with
  `page_not_responding` (not retryable): HTTP 504 over REST, and an MCP tool error with the same code and
  `retryable: false`. Its CDP session is detached and replaced on the next call, and one whose attach
  completes after its deadline, or after its call was cancelled, is detached once it does. Other calls still
  wait on the page as before (its title, mouse and keyboard input, and the checks after an action, such as the
  bot-challenge probe), so a page that hangs during an action, in its click handler for example, holds the
  action until it answers.

### Changed

- **The hit test before a click now runs after the 30–120 ms pause before the press**, for selector targets as
  well, so a cover put up during the pause is caught; the press follows the check with no deliberate delay.
- **A click or selection by `element_id` on an element `aria-disabled` disables is refused as
  `element_disabled`, by a port of Playwright's rules:** on an element whose role takes `aria-disabled` (a
  button, link, checkbox, textbox, option and the like), set on it or on the nearest ancestor that sets it
  either way; and, as in Playwright, the check is made on the button a part of it belongs to, or on the
  control of the label it is in. A generic `div` with `aria-disabled="true"` is still clicked, as in
  Playwright. 1.11.0 refused the same cases through Playwright, as a retryable `browser_action_failed` after
  the same wait.
- **A custom checkbox whose visible part is a `<label>` over a hidden input is refused at once when clicked by
  the input's `element_id`** (`element_covered`), where 1.11.0 failed after `ACTION_TIMEOUT_MS` as a retryable
  `browser_action_failed` (Playwright found that the label intercepts pointer events). The refusal names the
  label (or the part of it at the pointer) and the way out: click the label by coordinates, or with the
  selector `label[for="…"]` it gives when the label has a `for` and the whole selector fits in the advice. An
  element whose centre is an embedded frame inside it, which 1.11.0 clicked into, is refused with the advice
  to click a part of it outside the frame by coordinates. Such covers, which waiting cannot remove, are
  refused after one round of re-scroll alignments, not at the end of `ACTION_TIMEOUT_MS` (15 s at the
  default). A refusal after re-scrolling says the page was scrolled; the page is left where the last re-scroll
  put it. The cover a refusal names is bounded (its tag and its id, or its first class, each cut to 40
  characters; the description and the advice at most 200 characters each), whatever the page calls its
  elements.
- **Select by `element_id` waits for the named element's box to settle** before matching options, as a click
  does: a `<select>` named by its own `element_id` that never stops moving, which 1.11.0 selected, is now
  refused (`element_not_stable`). For a label, its own box is the one that has to settle.
- **`browser.drag_drop` with an end named by its `selector_hint` (an element end)** reads every other end once
  the element ends are in place, since bringing one into view can scroll the page or a scrolling element in
  it: an element end again, without scrolling, and a CSS end for the first time, each refused when its point
  is outside the viewport (`drag_ends_not_in_view`); a coordinate end is refused (`drag_page_scrolled`) when,
  afterwards, the window or a box an element end is drawn inside (a web component's shadow scroller included)
  is at another scroll position, an element end is drawn inside other boxes than before, or a scrolling
  element outside shadow roots sent a scroll event meanwhile, since the point may no longer be where it was.
  Both refusals give the way out: a viewport tall enough for both ends (`browser.set_viewport`), or scrolling
  so both are in view. A source named by its `selector_hint` is hit-tested after the move and the pause, right
  before the button goes down.
- **`browser.drag_drop` refuses a CSS end whose element has no box** (it is not rendered, as under `display:
  none`; `drag_end_not_visible`) before any mouse input, with or without an element end. It used to drag from
  or to the top-left corner of the viewport, (0, 0).
- **An upload is no longer a failure to retry once the file has gone in**, by `element_id` or by selector. In
  1.11.0 a page that closed while the upload settled, or any later step that failed with a browser error, made
  it a retryable `browser_action_failed` although the file was in, and a retry uploaded it twice. Now the
  upload is reported as done, with what failed in `target.after_change`. An error that is not retryable,
  raised after the transfer (a policy block, a bot challenge), or a cancelled request, still surfaces, and the
  approval the upload itself required (`REQUIRE_APPROVAL_FOR_UPLOADS`) is spent all the same. By `element_id`
  the action also records `target.delivery`: `{"outcome": "confirmed"}` when the file input holds one file of
  that name and size, now or when its `input` or `change` event fired, else `{"outcome": "not_confirmed",
  "reason": …}`; `verification.verified` follows it (signals `upload_confirmed` / `upload_not_confirmed`). The
  check is best-effort: a page can give the input a file of its own with the same name and size. By selector
  there is no `target.delivery`, and `verification.verified` means only that Playwright's transfer returned.

## [1.11.0] — 2026-10-24

A controller feature release over 1.10.2: a `lean` MCP tool profile and tool packs. The client,
LangChain and MCP bridge packages change only in version; update the controller image to get it.

Upgrade notes: nothing changes for a controller that doesn't set `MCP_TOOL_PACKS` and keeps
`MCP_TOOL_PROFILE` at `curated` or `full`. Those two serve the same tools, in the same order, with
the same descriptors as 1.10.2. A misspelt `MCP_TOOL_PROFILE` still serves `curated`, but now logs a
warning. The error text for a call to a tool the controller doesn't serve has changed (below). Update
anything that matches the old text.

### Added

- **A `lean` MCP tool profile, and tool packs you compose by name.** Every MCP tool now belongs to one
  of 21 packs (`browse`, `sessions`, `tabs`, `downloads`, `devtools`, `harness`, …), and a profile is a
  list of packs. `MCP_TOOL_PROFILE=lean` serves only `browse`: `browser.observe`, `browser.screenshot`,
  `browser.execute_action`, `browser.get_html`, `browser.find_elements`, `browser.request_human_takeover`
  and `browser.close_session`, about 12 KB of `tools/list` against curated's 25 KB.
  `MCP_TOOL_PACKS=tabs,downloads` adds packs to any profile and `-scripting` removes one; an unknown pack
  name stops the controller at startup, with the valid names in the error. `curated` (still the default)
  and `full` list the same tools, in the same order, with the same descriptors as before. The
  `initialize` instructions name only the tools the controller serves, the startup log says what is
  served, and the pack table is in `docs/mcp-clients.md`.

### Changed

- **An unrecognised `MCP_TOOL_PROFILE` now logs a warning.** Any value other than `full` used to mean
  `curated` without a word, `FULL`, `full ` and `leen` included. It still serves `curated`, and the
  startup log now says so and, when one is close, names the closest profile:
  `MCP_TOOL_PROFILE='leen' is not a tool profile (did you mean lean?); serving curated. Use lean, curated or full.`
  Unset, empty or blank still means `curated`, silently.
- **A call to a tool outside the selection names its pack.** It used to say the tool "is in the full MCP
  tool profile"; it now says, for example, `browser.get_console is in the devtools tool pack, which this
  controller does not serve (it serves the curated profile). To use it, add devtools to MCP_TOOL_PACKS or
  set MCP_TOOL_PROFILE=full on the controller.`

## [1.10.2] — 2026-10-24

A security release over 1.10.1, with three advisories: GHSA-3pwm-j9pq-4r6q (PII scrubbing,
traces and fork files), GHSA-m596-6q9j-x6mc (named credentials: artifacts and proxy personas)
and GHSA-hj9r-c8jj-mf9v (mesh peer registration). **Update the controller image.** The client,
LangChain and MCP bridge packages carry one bridge fix; updating them alone does not deploy the
controller fixes.

Upgrade notes:
- **Playwright tracing is off by default, unless your own settings turn it on.** The
  `.env.example` of earlier releases set `ENABLE_TRACING=true`, and an older compose file falls back
  to `true`: if yours do, set `ENABLE_TRACING=false`, then recreate the controller container
  (`docker compose up -d`; `docker compose restart` keeps the old environment) or restart the
  process. A trace is not scrubbed. Earlier releases recorded one for every session, so delete the
  `trace.zip` files under `ARTIFACT_ROOT`, the `fork_*` files under `AUTH_ROOT`, and the built-in
  agent loop's `agent_steps.jsonl` artifacts (which hold the request URLs it saw), with any copies.
  Rotate any credential those files may have held.
- **Network log:** query strings, form bodies and JSON bodies are now stored redacted, so a network
  hook registered on a query value no longer fires, and some ordinary parameter names are redacted by
  their name. `docs/deployment.md` lists both.
- **Named credentials (`API_BEARER_TOKENS`):** proxy personas saved before this release have no owner
  and stay open to every operator until you add `"owner": "<operator id>"` to each entry in
  `PROXY_PERSONA_FILE`; the startup warning names them. Check each persona's server and username
  against your own records first, since another operator could have changed them. Releases 1.8.1 to
  1.9.1 also returned a persona's stored password to any operator: rotate those passwords.
  `/artifacts` no longer serves a directory whose session record is gone, or a file placed directly
  in the artifact root.
- **Mesh (`MESH_ENABLED=true`):** `POST` and `DELETE /mesh/peers` are removed. Manage peers in the
  file `MESH_PEERS_PATH` names, and review it for entries you did not add and for keys that differ
  from what each peer's `/mesh/identity` reports. One invalid entry now turns every peer away: each
  `node_id` must be the SHA-256 of its key, so an entry registered under a name of your choosing,
  which earlier releases accepted, has to be re-registered under its key's hash (`docs/mesh.md`).
- **Credential files are written `0600`.** A backup job or second container that reads them as
  another user must now run as the controller's user.

### Added

- **`PII_SCRUB_SCREENSHOT_STRICT` (default `false`).** With screenshot scrubbing on, a screenshot that
  cannot be scrubbed (no OCR to drive it: tesseract missing or `OCR_ENABLED=false`; or a redaction that
  fails) used to be returned unscrubbed with a warning. In strict mode the image is deleted and the call
  fails with `screenshot_withheld` (HTTP 503); with OCR unavailable, `/readiness` also reports
  `screenshot_scrubbing` as `fail` instead of `warn`. An action that already ran is still reported and
  recorded (action log, audit event, witness receipt), with `observation_error` in place of the image.

### Changed

- **The harness's programmatic verifier tests every `url_matches` pattern in one child process.** It
  started one Python process per pattern (about 180 ms each on Windows). A verification now starts one,
  and another only after a pattern that outlasts the timeout; each stuck pattern still times out on
  its own and the others keep their verdicts.
- **The stealth fingerprint layer is canvas noise only, and says so.** Its WebGL1 `getParameter`
  wrapper returned the real value for every parameter, so it changed nothing except the function's
  `toString()`; it and its unused seed are removed. WebGL values are reported as the browser has them.

### Removed

- **`POST /mesh/peers` and `DELETE /mesh/peers/{node_id}`; mesh peers are managed in the peers
  file.** `/mesh/receive` does not use the bearer token, so registering a peer grants it access
  to the tool gateway, and any API credential could register one (with any key and grants,
  replacing an existing peer's entry too) and keep it after the credential was revoked. Only
  mesh users (`MESH_ENABLED=true`) are affected. **Migrating:** the file `MESH_PEERS_PATH`
  names (default `/data/mesh/peers.json`) already holds every peer registered over HTTP, so
  existing peers keep working. Review it, since anyone with an API token could add entries
  before this release, then add, change and remove peers by editing it; the controller
  re-reads it when it changes. `GET /mesh/peers` and `GET /mesh/identity` stay, and the
  dashboard's mesh list no longer has a Remove button. See the new `docs/mesh.md` for the file
  format. (GHSA-hj9r-c8jj-mf9v)

### Fixed

- **The stdio MCP bridge no longer advertises `resources.subscribe`.** The bridge only POSTs and never
  opens the controller's event stream, so a stdio client that subscribed would never receive
  `notifications/resources/updated`. `initialize` now reports `resources.subscribe: false`, and
  `resources/subscribe` / `resources/unsubscribe` answer JSON-RPC `-32601`. The HTTP transport is
  unchanged. Both bridge copies stay byte-identical.
- **`GET /sessions` still lists closed sessions when Redis is empty or unreachable.** Reading one
  session already fell back to the file record, but the listing asked only Redis, so a Redis restart
  without persistence hid every closed session and a dropped connection turned the listing into an
  error. The listing now merges the file records with Redis (Redis wins for an id in both) and falls
  back to the file records, with a warning, if Redis fails.
- **A cancelled session create no longer leaves its isolated tunnel behind.** Cancelling while
  autossh was starting, or while waiting for the tunnel lock after the startup grace period, left
  the log file open or autossh running and its remote port reserved. Both now stop the process and
  mark the tunnel as errored. A cancelled release still stops autossh, frees the port and closes
  the log before the cancel goes through; it used to be swallowed while release waited for the
  tunnel's heartbeat task.
- **More session routes answer a bad request or a refusal as itself, not as a 500.** `GET
  /sessions/{id}/downloads`, `/tabs`, `/audit`, `/witness`, `/witness/verify` and `/witness/bundle`,
  `POST /sessions/{id}/takeover`, `POST /sessions/{id}/storage-state`, `DELETE /sessions/{id}` and
  `POST /sessions/{id}/fork` now use the same mapping as the other session routes: a refused
  request is 403, an invalid one is 400, and a failure the route does not expect is logged and
  answers 500 "Internal error". A `KeyError` that is not an unknown session still answers 404 but is
  now logged as a warning, so a bug that surfaces as "Not found" can be traced.
- **`STEALTH_PROFILE` is read through settings.** `STEALTH_ENABLED` came from `.env`, but the
  profile was read straight from the process environment, so a run outside Docker with both set in
  `.env` kept the fingerprint profile off. `STEALTH_PROFILE` (`off`, `light` or `aggressive`; any
  other value is rejected at startup) is now a setting, and the compose `environment:` block passes
  it next to `STEALTH_ENABLED`.
- **`docker compose up` no longer stalls on an unhealthy `browser-node` after `cp .env.example .env`.**
  Compose filled `${BROWSER_WS_ENDPOINT_FILE}` in the `browser-node` healthcheck from the project
  `.env`, where `.env.example` set the controller's path (`/data/browser-profile/...`). That path does
  not exist inside `browser-node` (its profile is at `/data/profile`), so the check failed on every
  run and the controller, which waits for a healthy `browser-node`, never started. The healthcheck
  now expands the variable inside the container, and `.env.example` ships the line commented out
  because compose sets the path per service.
- **`CURATOR_ENABLED` no longer sends a placeholder transcript to the model.** With the setting on
  and a provider key present, every closed session started a background review that sent the model
  a fixed placeholder string instead of a transcript, and could write what came back to
  `skills-staging`. Nothing builds a session transcript yet, so the review is not started at all:
  startup logs that the setting is reserved, and `.env.example` says so. The adapter setup and the
  setting itself are unchanged.
- **A screenshot whose redaction fails is reported as failed, not as redacted.** When Pillow could
  not process the image, `scrub_screenshot` returned the original bytes with the matches attached,
  the caller audited `pii_redaction` as `ok`, and the result carried no sign of it. The function now
  raises, the result carries `screenshot_pii_scrub: {"applied": false, "reason": "redaction_failed"}`
  (the field used when OCR is unavailable), and the audit event has status `failed`.
- **A failing disk no longer hangs a download capture.** Reserving a file name for a captured
  download retried forever on any error other than "name already exists" (disk or quota full,
  read-only or mis-owned volume), blocking the event loop. It now tries a generated name once,
  tries at most 20 names, and raises the underlying error, which the background download handler
  logs.

### Security

- **Network inspector: URL-encoded form bodies, JSON string escapes and URL query strings are now
  scrubbed, and a body the scrubber cannot process is withheld instead of stored.** With network
  capture on (the default), `PII_SCRUB_NETWORK` had matched raw text only, so these were stored
  verbatim in the per-session network log (GHSA-3pwm-j9pq-4r6q). Network hooks match the stored
  URL, which is now redacted, so a hook registered on a query value (for example
  `*email=ops%40example.com`) no longer fires; one on the path or a parameter name still does.
  A JSON member whose name marks a secret (`pass`, `db_pass` and `page_token` do; a paging cursor such as
  `next_page_token` does not) is redacted whether or not the body has escapes, with the default
  `PII_SCRUB_REPLACEMENT` a redaction in JSON keeps the body valid (the exceptions: a `Cookie:` line inside a string, a private-key block with no `END`
  line, and a value that is not a string, such as `true` or `12345678`, under a name the password
  pattern knows, such as `"pass": true`), and the fragment of a URL, `Referer` or `Location` is scrubbed like its query. The URL of a
  failed request, which `get_request_failures` and every observation returned as the page asked for it,
  is scrubbed the same way. Playwright traces still record URLs, headers, bodies and typed text as they
  are, and are now off by default (below).
  `docs/deployment.md` lists what the inspector still stores as it is.
- Playwright tracing is now off by default (`ENABLE_TRACING=false` in the settings, `.env.example` and
  the compose file). A session's `trace.zip` holds every request header (`Authorization` and `Cookie`
  included), the request and response bodies, and the text typed into the page, passwords included,
  none of it scrubbed, and every session recorded one, written when tracing stopped or the session
  closed. Set `ENABLE_TRACING=true` to record traces again; traces written before this release stay
  on disk under `ARTIFACT_ROOT` until you delete them (GHSA-3pwm-j9pq-4r6q).
- `fork_session` no longer leaves the source session's cookies on disk. It exported them to
  `AUTH_ROOT/<session_id>/fork_<id>.json` (always plaintext through 1.3.0; from 1.3.1 plaintext unless
  `AUTH_STATE_ENCRYPTION_KEY` is set) for the
  new session to load, and never deleted the file; the file is now removed as soon as the new session
  has loaded it or failed to. Files left by earlier forks stay until you delete them
  (GHSA-3pwm-j9pq-4r6q).
- **`/artifacts` checks the owner of the file a path resolves to.** The mount took the session id
  from the first component of the path as typed, so a path that starts with `..` and comes back
  into the artifact root was judged as a session nobody owns and could be served to another
  operator. The session is now the first component of the resolved file, so every spelling, and
  a link from one session directory into another, is judged by the owner of what is actually
  served. With named credentials (`API_BEARER_TOKENS`), a path whose first component is not a
  session with a stored record (a directory whose record is gone, a file dropped into the
  artifact root) is not served to anyone; deployments without named credentials are unchanged. (GHSA-m596-6q9j-x6mc)
- **Proxy personas belong to the operator who saved them.** With named credentials, any
  operator could list, read the server and username of, overwrite or delete another operator's
  persona, and open a session through it with that operator's stored proxy password. The same
  rule as memory profiles now applies over HTTP and MCP: a persona records the token-verified
  operator who first saved it (an `"owner"` key in `PROXY_PERSONA_FILE`), and to every other
  caller it is missing; overwriting its name answers 409. **Upgrading:** personas that were
  saved before this release have no owner and stay open to every operator, exactly as before
  (shared-token deployments are unaffected). The controller logs a warning at startup when
  named credentials are set and such personas exist, naming how many there are, and a second one
  for any entry whose `"owner"` is an empty string, which counts as no owner. Until an owner is
  added, any operator can overwrite or delete the persona too, not only use it. To make one
  private, add `"owner": "<operator id>"` to its entry in the file. A save by a release before this one
  drops the `"owner"` keys, so do not roll back and save. (GHSA-m596-6q9j-x6mc)
- **Revoking a mesh peer by editing the peers file works reliably.** Deleting the file, or
  saving one that did not parse, left every peer in memory, and the controller rewrote the file
  each time it recorded `last_seen`, which could put a removed peer back or overwrite an edit made
  at the same moment. A missing file is now an empty registry; a file that cannot be read, is not
  valid JSON or has any invalid entry accepts no peer at all (the whole file is refused) and
  logs a `mesh.peers:` warning; `last_seen` is kept in memory and the controller never writes the
  file; and the file is checked on every request, so an edit is seen by the next one. Replace the
  file by rename, and in Docker mount its directory rather than the file; `docs/mesh.md` lists
  the changes that are not noticed. A request already past the sender check is not cancelled.
  (GHSA-hj9r-c8jj-mf9v)
- **The peers file refuses a key its `node_id` does not name.** Any API credential could post a key
  of its own under an existing `node_id`, which kept the id and grants an operator would recognise.
  A `node_id` is the SHA-256 of the peer's 32-byte Ed25519 key, as `/mesh/identity` reports both;
  a file with an entry whose key is not that (or is not strict base64, or is filed under another
  `node_id`) is now refused as a whole and logged. Put back the key the peer's own
  `/mesh/identity` reports. Earlier releases accepted any `node_id` a sender signed as, so an entry
  registered under a name of its own must be re-registered under its key's hash. `add()` checks the
  same. (GHSA-hj9r-c8jj-mf9v)
- **Mesh envelopes with a NaN timestamp are refused.** The timestamp window was written so a NaN
  passed it. A correctly signed envelope from a registered peer carrying one was accepted at any
  time. It now counts as outside the window, for requests and for replies. (GHSA-hj9r-c8jj-mf9v)
- **Files that hold credentials are written owner-only.** The stores wrote every file as
  `0666 & ~umask`, so a `0600` file became `0644` the next time it was saved, and a new
  credentials file was created `0644` under the default umask. `atomic_write_text` now keeps the
  mode a file already has and takes an explicit `mode=`; the proxy persona file, the cron store
  (webhook keys), encrypted auth state, session records, approvals, agent jobs and the MCP
  session store ask for `0600`. A file written by an earlier release is tightened the next time
  it is saved. A backup job or second container that reads these files from the data volume as
  a different user must now run as the controller's user (or `chmod` after each save).

## [1.10.1] — 2026-10-24

A dependency and release-process update over 1.10.0. The client, LangChain and MCP bridge
packages change only in version; the Docker images are rebuilt with the updated dependencies.

### Changed

- Controller dependencies: Pillow 13.0.0 (#208). The GHCR images for 1.10.0 were built before
  that bump, so `latest`, `1.10` and `1.10.1` now carry it.

### Fixed

- **Docker images publish only from green CI on main.** A `v*` tag already had to point at a
  commit on `main` for `docker-publish.yml` to push the `X.Y.Z`, `X.Y` and `latest` image tags.
  It now also needs a successful `CI` push run on `main` for that exact commit, the same gate
  `release.yml` has had since 1.10.0. `edge` and `sha-<commit>` are unchanged: every push to
  `main` still publishes them.

## [1.10.0] — 2026-10-19

A security update and correctness pass over 1.9.1: every finding was reproduced before it was
fixed. The client, LangChain and MCP bridge packages change too: see the client SDK, LangChain
and MCP bridge entries.

**If you verify witness chains, restrict `ALLOWED_HOSTS` or use `workflow_profile=governed`, read
the upgrade notes first.**

Upgrade notes:
- **Witness `valid` now covers the signatures.** `GET /sessions/{id}/witness/verify` and
  `browser.verify_witness` pass `valid` only when the hash walk, the anchor and the signatures
  all pass; the hash walk and anchor alone are now `chain_valid`. A session recorded entirely
  before signing, or by a controller without its signing key, reports `valid: false`.
- **`ALLOWED_HOSTS` is enforced where a page ends up.** A start URL that redirects off the list,
  a switch to a tab on a refused host, a cookie for another domain, and a page that later
  navigates itself off the list are now refused or sent back to `about:blank`.
- **Under `workflow_profile=governed`, `browser.delete_memory_profile` and `browser.cdp_attach`
  ask for approval**, held under `session_id: "controller"`. `browser.cdp_attach` is also
  refused when more than one operator credential is configured, and while live sessions still
  use the current browser.
- **`REQUEST_RATE_LIMIT_EXEMPT_PATHS` entries match one path exactly** (`/artifacts` stays a
  tree). If you exempted a sub-path by listing its parent, list the sub-path itself.
- **`STEALTH_ENABLED=true` now applies its patches**, so sessions with it on present differently
  to sites.
- **REST errors carry their real status.** Routes that answered 500 for an unknown session, a
  timeout or a missing element now answer 404, 403, 400 or the action error's own status, with
  its `code`.
- **If you run `scripts/codex_host_bridge.py` on the host, update it.** An older bridge answers
  400 to a text-only observation, and the new one caps request bodies and read time.
- **The client SDK raises `ValueError` for the ids `""`, `.` and `..`**, and the LangChain
  `AutoBrowserNode` raises `AutoBrowserToolError` when a tool call fails.
- **Removed:** `download_url` from the auth profile export response, and
  `app.browser.dom_pruner`.

### Security

Many of these matter only if you run the controller with named credentials
(`API_BEARER_TOKENS`); each entry says who it affects. The `ALLOWED_HOSTS` entries apply to every
deployment that restricts it.

- **Saved session auth state is owned by the session's operator.** `storage_state_path` is
  relative to the auth root, so another operator could name `<session id>/state.json` and open a
  browser logged in as the session's owner. A session that has an owner now leaves an
  `.owner.json` marker beside the state it saves (including forks), and a path into that
  directory is allowed only to that operator, even after the session closed or the controller
  restarted. State saved by an earlier release has no marker; it falls back to the owner on the
  session record, and stays open if there is none. An unreadable marker refuses.
- **Shadow-browse sessions belong to the session they were made from.** They were created with no
  owner, so any operator could list and drive the copy of another operator's logged-in browser.
  There is still no session-limit check, so `MAX_SESSIONS=1` setups can use shadow browsing.
- **Auth profile export leaves out the plaintext `state.json` when an encrypted
  `state.json.enc` exists.** A plaintext copy saved before the encryption key was set used to
  ride along in the archive. This applies to every deployment. Profiles with only a plaintext
  state still export it.
- **An exported auth archive can be imported only by the operator who exported it.** Export
  writes `<archive>.exporter.json` next to the archive; import refuses anyone else. Archives
  without it (made without named credentials, by an earlier release, or copied in from another
  box) import as before. The importer never becomes the owner: a profile keeps the owner
  recorded in its archive.
- **`browser.cdp_attach` is refused when more than one operator credential is configured.** It
  replaced the one browser every session runs on, so under `API_BEARER_TOKENS` any operator could
  attach a Chrome they control and every session any operator created afterwards ran on it, open
  to their own CDP connection. Run a controller per operator, or set `CDP_CONNECT_URL` at startup.
  With a single credential (or none) nothing changes except that attach is now refused while live
  sessions still use the current browser (close them first), and the browser it replaces is
  disconnected instead of leaking.
- **Closing a session no longer closes the shared browser after a swap.** The check compared the
  session's browser with `manager.browser`, which `cdp_attach` replaces; sessions now record whether
  their browser is their own (isolated runtime, shadow-browse window) and only those are closed.
- **Harness runs and staged skill candidates belong to the operator who started them.** Any
  operator could list every run, read its trace (traces of live sessions carry page content),
  graduate someone else's candidate, and read or drift-check their staged skills. A run now
  records the verified operator, and its candidate inherits that owner, which is signed into the
  envelope so stripping it is caught. Other operators get a permission error and don't see these
  in lists. An owned candidate's id now also depends on its owner, so two operators staging the
  same contract no longer overwrite each other. Runs and candidates from earlier releases, or
  made without named credentials, stay open.
- **An unowned cron job fires as nobody.** Triggering one by hand or by webhook ran it as the
  triggering operator, and the session and agent job it created became theirs. It now fires as
  the anonymous identity, the same as a scheduled fire. Owned jobs still fire as their owner.
- **Memory profiles belong to the operator who first saved them.** Another operator could list,
  read, append to and delete a profile, and load it into their own session. Profile text goes
  into the agent's goal prompt, so that was a prompt-injection path between operators. Those
  calls are now refused for another operator's profile, which is also left out of lists, and the
  name-collision error no longer reveals other operators' profile names. Profiles saved without
  named credentials, or before this release, stay open, and appending to one doesn't claim it.
- **MCP `resources/list` names only sessions you may use.** It listed every operator's session ids
  and their screenshot, dom, console and network URIs; `resources/subscribe` accepted them, and the
  update stream notified the subscriber whenever those sessions were active. Listing, subscribing
  and notifications now cover only sessions you may use. Unowned sessions are still listed for
  everyone, and reading another operator's session content was already refused.
- **Uploads can no longer be taken from another operator's session.** A session's staged files
  live in `UPLOAD_ROOT/<session id>/`, and the upload path check also allowed the shared
  `UPLOAD_ROOT`, so another operator could upload `<session id>/file` (or the absolute path) into a
  page of their own. A file in a session's directory can now be uploaded only by the operator who
  owns that session, also after it closed; files placed directly in `UPLOAD_ROOT` stay shared.
  Deployments without named credentials have no owners and see no change.
- **`GET /proxy-personas/{name}` no longer returns the proxy password.** It returned the stored
  persona, plaintext password included, to any caller with an API token; it now answers the same
  shape as the list (`has_password`). Session creation with `proxy_persona` is unchanged. This
  applies to every deployment.
- **Session creation checks where the start URL ended up.** It checked the URL it was given but
  not the page it landed on, so an allowed start URL that redirected to a host outside
  `ALLOWED_HOSTS` left a live session there. It now refuses and rolls the session back.
- **Switching to a tab on a disallowed host is refused.** `activate_tab` made any open tab the
  session's page, including a popup a page had opened onto a host the list refuses. It now
  refuses before the active page changes (REST: 403).
- **A blocked action that can't be rolled back no longer leaves the session, or its error, on the
  disallowed page.** After `location.replace()`, or in a popup's first page, there is no history
  entry, so going back did nothing: the session stayed on the refused page and the 403 carried
  its text and a screenshot. The session now moves to `about:blank`, and the error reports only
  the URL.
- **`browser.set_cookies` is held to `ALLOWED_HOSTS`.** It added cookies for any domain, so a
  caller confined to one site could plant a cookie on another. Each cookie's `url` or `domain` is
  checked first, and one disallowed cookie refuses the whole call.
- **`ALLOWED_HOSTS` holds after an action, not only at it.** A page that navigated itself later
  (a timer, a late redirect, a popup's own script) stayed on the disallowed host, and `observe`
  returned its title and text. Every page the session owns now has a listener that sends a
  top-level page that lands off the list back to `about:blank` and records a `navigation_blocked`
  audit event. Until it has, observe, screenshots, action snapshots, the page-reading MCP tools
  and the DOM resource refuse (REST: 403), actions other than `navigate` and `go_back` are
  refused, and summaries leave the page title empty. The list governs the top-level page only:
  iframes and subresources from other hosts are not filtered, and raw CDP passthrough is
  unchanged.
- **Witness verification no longer accepts a chain with every signature stripped.**
  `GET /sessions/{id}/witness/verify` and `browser.verify_witness` rejected an unsigned receipt
  after a signed one, but a chain with no signed receipt at all reported `signatures.valid: true`.
  Anyone who could write the witness directory could edit receipts, drop every signature,
  recompute the hashes and the anchor, and pass. Such a chain now fails with the reason
  `scripts/verify_witness_bundle.py` already gave. Unsigned receipts before the first signed one
  still pass. The top-level `valid` now passes only when the hash walk, the anchor and the
  signatures all do, so a client that reads that one field can't accept a stripped chain. The
  hash walk and anchor result alone moved to `chain_valid`. A session recorded entirely before
  signing existed, or by a controller that couldn't load its signing key, now reports
  `valid: false` with `chain_valid: true`, which is accurate. The new section in
  `docs/deployment.md` says what a signature can prove while the key sits beside the receipts,
  and how to pin a head hash for evidence that survives a compromised host.
- **Governed tools that name no session ask for approval.** `browser.delete_memory_profile` and
  `browser.cdp_attach` ran unapproved even under `workflow_profile=governed`, because the approval
  needed a session to belong to. They now return `approval_required` like every other governed
  tool, and the approval is held in a controller-wide scope (`session_id: "controller"`). With
  named credentials it belongs to the operator who asked: another operator cannot list, decide,
  reuse or spend it. Approvals now record that operator in a new `owner` field; records written
  before it load as unowned. Agents that use `governed` see the new approval step on those tools.
- **PII scrubbing removes a whole private key.** The `pem_header` pattern replaced only the
  `-----BEGIN ... PRIVATE KEY-----` line and left the key itself and the END line in scrubbed
  text, network bodies and console messages. It now removes the block from BEGIN to the matching
  END for every private-key label (PKCS#8, RSA, EC, DSA, OpenSSH, encrypted, PGP), with LF or CRLF
  line ends, and everything after a BEGIN that has no END. Public keys are no longer touched:
  they are not secret, and redacting their header only corrupted them. The pattern keeps its name,
  so `PII_SCRUB_PATTERNS` lists that name it still work.
- **Request bodies without a text content type are scrubbed.** A `fetch` with a string body (no
  content type), `application/yaml` and unrecognized vendor types went into the network inspector
  verbatim. A body is now scrubbed whenever it is text: its type names text, or it has no
  recognized type and decodes as UTF-8. Images, audio, video, fonts, common binary types and
  non-UTF-8 bytes are left as they were. An `application/html` response is now scrubbed too.
- **Screenshot scrubbing without tesseract is no longer silent.** Screenshot redaction draws over
  OCR-detected words, and tesseract ships only in the Docker image, so outside Docker every
  screenshot went out unredacted with no sign of it. `GET /readiness` now has a
  `screenshot_scrubbing` check that warns when tesseract is missing or `OCR_ENABLED=false`, the
  controller logs one warning, and observe, screenshot and action-snapshot results carry
  `screenshot_pii_scrub: {"applied": false, "reason": ...}`. The new section in
  `docs/deployment.md` lists what scrubbing covers and what it does not: page content, raw CDP
  (which can read back a typed password) and the console messages inside an observation.
- **Closed sessions keep their owner when Redis loses the record.** With `REDIS_URL` set, the
  session store read only Redis, so an evicted key, a Redis restart without persistence or a
  dropped connection made a closed session look unowned, and another operator's ownership check
  let them in. It now falls back to the file copy, which is written first, and logs a Redis error
  when there is one.
- **The noVNC page can no longer be framed.** The WebSocket origin guard stops a page from
  opening its own connection to the desktop, but a page the in-container browser visited could
  still embed `http://127.0.0.1:6080/vnc.html`, whose own WebSocket passes the guard. Every
  response noVNC serves now sends `X-Frame-Options: DENY` and
  `Content-Security-Policy: frame-ancestors 'none'`. `docs/deployment.md` now says what the guard
  and the headers each prevent. This applies to every deployment that exposes noVNC.
- **Client SDK ids can no longer retarget a request.** The client put ids into URL paths as
  given, so `get_session("../approvals/x/approve")` reached another route. Every id in a path,
  the event stream included, is now percent-encoded, and `""`, `.` and `..` raise `ValueError`.
  The client also gains `close()` and `aclose()` for an instance used outside `with`.
- **The Codex host bridge caps request bodies and times out stalled reads.** If you run
  `scripts/codex_host_bridge.py`: a body over 32 MiB gets 413 without being read, a bad
  `Content-Length` gets 400, and a client that stalls for 30 s gets 408. Before, a 64 MB body was
  read and parsed, and one idle connection held a handler thread for good.

### Fixed

- **The Playwright export script replays the session that ran.** `GET
  /sessions/{id}/export-script` and `browser.export_script` produced `page.goto('')` and
  `page.locator('').first.click()`, in reverse order, starting at the page the session ended on:
  anyone who used the export got an unusable script. It now replays the steps oldest first from
  the session's own start URL, and says when the session had more than 5000 audit events
  (`"truncated": true`). Steps that targeted an element by `element_id` carry a comment, because
  that id exists only after `observe()` tags the live page. A start URL containing `"""` or a
  backslash escape such as `\N{...}` could stop the script compiling; it is now a one-line comment.
- **A closed session's replay script and trace are served.** `GET /sessions/{id}/export-script`,
  `GET /sessions/{id}/trace` and `browser.export_script` answered 404 once a session closed, which
  is when `trace.zip` exists. They now read the stored session record; another operator's session
  and an unknown id still answer 404.
- **`STEALTH_ENABLED=true` runs the stealth patches.** The init script was a bare arrow function,
  which `add_init_script` defined and never called, so no patch applied: operators who turned
  stealth on got none of it, and sessions with it on now present differently to sites. It also
  adds `window.chrome.runtime` when headless Chromium already defines `window.chrome` without it.
- **Stealth and `ACTION_TIMEOUT_MS` apply to every tab and popup.** Both were set on a session's
  first page only, so tabs opened later and popups ran unpatched and waited Playwright's 30 s
  default. They are now set on the browser context, in session creation and in shadow browse.
- **The `STEALTH_PROFILE` canvas noise is applied once per read.** The fingerprint script wrapped
  `getImageData` again on every `getContext('2d')` call, which returns the same context, so each
  call stacked another layer of noise, and enough calls overflowed the page's stack.
- **`toDataURL` leaves the canvas as it found it.** With both stealth scripts on, each export read
  a pixel through the noisy `getImageData` and wrote it back, so the canvas drifted on every call.
  The base script now reads it with the native method.
- **REST errors keep their real status and `code`.** On the session action routes, observe,
  screenshot compare, `/approvals/{id}/execute` and the auth-profile export and import, a
  catch-all ran before the app's error handlers: an unknown or closed session, a timeout or a
  missing element came back as 500 "Internal error", which hid the `code` agents act on. They now
  answer as themselves: 404 with the session message and `code` (`unknown_session`,
  `session_closed`), a browser action error's own status and payload, 403 for a refusal, 400 for
  a bad value and 404 for a missing file. Anything unexpected is still logged and answers 500.
  `observe` and `wait` on an unknown session now carry that message and `code` instead of a bare
  "Unknown session".
- **Agent steps work on a text-only observation.** `observe(preset="text")` returns no
  screenshot, and `PERCEPTION_PRESET_DEFAULT=text` makes that the default, but the Claude, Gemini,
  OpenAI and OpenAI-compatible adapters (and the Codex CLI and host-bridge paths) read the
  screenshot unconditionally and crashed with `KeyError` or `TypeError` before sending anything.
  They now send a text-only request. If you run `scripts/codex_host_bridge.py` on the host,
  update it too: an older bridge answers 400 to a request without a screenshot.
- **The LangChain integration raises a clear error when a tool call fails.** `AutoBrowserNode`
  raised `JSONDecodeError` or `KeyError`, or returned an empty state, when the controller reported
  `isError: true`. It now raises `AutoBrowserToolError` with the tool name, the error text, and
  `code` and `retryable` when the controller sent them, so a graph can tell a missing session from
  a bad selector. Building `AutoBrowserTool` without `langchain-core` now raises an `ImportError`
  naming `pip install "auto-browser-langchain[langchain]"` instead of "takes no arguments".
- **MCP tool results that are lists no longer break strict clients.** Over the streamable MCP
  transport, a tool whose result is a list or a scalar (`browser.list_sessions`, for one) was
  sent with that value as `structuredContent`, which the MCP spec requires to be an object, so
  clients that validate the response rejected it. Such results now carry only the text block,
  which already held the same JSON. Thanks to @sean0407 (#192).
- **Network capture no longer buffers downloads.** With body capture on, the inspector checks
  the content type and the declared length before reading a response, so a large binary or
  oversize body is no longer loaded into memory only to be dropped. A response with no declared
  length is still read and then size-checked.
- **A failed session create no longer leaves its network log behind.** When a create failed
  after the session hook ran (an unreachable start URL, for one), the dead session's network
  inspector and CDP entry stayed, readable through `/sessions/<id>/network/requests`. They are
  now removed.
- **Isolated-session profiles, cookies included, are deleted on every exit path:** when Docker
  has already lost the container, at startup for anything a crashed controller left (except the
  profile of a container that could not be removed), and when a container fails to start.
  `ISOLATED_BROWSER_KEEP_CONTAINERS` still keeps everything.
- **The Universal Verifier process stops when the caller gives up.** A cancelled verification
  or a shutdown now kills and reaps the child instead of leaving it running.
- **The cleanup sweep no longer freezes the controller.** The file walk runs in a worker
  thread, so sessions and requests keep responding during a sweep (it blocked for 13 s on 6,000
  files).
- **Session tunnels start in parallel.** Concurrent provisions no longer wait out each other's
  startup grace period (four took 4 s, now about 1 s). A tunnel released while it is starting
  fails that provision cleanly, and a failed metadata write no longer leaks a log handle.
- **A pathological `url_matches` pattern can no longer hang the harness.** Python's regex
  engine can't be interrupted, so matches now run in a short-lived child process with a 2 s
  limit. A postcondition that times out is not satisfied, a forbidden state that times out
  counts as hit, and both are listed in the result's `details.regex_timeouts`.
- **A bad Host header is refused first.** It now gets the host check's 400 before the bearer
  token, operator id and rate limit are looked at, instead of a 401 or the missing-operator 400,
  and it no longer spends rate-limit budget. Every other answer is unchanged.
- **`/healthz/deep` is rate-limited.** An entry in `REQUEST_RATE_LIMIT_EXEMPT_PATHS` exempted
  everything under it, so the deep health probe, which opens a browser context and renders a page
  on every call, was unlimited for a token holder. Entries now match one path exactly;
  `/artifacts` stays exempt as a tree, because the UI loads many files from it. If you exempted
  a sub-path by listing its parent, list the sub-path itself. `/docs/oauth2-redirect` is now
  counted.
- **An open share link no longer slows the session it shows.** The share page polls every 5 s,
  and each poll ran a full observation (DOM, accessibility tree, OCR) under the session lock and
  kept the screenshot for good, so the agent waited on the viewer and the artifact directory
  filled with PNGs. A poll now takes one redacted frame plus the URL and title, and frames older
  than a minute are deleted.
- **Generated `SKILL.md` front matter is always valid YAML.** The goal went into `description`
  unquoted, so `Open the page: log in` made the file unparseable and a goal with a line break
  could add keys of its own, such as `status` or `safety_class`, to a file that is then signed.
  It is now a quoted string that reads back exactly.
- **Releases publish only from green CI on main.** A `v*` tag already had to point at a commit on
  `main`. It now also needs a successful `CI` push run on `main` for that exact commit, and the
  release workflow's actions are pinned to commit SHAs. For maintainers: tag after CI on main
  has finished. A tag pushed while CI is still running fails, and re-running the release
  workflow once CI is green publishes it.
- **The reverse-SSH sidecar writes `reverse-ssh.json` atomically and escapes it.** A host, user
  or URL containing a quote or a backslash produced invalid JSON, and the controller could read
  a half-written file. A non-numeric port or interval now stops the sidecar at start instead.
- **The smoke scripts send the bearer token** when `API_BEARER_TOKEN` is set, so `make smoke-*`
  works against a controller that requires it.
- **Docs:** the login example reads the session's `id` (it read `session_id`, which the response
  doesn't have), `docs/llm-adapters.md` matches the current providers (OpenAI's Responses API,
  Claude's `tool_choice: auto`, async calls, the isolation modes), `ROADMAP.md` names the current
  release, and `SECURITY.md` lists all five published advisories.
- **The dashboard says when a request failed.** Saving an auth profile, starting or reopening
  a login session, approving or rejecting, cancelling, resuming or discarding an agent job,
  removing a peer, and loading any table showed "Saved" or an empty list when the controller had
  answered with an error or could not be reached. Each now shows the controller's own error
  message, and one failing table no longer blanks the others.
- **Audit views show who did what.** The dashboard's audit table and the session replay page read
  `operator_id` and `data`, which no audit event has, so those columns were always blank. They now
  show the event's operator id, and the replay page shows its details as JSON.
- **The MCP bridge reports a failed re-initialize.** When the controller restarted and the
  bridge's `notifications/initialized` call then failed, the bridge kept the half-open session
  and the next call failed with "Session not initialized". It now drops that session, relays the
  controller's original error, and retries on the next call.
- **Named tokens count as authentication.** `GET /readiness`, the runtime-policy warning and the
  remote-access info said the API was unauthenticated when only `API_BEARER_TOKENS` was set.
- **`/version` answers under `REQUIRE_OPERATOR_ID`, and `/ui/*` redirects.** A version probe no
  longer needs an operator id, and an old bookmark such as `/ui/sessions` redirects to the
  dashboard as `/ui` does, instead of answering 401.
- **A network hook whose pattern contains `/` can be removed.** `DELETE
  /sessions/{id}/network/hooks/{pattern}` never matched a pattern such as `*/api/*`. A Host header
  such as `[::1]evil.com` is also no longer read as loopback.

### Changed

- Controller dependencies: FastAPI `>=0.143.2,<0.144` (#177, #183), Starlette 1.8.0 and
  pydantic-settings 2.16.0 (#191); ruff 0.17.1 for development.

### Added

- **`FORCE_GOVERNED_APPROVALS` makes governed approvals the server's rule.** Off by default,
  because it stalls an existing agent loop on its first write. When on, every MCP tool that writes
  (the 16 with a governed kind) and every step of the agent loop (MCP-queued steps and runs, REST
  `/agent/*`, cron) needs an operator's approval, whatever `workflow_profile` the request carried.
  `GET /readiness` warns on a deployment with several operator credentials that leaves it off. It
  does not change the REST action routes (`/sessions/{id}/actions/*`), which a bearer-token holder
  can still call directly: it governs agents that act through MCP tools and the agent loop, not
  token holders. `AUTONOMOUS_APPROVALS=true` lets agents approve their own calls and cancels it.

### Removed

- `download_url` from the auth profile export response. It pointed at `/auth-export/<archive>`,
  which no route serves; the archive is the file named by `archive_path` in the auth root.
- `app.browser.dom_pruner` (`DOMPruner`). Nothing in the controller called it, and it read keys
  that real observations don't have, so it pruned nothing. Only code importing it directly is
  affected.

## [1.9.1] — 2026-10-05

Prebuilt images: you can now run auto-browser without building it. Nothing else changes for
users; the client, LangChain and MCP bridge packages are unchanged apart from their version.

### Added

- **Prebuilt Docker images on GHCR** (thanks @FRFlo, #151):
  `ghcr.io/lvcidpsyche/auto-browser-controller` and `ghcr.io/lvcidpsyche/auto-browser-browser-node`.
  Run them with `docker compose -f docker-compose.yml -f docker-compose.images.yml up -d`;
  `AUTO_BROWSER_IMAGE_TAG` picks `latest` (default), a release such as `1.9.1`, or `edge`.
  Every push to `main` publishes `edge` and `sha-<commit>`. Release tags publish `X.Y.Z`, `X.Y` and
  `latest`, and only from a tag on `main` whose version matches the packages. Each image carries an
  SBOM and a build-provenance attestation:
  `gh attestation verify oci://ghcr.io/lvcidpsyche/auto-browser-controller:1.9.1 -R LvcidPsyche/auto-browser`.
  The images are linux/amd64. The controller image is built without the agent CLIs, so
  `*_AUTH_MODE=cli` still needs a local build with `INSTALL_AGENT_CLIS=true`.

### Changed

- Controller dependencies: FastAPI `>=0.142.2,<0.143` (#173); ruff 0.16.10 and cryptography
  50.0.2 (#172).

## [1.9.0] — 2026-10-02

A security and correctness pass over 1.8.1, from a maintainer review: every finding was
reproduced before it was fixed. The client, LangChain and MCP bridge packages are unchanged
apart from their version.

**If you run the controller with named credentials (`API_BEARER_TOKENS`) or keep settings in
`.env`, read the upgrade notes first:** operators no longer share sessions, and every setting
in `.env` now takes effect.

Upgrade notes:
- **Everything in `.env` now reaches the controller.** Docker Compose used to pass only the
  keys it listed, so `API_BEARER_TOKENS`, `PII_SCRUB_*`, `WITNESS_*`, `SHARE_TOKEN_SECRET`,
  `APPROVAL_WEBHOOK_*` and other documented settings set in `.env` were ignored. Check your
  `.env` for values you did not mean to apply. Needs Docker Compose 2.24 or newer.
- `SHADOW_BROWSE_ENABLED` and the new `CURATOR_ENABLED` default to `false`. The curator
  reviewed every closed session with a paid model call whenever a provider key was set.
- `scripts/verify_witness_bundle.py` fails a bundle with no signed receipt unless you pass
  `--allow-unsigned`, and takes `--expect-key-id` and `--expect-head` to pin the signing key
  and the chain head.
- Staged skill candidates signed before this release fail verification, because their
  envelopes carry no file hashes; induce them again.
- A `type` action whose field will not keep keyboard focus now fails with `focus_lost`
  instead of typing elsewhere.
- `browser.approve_approval` over MCP (the `full` tool profile) refuses unless
  `AUTONOMOUS_APPROVALS=true`. It let the agent whose action was waiting approve it. Operators
  approve in the dashboard or with `POST /approvals/{id}/approve`, as before.
- **With named credentials (`API_BEARER_TOKENS`), sessions belong to the operator who created
  them**, as auth profiles already did. Other operators no longer see or use them. Sessions
  created before the upgrade, and every session under the shared `API_BEARER_TOKEN`, stay
  unowned and open to all.
- `OPENAI_MODEL` defaults to `gpt-6.1-sol` (was `gpt-5-mini`). Set it to keep another model.

### Security

- Hardened approvals, navigation, the TOTP autofill, click and type targeting, PII scrubbing,
  auth-state handling and witness bundle verification. Advisories will follow with details.
- **Sessions are no longer shared between operators** under named credentials. Operator A could
  drive operator B's logged-in session, read its pages and save its cookies to a profile of
  their own, which got around auth profile ownership. Another operator's session is now left
  out of listings and answers like one that does not exist: over REST, MCP and `/artifacts`,
  with its approvals, agent jobs and cron jobs. Agent jobs run as the operator who queued them,
  and cron jobs fire as their creator and may use only the auth profiles their creator can.
  The audit log stays operator-wide.

### Fixed

- **Governed approvals work.** A governed payment, post, account change, destructive action
  or upload through the MCP gateway failed with "already being executed" and never ran. A
  governed write approval is consumed when its action runs, through the orchestrator and
  `POST /approvals/{id}/execute` alike, and an expired approval is refused before its action
  runs.
- **A page that never answers cannot hang the controller.** A page running a script in an
  endless loop hung `GET /sessions` and `DELETE /sessions/{id}`; with the default
  `MAX_SESSIONS=1` it held the only slot until a restart. Listing no longer fails when a
  session closes mid-list.
- **The Claude provider works on Claude Opus 5.5, Sonnet 5.5 and Fable 5.1**, which reject a
  forced tool choice, and has room for their thinking (16k output tokens instead of 1,024).
- **The OpenAI provider works again.** OpenAI rejected every step: the request carried a schema
  strict mode refuses and a `temperature` current models reject, and current models refuse
  function tools on chat completions while they reason. It now uses the Responses API. The
  OpenAI-compatible providers stay on chat completions and now send neither.
- **PII scrubbing:** card numbers written in groups, provider API tokens, Basic credentials,
  cookie headers and OAuth codes are redacted; screenshots are redacted a line at a time, so
  phone numbers and grouped card numbers no longer slip through; console text that a page
  writes can no longer stall the controller.
- **Codespaces start**, with an API token generated into `.env`. `make doctor` sends the token
  and refuses to run when it cannot see whether live sessions would be interrupted.
- **Isolated sessions work from any checkout directory**: the browser image has a fixed name.
- **Releases publish only commits on `main`.**
- **The browser node waits for its display** before starting the takeover desktop, which
  could otherwise fail silently while the container reported healthy.
- **Memory profiles** whose names map to the same file (`github.com`, `github_com`) are no
  longer merged.
- `read_download` reads CSV files on Windows hosts, where the registry types them as Excel.

### Changed

- The test suite writes only to a temporary directory; it used to write into `./data` (and
  under `make test`, into the real witness chains). Real-Chromium tests run in CI.

### Added

- `PII_SCRUB_ACTION_SCREENSHOTS` (default `true`). Redacting the before and after snapshots of
  every action runs OCR twice per action; `false` skips it for those snapshots, which makes
  actions much faster, while observation screenshots stay redacted.
- The dashboard's Operator column shows who owns each session; it was always empty.
- **Autonomous mode**, off by default: with `AUTONOMOUS_APPROVALS=true` agents approve their
  own actions instead of waiting for an operator. The built-in agent approves and carries on,
  and MCP clients may call `browser.approve_approval`. Every approval is still created and
  recorded, marked `decided_via: agent` on the approval, in the audit log and in the witness
  chain. An agent cannot overturn an operator's decision, or approve again an action an
  operator rejected in that session; those wait for an operator.

### Removed

- **`/workflows`** (`POST /workflows/run`, `GET /workflows/runs`, `GET /workflows/runs/{id}`)
  and the dashboard's Workflow Runs panel. The engine had no step actions registered, so every
  run failed; it will come back when there are workflows to run with it. `WORKFLOWS_ROOT` is no
  longer read, and run records already in `/data/workflows` can be deleted. A mesh peer asking
  for a `workflow:` capability now gets "Unknown capability kind" instead of "not yet wired".

## [1.8.1] — 2026-09-26

A reliability, speed, polish and security pass over 1.8.0.

**If you use the stdio MCP bridge (`uvx auto-browser-mcp`, Claude Desktop, Cursor), upgrade.**
It now survives a controller restart, reports auth and rate-limit errors instead of hanging,
and can send an operator id (`--operator-id` / `AUTO_BROWSER_OPERATOR_ID`) to controllers
that set `REQUIRE_OPERATOR_ID=true`.

Upgrade notes:
- `browser.create_session` with `totp_secret` now needs `totp_hosts` unless it also sets
  `start_url`, whose host becomes the default.
- noVNC takeover now accepts only its own page on a loopback host name. If your takeover URL
  uses another name (a LAN IP, a bastion, a domain), set `NOVNC_ALLOWED_HOSTS`.
- `POST /workflows/run` validates its steps up front. Unknown keys, duplicate ids, unknown
  dependencies and unbounded retries now get a 422 before the run starts.
- `GET /sessions/{id}/trace` returns a `viewer_url` that opens the Playwright trace viewer
  without a trace preloaded, plus a new `viewer_command`. The old `?trace=` link never loaded.
- `GET /audit/events` with `limit <= 0` returns an empty list.
- The controller image no longer includes the test tooling. Build with `INSTALL_DEV_DEPS=true`
  to run pytest inside it (`make test` and CI already do).

### Security

- Hardened session creation, the TOTP autofill, approvals, the noVNC takeover
  socket and witness receipts. Advisories will follow with details.
- **New:** `totp_hosts` on `browser.create_session` names the hosts where
  one-time codes may be typed; it defaults to the `start_url` host, and a
  `totp_secret` with neither is now refused.
- **New:** noVNC takeover accepts only its own page on a loopback host name.
  If your takeover URL uses another name (a LAN IP, a bastion, a domain), set
  `NOVNC_ALLOWED_HOSTS`; if a proxy in front of the noVNC port rewrites the
  `Host` header, set `NOVNC_ALLOWED_ORIGINS`. Isolated session containers get
  `ISOLATED_TAKEOVER_HOST` automatically.
- An approval for text typed with `sensitive: true` can be executed only by the
  controller process that created it (not after a restart, by another uvicorn
  worker or replica, or after 24 hours); the action then asks for a new one.

### Fixed

- **Actions that ran are no longer reported as failed.** A page that navigated just after a
  successful action (a click whose handler redirects) used to turn the result into a failure,
  so callers retried and submitted forms twice. The result now comes back with an
  `observation_error` telling the caller to observe again. When a failed page can't be
  snapshotted, the normalized error is kept.
- **An approved action runs at most once**, even when two requests carry the same approval.
- **MAX_SESSIONS counts sessions still being created**, so concurrent creates can't exceed it.
- **Sessions tear down cleanly.** A failing teardown step no longer strands the session and its
  slot. A cancelled create rolls back the way a failed one does.
- **Tabs:** a session whose active tab closes itself moves to another tab. A tab that fails to
  open is closed. The CDP routes and the network inspector follow every tab, not only the first.
- **Stores:** every atomic JSON write gets its own temp file. Before, 16 parallel upserts lost
  177 of 320 writes. An audit trim no longer drops events appended while it runs. Damaged
  auth-profile metadata refuses access instead of reading as unowned. Encrypted storage state
  never leaves a plaintext temp file behind.
- **MCP:** sessions are evicted by last use, not creation time. The stdio bridge re-initializes
  when the controller forgets its session, and answers HTTP-layer errors (401, 400, 429) as
  JSON-RPC errors.
- **Cron:** jobs no longer leak sessions or silently stop firing. An invalid schedule is
  refused, and a webhook and a scheduled fire can't both start a run.
- **Agent jobs:** jobs caught mid-cancellation by a restart are settled. Resumed jobs stay
  within the context-hint limit. The orchestrator ends a run with its history when the page
  can't be observed, instead of returning a 500.
- **Providers:** rate-limited retries honor `Retry-After`, and a cancelled job kills its CLI
  subprocess.
- **Also:** session event streams end when the session closes. The network inspector bounds
  in-flight requests. A cancelled tunnel provision stops its autossh. The cleanup sweep no
  longer removes a new session's empty directories. Two downloads with the same name keep both
  files.

### Changed

- **Actions and observations are faster (#161).** A selector click on a
  300-row page went from about 1,440 ms to 1,250 ms against local Chromium.
  An observation's page summary now makes two concurrent browser calls instead
  of four in a row. The screenshot is taken while the DOM is read. The
  post-action bot-challenge probe makes one call instead of three. Tab titles
  are fetched together. The accessibility outline no longer builds nodes past
  its 30-node cap, which halves its parse time on large pages (85 ms to 47 ms
  on a 3,000-row page). Observation payloads keep the same shape.
- **Human-like mouse moves keep their intended 4–18 ms pacing (#161).** Each
  step used to sleep its full gap on top of the ~17 ms Chromium takes to
  dispatch a move. Moves now arrive at about the browser's dispatch rate, and
  the path keeps its shape and step count.
- **Listing audit events stops at the limit (#161).** The file-backed store
  read and validated every stored event (up to 10,000) to return the newest
  100. It now reads newest first and stops once it has enough: 67 ms to 6 ms.
  A `limit` of zero or less now returns nothing.
- **The controller image leaves out the test tooling (#161).** pytest, ruff,
  pip-audit and the rest of `requirements-dev.txt` (about 58 MB) install only
  when the image is built with `INSTALL_DEV_DEPS=true`, which `make test` and
  CI set. Anything else that runs pytest inside the image needs that build arg.
- **Clearer MCP tools.** Every argument of the curated tools is described. An
  unknown tool name points at the tool the caller meant. Validation errors drop
  pydantic's "Value error" prefix.
- **The OpenAPI docs are grouped by area** instead of one flat list.

### Added

- `auto-browser-client`: `operator_id` and `headers` arguments, and `AutoBrowserError` exported
  from the package.
- `auto-browser-langchain`: `operator_id` on `AutoBrowserTool`, `list_tools` and
  `AutoBrowserNode`. The tool description no longer names tools that don't exist.
- Stdio bridge: `--operator-id` / `AUTO_BROWSER_OPERATOR_ID`, and `--help` names each flag's
  environment variable.

### Documentation

- The README's production settings now let the controller start. They were missing `SHARE_TOKEN_SECRET` and
  `CONTROLLER_ALLOWED_HOSTS`, and a test runs the startup policy over them.
- `.env.example` lists every setting and the current default models, and a test keeps it that
  way.
- Doc examples that called removed tools are fixed, and a test validates every curl MCP call in
  the docs.
- The README says when to choose per-session isolation, and the architecture doc marks the
  shipped roadmap phases.

## [1.8.0] — 2026-09-25

Two passes since 1.7.0.

The first was a security scan-and-review of the controller, client and
deployment files. The automated scanners (bandit, semgrep, pip-audit, npm
audit, shellcheck) turned up nothing that survived triage. Everything under
*Security* came from reading the code and was confirmed with a reproduction
before it was fixed.

The second drove the controller the way an agent does, over MCP against a real
Chromium. It measured what each call costs a model and fixed what got in the
way. Sizes below are measured, and each fix was checked live.

**If you run the controller directly without a token and reach it by a
non-loopback name, read the Host-header entry before upgrading** — that
configuration now answers `400` until you list the name in
`CONTROLLER_ALLOWED_HOSTS`.

**If you integrate over MCP or use CLI-authenticated providers, read
*Changed*.** Four defaults changed:
- MCP results are compact (`detail="full"` returns the old payload).
- The default tool profile lists 20 tools (`MCP_TOOL_PROFILE=full` for the
  rest).
- `browser.get_html` returns at most 20,000 characters per call (page with
  `offset`).
- The controller image leaves out the provider CLIs unless built with
  `INSTALL_AGENT_CLIS=true`.

Two smaller upgrade notes:
- `./data/browser-profile` and `./data/downloads` become owned by uid 10001 on
  the host, because the browser no longer runs as root.
- `/share/{token}/observe` returns only what the share viewer renders.

### Security

- **The navigation allowlist judged a different host than the browser loaded.**
  `ALLOWED_HOSTS` checks parsed URLs with Python's urllib, but Chromium parses
  them per the WHATWG URL standard, and for http(s) the two disagree on
  backslashes. For `http://evil.com\@example.com/` urllib reports
  `example.com` (everything before the last `@` is userinfo to it) while
  Chromium loads `evil.com` with path `/@example.com/`. Appending
  `\@<allowlisted-host>` to any URL got it past the allowlist on navigate,
  `create_session`'s `start_url` and tab open — cloud metadata addresses
  included. Checks now parse the URL in the form both parsers agree on
  (`app/url_safety.py`). A differential fuzz of 31,174 generated URLs against
  Chromium's own `new URL()` found 28 such bypasses before the change and none
  after.

- **Opening a tab skipped the navigation allowlist entirely.**
  `POST /sessions/{id}/tabs/open` called `page.goto()` directly, so it reached
  any http(s) host that `navigate` refuses. The URL is now checked before a page
  is created, and a refusal is a `403`.

- **A tokenless controller accepted any Host header — DNS rebinding.** A
  controller without a bearer credential is permitted only on loopback, but
  nothing checked the Host header unless `CONTROLLER_ALLOWED_HOSTS` was set.
  Compose sets it; running the controller directly left it empty, and empty
  meant any Host. A web page whose hostname re-resolves to `127.0.0.1` then
  becomes a same-origin client of an API that asks for no credential, and the
  MCP Origin check does not stop it because it accepts the origin the Host
  header claims. Reproduced on a live server: a request with Host and Origin set
  to `attacker.example` completed an MCP `initialize` and listed
  `/auth-profiles`. With `CONTROLLER_ALLOWED_HOSTS` unset and no credential
  configured, only loopback Host names are now answered (`/healthz` exempt);
  deployments with a token are unaffected.

  `CONTROLLER_ALLOWED_HOSTS` matching also moved off Starlette's
  `TrustedHostMiddleware`, which took everything before the first colon as the
  host — `[::1]:8000` became `[` — so the `::1` entry shipped in compose and
  `.env.example` never matched and IPv6 loopback clients were refused.

- **Browser downloads could run script as the controller.** `/artifacts`
  serves files the browser produced, including downloads whose name and bytes a
  visited site chooses, from the controller's own origin. A downloaded `.html`
  or `.svg` therefore ran as the controller; on a tokenless loopback
  deployment, opening one let it call every route, auth-profile export
  included. Reproduced in Chromium: the downloaded page's
  `fetch('/auth-profiles')` succeeded. `/artifacts` responses now carry a
  `sandbox` Content-Security-Policy (opaque origin, no script; images still
  render), and every response gets `X-Content-Type-Options: nosniff`,
  `X-Frame-Options: DENY` and `Referrer-Policy: no-referrer`.

- **Record ids from MCP arguments could name files outside their store.** The
  session, agent-job and approval file stores and the witness recorder built
  paths as `root / f"{id}.json"`. REST path parameters cannot carry `/`, but MCP
  tool arguments can, so ids like `../planted` read a file next to the store
  root and returned it as the store's own. Ids must now be one plain name; any
  other id is simply not found.

- **A mesh grant's `url_allowlist` was bypassable two ways.** Only top-level
  `url`/`start_url` arguments were checked, so `browser.execute_action` — whose
  target sits at `action.url` — was never checked; and patterns were matched
  with `fnmatch` over the whole URL, where `*` also matches `/`, `?`, `#` and
  `@`, so `https://*.example.com/*` admitted `https://evil.com/.example.com/`.
  URL arguments are now collected at any depth, and patterns match
  component-wise. **Behaviour change:** a pattern without a scheme (such as
  `*.example.com`) now matches the host only, and a URL with userinfo never
  matches. Mesh is opt-in (`MESH_ENABLED`).

- **Chromium and the display stack no longer run as root.** Chromium runs
  without its own sandbox in the container (Docker's default seccomp profile
  leaves it no user namespace to build one in), so root inside the container
  was the whole of what a renderer exploit started with. Chromium, Xvfb,
  x11vnc and noVNC now run as the unprivileged `browser` user (uid 10001); the
  entrypoint uses root only to take ownership of the mounted data directories.
  **Upgrading:** `./data/browser-profile` and `./data/downloads` become owned
  by uid 10001 on the host.

- **Optional VNC authentication.** noVNC (6080) and raw VNC (5900) had no
  authentication at all, which is safe only while both stay on loopback.
  `VNC_PASSWORD` now enables VNC authentication on the shared browser-node and
  on isolated session containers, and noVNC prompts for it. It is a second
  layer, not a gateway: the VNC protocol uses only the first 8 characters.

- **Observations named form fields by what was typed into them.** The
  interactables, active-element and form-outline scripts named a field by
  `aria-label`, placeholder, text and then its **value**. A login form's
  fields read `you@example.com`, `pw` and `on` instead of Email, Password and
  Remember me. A password typed into a field without a placeholder became that
  field's name in every later observation, reaching model prompts, MCP clients
  and logs, even though the type action had redacted it. Fields are now named
  the way a person reads them: `aria-labelledby`, `aria-label`, their
  `<label>`, button captions and image `alt`. A field's value is never its
  name. The same holds for rich-text editors (`contenteditable`) and
  textbox-like ARIA widgets, whose text content is what was typed into them.
  Interactables also report ARIA roles (textbox, checkbox, combobox, …) and
  checked state. The three scripts share one naming helper, checked under Node
  and in a real Chromium.

- **Approving a governed tool call approved any arguments.** The stand-in
  decision an approval is matched against carried only the tool name, and
  matching ignores the reason. An operator approving `browser.eval_js`
  approved code they never saw, and the approval covered whatever expression
  came next. The canonical arguments are now hashed into the decision, so an
  approval covers exactly one call. The operator reads a preview of the
  arguments, with cookie and storage values and other credential fields
  redacted.

### Fixed

- **An omitted `session_id` could target a closed session.** Resolution
  counted persisted records of closed and interrupted sessions, so after one
  close it picked the dead session or reported the call "ambiguous". With
  `MAX_SESSIONS=1`, every create → close → create cycle broke the
  convenience. Only live sessions are candidates now.

- **An unusable session id was its own error message.** A lookup raised
  `KeyError(session_id)`, which MCP surfaced as `{"error": "ec7fba8336ac"}`.
  The error now says why: the session is closed, interrupted (its browser is
  gone), recorded as active but not running on this controller (with a shared
  session store, another instance may own it), or unknown. It carries a code
  (`session_closed`, `session_interrupted`, `session_not_live`,
  `unknown_session`) over MCP and REST. It is still a `KeyError`, so existing
  404 handling is unchanged.

- **`browser.eval_js` could only fail.** It required
  `workflow_profile=governed`, a parameter its schema never advertised. Every
  call now goes through approval: the first returns `approval_required` with an
  `approval_id`, and the retry carries it.

- **The accessibility outline has been empty since Playwright removed
  `page.accessibility`.** Every observation reported `available: false`. The
  documented accessibility tree was missing from every preset, the OCR skip for
  pages with extracted text never applied, and the `accessibility_focus_changed`
  verification signal could not fire. The unit tests faked the removed API, so
  the bump passed.
  The outline is rebuilt from `page.aria_snapshot()`. That snapshot includes
  what each field holds (a filled password field reads
  `textbox "Secret": hunter2`), and the old outline copied a `value` for every
  node, so the new one keeps roles, accessible names and states only. A large
  page's snapshot (3 MB for 20,000 links) is parsed off the event loop. A test
  now asserts that the pinned Playwright has the API.

- **`scripts/fixture_live.py` has not worked since the DNS-rebinding guard.**
  Its TestClient sent `Host: testserver`, which a tokenless controller now
  refuses unless `CONTROLLER_ALLOWED_HOSTS` lists it. The script reported the
  resulting 400 as "SKIP: live browser stack unavailable". It now uses a
  loopback base URL, and a 4xx from the controller is a failure rather than a
  skip. All six fixtures pass live.

- **Policy refusals reached MCP agents as "Tool execution failed".** Some
  refusals raise `PermissionError`: a host outside `ALLOWED_HOSTS`, a retry
  with an approval that is not granted yet, a path outside its root. The
  gateway did not surface those, so a blocked navigation looked like a crash.
  They now return their reason with code `not_permitted`. Lookups that miss
  return their reason with code `not_found`: a mistyped `auth_profile` in
  `create_session` now says "No saved auth profile 'shop'", and an upload
  names the file missing from the upload directory. Before, both said "Tool
  execution failed". Those messages name what the caller asked for instead of
  the resolved path under a data root. An upload through `execute_action` now
  checks the file before asking for approval, so an operator is no longer asked
  to approve an upload that could only fail. OS-level permission and file errors,
  which can name server paths, stay opaque. The browser's own errors come back
  with their reason too, code `timeout` or `browser_error`: a
  `wait_for_selector` timeout, an invalid selector, or an exception thrown by
  an approved `eval_js` expression. Playwright's call log and wrapper stack
  frames are trimmed. The `approval_required`
  payload also gains a top-level `approval_id`, which the tool descriptions
  tell callers to send back.

- **Page text lost its structure.** The observation's `text_excerpt` squashed
  every run of whitespace, so a table's cells, a list's items and separate
  paragraphs ran together into one line. Line breaks and innerText's tab
  between table cells are kept now.

- **Share links did not work for the people they were handed to.** With a
  bearer token configured, `/share/{token}` answered `401` to anyone without
  the API token, and the screenshot the viewer renders came from `/artifacts`,
  which needs the token too. The signed share token is now the credential for
  the `/share/{token}/...` routes. Because those routes are unauthenticated,
  they return only what the viewer renders. **Behaviour change:**
  `/share/{token}/observe` returns the session id, URL, title and a screenshot
  URL instead of the full observation, and screenshots are served through
  `/share/{token}/screenshots/{name}` for that session only. A non-ASCII token
  also produced a `500`; it is a `403`.

- **Cron webhook triggers were unusable over the API.** `POST /crons`
  generated a `webhook_key` and then masked it in the response, so the key the
  trigger endpoint demands existed only in the store file. It is now returned
  once, on creation. The trigger route also answered a non-object JSON body with
  a `500`, let a body `job_id` override the job in the path, and turned a
  non-ASCII key into a `500` instead of a `403`.

- **A failed auth-profile import with `overwrite=true` destroyed the existing
  login.** The old profile was deleted before extraction began, so an archive
  that failed part-way left a partial profile in its place. Imports now extract
  into a staging directory and swap it in only once every member is written.

- **The Glama inspection image has not started since 1.7.0.** Its entrypoint
  binds uvicorn with `--host 127.0.0.1`, which the controller cannot see, so it
  assumed the fail-safe `exposed` scope and refused to start without a token.
  The entrypoint now declares `API_BIND_SCOPE=loopback`.

- CDP element intelligence embedded the caller's selector in JavaScript with
  Python's `repr()`, which mis-encodes some characters (no string break-out was
  found by fuzzing, but the in-page query could target a different selector).
  It now uses a real JSON/JS string literal.

- The Python client's `stream_events` disabled the connect timeout along with
  the read timeout, so an unreachable controller hung it forever.

### Added

- **Screenshots as MCP image content.** `browser.screenshot` and observe's
  `fast` preset return the screenshot as an image block after the JSON text.
  Before, they returned only a path on the controller's disk and a URL on the
  controller, and a model behind an MCP client can open neither. The file is
  read back only from inside `ARTIFACT_ROOT`, up to 4 MiB.

- **`browser.read_download`.** Reads a captured download as text, paged: the
  latest one, or one by `download_id`. Files are read only from the session's
  own downloads directory. Binaries (PDF, XLSX, images) are refused with their
  artifact URL. UTF-8 and BOM-marked UTF-16 decode exactly, and other text is
  flagged `lossy`. As with page text from observe and `get_html`, contents are
  not PII-scrubbed.

- **A pending-approvals queue on the dashboard.** It shows the action and
  reason, with Approve and Reject buttons. Before, approvals appeared only
  inside a finished job's replay. Reasons are rendered as text, a sensitive
  action's typed text is never shown, and a governed tool call reads as the
  tool rather than as its stand-in digest.

### Changed

- **MCP results are compact.** Every session reference in a tool result was
  the full session record, about 1.9k characters. An action result also
  carried the page before and after the action, each with its own copy of
  that record.
  - Nested session summaries are now references (id, name, status, live,
    current URL, title, takeover URL), and `browser.list_sessions` returns
    references too.
  - `execute_action` drops the pre-action snapshot, which its `verification`
    already summarises.
  - observe drops per-observation remote-access diagnostics.
  - Interactables drop keys that are null for that element.

  Measured on a login form at the end of this pass, counting both result
  copies. The "after" figures include the restored accessibility outline,
  about 600 characters of real content that the "before" figures lacked.
  - `execute_action`: 19.6k → 9.4k characters
  - observe: 12.9k → 8.6k
  - screenshot text: 4.8k → 1.3k
  - `list_sessions`: 13k for 6 sessions → 1.6k for 7

  A compact result is a subset of the full one. `detail="full"` on observe,
  `execute_action` and `execute_approval` returns the full payload.
  `browser.get_session`, `browser.create_session` and REST responses are
  unchanged. The built-in providers' prompts use the same session reference.

- **The curated MCP profile lists the 20 tools a browsing agent needs.** It
  listed 37 tools, about 41k characters of `tools/list` carried on every
  request. Harness inspection, Witness verification and export, the readiness
  check, memory profiles, traces, the network log, the console, page-error and
  request-failure tails (observe carries the last ten), auth-profile
  inspection, drag-and-drop and viewport sizing are now in the `full` profile.
  The curated list is 25.0k characters. Calling a full-profile tool on a
  curated controller names `MCP_TOOL_PROFILE=full` instead of answering
  "Unknown tool". `/mcp/tools/call` and mesh delegation serve tools through the
  same profile, so a peer delegating one of the moved tools needs the full
  profile too.

- **The MCP server's instructions describe how the tools fit together.**
  Clients put these in the model's context on connect, and they were one
  generic sentence. They now cover the observe → execute_action loop, reading
  with `get_html(text_only=true)`, `find_elements` and `read_download`, the
  `approval_required` → `approval_id` retry, and human takeover. A test keeps
  every tool they name in the curated profile.

- **`browser.get_html` is bounded and paged.** It returned the whole
  serialized DOM or page text in one result, routinely megabytes. It now
  returns up to `max_chars` (default 20,000, at most 1,000,000) from `offset`,
  with `total_chars`, `truncated` and `next_offset`. With `text_only=true` it
  uses the same line-preserving text as the observation. Its deprecated
  `full_page` argument, which never did anything, is still accepted but no
  longer advertised in the schema.

- **The controller image leaves out the provider CLIs by default.** Node.js
  and the codex, claude and gemini CLIs (about 750 MB) are needed only for
  `*_AUTH_MODE=cli`. Build with `INSTALL_AGENT_CLIS=true` (read from `.env` by
  compose) to include them. `docker-compose.host-subscriptions.yml` sets it,
  and `bootstrap_cli_auth.sh` stops with instructions when it is missing. A
  missing CLI binary now names the setting in the production startup error and
  in `GET /agent/providers`.

- Host-side developer scripts require Python 3.11, the floor every package
  declares. They accepted 3.10.

- The unserved legacy dashboard page, `controller/app/ui/index.html`, is
  removed. `/ui` still redirects to `/dashboard`.

- `make test` and `make test-local` run pytest, as CI does. They ran
  `unittest discover -s tests`, which imports test modules outside the `tests`
  package, so `tests/__init__.py` (the suite's environment defaults) never ran
  and about 145 HTTP tests failed. It also skipped every pytest-style test,
  roughly a third of the suite. `make test-local` now runs all 1,091 tests.

- The three PyPI packages declare their license as the SPDX expression `MIT`
  instead of the deprecated `license = { text = "MIT" }` table, which
  setuptools stops building after 2027-02-18. Building them from source needs
  setuptools 77 or later (`auto-browser-client`, `auto-browser-mcp`) or
  hatchling 1.27 or later (`auto-browser-langchain`). pip's isolated builds
  fetch these automatically.

- Controller dependencies: starlette 1.3.1 → 1.6.0, uvicorn 0.52.0 → 0.52.4,
  pydantic-settings 2.14.2 → 2.15.0, cryptography 50.0.0 → 50.0.1, and ruff
  0.16.1 → 0.16.5 for development. Starlette 1.5.1 limits a `FileResponse` to
  100 byte ranges and rejects inverted ranges, and `/artifacts` is served
  through it.

### Documentation

- `docs/llm-adapters.md` now covers the OpenAI-compatible provider family,
  shows how to point `openai_compatible` at any gateway or self-hosted server,
  and states when a provider gets a named profile.

- `docs/mcp-clients.md` shows direct HTTP setup for Claude Code, Cursor and
  VS Code, with bearer and operator headers. It also covers pairing Auto
  Browser with a web-search MCP server, including the `ALLOWED_HOSTS` change
  that search results need.

- The README's release highlights were for v1.5.0 and sat above the
  quickstart. A short "Recent Changes" section now follows the first demo.
  ROADMAP is current again.

- `AGENTS.md` gives coding agents the repo's commands and the invariants CI
  enforces.

## [1.7.0] — 2026-08-08

Closes the design issues raised in
[GHSA-xmh3-cw7j-9gp5](https://github.com/LvcidPsyche/auto-browser/security/advisories/GHSA-xmh3-cw7j-9gp5)
that 1.6.1 fixed the patchable half of and listed the rest of as *Known and not
yet addressed*, plus one item from the same report that list omitted. Two of the
three witness limits documented in 1.6.0 are fixed as well.

The thread running through all of it: a control that fails open is not a control.
Authentication that switched itself off when no token was set, an operator
identity anybody could assert, profiles with no owner, a signature nothing
checked, and a sandbox flag that disabled the sandbox.

**If you publish the API anywhere other than loopback, read the first entry
before upgrading** — it is the one change that can stop an existing deployment
from starting, deliberately.

### Security

- **The API is no longer unauthenticated by default when it is reachable.**
  Three layers were supposed to answer "is this API authenticated?" and all
  three failed open. `API_BEARER_TOKEN` defaulted to unset; the bearer
  middleware returned early when it was unset, so the *absence* of a credential
  disabled authentication instead of denying requests; and the only hard check
  lived in startup validation, which downgraded to a warning unless
  `APP_ENV=production` — while shipped compose set
  `APP_ENV: ${APP_ENV:-development}`. The default was an open control plane
  driving a browser that holds stored logins.

  The switch is now reachability rather than an environment name, because
  reachability is what decides whether an open control plane is a local
  convenience or an account takeover. New setting **`API_BIND_SCOPE`**
  (`loopback` | `exposed`) declares it, and the controller refuses to start when
  the scope is `exposed` without a token of at least 32 characters — in any
  `APP_ENV`.

  It defaults to **`exposed`**, so a deployment that declares nothing is assumed
  reachable and fails closed. The base `docker-compose.yml` declares `loopback`
  to match its `127.0.0.1:8000:8000` publish mapping, so `docker compose up` on
  a clean checkout still needs no token; the Codespaces overlay declares
  `exposed`. A hand-rolled compose file that publishes on `0.0.0.0` without
  saying so now refuses to start instead of silently serving an open API. If you
  run the controller directly, a loopback bind host in `API_BIND_HOST`,
  `UVICORN_HOST` or `HOST` is detected and treated as `loopback`.

  Authentication is decided in one place (`app/auth_policy.py`) for both the
  auth gate and the rate limiter, and the request path is what the tests assert:
  a reachable, tokenless controller answers 401 to `/sessions` while `/healthz`
  stays reachable for orchestrators.

  **Upgrading:** if you publish the API anywhere other than loopback and were
  relying on it being open, set `API_BEARER_TOKEN` (32+ characters). If you
  publish only on loopback with a compose file of your own, add
  `API_BIND_SCOPE=loopback`.

- **Two of the witness limits documented in 1.6.0 are now fixed.**

  *Chain forking* was a correctness bug rather than a limit. Appends were
  serialised with an `asyncio.Lock`, which orders tasks on one event loop —
  not threads in this process, and not other processes. Two workers
  (`AGENT_JOB_WORKER_COUNT > 1`, several uvicorn workers, or two replicas on a
  shared volume) could read the same head and write two receipts claiming the
  same predecessor. Reading the head, signing, and appending are now one
  critical section under an OS-level lock on the chain file, with an in-process
  thread lock inside it.

  *Tail truncation* was undetectable: drop the last k receipts and what remains
  is a shorter chain whose every signature still verifies. Each append now also
  updates an anchor file beside the chain holding the head hash and receipt
  count, and `verify()` compares them — the result gains an `anchor` block, and
  a truncated or rewritten chain reports `valid: false` with the reason.
  Chains written before this release report `anchor: {"status": "unanchored"}`
  and keep verifying, because a missing anchor is not evidence of tampering.

  This needs no third party. An attacker who rewrites the anchor as well still
  defeats it, which is what a genuinely external anchor is for; the anchor is a
  separate artifact so one can be added later without changing this shape.
  Key compromise remains a stated limit.

  Appends also stopped re-reading the whole chain to find its head.

- **Staged skill candidates are verified on read, not just signed on write.**
  Induction could sign a candidate envelope, but nothing on the read side ever
  verified one — so the signature was an assertion the artifact made about
  itself, the same shape as the pre-1.6.0 witness chain. Anyone able to write to
  the staging root could edit a staged skill, or drop a new one in, and it was
  served as a governed candidate carrying provenance.

  The registry now checks the signature before returning a candidate, and checks
  that the envelope matches the artifact it sits in — a genuine signature lifted
  from a different candidate is still a forgery. A candidate that fails is
  refused; `list` omits what it cannot verify. Deployments with no signer
  configured are unaffected: there is nothing to check, and `signed` on the
  candidate now records which case it was, so an unsigned envelope is no longer
  a dict shaped exactly like a signed one.

  Candidates induced from a mock run are marked `simulated`, inside the
  provenance hash and the envelope, so a skill that no browser ever executed
  cannot present itself as converged. The README's "signed provenance" claim is
  reworded to say what actually holds.

- **Codex no longer runs on the host with approvals and sandboxing disabled.**
  Both Codex paths — the `cli` provider adapter and the host bridge — passed
  `--dangerously-bypass-approvals-and-sandbox`, a flag whose own help text reads
  "EXTREMELY DANGEROUS. Intended solely for running in environments that are
  externally sandboxed". A model decision could therefore run any command on the
  host.

  Nothing about the work needed it: both paths hand Codex a screenshot and a
  prompt in an ephemeral temp directory and read back a JSON decision. Codex now
  runs with `-s read-only` by default. **`CODEX_SANDBOX_MODE`** widens that to
  `workspace-write` or `danger-full-access` if you need it, and
  **`CODEX_BRIDGE_ALLOW_HOST_EXEC=true`** restores the bypass for the case its
  help text actually describes — an environment that is itself sandboxed. That
  opt-in logs a warning at startup and on the bridge's stderr.

- **Auth profiles now belong to the operator who saved them.** Profiles lived in
  a flat root with no owner, so any caller who could reach the API could read
  one, export its cookie archive, or — the takeover that matters — open a
  session against it and drive a browser already logged in as somebody else.

  A profile saved by a caller with a *proven* identity records that operator as
  its owner. Reading, exporting, overwriting on import, saving over it, and
  opening a session from it then require authenticating as that operator, and
  listing hides profiles you cannot access rather than advertising which sites
  someone else holds logins for. Refusals are `403`, including on export, where
  the route's catch-all previously turned any refusal into a `500`.

  Ownership keys on `source: "token"`, so *claiming* to be the owner in an
  `X-Operator-Id` header does not work. It also means ownership starts applying
  exactly when named credentials do: a profile saved without a proven identity
  records no owner, so shared-token deployments and every profile written before
  this release keep working, with no migration step and no way to be locked out
  of your own logins.

- **Operator identity can now be proven instead of asserted.** `X-Operator-Id`
  is a request header, and until now it was the only thing that ever set the
  operator on an audit event — so the trail attributed actions to a string the
  caller chose, which reads as identity while being a label.

  New setting **`API_BEARER_TOKENS`** takes named credentials
  (`alice:token-a,bob:token-b`). A request authenticating with one of those has
  a verified identity recorded as `source: "token"`, and a `X-Operator-Id`
  header that disagrees no longer wins — the credential does, and the false
  claim is kept on the audit record as `asserted_id` rather than dropped. A
  named credential also satisfies `REQUIRE_OPERATOR_ID` on its own.

  The shared `API_BEARER_TOKEN` still works and still records
  `source: "header"`, because one shared credential genuinely cannot tell
  operators apart. That distinction is now explicit in the data, so
  authorization can require `source: "token"` — which is what the next release
  needs in order to scope auth profiles to an owner.

  Every named token must also clear the 32-character floor; one weak entry in
  `API_BEARER_TOKENS` is a way in.

- **A privately reported advisory can no longer sit unnoticed.**
  [GHSA-xmh3-cw7j-9gp5](https://github.com/LvcidPsyche/auto-browser/security/advisories/GHSA-xmh3-cw7j-9gp5)
  was reported on 2026-06-17 and sat in triage for seven weeks, because a
  private report appears in none of the views a maintainer opens day to day —
  not issues, not pull requests — and was found only by listing advisories
  through the API while publishing an unrelated one. `SECURITY.md` promises
  reporters a quick acknowledgement.

  `scripts/check_open_advisories.py` now fails the release audit while any
  report is still waiting in triage. Accepted drafts are reported but do not
  block, since accepted-and-being-fixed is a legitimate place to be mid-release.
  The check attaches to cutting a release because that is the one process
  guaranteed to run before users are affected by anything.

  The blocking path is what the tests cover: a gate exercised only against a
  clean repo is indistinguishable from one that always reports "all clear".

### Notes

The design items listed as *Known and not yet addressed* under 1.6.1 are the
scope of 1.7.0, along with one more from the same report that the 1.6.1 list
omitted: skill-candidate provenance is hashed but never signed or verified.

## [1.6.1] — 2026-08-04

Security fixes from a **privately reported** vulnerability disclosure (received
2026-06-17). Reported findings, verified before fixing.

**If you use the Codespaces overlay, upgrade and set `API_BEARER_TOKEN`.**

### Security

- **`Runtime.evaluate` and `Network.getCookies` were in the "safe" raw-CDP
  allowlist.** `/sessions/{id}/cdp/raw` is gated solely by
  `_ALLOWED_CDP_COMMANDS`, and that list — described as safe — permitted
  arbitrary JavaScript execution in the page context. Because sessions reuse
  stored auth profiles, that meant cookie theft and acting as the logged-in user
  on every site a profile is authenticated to, plus `fetch()`-based SSRF to
  internal and cloud-metadata addresses which bypasses the navigation allowlist
  entirely. `Network.getCookies` returned credential material directly.

  Both removed. This does not affect internal element intelligence (which issues
  CDP commands directly rather than through `raw_cdp_command`) or
  `browser.eval_js` (which uses Playwright's `page.evaluate` and is governed and
  auditable). The allowlist is now pinned by tests that reject any entry which
  is not read-only introspection.

- **The Codespaces overlay published an unauthenticated control plane.**
  `docker-compose.codespaces.yml` binds the API to `0.0.0.0` so the port
  forwarder can reach it, while `API_BEARER_TOKEN` defaults to unset and the
  bearer middleware fails open when it is. Combined with the CDP issue above,
  anyone who could reach the forwarded port could open a session from a saved
  auth profile and export its cookies.

  The overlay now requires `API_BEARER_TOKEN` via Compose's `${VAR:?message}`
  form, so it refuses to start rather than silently publishing an
  unauthenticated browser control plane.

- **Raw VNC is no longer published on `0.0.0.0` in that overlay.** `x11vnc` runs
  `-nopw`, so port 5900 is unauthenticated by design and is only safe behind a
  loopback bind. noVNC (6080) remains published, so human takeover still works.

### Known and not yet addressed

The same report raised items that need design decisions rather than patches, and
they are deliberately **not** claimed as fixed here: the API remaining
unauthenticated by default outside the Codespaces overlay (loopback-bound in the
base compose), auth profiles not being owner-scoped, operator identity being a
self-asserted header, and the Codex host-bridge running with sandbox approvals
bypassed. These are tracked for the next release.

## [1.6.0] — 2026-08-04

Witness receipts are now signed, and an exported bundle can be verified by
someone who does not run — and does not trust — this controller.

This also closes the August execution audit. Its full findings, reproductions,
and the gates that close the defect class are published in
[`docs/audits/2026-08-execution-audit.md`](./docs/audits/2026-08-execution-audit.md),
and the two findings with user-facing security impact are disclosed as
[GHSA-32ph-8hp6-7qgj](https://github.com/LvcidPsyche/auto-browser/security/advisories/GHSA-32ph-8hp6-7qgj).

### Added

- **Ed25519-signed Witness receipt chains.** The chain was SHA-256 linked and
  nothing else, which detects accidental corruption and nothing more: anyone
  holding the JSONL could edit a receipt, recompute every downstream hash, and
  produce a chain that `verify()` passed. Each receipt's `chain_hash` is now
  signed, and because that hash already covers the entire preceding chain, one
  signature attests to both the receipt and its history to that point. Signing
  is on by default — keys live at `<witness_root>/keys` and generate on first
  use.
- **Exportable evidence bundles.** `GET /sessions/{id}/witness/bundle` and
  `browser.export_witness_bundle` produce a self-contained bundle: every
  receipt, the head hash, the signing key id, and the public key.
  `scripts/verify_witness_bundle.py` checks it while importing nothing from this
  project — that independence is what makes a receipt evidence rather than an
  assertion about itself.
- **`verify_witness_chain` now returns a `signatures` block**, so `valid: true`
  can never be mistaken for "attested". The hash chain only ever proved internal
  consistency.
- **Auth-profile export and import emit Witness receipts.** They previously had
  none, because receipts were session-scoped and these operations have no
  session; they now record under an `auth-profiles` scope with their own signed
  chain. A witness outage logs and continues — recording evidence must never
  fail the operation it records.

### Fixed

- `WitnessRecorder.list(limit=0)` sliced `lines[-0:]` — the whole list — so a
  caller passing a computed limit that reached zero received the entire receipt
  chain instead of an empty page.

### Notes

Existing chains keep verifying unchanged: the signature fields are excluded from
the hash input, so it stays byte-identical to what pre-signing builds produced.

Two limits are stated in `witness_signing.py` rather than left to assumption.
**Tail truncation** remains undetectable without an external anchor — dropping
the last k receipts leaves a shorter chain whose signatures all still verify, so
`verify()` reports the head for comparison against an independently obtained
one. **Key compromise** still allows rewriting history; signing raises the bar
from "anyone with the file" to "anyone with the key", and is not tamper-proof
storage.

## [1.5.3] — 2026-08-04

Closes the audit. The remaining lead turned out to hide a worse defect than the
one it described.

**If you set `REQUIRE_AUTH_STATE_ENCRYPTION=true`, upgrade.** It did not do what
it says.

### Security

- **`REQUIRE_AUTH_STATE_ENCRYPTION=true` loaded plaintext auth state.** The
  setting was enforced only at construction — "is a key configured?" — and never
  on the read path, so a plaintext state file loaded happily and its cookies went
  straight into a live browser context while the deployment believed encryption
  was mandatory. Measured against the real code:

  ```
  inspect().encrypted  : False
  encryption_required  : True
  prepare_for_context  : ACCEPTED, cookie value = 'SUPER-SECRET'
  ```

  `prepare_for_context` now refuses unencrypted state when encryption is
  required (#137).
- **Auth-state encryption was classified by filename, not content.** `inspect()`
  decided `encrypted` from `path.name.endswith(".enc")`, so the classification
  was wrong in both directions. An encrypted envelope named without `.enc` was
  *not* leaked as plaintext — it is ciphertext — but it was handed to Playwright
  verbatim as if the envelope were storage state, so no cookies loaded and the
  agent proceeded believing the auth profile had been applied. A silent auth
  failure rather than an exposure. Content now decides for a file that exists;
  the suffix remains only as the hint for a path that does not exist yet, and an
  unclassifiable file falls back rather than guessing (#137).

### Fixed

- **`/readyz` could hang for a minute while holding the global browser lock.**
  It called `ensure_browser()`, which retries `CONNECT_RETRIES` (default 60)
  times a second apart while holding `_browser_lock`, so with browser-node down
  every concurrent probe and every `create_session` queued behind it — the API
  looked dead rather than reporting "not ready", which is the opposite of a
  readiness probe's purpose. Now bounded at 5 seconds (#138).
- **Isolated sessions leaked their entire profile tree.** `_release_sync` removed
  the container but never `<data>/browser-sessions/<id>`, which holds a full
  Chromium profile — tens to hundreds of megabytes per session — and the
  maintenance sweep covers only the artifact, upload and auth roots. Unbounded
  growth with no signal until the volume filled mid-session. Removal is refused
  for any path resolving outside the managed runtime root (#138).
- **browser-node's healthcheck watched the wrong service.** It probed noVNC
  `:6080`, not the Playwright server `:9223` the controller actually depends on,
  so a wedged or dead Chromium reported healthy for as long as websockify
  survived — and the controller's `depends_on: service_healthy` gate passed
  anyway (#137).
- **No restart policy on controller or browser-node**, so a controller OOM left
  the container stopped forever with nothing recovering. Added, with a 60s
  `stop_grace_period`: sessions close sequentially and an isolated one can take
  ~10s, so the 10s default SIGKILLed cleanup mid-flight and orphaned containers
  and tunnels (#137).

### Changed

- `controller/pyproject.toml` raised to `requires-python = ">=3.11"` (with mypy
  and ruff `target-version` to match) — the last instance of the unbacked-floor
  pattern. Its ruff target also disagreed with the root `ruff.toml` (py310 vs
  py311), which meant the two byte-identical stdio-bridge copies were formatted
  under different targets and could have drifted apart silently (#137).

### CI

- **The Python floor is now an invariant, not a repeated correction.** This
  pattern shipped two bugs — 3.14 advertised and untested in langchain, 3.10 in
  the client and mcp packages. A test parses the CI matrix and fails if any
  package declares a Python version CI does not run, or ships a classifier below
  its own floor (#137).

## [1.5.2] — 2026-08-04

The rest of the audit that produced 1.5.1. Same theme — guarantees that were
never verified end to end — but these fail by *leaking*, *wedging*, or *going
quiet* rather than by silently permitting.

**If you use cron triggers, upgrade.** The first cron fire permanently consumed
your only session slot.

### Fixed

- **Cron-triggered sessions were never closed, and the first fire wedged the
  service.** `_run_job_now` created a session per fire and nothing ever released
  it. With `MAX_SESSIONS` defaulting to **1**, the first cron fire consumed the
  only slot permanently — every later fire *and every manual `create_session`*
  then failed "Session limit reached". Under `docker_ephemeral` each fire also
  leaked a browser container. The job queue now carries a finish-callback
  registry invoked from a `finally`, so the session is released on completion,
  failure and cancellation alike; a fire is skipped while that job's previous
  run is still in flight; and a rejected enqueue releases too (#132).
- **The maintenance cleanup loop died permanently on its first exception**, with
  nothing observing it — artifacts, uploads and auth then grew forever with only
  a stale `last_report` as the clue. A live trigger sat in the same file: the
  `st_size` stat raced concurrent deletion while the `mtime` stat above it was
  already guarded (#132).
- **A corrupt cron store erased every cron job.** `_load` returned `{}` on a
  parse error and the next `_save` wrote that empty dict over the damaged file.
  It now quarantines the file and raises (#132).
- **One torn line broke audit listing forever.** A kill mid-append leaves a
  partial record; validation raised, so `list` 500s'd permanently and `_trim_sync`
  could never age the bad line out (#132).
- **Agent-job and orchestrator failures discarded the real exception.** Jobs
  recorded the constant `"agent_job_failed"` and logged nothing; `orchestrator.py`
  did not even import `logging`. A crashing provider adapter, a Playwright error
  and a JSON parse failure were indistinguishable, with no traceback anywhere
  (#132).
- **The published client raised the wrong exception on a failed SSE stream.**
  `_raise` read `r.text` on a streaming response, which raises
  `httpx.ResponseNotRead` — so a 401 on `stream_events` surfaced as an httpx
  internal error instead of `AutoBrowserError(401, ...)` (#133).
- **`.get(key, default)` defeated by explicit null / empty list in the LangChain
  package.** `{"content": []}` gave `IndexError`; `{"content": null}` gave
  `TypeError`, inside a LangChain tool call. Same class as the crash that shipped
  in v1.4.2 (#133).
- **Fire-and-forget task failures** surfaced only as asyncio's GC-time "exception
  was never retrieved" warning, and **SSE drops were DEBUG-only**, so an operator
  watching a live stream silently missed actions (#132).

### Security

- **Rate limiting could not throttle bearer-token brute force.** The bucket key
  was derived from the `authorization` header, so every guessed token hashed to
  its own fresh bucket — an attacker never shared a counter with themselves and
  never hit the limit. An attacker-chosen `X-Operator-Id` did the same, and a
  flood of distinct values could evict legitimate buckets from the LRU.
  Unauthenticated requests are now keyed by client IP (#134).
- **Auth-profile export and import left no audit record.** `save_storage_state`,
  which merely *writes* auth material, is wrapped in witness policy, an audit
  event and a receipt. Export — which packages every cookie and localStorage
  entry for a logged-in account into a downloadable archive — and import had
  none of it (#135).
- **Auth-profile archive import had no limits** on member count, member size, or
  total expanded bytes, so a decompression bomb dropped in `AUTH_ROOT` could
  exhaust the disk (#134).
- **Production hardening had two holes.** `API_BEARER_TOKEN=x` satisfied
  "required" — there is now a 32-character floor. And `SHARE_TOKEN_SECRET` was
  unchecked: with no flag to disable sharing the endpoint is always reachable,
  and without a configured secret the signing key is generated per process, so
  every share link silently died on restart (#134).
- **redis had no socket timeouts**, so a hung (not refused) server blocked
  `upsert` indefinitely — and `upsert` runs inside `create_session` and after
  every successful action (#132).
- **Unbounded Prometheus label cardinality**: the raw URL path became a metric
  label, so on a public MCP endpoint ordinary scanner traffic grew the registry
  for the lifetime of the process (#132).

### Changed

- **`requires-python` raised to `>=3.11`** for `auto-browser-client` and
  `auto-browser-mcp`, and the 3.10 classifier dropped. Both declared 3.10 support
  that CI never tested — the same unbacked-claim pattern that shipped the v1.4.2
  langchain bug (#133).
- **`docker-compose.yml` pinned model defaults `config.py` had moved past**
  (`gpt-4.1-mini`, `claude-sonnet-4-20250514`, `gemini-2.5-flash`). Docker is the
  primary deploy path, so those users silently ran older models than pip installs
  and than anything CI tested — a delayed failure surfacing as provider 404s when
  an old model id retires. Synced and pinned by a test (#135).
- Added `.gitattributes`; line endings previously depended on each contributor's
  git config, on a repo whose `browser-node/Dockerfile` already carries a
  `sed -i 's/\r$//'` workaround for that exact class (#133).

### CI

- **Security guards with zero coverage are now pinned.** Every rejection branch
  in `require_approved` and in share-token validation never executed under the
  suite, so a refactor weakening one would have shipped green. Covered: approval
  from another session, of another kind, and for a **mutated action** (approve a
  click on element A, execute on element B); rejected and unapproved approvals;
  double execution; share-token tampering, foreign-secret signing, and expiry.
  None of these found a bug — they exist so a future change cannot quietly
  remove the guard (#134).
- Compose-vs-config model parity is enforced by a test, joining the existing
  version-string and Playwright-pin guards (#135).

## [1.5.1] — 2026-08-04

Found by an adversarial audit of this repo, not by a user report. Several safety
controls were asserted in code and documentation but never verified end to end,
and three of them silently did nothing while reporting success. Every one was
green in CI.

**If you rely on screenshot PII redaction, upgrade.** The severity is bounded by
auto-browser being local-first and single-tenant — for most operators the
affected artifacts never left their own box — but the real exposure surfaces are
shared session links, auth-profile exports, and remote witness sinks.

### Security

- **Screenshot PII redaction was a silent no-op.** `OCRExtractor` emits geometry
  nested under `block["bbox"]`; `scrub_screenshot` read flat `x`/`y`/`width`/
  `height`, so every `.get(..., 0)` fell to its default and every redaction
  rectangle computed to `(0, 0, 0, 0)`. Measured on a rendered image: **307 ink
  pixels in the secret region before, 307 after**, while the function returned a
  hit and the caller wrote a `pii_redaction / ok` audit event over an unredacted
  screenshot — which was then stored under `/data/artifacts/`, served over
  `/artifacts/`, and handed to the model. The existing test fed flat keys, a
  shape production never produces, which is why nothing caught it. A degenerate
  box is now refused rather than counted as a redaction (#129).
- **A typo in `PII_SCRUB_PATTERNS` disabled all PII scrubbing, fail-open.**
  Unknown pattern names were "silently dropped" by intersecting with the known
  set, so `PII_SCRUB_PATTERNS="emial,phon"` produced an empty set — and an empty
  but non-`None` set makes `scrub_text` skip every pattern. `summary()` still
  reported `enabled: True`. Unknown names now raise at construction (#129).
- **The AWS access-key pattern could never match a real key.** It spelled the
  prefix as `A[KSIARP][IDA]` (3 chars) + 16 = 19 characters; real AWS key ids are
  20, so the trailing lookahead rejected every one. `AKIAIOSFODNN7EXAMPLE` passed
  through unredacted. The eight documented prefixes are now explicit (#129).
- **Most screenshots were never redacted at all.** `PII_SCRUB_SCREENSHOT=true`
  only covered `normal`/`rich` observes. The `fast` preset, manual captures, and
  the before/after snapshot taken on **every action** wrote unredacted PNGs. All
  screenshot writes now go through one redacting path (#129).
- **Redaction was starved by a token budget.** `image_to_data` returns one block
  per *word*, and the list was truncated at `ocr_max_blocks` (default 20), so
  only the first ~20 words of a page could ever be redacted — a navigation bar
  exhausted the budget before the content. OCR now returns an uncapped
  `redaction_blocks` alongside the capped model-facing `blocks`, and
  low-confidence blocks stay redaction-eligible because dropping them is
  fail-open for privacy (#129).
- **`cryptography` 49.0.0 → 50.0.0 for CVE-2026-69247.** [GHSA-g6cj-pr64-35w5](https://github.com/advisories/GHSA-g6cj-pr64-35w5) is a Bleichenbacher oracle in PKCS#7 `EnvelopedData` decryption: `pkcs7_decrypt_der`/`_pem`/`_smime` distinguished invalid RSA padding from a wrong key length (leaking the recovered length) from bad content padding, by both error and timing. **Not reachable in this controller** — `cryptography` is used here only for `Fernet` (auth state at rest) and `Ed25519` (mesh identity), neither of which is on the affected path. The bump clears a real CVE off a pinned runtime dependency rather than closing a live hole here, and it unblocked `dependency-audit`, which had gone red on every open PR the day the advisory published (#120).

### Changed
- **Playwright upgraded to 1.62.0 on both the pip and npm sides together** (#122), and Dependabot no longer proposes it from either ecosystem (#124). Playwright's websocket protocol requires an exact client/server version match, but the two pins are separate ecosystems to Dependabot, so it can only ever open half the change — which is not a smaller upgrade but the #60 outage, where every `docker compose up --build` crash-looped on readiness. It re-proposed that half in #97 (npm) and #121 (pip); `scripts/check_playwright_pins.py` blocked both. The guard stays and Playwright is now bumped by hand on both sides at once. 1.62 also raises the engine floor to Node ≥ 20, which `browser-node` meets because `python:3.11-slim` now aliases Debian trixie (Node 20.19).
- Dependency bumps: `fastapi` `>=0.141.1,<0.142` (#115), `uvicorn[standard]` 0.52.0, `redis` 8.1.0, `prometheus-client` 0.26.0, `ruff` 0.16.1 (#124).

### Fixed
- **`browser.export_script` had never worked over MCP.** `tool_gateway/gateway.py`
  did `from .playwright_export import ...`, which resolves to
  `app.tool_gateway.playwright_export` — a module that does not exist. The real
  module is `app.playwright_export`, and the REST route imported it correctly,
  which hid the difference. Every MCP call raised `ModuleNotFoundError` and the
  catch-all collapsed it into the opaque "Tool execution failed". No test touched
  the tool (#130).
- **The stealth init script was never valid JavaScript.** Two shell-escape
  artifacts (`\!`) inside an r-string reached the JS source, so
  `add_init_script` installed a script that threw at parse time in every page
  context — no stealth patch had ever applied, silently and page-side. Stealth
  is default-off and an explicit non-goal, so impact is low; the defect class is
  the point (#130).
- **MCP version negotiation violated a spec MUST.** `initialize` returned
  `-32602` for any unrecognised `protocolVersion`. The spec requires responding
  with a version the server *does* support so the client can downgrade, so a
  newer client probing for backwards compatibility got a dead connection instead
  of the graceful path (#130).
- **`-32002` meant two different things** — the spec's "resource not found" and
  "initialization required" — so clients could not tell them apart.
  Initialization-required moves to `-32005` (#130).
- **`browser.get_html` advertised a parameter that does nothing.** `full_page`
  was in the published schema and the description promised "visible viewport
  only", but the handler never read it and `page.content()` always returns the
  full DOM. Still accepted so callers passing it do not start getting 422s;
  marked deprecated and slated for removal in 1.6.0 (#130).

### CI
- **The Docker job ran 566 of 637 tests.** `controller-tests` used
  `unittest discover`, which only collects `unittest.TestCase` subclasses — so
  `test_1_0.py` (61 tests: mesh Ed25519 identity and signing, peer registry,
  delegation policy, stealth, network inspector, CDP, workflow engine),
  `test_pii_scrub.py` (8) and `test_readiness.py` (4) were invisible to it. The
  one required check that validates the shipped container ran zero PII-scrubber
  and zero mesh-crypto tests, and any new pytest-style file would have been
  dropped from it with no warning. Now runs pytest (#128).
- **Two gates for the defect class behind this release**, both confirmed to fail
  against the pre-fix code. `test_tool_surface_walk.py` resolves every relative
  import in all 129 modules under `app/`, at any depth, module-level or lazy —
  function-body imports are invisible to import-time checks and to linters that
  only resolve top-level imports, which is exactly why `export_script` survived.
  `test_browser_scripts_syntax.py` parses all 15 shipped `*_SCRIPT` constants
  with `node --check`; those strings only ever execute in a browser, so Python
  tooling could never validate them (#130).
- **All 16 PII patterns now have a behavioural test**, plus a completeness test
  that fails if a pattern is added without one. Twelve had no assertion at all,
  which is how the AWS defect survived. Redaction tests now assert pixels
  changed, driven through the real OCR code path so the two modules cannot drift
  apart again (#129).

### Added
- **`session_id` may be omitted on MCP tools.** With exactly one live session, tools target it; with none live, observe/act tools (`observe`, `execute_action`, `find_elements`, `screenshot`, `get_html`, `wait_for_selector`) create one on demand — an agent's first `browser.observe` now works with zero setup calls. Anything ambiguous (multiple live sessions, or a non-create tool with none) stays an explicit structured error (`ambiguous_session` / `no_session`) rather than a guess. Explicit `session_id` behavior is unchanged.

## [1.5.0] — 2026-07-30

### Added
- **`text` observation preset — read a page without paying for pixels.** `browser.observe` (and `GET/POST /sessions/{id}/observe`) now takes `preset="text"`: populated accessibility outline, text excerpt, DOM outline, and interactables with **no screenshot and no OCR**. This is the cheapest way for an agent to read a page's content, and closes the cost gap with accessibility-snapshot-first browser MCP servers. `screenshot_path`/`screenshot_url` stay in the payload as `null`, so consumers keep a stable shape.
- **`browser.find_elements` query mode.** Pass `query` (with optional `regex` and `context`) instead of `selector` to search the page's text content and get back each match plus surrounding text — locate one string on a page in a single cheap call instead of a full observe. Matching is case-insensitive in both modes; exactly one of `selector`/`query` is required.
- **OCR skipping on `normal`/`rich` observes** when text extraction already produced usable content (`OCR_SKIP_WHEN_TEXT_AVAILABLE`, default on). Never skipped while screenshot PII scrubbing is active — scrubbing consumes OCR's bounding boxes, so redaction always wins over token savings. Under default config (scrubbing on) OCR therefore still runs; use `preset="text"` for the real savings.

### Fixed
- **The MCP stdio bridge's cold-start error is actionable.** A first-time `uvx auto-browser-mcp` user with no controller running used to get `Unable to reach Auto Browser MCP HTTP endpoint: [WinError 10061]` — the exact moment an agent silently falls back to a competing server. The error now names the endpoint it tried and the fix (`docker compose up -d`, or `--base-url`/`AUTO_BROWSER_BASE_URL` for remote deployments).
- **Tool errors an agent can act on.** Invalid tool arguments now report pydantic's field-level errors, handler-raised `ValueError`/`KeyError`/`RuntimeError` messages ("Provide source_selector or source_x/source_y", "Memory profile not found") pass through to the caller, and an invalid regex in `find_elements` returns a structured `invalid_regex` error — all of these previously collapsed into an opaque `Tool execution failed`.
- **`PERCEPTION_PRESET_DEFAULT` actually works.** The setting existed but every observe path hardcoded `normal`, so it was dead config. An omitted preset now resolves against it (unknown values clamp to `normal` with a warning), and the client SDK stopped forcing `preset="normal"` on every call — omitted means the deployment default. One env var now flips a whole deployment to screenshot-free observes.
- **`./scripts/test_local.sh` no longer reports phantom failures on developer boxes.** It ran discovery from the repo root, where pydantic-settings picks up a developer's local dotenv — auth and rate limits turned on and ~138 route tests failed with 400s that CI and Docker (which have no dotenv) never see. Discovery now runs from `controller/`. The interpreter search also probes for the controller's dependencies rather than accepting on version alone, and falls back to the Windows `py` launcher — a stock Windows Git Bash box now finds its working interpreter without `AUTO_BROWSER_PYTHON_BIN`.

### CI
- **The stdio bridge's two copies are parity-enforced.** `client/auto_browser_client/mcp_bridge.py` and `controller/app/mcp_stdio.py` are intentionally byte-identical, and nothing caught an edit applied to only one. `scripts/check_bridge_parity.py` now fails CI on drift — same one-thing-two-sources class as the version and Playwright pin guards.

## [1.4.2] — 2026-07-25

### Fixed
- **`AutoBrowserTool` works again on Python 3.14.** The synchronous path — what LangChain and CrewAI call for `.invoke()` — used `asyncio.get_event_loop().run_until_complete()`, and since 3.14 `get_event_loop()` raises `RuntimeError: There is no current event loop` rather than creating one. `auto-browser-langchain` advertises 3.14 in `requires-python` and its classifiers, and nothing tested the package at all, so this shipped unnoticed. Now uses `asyncio.run()`, which is correct on every supported version; callers already inside an event loop should await `_arun` via `ainvoke` (#110).
- **`python -m app.harness.run` no longer crashes when a task fails to converge.** The run record's `candidate` field is present but null unless the run succeeded, and `payload.get("candidate", {})` returns `None` rather than the `{}` default when a key exists with a null value — so the summary line raised `AttributeError` instead of printing, exactly when an operator was reading the output to find out why the run failed. The `--json` path was unaffected (#108).

### Changed
- **The auth-profile containment guards are now pinned by tests.** `BrowserAuthProfileService` handles stored browser auth state (cookies, session tokens) and was the least-covered module in the controller at 22%; its guards were correct but untested, so a refactor that weakened one would have shipped green. Rejection behaviour is now covered for Zip Slip member names, symlink/hardlink/device archive members, containment on a separator boundary rather than a raw string prefix, the profile-name whitelist, and archive-path traversal — plus the end-to-end property that a malicious archive writes nothing outside the root. Each guard's test was verified by breaking the guard and confirming the failure (#105).
- **The MCP stdio bridge's failure paths are covered.** `app/mcp_stdio.py` — what `uvx auto-browser-mcp` runs — went from 58% to 99%, covering HTTP errors being returned rather than raised (so the server's JSON-RPC error reaches the client instead of a transport crash), teardown swallowing a dead connection, batch/non-object rejection, unreachable-endpoint handling, and protocol-version fallback when the response header is absent (#106).
- **The quality gates now cover the whole repo instead of the controller.** `make lint` ran on a hardcoded path list that excluded `client/`, `integrations/`, `benchmarks/` and `examples/` — including two packages published to PyPI — and four real errors had accumulated there unseen; all are fixed and the scope is now the repo. A root `ruff.toml` gives the previously-unlinted areas the controller's settings rather than Ruff's bare defaults. `auto-browser-langchain` went from **zero tests to 94%** with a CI job that runs 3.11 and 3.14, and `auto-browser-client` gained a coverage gate at 85% (it measures 90%) — the controller had enforced 80% while the packages users actually install enforced nothing (#110).
- **Version parity across all nine version strings is machine-enforced.** The release workflow only ever verified the tag against the three published `pyproject.toml` files, which is how v1.4.0 shipped with the runtime version strings still at 1.3.1. `scripts/check_version_parity.py` now checks every location and reports all offenders (#110).
- Roadmap corrected: MCP `resources/subscribe` push notifications were listed under "Next" but shipped in v1.1.0 (#107).

## [1.4.1] — 2026-07-24

### Added
- **Route-presence gate (`controller/tests/test_route_presence.py`).** Router mounting is now verified directly instead of being guarded by a dependency pin. Three independent layers: every `include_router` call site is represented in the OpenAPI surface (13 canaries, each naming its owning module), the surface has not collapsed, and the canaries actually dispatch at runtime. Layer 3 is not redundant — since FastAPI 0.137 `app.routes` holds `_IncludedRouter` wrappers rather than flattened `Route` objects, so introspection and dispatch can diverge (#101).

### Changed
- **`fastapi` cap `<0.137` lifted to `>=0.139.2,<0.140`, and its stated rationale corrected.** The cap claimed 0.137 changed `include_router` internals so every mounted route vanishes silently, and set the condition for lifting it — "revisit behind a route-presence smoke test" — but that test was never written, so the cap could not be evaluated and simply ossified. Measured directly: the app exposes an identical 91-path surface on 0.136.3, 0.137.0 and 0.139.2, with the full suite green on 0.139.2; PR #82, the bump that triggered the cap, was itself fully green. What 0.137 *did* change is `app.routes` holding `_IncludedRouter` wrappers, so nothing may enumerate `app.routes` expecting `.path` (#99, #101, #102).
- **CI lint no longer drifts from the ruff pin it is supposed to enforce.** The lint job hardcoded `ruff==0.15.12` while `controller/requirements-dev.txt` pinned `0.15.21`; Dependabot only bumps the requirements file, so the gate sat 9 patch versions behind and drifted further with every bump — lint could pass in CI and fail locally. The job now reads the pin from the requirements file. Same one-dependency-two-sources failure class as the Playwright drift guarded by `scripts/check_playwright_pins.py` (#101).
- **Richer MCP tool schemas for the lowest-rated tools.** `browser.get_session`, `browser.get_auth_profile`, `browser.activate_tab`, `browser.execute_action`, and `harness.list_runs` (the five tools Glama graded C) now document what they return, where their IDs come from, and every input parameter; shared input fields (`session_id`, tab `index`, `run_id`) gained schema descriptions that flow through to every tool built on them.

### Fixed
- **Compose deploy now wires `APP_ENV` and the v1.4.0 OpenAI-compatible providers into the controller.** `APP_ENV` was absent from `docker-compose.yml`, so `APP_ENV=production` in `.env` never reached the container — it always ran in `development`, silently skipping production hardening. And the new providers (`openrouter`, `xai`, `deepseek`, `minimax`, `openai_compatible`) weren't passed through, so they couldn't be configured through a standard compose deploy despite being supported in code. Both are now in the controller `environment:` block. Caught by smoke-testing the deploy end to end.

## [1.4.0] — 2026-07-09

### Added
- **Any OpenAI-compatible model can now drive the browser.** A single generic adapter serves every model reachable over an OpenAI `/chat/completions` endpoint, so Auto Browser is no longer limited to OpenAI / Claude / Gemini. New providers: `openrouter` (one key → ~every frontier model — Claude, GPT, Gemini, Grok, DeepSeek, Llama, Mistral, Qwen, …), `xai` (Grok), `deepseek`, `minimax`, and `openai_compatible` (a custom base URL for self-hosted Ollama / vLLM / LM Studio, Azure, Together, Groq, Fireworks, …). Vision + function-calling with a content-parse fallback for endpoints that ignore `tool_choice`; DeepSeek runs text-only from the DOM/accessibility outline. Configure via the `*_API_KEY` / `*_BASE_URL` / `*_MODEL` settings in `.env.example` (#85). Supersedes the bespoke MiniMax adapter from #77 — MiniMax is now a generic profile.
- **`browser://audit/events` MCP resource** — list and read recent audit events across sessions over MCP, guarded on `manager.list_audit_events` so it no-ops where unavailable (#86, adopted from #48 by @luohui1).
- **CI guard for Playwright pin parity** between the controller (`requirements.txt`) and browser-node (`package.json`) so a single-side bump can no longer merge; and `fastapi` capped `<0.137`, whose router-internals change silently drops every mounted route (#84).

### Fixed
- **Controller could not connect to the browser node in compose deployments.** Dependabot #60 bumped browser-node's npm `playwright` to 1.61.1 while the controller's pip pin stayed at 1.60.0; Playwright's websocket protocol requires an exact client/server version match, so every `docker compose up --build` crash-looped readiness. Fixed in two steps: first re-aligned both sides to the known-good 1.60.0, then landed the coordinated upgrade pinning `playwright==1.61.0` on both pip and npm (#76 by @itsreese83, who also diagnosed the mismatch).
- `scripts/doctor.sh` now dumps controller and browser-node container logs when the readiness probe times out, so compose-smoke failures are diagnosable from CI output.

### Changed
- Dependency bumps: `uvicorn` 0.49.0 → 0.50.1 (#79), `pydantic-settings` 2.10.1 → 2.14.2 (#80), `pillow` 12.2.0 → 12.3.0 (#81), and dev `ruff` 0.15.12 → 0.15.20 (#78).

## [1.3.1] — 2026-07-01

### Changed
- **`browser_manager.py` is now a pure facade + composition root** (1,284 → 769 lines). The domain logic that remained after the v1.2 service extraction moved into `app/browser/services/` (fork / shadow-browse / network log → sessions & diagnostics; settle / action verification → actions; platform detection + auth-state info → auth profiles), and ~50 delegation shims with zero callers were deleted. The public API and the private seams that tests patch are unchanged.
- **Fork state exports are encrypted at rest.** `fork_session` now routes its storage-state export through `AuthStateManager`, so exported cookies/localStorage are Fernet-encrypted whenever `AUTH_STATE_ENCRYPTION_KEY` is set (previously always plaintext JSON, regardless of settings).
- **Shadow-browse state never touches disk.** `enable_shadow_browse` hands the exported storage state to the headed context as an in-memory dict instead of writing a plaintext temp file.

### Fixed
- **Download capture tasks can no longer be garbage-collected mid-flight.** Page `download` handlers now go through `spawn_background_task`; the event loop keeps only weak task references, so the old bare `asyncio.create_task` could silently drop a download and its audit record.
- **Shadow-browse failures roll back cleanly.** If navigation in the headed clone fails, the headed Chromium process is closed and the half-registered session is removed (previously both leaked until manual cleanup).
- **Page listeners survive object-id reuse.** Sessions track listener-attached pages in a `WeakSet` instead of raw `id()` values, so a recycled id can no longer cause a new page to skip listener attachment.
- `shutdown()` is idempotent (the Playwright handle is cleared after stop), and `_assert_url_allowed` matches host patterns case-insensitively on all platforms.

## [1.3.0] — 2026-07-01

### Added
- **Operator dashboard: run replay view.** Open a completed agent run by job id to see its action order, approvals, final status, and screenshot artifacts, reusing the existing `/agent/jobs` and `/approvals` endpoints. All untrusted run data renders via text nodes and safe cell helpers (never `innerHTML`).
- **Operator dashboard: auth profile setup wizard.** A four-step flow — name a profile and start a login session, complete login by hand in the takeover window, save the captured auth state as a named profile, and reopen a session from any saved profile.
- **Local fixture server + optional live execution** (`scripts/fixture_server.py`, `scripts/fixture_live.py`): serve `evals/fixtures/` over loopback and drive the real controller (create session → navigate → observe) against a fixture. Opt-in; requires Playwright browsers and never runs in default CI.
- **WebArena Stage 0 executable contracts** (`benchmarks/webarena/`): typed `TaskContract`s parsed from the manifest, an environment-revision pin (null until a reviewed SHA is set), and a runner with `validate`/`execute` modes that materializes the trace/actions/screenshots/model_decisions evidence layout. Lane stays tracked-only until pinned.
- **Verifier lane adapter** (`benchmarks/adapters/verifier_adapter.py`): maps an `AgentRunResult` into the CUAVerifier and Online-Mind2Web evidence lanes. Never scores — `verifier_result` is always `None` and records are `scored: false`.
- **Closed-tab recovery fixture + regression** (`closed-tab-recovery`): the fixture-eval mandatory set and a controller test now cover closing the active tab and recovering to a usable, foregrounded tab.
- **MCP resources & subscription examples** (`examples/mcp-resources.md`) with a doc-sync test that keeps the documented URIs, methods, and error codes aligned with `mcp_transport.py`.
- **Live-free coverage** for the provider base layer (readiness checks, decision-parse ladder, error extraction), the stealth timing/fingerprint layer, and the mesh nonce replay cache. Controller coverage ratcheted upward while keeping the 80% gate green and avoiding live browser/network dependencies.
- **Scheduled dependency audit** is provided by the existing `dependency-audit` CI job (pip-audit) plus GitHub Dependabot alerts.

### Changed
- **Startup warns when `API_BEARER_TOKEN` is unset in non-production.** Production already hard-fails; non-production now surfaces a runtime-policy warning so a reachable dev/staging instance is not silently served unauthenticated.
- **Provider decision-parse ladder** narrows its fall-through handlers from bare `except Exception` to `(ValidationError, ValueError)`, so a genuine bug propagates instead of being masked as a parse miss.

### Fixed
- **Codespaces stack no longer double-binds ports.** `docker-compose.codespaces.yml` now tags its `ports` lists with `!override` so they replace the base `127.0.0.1` bindings instead of appending `0.0.0.0` on top (which failed with "address already in use" and broke the devcontainer `postStartCommand`).
- **`GET /sessions` no longer 500s after the browser is closed from VNC** (external fix, thanks @gmother): session summary detects a disconnected page and marks the session `interrupted`/`live:false` instead of raising.

### Security
- Resolved all open Dependabot alerts by bumping pinned dependencies: `starlette` 1.0.1 → 1.3.1, `cryptography` 46.0.7 → 49.0.0, plus `redis` 8.0.1, `pyotp` 2.10.0, `prometheus-client` 0.25.0, and Playwright/GitHub Actions updates.

## [1.2.1] — 2026-06-10

### Added
- Published to PyPI: `auto-browser-client` (SDK + bridge), `auto-browser-langchain` (LangChain/LangGraph/CrewAI adapters), and `auto-browser-mcp` (metapackage so `uvx auto-browser-mcp` runs the stdio bridge directly).
- Added the `auto-browser-mcp` console script: the stdio bridge now lives in the client package as `auto_browser_client.mcp_bridge` and ships on PyPI. The controller's `app.mcp_stdio` copy remains for the Docker/Glama entrypoint; a guard test keeps the two copies byte-identical and their header constants in sync with `app.mcp_transport`.
- Added a tag-triggered `release.yml` workflow: verifies tag/version agreement, builds the three distributions, publishes via PyPI trusted publishing (OIDC — no stored tokens), and creates the GitHub release with CHANGELOG notes and artifacts attached.
- Added `scripts/extract_changelog.py` to pull one version's section out of CHANGELOG.md for release notes, failing loudly when the section is missing.

### Changed
- Claude Desktop / Cursor / MCP client examples now use `uvx auto-browser-mcp` as the primary setup path, with the repo-checkout script as fallback.
- Filled out PyPI packaging metadata (license, readme, classifiers, keywords, project URLs) for the client and LangChain packages.
- Bumped controller, client, LangChain integration, and browser-node package metadata to `1.2.1`, and refreshed release-facing version strings.

## [1.2.0] — 2026-06-10

### Added
- Added Witness receipt chain verification: `WitnessRecorder.verify` walks a session's full hash chain and reports the first divergent receipt, exposed as `GET /sessions/{session_id}/witness/verify` and the read-only `browser.verify_witness` MCP tool (curated profile). Detects altered, reordered, truncated, and unparseable receipts.
- Added orphaned-container reaping: `docker_ephemeral` startup now removes session containers labeled `auto-browser.managed=true` that a crashed or killed controller left behind, honoring `ISOLATED_BROWSER_KEEP_CONTAINERS`.
- Added resource caps for per-session browser containers: `ISOLATED_BROWSER_MEM_LIMIT` (default `4g`), `ISOLATED_BROWSER_PIDS_LIMIT` (default `2048`), and `ISOLATED_BROWSER_CPUS` (default off).
- Added a Python 3.14 lane to the host-tests CI matrix alongside 3.11.
- Added a private security-advisory reporting channel to `SECURITY.md` (GitHub private vulnerability reporting is enabled on the repo).

### Changed
- Unified the stealth user-agent pools: `stealth.fingerprint.CHROME_UA_POOL` (refreshed to Chrome 149, June 2026 stable) is now the single source for both the fingerprint layer and the `USER_AGENT_POOL` config default, which previously shipped a stale Chrome 122–124 list. The fingerprint pool no longer cycles Firefox/Safari UAs on the Chromium engine — an engine/UA mismatch is itself a bot signal.
- Upgraded pinned dependencies: Playwright 1.56.0 → 1.60.0 (controller and browser-node together, keeping the WS protocol versions aligned), uvicorn 0.35.0 → 0.49.0, APScheduler 3.11.0 → 3.11.2, and raised dev floors for pytest-asyncio (>=1.4.0) and pytest-cov (>=7.1.0). Closes the open Dependabot batch.
- Refreshed default model IDs: `CLAUDE_MODEL` → `claude-sonnet-4-6`, `OPENAI_MODEL` → `gpt-5-mini`, `GEMINI_MODEL` → `gemini-3.5-flash` (Gemini 2.0-era defaults stopped being served on 2026-06-01).
- Refreshed `ROADMAP.md` to the v1.2.0 surface (the "Now" section had been frozen at v1.0.5) and corrected the tool count.
- Documented the dashboard `#token=` URL-hash trade-off in the production hardening guide.
- Bumped controller, client, LangChain integration, and browser-node package metadata to `1.2.0`, and refreshed release-facing version strings in the dashboard badge, webhook user-agent, README highlights, launch notes, and good-first-issue docs.

### Fixed
- Fixed silent `except: pass` blocks in cleanup and capture paths (session isolation, network inspector, navigation settle, bot-challenge probe, workflow run listing): failures are now logged with context instead of vanishing. A takeover request that fails after a detected bot challenge now logs a warning. Deliberate recovery cascades (provider decision parsing, event queue removal) were reviewed and left as-is.

## [1.1.4] — 2026-06-08

### Changed
- Documented the single-writer chain-integrity invariant on `WitnessRecorder`: the `asyncio.Lock` and in-memory head-hash cache are correct only within one process (the supported single-worker uvicorn deployment), so running multiple workers against the same `witness_root` would fork the receipt hash chain. No functional changes.
- Bumped controller, client, LangChain integration, and browser-node package metadata to `1.1.4`, and refreshed release-facing version strings in the dashboard badge, webhook user-agent, README highlights, launch notes, and good-first-issue docs.

## [1.1.3] — 2026-06-02

### Fixed
- Fixed fire-and-forget background work (network-capture listeners, the on-detach pending flush, approval webhook dispatch, and post-session curator review) being scheduled without a retained task reference, which allowed CPython to garbage-collect the tasks before they completed. They now route through a shared `spawn_background_task` helper that holds a strong reference until the task finishes.
- Fixed operator-identity audit attribution sharing a single mutable `OperatorIdentity` instance as a `ContextVar` default across all request contexts. The default is now `None` and `get_current_operator()` mints a fresh anonymous identity when no operator is set.

### Removed
- Removed the extracted social clients and the Veo3/viral-research integration, along with their unit tests and the now-empty packaging exclude. They were already unwired from routes, tools, the orchestrator, and startup, and excluded from the wheel build; the guard tests that assert those routes/tools stay unshipped are retained.

### Changed
- Bumped controller, client, LangChain integration, and browser-node package metadata to `1.1.3`, and refreshed release-facing version strings in the dashboard badge, webhook user-agent, README highlights, launch notes, and good-first-issue docs.

## [1.1.2] — 2026-06-02

### Added
- Added regression coverage for Host-header path confusion so crafted Host values cannot bypass bearer-token checks.
- Added CI gates for Python dependency audits, browser-node npm audits, fixture eval validation, client tests, and Python wheel builds.
- Added Dependabot configuration and CI dependency-audit gates for recurring security coverage.
- Added concrete benchmark manifest tracking for WebArena-style, Online-Mind2Web-style, and CUAVerifier regression lanes.

### Changed
- Bumped controller, client, LangChain integration, and browser-node package metadata to `1.1.2`.
- Upgraded FastAPI to `0.136.3` and Starlette to `1.0.1`.
- Made `CONTROLLER_ALLOWED_HOSTS` a production startup requirement instead of a warning.
- Raised the controller CI coverage gate from 65% to the release-audit 80% threshold.
- Switched the browser-node Docker build to `npm ci` against the committed lockfile.

### Fixed
- Fixed bearer-token, rate-limit, operator-identity, and metrics middleware path handling to use ASGI scope paths instead of reconstructed URL paths.
- Fixed stale `v1.1.0` release-facing version strings in dashboard, webhook user-agent, README, launch notes, and good-first-issue docs.

## [1.1.1] — 2026-05-17

### Added
- Added `.github/FUNDING.yml` wiring GitHub Sponsors.
- Added `docs/session-isolation-audit.md` documenting per-session isolation across `shared_browser_node` and `docker_ephemeral` modes.

### Changed
- Renamed the regulated compliance template names to neutral policy presets: `HIPAA`/`PCI-DSS` → `strict`, `SOC2`/`GDPR` → `balanced`. Legacy names still work as deprecated aliases and emit a warning at startup.
- Promoted read-only harness inspection tools (`harness.list_runs`, `harness.get_status`, `harness.get_trace`) into the default `curated` MCP tool profile so agents can introspect harness state without elevated access. Convergence runs, drift checks, candidate management, and graduation still require `MCP_TOOL_PROFILE=full`.
- Restored convergence harness positioning in the README as a first-class feature and v1.1.0 release highlight.
- Simplified compliance-template normalization at controller startup; the preset module is now the single source of truth for validation and alias resolution.
- Updated `LICENSE` copyright holder to JAI Studios.
- Moved tip/sponsor pointers from the README body into `TIPS.md` and added the GitHub Sponsors link there.
- Bumped controller, client, LangChain integration, and browser-node package metadata to `1.1.1`.

### Removed
- Removed the unused `open` compliance preset that was added during the rename pass; only `strict` and `balanced` remain.

## [1.1.0] — 2026-05-09

### Added
- Added MCP resource listing and subscription surfaces for session observations, harness run status, staged candidates, and recent audit events.
- Added per-tool MCP metrics and response metadata for latency, status, and tool identity.
- Added skill drift monitoring with `harness.check_drift` and `harness.check_all_drifts` so staged skills can be re-verified after site or contract changes.
- Added `/healthz/deep` to exercise a real browser context against a deterministic fixture, with an embedded fallback when packaged without `evals/`.

### Changed
- Refactored the controller into an app factory, focused routers, controller middleware modules, tool packs, browser services, and a shared action pipeline while preserving the public API.
- Split BrowserManager internals into lifecycle, action execution, runtime policy, approvals, observation, auth profile, witness, human takeover, bot challenge, tabs, downloads, uploads, and TOTP services.
- Split the MCP tool gateway into a registry plus domain tool packs with MCP tool annotations for read-only, destructive, idempotent, and open-world behavior.
- Centralized SQLite WAL connection tuning for audit, approvals, traces, and related stores.
- Bumped controller, client, LangChain integration, and browser-node package metadata to `1.1.0`.

### Fixed
- Fixed tool descriptor caching so tools/list avoids repeated schema generation while returning JSON-safe copies.
- Fixed broad route-level failure handlers to log traceback context before returning stable `500` responses.
- Fixed staged skill drift checks so artifact reads are derived from the candidate directory instead of trusting recorded absolute paths.
- Fixed app startup so router registration failures fail closed instead of booting a partial controller.
- Fixed deep health packaging behavior so missing fixture files are visible in logs but do not break packaged deployments.

## [1.0.6] — 2026-05-09

### Added
- Added the Stage 0 convergence harness for Agent Skill Induction with task contracts, hash-chained traces, deterministic verification, budgeted iteration, staged skill induction, and CLI smoke support.
- Added Universal Verifier adapter boundaries and ensemble verifier plumbing so UV/Stagehand-style verification can be swapped in without changing harness callers.
- Added staged skill candidate artifacts with provenance, embedded self-tests, trace/contract copies, and optional mesh-signed envelopes that are round-trip verified before write.
- Added full-profile MCP tools for harness runs and staged candidate review: `harness.start_convergence`, `harness.get_status`, `harness.get_trace`, `harness.list_runs`, `harness.list_candidates`, `harness.get_candidate`, and `harness.graduate`.
- Added benchmark scaffolds for WebArena, Online-Mind2Web, and CUAVerifierBench plus a deterministic example contract.
- Added `/version` for operator/runtime identification.

### Changed
- Requires `workflow_profile=governed` for page-level JavaScript evaluation and live-session harness convergence.
- Tightened bearer-token exemptions so dashboard/UI roots are exact-match only, not broad path prefixes.
- Removed the unused external HTMX CDN script from the operator dashboard.
- Strengthened approval webhook target validation against loopback, private, link-local, metadata, unspecified, multicast, and reserved IP targets.
- Improved gateway, cron, harness run, and staged-candidate logging around failures and unreadable artifacts.
- Bumped controller, client, LangChain integration, and browser-node package metadata to `1.0.6`.

### Fixed
- Fixed staging path traversal and long-slug collision risks in induced skill IDs.
- Fixed trace hash-chain validation so tampering is detected on read, not only at write time.
- Fixed sensitive trace fields so auth, cookie, token, password, secret, and API-key payloads are redacted before persistence.
- Fixed harness startup failure behavior so MCP callers get a clear harness-unavailable error instead of a generic tool failure.

## [1.0.5] — 2026-05-07

### Added
- Added local HTML eval fixtures for auth-profile reuse, popup/download recovery, governed write blocking, upload approval, resume-after-failure, and multi-tab recovery.
- Added `scripts/fixture_eval.py` and `make fixture-eval` to validate release-critical browser workflow fixtures without a live provider.
- Added portable `scripts/release_audit.py` with fixture validation, dependency audits, wheel builds, controller wheel inspection, compile checks, and an 80% controller coverage gate.

### Changed
- Removed the social/Veo3 HTTP and MCP surface from the shipped controller package instead of keeping it behind an environment flag.
- Removed the legacy `EXPERIMENTAL_SOCIAL` configuration knob from the production posture.
- Raised controller coverage to the 80% release gate with focused BrowserManager, route, event, webhook, and session-store coverage.
- Updated public docs to describe Auto Browser as the authorized browser MCP surface only.

## [1.0.4] — 2026-05-06

### Added
- Added enforced governed workflow approvals for non-read agent actions, including generic click/type writes.
- Expanded the agent eval matrix to cover auth reuse, popup/download recovery, upload approval, resume recovery, multi-tab recovery, and `fast` versus `governed` divergence.
- Added deterministic mock eval mode via `make eval`.
- Added `EXPERIMENTAL_SOCIAL` to explicitly gate social/Veo3 HTTP routes, workflow actions, startup clients, and MCP tools.

### Changed
- Changed `STEALTH_ENABLED` to default to `false`.
- Hid social/Veo3 tooling from the default controller and MCP surface unless `EXPERIMENTAL_SOCIAL=true` and `MCP_TOOL_PROFILE=full`.
- Replaced stale public good-first-issue suggestions with current gaps around multi-tab recovery, MCP resources, auth-profile setup, approval fixtures, and replay.
- Moved crypto tip addresses out of the README and into `TIPS.md`.
- Strengthened `scripts/release_audit.sh` with Python dependency audit, browser-node npm audit, Python wheel builds, mock eval scoring, and a controller coverage ratchet gate.

## [1.0.3] — 2026-05-05

### Added
- Added request-level agent workflow profiles: `fast` for direct execution and `governed` for conservative review guidance.
- Added durable per-step checkpoints for background agent jobs plus REST/MCP resume support for interrupted, failed, or step-limited runs.
- Added dashboard controls for viewing, resuming, and discarding background agent jobs with checkpoint timelines.
- Added a repeatable agent eval harness for provider/profile comparison in offline scoring or live-controller execution mode.
- Added explicit REST/MCP/dashboard cancellation for queued and running background agent jobs.

### Changed
- Split session artifact preparation, screenshots, trace payloads, and JSONL persistence into a dedicated artifact service.
- Split download capture persistence into a dedicated service and added CI validation for eval case files.
- Added a committed browser-node package lock so npm audit produces a real release gate.

## [1.0.2] — 2026-04-26

### Fixed
- Upgraded FastAPI and Starlette to pick up the latest framework security fixes
- Replaced remaining client-visible raw exception strings with stable error codes across CDP, OCR, mesh, workflow, tunnel, social, share-token, and browser action paths
- Bounded request rate-limit buckets and hashed operator identifiers so untrusted headers cannot expand memory or echo raw identity values
- Tightened default host allowlisting and production runtime policy checks for `ALLOWED_HOSTS`
- Strengthened auth/upload path containment checks for absolute paths and traversal edge cases

## [1.0.1] — 2026-04-25

### Added
- Added regression coverage for Playwright session export script generation

### Fixed
- Reapplied the closed CodeQL hardening fixes to the release line for workflow permissions, path validation, URL allowlist checks, reflected XSS, and stack-trace exposure
- Bound remaining route exceptions to fixed error responses so unexpected manager failures do not expose internals
- Corrected reusable auth profile export/import so archives round-trip through `AUTH_ROOT/profiles`
- Restored Python client package builds and updated the SDK to the current action and audit REST routes
- Rebuilt the operator dashboard tables with DOM text nodes and validated links instead of interpolating untrusted values into `innerHTML`
- Fixed the active-session dashboard stat update
- Updated the bundled operator UI version label to `v1.0.1`
- Aligned package metadata, launch notes, roadmap text, and stale code comments with the `v1.0.1` release line
- Redirected legacy `/ui/` requests to `/dashboard` so secured deployments consistently land on the bootstrap-aware operator dashboard

## [1.0.0] — 2026-04-21

### Added
- Signed mesh envelopes, peer registry routes, and delegation plumbing for trusted node-to-node work distribution
- Session network inspection, CDP passthrough, workflow routes, social route surface, and the bootstrap-aware `/dashboard`
- Curator, Veo3/research, and social client packages merged into the controller tree for the 1.0 release line

### Fixed
- Mesh recipient validation so signed envelopes cannot be replayed to the wrong node
- False-success delegation responses when tool/workflow/session handlers fail or require approval
- Session network and CDP wiring so session lifecycle hooks register inspectors and passthrough state correctly
- Windows agent-job persistence, audit retention ordering, and tar extraction safety in the host test path
- Legacy `/ui/` routing and operator-auth bootstrap handling so secured deployments land on the current dashboard

## [0.7.0] — 2026-04-17

### Added
- Deployment readiness advisor (`GET /readiness`, `browser.readiness_check` MCP tool)
- Compliance templates: HIPAA, SOC2, GDPR, PCI-DSS via `COMPLIANCE_TEMPLATE` env var
- Compliance manifest written to `/data/compliance-manifest.json` on startup
- GitHub Codespaces devcontainer for one-click live demos without local Docker
- Agent memory profiles (`browser.save_memory_profile`, `browser.get_memory_profile`, `browser.list_memory_profiles`, `browser.delete_memory_profile`)
- Memory profile context injected into the orchestrator prompt prefix
- LangChain / LangGraph / CrewAI integration package under `integrations/langchain/`
- `LOG_LEVEL` environment variable for runtime log level control
- `browser.find_by_vision` is now absent from the tool list when `ANTHROPIC_API_KEY` is not configured

### Fixed
- Bearer token comparison now uses constant-time `hmac.compare_digest`
- `storage_type` is validated to `{"local", "session"}` to harden storage access
- `generic_hex_token` PII matching is now opt-in by default to reduce false positives
- `phone_us` PII matching no longer trips on version-string-like inputs
- Vision targeting now defaults to `VISION_MODEL=claude-haiku-4-5-20251001`
- `ALLOWED_HOSTS` now defaults to `"*"` for frictionless local development
- MCP session persistence now evicts excess sessions to avoid unbounded growth
- SQLite-backed approval and audit stores now close connections correctly during host-side test runs

## [0.5.4] — 2026-04-16

### Fixed

#### Dependency security updates
- bumped Python `cryptography` from `46.0.5` to `46.0.6` to clear `GHSA-m959-cc7f-wv43` / `CVE-2026-34073`
- bumped controller and browser-node `playwright` from `1.52.0` to `1.56.0` to clear `GHSA-7mvr-c777-76hp` / `CVE-2025-59288`

### Added

#### Hosted Witness forwarding from the controller
`auto-browser` can now forward local Witness receipts into a hosted Witness deployment.

The controller now supports:

- `WITNESS_REMOTE_URL`, `WITNESS_REMOTE_API_KEY`, and `WITNESS_REMOTE_TENANT_ID`
- per-session remote delivery status in session summaries and persisted session records
- hosted Witness preflight for confidential sessions when `WITNESS_REMOTE_REQUIRED_FOR_CONFIDENTIAL=true`
- fail-open remote delivery for normal sessions so browser work keeps moving even if the hosted Witness service is degraded

### Changed

#### Confidential Witness delivery behavior
Confidential sessions can now require a reachable hosted Witness service before mutating
actions or auth-material saves run. This keeps strict deployments from discovering
after-the-fact that the external system of record was unavailable.

Session creation remains local-first so operators can still establish and inspect
confidential sessions while strict hosted delivery gates apply to write/auth work.

## [0.5.3] — 2026-04-01

### Added

#### Witness receipts and protection profiles
Added a first-pass `Witness` core inside the controller with two protection modes:

- `normal` — records tamper-evident, hash-chained action receipts without adding new
  user-facing constraints
- `confidential` — adds stricter policy checks for high-risk actions, stronger evidence
  restriction, and blocks unsafe auth-material handling when encryption/isolation posture
  is too weak

The controller now:

- persists per-session Witness receipts under a dedicated witness store
- attaches Witness receipt recording to session lifecycle events, browser actions,
  human takeovers, and auth-state/profile saves
- exposes `protection_mode` on session creation and session summaries
- exposes `GET /sessions/{id}/witness` for receipt inspection

Runtime policy now also warns when confidential mode is the default but the deployment
is still using weak isolation or unencrypted auth-state settings.

### Fixed

#### Witness packaging and runtime hygiene
- Added `WITNESS_ROOT`, `WITNESS_ENABLED`, and `WITNESS_PROTECTION_MODE_DEFAULT` to the documented environment surface
- Added `data/witness/.gitkeep` and ignore rules so runtime receipts do not dirty the repo during local smoke runs
- Extended HTTP and controller tests to cover the witness route, approval lifecycle recording, and confidential auth-material blocking

## [0.5.2] — 2026-03-31

### Fixed

#### `make doctor` sandbox preflight
`scripts/doctor.sh` now fails fast with a clear message when the current shell cannot
open local sockets (for example, a sandboxed agent session). This avoids repeated
Python `PermissionError` tracebacks during port probing and points contributors to
rerun the readiness smoke from a normal terminal or an elevated session.

#### Local developer Python preflight
Host-side controller entrypoints now require Python 3.10+ up front and print a direct
compatibility message when only an older interpreter is available. This aligns local
controller workflows with the runtime and avoids late failures from Python-version drift.

#### Host-side controller test path
Added `make test-local` plus editable package metadata for `./controller`, making it
possible to run the controller test suite on a host Python 3.10+ environment without
going through Docker every time.

#### Provider HTTP coverage and broader linting
CI now exercises host-side controller tests, includes HTTP coverage for `/agent/providers`
and `/sessions/{id}/agent/step` without real provider credentials, and widens Ruff checks
to cover controller tests and Python helper scripts with import sorting.

#### `browser-node` Xvfb restart cleanup
The browser-node entrypoint now clears stale `:99` X lock/socket files before starting Xvfb,
preventing rerun failures where Playwright launched before an X server was actually available.

## [0.5.1] — 2026-03-26

### Fixed

#### Shared `utc_now()` utility
`_timestamp()` was duplicated identically in five modules (`audit.py`, `approvals.py`,
`agent_jobs.py`, `browser_manager.py`, `session_tunnel.py`). Extracted to `utils.utc_now()`.
Corrected the screenshot filename site to use the compact `strftime` format it always required
(ISO-8601 is not suitable for filesystem paths).

#### `tool_inputs.py` module split
`tool_gateway.py` mixed ~280 lines of Pydantic input model class definitions with dispatch
logic. All input models are now in a dedicated `tool_inputs.py` module. `tool_gateway.py`
re-exports them for backwards compatibility.

#### `agent_jobs.py` cleanup
- Deleted dead `hasattr(store, 'update_status')` guard that was always `False`.
- Merged duplicate `enqueue_step` / `enqueue_run` into shared `_enqueue()`.

#### `orchestrator.py` exception handler merge
Two 90%-identical `except ProviderAPIError` + `except Exception` branches merged into one
with an `isinstance` check for error-code derivation.

#### `mcp_transport.py` exception narrowing
Overly-broad `except Exception` on JSON parse boundary narrowed to `except ValueError`.

#### `approvals.py` hardening
- SQLite WAL mode + `PRAGMA synchronous=NORMAL` for concurrent read performance.
- Silent `except Exception: continue` in `FileApprovalStore._list_sync` now logs at DEBUG.

#### `cron_service.py` atomic writes
`_save()` replaced `write_text()` with tmp-file + rename to prevent corrupt-store-on-crash.

#### `models.py` — `_WithApproval` mixin
Nine social action request models and `UploadRequest` all repeated `approval_id: str | None = None`.
Extracted to `_WithApproval` base class.

#### `session_store.py` — `_MarkInterruptedMixin`
`mark_all_active_interrupted` was implemented identically in both `FileSessionStore` and
`RedisSessionStore`. Extracted to shared `_MarkInterruptedMixin`.

#### `network_inspector.py` — pending dict memory leak
When a page is detached (tab close, browser crash), in-flight requests that never received
`requestfailed` / `requestfinished` events would accumulate in `_pending` indefinitely.
`detach()` now schedules `_flush_pending()` which drains all pending entries as `failed` with
`failure_text = "session detached"`.

#### `browser_manager.py` — `create_session` decomposition
190-line `create_session` method split into four focused private helpers:
`_check_session_limit`, `_prepare_session_dirs`, `_build_context_kwargs`,
`_cleanup_failed_session`.

#### `main.py` — global `KeyError → 404` handler + route simplification
A `@app.exception_handler(KeyError)` handler was added so all store-layer `KeyError` raises
automatically return `404`. Removed redundant per-route `except KeyError` blocks across
~30 route handlers, reducing main.py by ~120 lines.

---

## [0.5.0] — 2026-03-25

### Added

#### CDP Connect Mode
`POST /sessions/cdp-attach` and `browser.cdp_attach` MCP tool — attach to an existing Chrome
instance that is already running with `--remote-debugging-port`. Useful for connecting to a browser
the user already has open, or a browser managed by another process.

#### Network Inspector
Per-session request/response capture via Playwright's CDP event bridge.
- Captures: method, URL, resource type, status, timing, headers, body (text only, size-limited)
- `GET /sessions/{id}/network-log` REST endpoint
- `browser.get_network_log` MCP tool (supports `limit`, `resource_type`, `url_pattern` filters)
- Sensitive headers automatically masked (`Authorization`, `Cookie`, `Set-Cookie`, `x-api-key`)
- PII scrubbing applied to request/response bodies
- Config: `NETWORK_INSPECTOR_ENABLED`, `NETWORK_INSPECTOR_MAX_ENTRIES`, `NETWORK_INSPECTOR_CAPTURE_BODIES`, `NETWORK_INSPECTOR_BODY_MAX_BYTES`

#### PII Scrubbing Layer
Comprehensive multi-layer sensitive data redaction throughout the pipeline.
- **16 pattern classes**: AWS access/secret keys, JWT tokens, Bearer tokens, PEM headers, API key URL params, password fields, credit cards (Luhn-validated), SSNs, emails, US/intl phones, GCP service account keys, Azure secrets, generic hex tokens, generic base64 secrets
- **Screenshot pixel redaction**: Pillow draws black rectangles over OCR bounding boxes where PII was detected
- **Console log scrubbing**: Applied to all `get_console_messages` responses
- **Network body scrubbing**: Applied to captured request/response bodies
- `GET /pii-scrubber` — live status endpoint (patterns active, enabled flags, scrub stats)
- `browser.pii_scrubber_status` MCP tool
- Config: `PII_SCRUB_ENABLED`, `PII_SCRUB_SCREENSHOT`, `PII_SCRUB_NETWORK`, `PII_SCRUB_CONSOLE`, `PII_SCRUB_PATTERNS` (comma-separated pattern names), `PII_SCRUB_REPLACEMENT`, `PII_SCRUB_AUDIT_REPORT`

#### Proxy Partitioning
Named proxy personas for per-agent static IP assignment — prevents shared network footprints.
- `browser.list_proxy_personas`, `browser.create_proxy_persona`, `browser.delete_proxy_persona` MCP tools
- REST: `GET /proxy-personas`, `POST /proxy-personas`, `DELETE /proxy-personas/{name}`
- Proxy config stored in JSON file (`PROXY_PERSONA_FILE`); passwords never returned in list/summary calls
- Session creation accepts `proxy_persona` param to route through a named proxy

#### Shadow Browsing
Flip a running headless session to a headed (visible) browser for live debugging.
- `POST /sessions/{id}/shadow-browse` — migrates cookies/storage to a new local-headed Playwright instance
- `browser.enable_shadow_browse` MCP tool
- Original session continues running; headed session is a fork with the same auth state
- Config: `SHADOW_BROWSE_ENABLED`

#### Session Forking
Branch a session's current state (cookies + local/session storage) into a new independent session.
- `POST /sessions/{id}/fork` — returns new session ID with full auth state cloned
- `browser.fork_session` MCP tool — optional `name` for the fork

#### Playwright Script Export
Export any session's recorded actions as a runnable Python Playwright script.
- `GET /sessions/{id}/export-script` — downloads `.py` file
- `browser.export_script` MCP tool
- Sensitive typed text replaced with `<REDACTED>` placeholders
- Supports: navigate, click, hover, type, press, scroll, wait, reload, go_back/forward, select_option, open_tab

#### Shared Session Links
HMAC-signed, TTL-enforced observer tokens for team handoffs.
- `POST /sessions/{id}/share` — creates a time-limited share token
- `GET /share/{token}/observe` — read-only session view (screenshot + metadata)
- `browser.share_session` MCP tool
- Config: `SHARE_TOKEN_SECRET`, `SHARE_TOKEN_TTL_MINUTES` (default: 60)

#### Vision-Grounded Targeting
Use Claude Vision to locate elements by natural language description instead of CSS selectors.
- `browser.find_by_vision` MCP tool — `description` + optional `screenshot_path`
- Returns pixel coordinates `{x, y}`, confidence, and `selector_hint`
- Falls back gracefully when `ANTHROPIC_API_KEY` is not set
- Config: `ANTHROPIC_API_KEY`, `VISION_MODEL` (default: `claude-opus-4-5`)

#### Cron / Webhook Triggers
Autonomous scheduled and webhook-triggered browser automation jobs.
- Full CRUD: `GET/POST /crons`, `GET/DELETE /crons/{id}`, `POST /crons/{id}/trigger`
- `browser.list_cron_jobs`, `browser.create_cron_job`, `browser.delete_cron_job`, `browser.trigger_cron_job` MCP tools
- APScheduler for cron expressions (optional install: `pip install apscheduler`)
- Webhook trigger with HMAC key (`webhook_key`) — compare via `hmac.compare_digest`
- Config: `CRON_STORE_PATH`, `CRON_MAX_JOBS`

#### MCP Resources Protocol
Live browser state exposed as MCP subscribable resources.
- Capabilities advertisement: `{"resources": {"subscribe": false}}`
- `resources/list` — enumerates all active sessions and their sub-resources
- `resources/read` — fetches live content:
  - `browser://sessions` → JSON list of all sessions
  - `browser://{id}/screenshot` → PNG as base64 blob
  - `browser://{id}/dom` → page HTML as text
  - `browser://{id}/console` → recent console messages as JSON
  - `browser://{id}/network` → recent network log as JSON

#### Expanded Tool Surface (30+ new MCP tools)
New tools beyond the existing core:
`browser.get_network_log`, `browser.fork_session`, `browser.eval_js`, `browser.wait_for_selector`,
`browser.get_html`, `browser.find_elements`, `browser.drag_drop`, `browser.set_viewport`,
`browser.get_cookies`, `browser.set_cookies`, `browser.get_local_storage`, `browser.set_local_storage`,
`browser.export_script`, `browser.cdp_attach`, `browser.find_by_vision`, `browser.share_session`,
`browser.enable_shadow_browse`, `browser.list_proxy_personas`, `browser.create_proxy_persona`,
`browser.delete_proxy_persona`, `browser.list_cron_jobs`, `browser.create_cron_job`,
`browser.delete_cron_job`, `browser.trigger_cron_job`, `browser.pii_scrubber_status`

### Changed
- `McpHttpTransport` now accepts `manager` param for Resources protocol live data
- MCP server version bumped to `0.5.0`

---

## [0.4.0] — 2026-03-23

### Added

#### Open New Tab
`POST /sessions/{id}/tabs/open` — open a new browser tab in the session's existing context.
- `url` (optional) — navigate to a URL immediately after opening
- `activate` (bool, default `true`) — make the new tab the active page
- New tab inherits cookies and auth state from the session automatically
- Returns updated tab list and session summary

Completes the tab management surface: list (`GET`), open, activate, close.

#### Session Replay View
`GET /sessions/{id}/replay` — dark-mode HTML page for reviewing a session after the fact.
- Screenshot gallery (chronological, sourced from `/artifacts/{id}/`)
- Audit event timeline with timestamp, type, operator, and data excerpt
- Session metadata header (status, title, created time, current URL)

Useful for debugging agent runs and as a demo/handoff surface.

### Fixed
- `AUDIT_ROOT` now included in all test `Settings` instantiations that construct `BrowserManager`,
  resolving `PermissionError: /data` failures in the local (non-Docker) test suite. 149 tests passing.

---

## [0.3.0] — 2026-03-18

### Added

#### Perception Presets
Three observe modes via `preset` query param or `POST /sessions/{id}/observe` body:
- **`fast`** — screenshot only; skips OCR and accessibility tree. Sub-200ms observe loops for tight agent feedback cycles.
- **`normal`** — current default. Screenshot + OCR + accessibility tree + interactables.
- **`rich`** — normal with doubled interactable limit and 4000-char text excerpt for complex pages.

New `POST /sessions/{id}/observe` endpoint accepts `{preset, limit}` body for richer control.
Config: `PERCEPTION_PRESET_DEFAULT` (default: `normal`).

#### SSE Event Stream
`GET /sessions/{id}/events` — Server-Sent Events stream for live session monitoring.
- Events: `observe`, `action`, `approval`, `session`
- Keepalive comments sent every `SSE_KEEPALIVE_SECONDS` (default: 15s) to prevent proxy timeouts
- Global subscriber support for multi-session dashboards

#### Screenshot Diff
`POST /sessions/{id}/screenshot/compare` — pixel-by-pixel diff against the most recent prior screenshot.
Returns `changed_pixels`, `changed_pct`, diff image URL, and source image URLs.
Useful for verifying that an action had visible effect.

#### Approval Webhooks
Set `APPROVAL_WEBHOOK_URL` to receive a signed POST whenever an approval is created.
- Payload: `{event, approval_id, session_id, kind, status, reason, created_at, updated_at}`
- Signature: `X-Webhook-Signature: sha256=<hmac>` (Slack-compatible)
- Secret: `APPROVAL_WEBHOOK_SECRET`

#### Auth Profile Export / Import
- `GET /auth-profiles/{name}/export` — downloads the named auth profile as a `.tar.gz` archive
- `POST /auth-profiles/import` — imports a `.tar.gz` archive into the auth root (supports `overwrite` flag)

#### Operator Dashboard
`/ui/` — dark-mode single-page operator dashboard served as static HTML.
- Session list with live status
- Screenshot panel with auto-refresh on SSE observe events
- SSE event log (newest first, capped at 200 entries)
- Pending approvals queue with one-click approve/reject
- Perception preset selector
- Screenshot diff button with pixel change readout

#### Python Client SDK
New `client/` package: `auto-browser-client` on PyPI (installable as `pip install auto-browser-client`).
- Sync and async variants for all core endpoints
- `stream_events()` generator for SSE
- `AutoBrowserError` with status code and detail

### Changed
- `GET /sessions/{id}/observe` now accepts optional `preset` query param (default: `normal`)
- `_observation_payload` returns a `preset` field indicating which mode was used
- `_page_summary` now accepts `text_limit` parameter (used by `rich` preset)
- Version bumped to `0.3.0` in FastAPI app and MCP transport

### Fixed
- `_write_tar` and `_compute_diff` are pure static methods — no BrowserManager instantiation needed for offline testing

## [0.2.0] — 2026-03-15

### Added
- 6 new REST endpoints: hover, select-option, wait, reload, go-back, go-forward
- ruff CI linting job
- 9 new unit tests
- `.env.example` improvements

## [0.1.0] — Initial release

- Playwright-based browser controller
- MCP JSON-RPC transport
- Agent step/run with OpenAI, Claude, Gemini
- Approval workflow (upload/post/payment/destructive)
- Auth profile management
- noVNC human takeover
- Docker isolation mode
- Social actions (post, comment, like, follow, dm)
- Audit log + metrics
