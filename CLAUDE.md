# Claude instructions

This repository packages Fluxer as an unofficial beta plugin for Unraid 7.

Unraid® is a registered trademark of Lime Technology, Inc. This application is not affiliated with, endorsed, or sponsored by Lime Technology, Inc.

[CONTRIBUTING.md](CONTRIBUTING.md) gives the full rules. This page gives the rules that Claude needs most.

## Scope

Keep changes within the installer, the controller, the local Compose overrides, the tests, and the documentation.
Make the smallest change that fixes the problem.
Keep the official upstream bundle separate from local packaging changes. `UPSTREAM.json` records the upstream release and its checksum.
Review the upstream changes before you add a guided upgrade. See [Prepare a Fluxer upgrade](PUBLISHING.md#prepare-a-fluxer-upgrade).

## Safety

Keep tokens, setup keys, passwords, and `.env` values out of Git, logs, comments, and pull requests.
Add a regression test when a change can affect application keys, persistent data, port bindings, or the owner of an existing Compose project.
In shell functions, return an explicit status, such as `return 0` or `return 1`. Bash 5.2 gives a bare `return` in a trap the wrong status.
Use only `192.168.1.10` as an example LAN address.

## Text

Put the trademark notice in each public Markdown file, close after the first use of the Unraid name. A test checks this.
Make sure that each relative link and anchor resolves. A test checks this too.
Use short sentences and active voice.
Record changes for users under `## Unreleased` at the top of [CHANGELOG.md](CHANGELOG.md).
Keep release and submission claims the same as their recorded results.
Do not describe operator reports as maintainer tests.

## Checks

Run the [required checks](CONTRIBUTING.md#required-checks) before you open a pull request. The full test suite takes about 10 minutes on one core.
Changes to runtime behavior also need a test on an Unraid 7 system. Claude cannot do that test.
Say in the pull request which Unraid tests are still open, and record them in the [test record](docs/manual-deployment.md#checks).

## Claude in GitHub

The `claude-review.yml` workflow lets Claude review each pull request in CI. A person approves each pull request.
Mention `@claude` in a pull request or an issue to give Claude a task in CI.
For example, ask Claude to fix a review finding or to record a lesson.
To record a lesson, find the cause. Then add a short rule to this file, in its own commit.
The review runs one time for each pull request from this repository. It stops when Claude already posted a review.
Both workflows need the Claude GitHub app (<https://github.com/apps/claude>) on the repository. Without the app, the job fails.
They also need the `CLAUDE_CODE_OAUTH_TOKEN` repository secret. Without the secret, they skip Claude and show a notice.
On a pull request, the action puts the base branch copy of this file in the working tree. The workflow tells Claude to start from the pull request copy.

The `claude-shepherd.yml` workflow keeps open pull requests moving. It does not approve or merge a pull request.
When CI fails on a pull request, Claude fixes the cause and pushes. It does this one time for each push by a person, and marks the commit with `Shepherd: ci-fix`.
When the Claude review posts findings, Claude fixes the correct ones and answers each thread. It skips the findings when another person commented on the pull request.
Every day, Claude merges `main` into each pull request that has a merge conflict. When a merge needs a person, it adds a comment and the `shepherd-needs-person` label. Remove the label to let it try again.
The shepherd cannot change files in `.github/workflows`. It uses the pull request copy of this file.
The shepherd works only on pull requests that the owner opened from this repository. Add the `no-shepherd` label to stop it on a pull request.
Claude can use only the listed commands. The tests run code that Claude can change, so this list is not a security boundary.
