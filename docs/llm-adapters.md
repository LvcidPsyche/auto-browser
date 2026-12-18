# LLM Adapter Pattern

The browser harness is now **model-agnostic** and has a real orchestrator.

## Internal contract

Every provider adapter returns the same internal decision schema:
- `navigate`
- `click`
- `hover`
- `select_option`
- `type`
- `press`
- `scroll`
- `wait`
- `reload`
- `go_back`
- `go_forward`
- `upload`
- `request_human_takeover`
- `done`

Each decision also carries a `risk_category`:
- `read`
- `write`
- `upload`
- `post`
- `payment`
- `account_change`
- `destructive`

The LLM does **not** talk to Playwright directly.

## Current implementation

The controller now includes:
- `ProviderRegistry` for `openai`, `claude`, `gemini`, and the OpenAI-compatible
  family (`openrouter`, `xai`, `deepseek`, `minimax`, `openai_compatible`)
- provider adapters under `controller/app/providers/`
- `BrowserOrchestrator` for one-step or multi-step loops
- provider discovery endpoint: `GET /agent/providers`
- step endpoint: `POST /sessions/{session_id}/agent/step`
- run endpoint: `POST /sessions/{session_id}/agent/run`
- background job resume endpoint: `POST /agent/jobs/{job_id}/resume`

## How a step works

1. capture a fresh observation
2. send screenshot + structured page state to the chosen model
3. parse a strict structured action
4. execute that action through the controller, or queue approval if it is sensitive
5. store artifacts and logs

## Provider strategy

Each of the three first-party providers has an `api` mode (a key in the environment)
and a `cli` mode (the vendor's CLI, signed in under `CLI_HOME`: `codex`, `claude`,
`gemini`). OpenAI also has a `host_bridge` mode that reaches a host-side Codex over a
Unix socket (`scripts/codex_host_bridge.py`, which gives Codex an allowlisted environment plus each
`--pass-env NAME`; see docs/deployment.md). `GET /agent/providers` reports the mode each provider is in.

