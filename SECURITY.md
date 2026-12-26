# Security Policy

## Supported versions

Vibe Squad develops on a single `main` branch. There are no release or
maintenance branches, so security fixes land on `main` and are not backported to
tagged releases. The current release is **v3.0.0**; `git tag` lists the tags fetched in your
local clone (inspect the published remote for full release-tag completeness, as
`v1.1.7` onward are tagged on the published public commit rather than private
`main`), and every released version has a section in `CHANGELOG.md`. Later work
can be tracked under an `Unreleased` section until the next release is prepared.

If you are running a tagged release, update to `main` to pick up a fix.

## Reporting a vulnerability

**Use GitHub's private vulnerability reporting**: go to the repository's
**Security** tab and choose **Report a vulnerability**. This opens a private
advisory visible only to the maintainers.

Please do not open a public issue for a security report. A public issue
discloses the problem to everyone before there is a fix.

Include what you can: the affected file or component, reproduction steps, the
impact you believe it has, and your environment (OS, model-CLI versions). A
minimal proof of concept helps; a weaponized exploit is not required.

## What to expect

This is a small project, so treat response times as best-effort rather than a
commitment. We will reproduce the issue, judge its severity, and tell you what we
conclude, including if we decide it is not a vulnerability. We ask that you hold
public disclosure until a fix has landed. Credit in the changelog or advisory is
yours if you want it, and anonymity if you prefer.

There is no paid bug bounty program for this repository.

## Scope

**In scope:** the code in this repository, including the dispatch rail, the
export and leak gates, the approval-gate logic, the memory plugins, and the
launcher.

**Out of scope:** vulnerabilities in the upstream model CLIs (Claude Code, Codex,
Gemini, Grok) or their providers. Report those to the vendors directly. Also out
of scope: issues that require an attacker to already have local access to the
machine running Vibe Squad, since the system runs with the operator's own
privileges by design.

## What is not protected

Chrono and the workers run with your user privileges, without permission
prompts, and without a host sandbox. Only Codex's shell and file edits run in a
write sandbox; its MCP tools do not. Every worker keeps your `HOME` directory
and can read files you can read. Hostile web pages, repository files, or MCP
responses can trigger prompt injection with your local access. Only use Vibe
Squad on projects and inputs you trust.

## The offensive tooling in this repository

Vibe Squad ships the `security` work type (`shared/specialists/security.md`),
security guides (`guides/security.md`, `guides/bug-hunting.md`), and
reconnaissance plugins (`plugins/chrono-recon/`). These exist for security work
you are **authorized to perform**: your own systems, or targets covered by a
written scope such as a bug-bounty program.

Pointing them at systems you do not own and have no permission to test is
unauthorized access. That is illegal in most jurisdictions and is not a use this
project supports. Nothing in the code checks what target you point the tools at,
and approval holds check the task packet at admission rather than blocking tool
calls at runtime. Keeping to your written scope is your responsibility.

Using this project to attack third parties is not a vulnerability in this project.
