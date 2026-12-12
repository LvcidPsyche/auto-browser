# Responsible use

Auto Browser is a supervised browser control plane for authorized workflows. This page says what that asks of the
people who run it and the people who work on it.

## Running it

- Use Auto Browser only on accounts and data you are authorized to use, and only for workflows the site's terms
  permit.
- When a site revokes your permission or blocks the workflow, stop. Don't work around the block.

## What the project accepts

The controller has no per-site automation: no page script, selector or flow written to operate one particular website
or app. So the project accepts no contributions that add site-specific playbooks, selectors or login flows, or
features meant to evade a site's protections: stealth or anti-detection, CAPTCHA solving, deceptive fingerprint
spoofing, or anything else aimed at bypassing them ([`CONTRIBUTING.md`](../CONTRIBUTING.md), "Areas that are out of
scope").

## Building, testing and demos

Maintainers and contributors don't build, test, demo or reproduce issues against a third-party platform whose terms
forbid automation, with any account, their own included. Use local fixture pages instead (the eval fixtures in
`evals/fixtures/` or the sign-in page in `examples/fixtures/`), or `example.com`, the domain reserved for
documentation, which the default `ALLOWED_HOSTS` lists. Testing on such a platform anyway needs its documented
permission first.

## Reaching the maintainers

A platform or rights holder with any concern about Auto Browser, not only a security report, can reach the
maintainers privately through the private advisory form in [`SECURITY.md`](../SECURITY.md):
**[open a private security advisory](https://github.com/LvcidPsyche/auto-browser/security/advisories/new)**. If you
cannot use GitHub advisories, open a regular issue asking only for a private contact, with no details, and the
maintainer will follow up.
