# Security Policy

## Reporting a vulnerability

Please report security problems privately, using GitHub private vulnerability reporting:

1. Open the repository's **Security** tab.
2. Choose **Report a vulnerability**.
3. Describe the problem, how to reproduce it, and what an attacker could do with it.

Do not open a public issue, pull request or discussion for a vulnerability, and do not post details
anywhere public until it has been fixed.

If you accidentally find someone's secrets or personal data in this repository, report it the same
way.

## What to expect

This is a small project run by one volunteer maintainer. The maintainer aims to acknowledge a
report within about 7 days and to give a first assessment within about 14 days, but these are
targets, not guarantees. Fixes or mitigations follow as soon as practical, with credit in the
advisory if you want it.

## Scope

In scope: the code in this repository, its GitHub Actions workflows and the container images it publishes.

Out of scope: vulnerabilities in third-party services or libraries (report those to their
maintainers), and social engineering of the maintainer or contributors.

## Supported versions

The project is early. Security fixes go to `main` and into the next release. Only the newest release is supported;
older versions get no fixes. Until the first release exists, use `main`.

## Known and accepted risks

These are documented, so a report about them needs something new: see "Residual risks" in
[docs/threat-model.md](docs/threat-model.md) and "Known limits" in the [README](README.md). The most important one: use
only LaTeX CV templates that you wrote or trust.
