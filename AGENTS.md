# AGENTS.md — auto-browser

For coding agents working in this repo. Humans: start with `README.md` and `CONTRIBUTING.md`.

## Commands

```
make help            # every target
make lint            # ruff across the repo (config: ruff.toml)
make test-local      # controller suite on the host (Python 3.11+ with ./controller[dev])
make test            # same suite in Docker
make release-audit   # launch-prep audit; run before any release PR
```

- Use a virtualenv for the host suite
  (`python -m pip install -e ./controller[dev] -c controller/constraints.txt`) and point
  `AUTO_BROWSER_PYTHON_BIN` at it if several interpreters exist. The controller's FastAPI floor
  conflicts with other projects' pins, so don't share a global interpreter. The real-browser tests drive the
  Chromium build the installed pip Playwright names (or `AUTO_BROWSER_TEST_CHROMIUM`), and skip until
  `python -m playwright install chromium` has fetched it, or fail as pytest starts under CI's
  `AUTO_BROWSER_REQUIRE_CHROMIUM`.
- `make test-local` runs from `controller/` on purpose: pydantic-settings reads `.env` from the
  working directory, and a developer's root `.env` turns on auth the tests don't send (~138
  false 400s). If you invoke the tests yourself, run them from `controller/` too.
  `controller/tests/__init__.py` also clears every variable `Settings` reads and stops it
  reading `.env`, so a developer's setup no longer changes results; the working directory is the
  second line of defence.
- Test-suite defaults belong in `controller/tests/__init__.py`, not `conftest.py`: the
  controller image ships `tests/__init__.py`, so a conftest-only default passes on the host and
  fails in Docker.

## Invariants CI enforces

- **Version parity:** every version string in the repo must match (`scripts/check_version_parity.py`
  lists them). A release bumps all of them together with `python scripts/bump_version.py X.Y.Z`.
- **Playwright pairing:** the controller (pip) and `browser-node` (npm) Playwright meet two rules
  (`scripts/check_playwright_pins.py`). One major.minor across the two, because browser-node's server refuses a
  client of another one, with one exact version inside each ecosystem (read from the pins, in the lint job). And the
  same browser, which equal versions do not give (pip 1.65.1 and npm 1.65.1 carry different Chromium builds): with
  `--installed` the script compares the Chromium the installed pip driver and npm's `playwright-core` name (CI's
  `dependency-audit` job).
- **Pinned dependency tree:** `controller/constraints.txt` pins every package `controller/requirements.txt`,
  `requirements-dev.txt` and `requirements-build.txt` pull in, at releases at least 72 hours old; the image and the
  host tests install under it. The build tools are in the tree too: `build`, from `requirements-dev.txt`, and the
  `pip` it installs the backends with and the two build backends (setuptools and hatchling; their floors stay in
  the four `pyproject.toml` files), which `requirements-build.txt` names. When any of the three files
  changes (a Dependabot bump, a Playwright bump, a new package), generate it again from `controller/` with the
  command in its header and a cutoff 72 hours before then: a bump it contradicts fails CI's install, and a new
  package it lacks goes in unpinned. Dependabot bumps the file's own lines as it would a requirements file's, without
  resolving them together: generate it again in such a PR too. A `[build-system]` floor raised past the lock's pin of
  that backend also needs `-P <backend>` on the header's command: none of the three files changes, so without it uv
  keeps the pin it has, and `controller/tests/test_build_tool_pins.py` fails.
- **Child-environment wraps:** `controller/app/process_hardening.py` confines two children by replacing a private
  name in a dependency. At every pytesseract bump, re-check that `pytesseract.pytesseract` still passes its
  module-level `environ` as `env=` in the two launches that read it, `subprocess_args` and `get_tesseract_version`,
  read at call time (`confine_tesseract_environment`); `get_languages` passes no `env=`, so the controller must not
  call it (a test in `test_process_hardening.py` fails if `controller/app` names it). At every Playwright bump,
  re-check that `PipeTransport.connect` still starts the driver with `get_driver_env()` from
  `playwright._impl.transport` (`confine_playwright_driver_environment`), and that
  `Connection.send_message_to_server` still writes a call's message before its first wait (`_sent_while` in
  `controller/app/browser/services/actions.py` relies on it).
- **Script-world recorder:** the real-browser tests record the scripts the controller sends through Playwright
  (`controller/tests/_page_script_recorder.py`). At every Playwright bump, re-check what it wraps and reads:
  `Connection.send_message_to_server(object, method, params, options)` and the future it returns (a `CDPSession.send`
  answers `{"result": ...}`), `Connection.dispatch(message)` and the `event` messages it hands a `CDPSession`
  (`{"method": ..., "params": ...}`), `Connection._objects`, `ChannelOwner._type` and `_guid`, the coroutine methods of
  `playwright.async_api._generated`, and the messages and parameters in its tables (a host test holds them against
  `playwright._impl._protocol`). Then run `controller/tests/test_page_script_worlds_chromium.py`, which holds its
  readings, and the scripts Playwright itself compiles in a page, against Chromium; it reads the text of
  Playwright's injected and utility scripts from the driver's `coreBundle.js`.
- **Codex pin:** with `INSTALL_AGENT_CLIS=true` the controller image installs codex-cli from Codex's GitHub release,
  checked against four sha256 ARGs (each architecture's tarball and the binary in it). A Codex bump changes
  `CODEX_CLI_VERSION` and all four sums in one commit, each binary first verified against the release's `.sigstore`
  bundle: `cosign verify-blob --bundle codex-<triple>.sigstore --new-bundle-format=false --certificate-identity
  https://github.com/openai/codex/.github/workflows/rust-release.yml@refs/tags/rust-v<version>
  --certificate-oidc-issuer https://token.actions.githubusercontent.com codex-<triple>`. From 0.115.0 Codex's helper
  defaults to bubblewrap, so such a bump very likely needs more than new sums (inferred, not measured:
  `docs/deployment.md`, "Codex's own sandbox").
- The controller works on whatever page its user opens, and it has no per-site automation: no page script, selector or
  flow written to operate one particular website or app. Page scripts find elements by standard HTML and ARIA attributes
  and the controller's own markers. They do not select by a site's own markup (`data-*` attributes, class names, or
  fragments of attribute values); the one-time-code field finder is the one exception.
  `controller/tests/test_page_script_selectors.py` enforces the parts of this that a test can see. Release files and
  images are published only by the release workflows, never by hand.
- Build, test and reproduce against local fixture pages (`evals/fixtures/`), never a third-party platform whose terms
  forbid automation: `docs/responsible-use.md`.
- Security-sensitive changes (auth, isolation, witness receipts, PII scrubbing) follow `SECURITY.md`.

## Releases

A `v*` tag runs `.github/workflows/release.yml`, which publishes three packages to PyPI
(`client/`, `integrations/langchain/` and `packaging/auto-browser-mcp/`), and
`.github/workflows/docker-publish.yml`, which publishes the controller and browser-node images as
`X.Y.Z`, `X.Y` and `latest`. Cut a release only when something users install has changed since
the last tag: a package (`git diff <last-tag>..main -- client/ integrations/langchain/
packaging/auto-browser-mcp/` is non-empty) or an image (the same diff over `controller/` and
`browser-node/`, tests aside). A controller-only release bumps every version string as usual and
says in its CHANGELOG intro that the three packages change only in version (1.10.1, 1.11.0).
`main` is protected: changes land through a PR with green CI, one merge at a time.
The controller's own wheel (`auto-browser-controller`) is built only for the release audit and CI to inspect, never
published; its top-level package is `app`, so it goes only into an environment of its own (`controller/pyproject.toml`).