A `cli` provider's CLI gets an allowlisted environment, and on Linux the controller (and the bridge) is
non-dumpable, so the CLI cannot read the controller's environment through `/proc`. On Linux with Landlock the
controller also starts the CLI in a sandbox: of `/data` it can open only `CLI_HOME`, what `CLI_SANDBOX_WRITABLE`
names there and the screenshot of its own call, so it cannot read `data/api-token`, `data/takeover-token` or the
mesh and witness keys kept in their default places, though it runs as the controller's uid; outside `/data` it reads
what it did before and writes only its home,
the temp directories, `/dev` and the directories `CLI_SANDBOX_WRITABLE` names (on a kernel older than 6.2 it can
still empty any file the controller's user may write). Where the sandbox is not in use, or is
in use and would leave a secret open (a secret's setting outside `/data`, for one), the controller says so in one
warning, and `CLI_SANDBOX_REQUIRED=true` refuses to run the CLI instead ("The CLI sandbox" in docs/deployment.md,
which also lists what it does not stop). `CLI_SANDBOX_ENABLED=false` turns the sandbox off, for a CLI that cannot run
under it. With the sandbox on, the codex of an image built with `INSTALL_AGENT_CLIS=true` (the glibc build of
codex-cli 0.114.0, from Codex's GitHub release) runs its own sandbox, which wraps each command its model asks for
under `CODEX_SANDBOX_MODE=read-only` and `workspace-write`, beneath this one; under `danger-full-access` and with
`CODEX_BRIDGE_ALLOW_HOST_EXEC=true` Codex runs the command beneath this sandbox alone. The npm package's codex is the
musl build, whose own sandbox does not work beneath this one, so a controller run on the host with it cannot run
such a command under `read-only` or `workspace-write`. "Codex's own sandbox" in docs/deployment.md gives what each
setting reaches (measured) and what a pin of 0.115.0 or later needs; a decision call starts no MCP server of the
system, managed, home or project configuration and offers the model no command tool, and is not made where Codex's own
lists, read before it (`codex features list`, `codex mcp list`), show a feature the call turns off (each but
`unified_exec`) or an MCP server still on ("Option B" there; measured with codex-cli 0.114.0). The decision the
controller asks Codex for needs no command. Known limit: the bridge's Codex runs as the bridge's uid on the host,
outside that sandbox, so it can still read that user's files. Page content shown to the model can prompt-inject a CLI
into trying. On macOS and Windows there is no sandbox and the controller and the bridge do not make themselves
non-dumpable, and whether a process of the same user can read their environment depends on the system.

### OpenAI
Uses the Responses API (`POST {OPENAI_BASE_URL}/responses`) with:
- image input (`input_image`)
- strict function calling
- one required tool: `browser_action` (`tool_choice` names it)

Not Chat Completions: current OpenAI models refuse function tools there while they reason.

### Claude
Uses the Anthropic Messages API with:
- image input
- one tool, `browser_action`, requested rather than forced: `tool_choice` is `auto`
  with `disable_parallel_tool_use`, because Opus 5.5, Sonnet 5.5 and Fable 5.1 reject a
  forced `tool`/`any` choice with a 400, and the system prompt asks for the call
- `max_tokens` of 16,000, since thinking counts against it

### Gemini
Uses the Gemini `generateContent` API with:
- image input
- `responseMimeType: application/json`
- `responseJsonSchema`

### OpenAI-compatible providers
One shared adapter (`controller/app/providers/openai_compatible.py`) drives every
provider that speaks the OpenAI Chat Completions dialect (`POST {base_url}/chat/completions`,
unlike the OpenAI provider above, which uses the Responses API): screenshot input
(`image_url`) and a strict `browser_action` tool, no `temperature`. The request names
that tool with `tool_choice`. Some models refuse a named choice (Claude Opus 5.5, Sonnet
5.5 and Fable 5.1 through OpenRouter, and, by DeepSeek's documentation, DeepSeek with
thinking on): when an endpoint answers 400 and
the error mentions `tool_choice` (or `tool choice`), the adapter sends that request once
more without it. If the endpoint accepts that, later requests from the same provider to
the same base URL and model go without it until the controller restarts, and the
controller logs the switch; if it refuses that too, its error is raised and nothing
is remembered. Any other error is handled as before: `429`, `5xx` and network errors keep
their backoff retries, and other statuses are raised. A fallback parses the decision from
message content when a response has no tool call. The `deepseek` profile is text-only, so
it gets no screenshot and works from the page outline.

Named profiles exist for `openrouter`, `xai`, `deepseek` and `minimax`. Anything
else — a hosted gateway or router, a self-hosted Ollama / vLLM / LM Studio server,
Azure OpenAI, Together, Groq, Fireworks — uses the `openai_compatible` slot with
no code change:

```env
OPENAI_COMPATIBLE_BASE_URL=https://gateway.example.com/v1   # the URL that /chat/completions hangs off
OPENAI_COMPATIBLE_API_KEY=...                               # sent as Authorization: Bearer
OPENAI_COMPATIBLE_MODEL=provider/model-id
```

then pass `"provider": "openai_compatible"` in agent requests.
`GET /agent/providers` reports whether the slot is ready and what is missing.

**Adding a named profile.** The named list is kept short and vendor-neutral on
purpose: every entry adds three settings, three compose variables and a default
model that goes stale and has to be kept current (the compose-vs-config parity
test exists because it once did). A profile is worth that when the provider needs
something the generic slot cannot express — a text-only model family, as with
`deepseek` — or when a large share of users already run it. A gateway that works
through `openai_compatible` unchanged is documented rather than given its own
profile; that is a statement about maintenance cost, not about the gateway.

## Example step request

```json
{
  "provider": "openai",
  "goal": "Open the main link on the page and stop.",
  "observation_limit": 25,
  "context_hints": "Prefer element_id over selector."
}
```

## Example run request

```json
{
  "provider": "claude",
  "goal": "Fill the search field with `playwright mcp` and stop before submitting.",
  "workflow_profile": "governed",
  "max_steps": 4,
  "observation_limit": 25
}
```

`workflow_profile` defaults to `fast`. Use `governed` when an operator wants the
agent to inspect first and require approval before write-sensitive actions.

With `FORCE_GOVERNED_APPROVALS=true` the controller ignores this field and runs every step of
the loop as `governed`, whether the run came from REST `/agent/*`, a queued MCP job or cron; the
same setting forces `governed` on MCP tool calls. It does not cover the REST action routes, which
an agent holding a bearer token can still call directly (see `docs/mcp-clients.md`).

## Background jobs and resume

Queued agent runs persist a compact checkpoint after every completed step. A
checkpoint stores status, action, reason, URL/title, and error summary without
raw provider text. If the controller restarts while a job is running, startup
marks that job `interrupted` and leaves its checkpoints in the job record.

Resume through REST:

```bash
curl -X POST http://localhost:8000/agent/jobs/<job_id>/resume \
  -H "Authorization: Bearer ${API_BEARER_TOKEN:-$(cat data/api-token)}" \
  -H "Content-Type: application/json" \
  -d '{"max_steps": 4}'
```

The MCP full profile exposes the same behavior as `browser.resume_agent_job`.
Resume creates a new child job with `parent_job_id` set to the original job and
carries the original's last six checkpoints in the request's `resume_checkpoints` field (step, status, action, URL
and title). The planner is shown them as page data, inside the observation, since a URL or a title came from a page;
`context_hints` of the child stays the operator's. The child gets the original
job's `max_steps`, not what was left of them, unless the request gives
`max_steps`. It does not carry the original job's `approval_id`: a step that
needs an approval asks for a new one.

## Safety behavior

The prompt tells all providers to choose `request_human_takeover` for:
- login
- MFA / 2FA
- CAPTCHA
- payments
- posting / sending
- uncertainty

Approval stays in the controller, not the model.

If a provider still proposes a side effect, the controller does not trust it blindly:
- in `fast`, uploads (with `REQUIRE_APPROVAL_FOR_UPLOADS=true`, the default) and high-risk `post`, `payment`, `account_change`, and `destructive` decisions use the approval queue
- in `governed`, every non-read decision requires approval, including ordinary click/type writes
- the step/run returns `approval_required` until an approval token is supplied
  (with `AUTONOMOUS_APPROVALS=true` the agent approves its own action instead; the
  approval is still recorded. After an operator's rejection the agent's own approvals
  are paused, and the step returns `approval_required` until an operator approves it or
  the pause is lifted: see `docs/mcp-clients.md`)

## Important limits

- By default (`SESSION_ISOLATION_MODE=shared_browser_node`) all sessions share one Chromium
  and one noVNC desktop: cookies and storage stay separate per session, but a human taking
  over one session sees the others' windows. `docker_ephemeral` gives each session its own
  browser container (see `docs/session-isolation-audit.md`).
- `element_id` values are **document-scoped**: each names an element of the document it was observed in. The
  controller keeps them in an isolated world page scripts cannot read or change, not in the page, and refuses an
  id from an earlier document or for an element the page removed or moved into another document, a frame's
  (`stale_element_id`), one the tab was never given (`unknown_element_id`; past the last 10,000 ids a tab was
  issued, stale and unknown are told apart best-effort) or one not in the form observe issues
  (`invalid_element_id`). Observe again and use an id from the new observation.
- What an `element_id` guarantees: the page cannot choose, forge or copy which element it names. Click, hover,
  type and select by `element_id` find and check that element in the isolated world and aim the mouse or keys at
  it: they wait until it is visible, stable (the same box in two consecutive animation frames; on a page that
  draws no frame at all for 1 s, such as a hidden tab, two checks 50 ms apart; a wait whose frames stop partway is
  refused as `element_not_stable` at its deadline), in view for click, hover and type, and enabled, by
  Playwright's rules, for click, type and select (type waits up to 1 s, then focuses the field directly); aim
  within 2.5 px, in each direction, of the centre of its first client rect inside the viewport (a hover at the
  centre itself); press, or hover, only where the element itself takes the pointer (a label for it, an embedded
  frame in the document or its open shadow roots, or anything over it is refused as `element_covered`, naming the
  cover); check that keyboard focus is in it (not in a frame inside it, open shadow roots included) before keys go
  out; and add no attribute or node to the page. A selection or an upload by the `element_id` of a label, or of an
  element in a label that is not a control itself (Playwright's 'follow-label' rule), goes to the `<select>` or
  file input the label is for when the action starts, as Playwright's does; upload marks that input for the one
  action. `browser.find_elements` and `browser.wait_for_selector` refuse a `selector_hint`; pass `element_id` to
  the action tools.
- What it does not guarantee is delivery against a page that runs script in the gaps between the checks and the
  input: the few milliseconds between the last hit test and the press, and the 20-80 ms between mouse down and up;
  focus is checked as the field is focused, before select-all, between select-all and delete and after the clear
  (a type by selector checks its clear the same way, asking the element its selector named as the type focused
  it, so a page that puts another node in that element's place during the clear is refused as `focus_lost` too),
  not between keystrokes: a key of the text that moves focus on (an Enter that takes a login form to its password
  field) sends the rest of the text to the field focus moved to, and the type then keeps no preview of its text
  (`text_redacted`, with why in `text_redacted_reason`, under a `restricted` receipt), which it keeps only where the
  node that had focus as the clear began (as the text began, where nothing is cleared) reads as an ordinary text
  field that is not secret there, again after the clear and once the text is in (a read-write text input, date and
  time inputs included, a read-write textarea, or a contenteditable editing host with no closed shadow root), and
  kept focus throughout (a page that stops focus events before its nodes hear them can still move focus away and
  back unheard); that node is read in the controller's isolated world, by selector as by `element_id` (the node
  the browser's focus is on, in the document of a same-origin frame focus is in too), and one the controller cannot
  read, in a cross-origin frame among them, keeps no preview; and a keydown handler can move focus within the key it
  handles, the clear's
  Delete included: the check after the clear then reports `focus_lost` after the field it moved to was emptied;
  hover is not hit-tested once the pointer arrives; a drag's destination is not hit-tested (drag libraries put the
  dragged element under the pointer),
  and its check of a coordinate end compares scroll positions, so a page can still change what is under
  that point (by scrolling a box no element end is drawn inside while stopping its scroll events or inside a
  shadow root, by scrolling back to where it was, or by replacing content), and a scroller an element end is
  slotted into through a closed shadow root is not seen; the hit test and the focus check do not see into closed
  shadow roots, so an embedded frame behind one inside the element takes the click (as with Playwright or a person
  clicking), and focus in such a frame reads as focus on the element, so typed text goes to the frame; and between
  the check before Playwright resolves the marked file input and the check after it, a page script can move the
  marker to another file input of its own document, so that the upload goes there, and then put it back. An upload
  is never a retryable failure once the file has gone in: by `element_id` it records `target.delivery` as
  `confirmed` (the file input holds one file of that name and size) or `not_confirmed` with a reason, best-effort,
  since the page can give the input a file of the same name and size (by selector there is no `target.delivery`);
  a step that fails after the transfer with a browser error (the page closing while it settles) is reported in
  `target.after_change`, and the upload must not be repeated. An error that is not retryable (a policy block, a
  bot challenge) still surfaces after the transfer, and so does a cancelled request; the file went in all the
  same.
- Each message to the isolated world has a deadline, `ACTION_TIMEOUT_MS` plus its own wait for a script that waits
  on the element: a bound per message, not a deadline for the whole action. A page that does not answer in time
  fails with `page_not_responding` (not retryable; HTTP 504 over REST, an MCP tool error with that code). A call
  that gave up waiting while another call was still opening the page's session fails with the same code and is
  retryable: it sent the page nothing more (a read whose answer was lost is asked a second time, and that second
  asking is what gave up). Other calls still wait on the page (its title, mouse and keyboard input, the checks
  after an action), so a page that hangs in its click handler holds that action until it answers. A change sent to
  the world (a focus, a selection, the upload's marker) whose answer is lost after it was sent fails as
  `change_unconfirmed` (not retryable): observe the page before acting again. A click or `type` whose target the
  controller cannot read (no answer in time, or a read error) fails with `target_classification_failed` (retryable;
  HTTP 409 over REST, an MCP tool error with that code, `error_code` 409 in an agent step): observe the page again
  and retry.
- Provider calls are awaited HTTP requests made from the API process; there is no separate model worker.
- Provider HTTP calls retry timeouts, network errors, `429` and `5xx` responses with exponential backoff (`MODEL_MAX_RETRIES`, `MODEL_RETRY_BACKOFF_SECONDS`); a `Retry-After` header on a `429`/`5xx` lengthens the wait (capped).
- Live provider execution depends on either provider API keys or mounted CLI auth state under `CLI_HOME` (OpenAI can also use `host_bridge`).
- Session observations now also include `tabs` and `recent_downloads`, so providers can follow popup flows and stop after a file lands or an export completes.
