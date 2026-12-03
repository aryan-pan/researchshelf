# Contributing to ResearchShelf

Bug reports, ideas, documentation, tests and code contributions are welcome.
This guide is a starting point for discussing changes with the maintainer.

## Before starting

Check the [existing issues](https://github.com/aryan-pan/researchshelf/issues),
[open pull requests](https://github.com/aryan-pan/researchshelf/pulls) and
[roadmap](docs/SPEC.md#roadmap) for related work. Some features may already
be in an open PR even if they are not available on `main` yet.

For a substantial change, open an issue describing the problem, use case
and proposed scope before investing in the implementation. A small fix or
documentation correction can go straight to a PR. Opening an issue does
not require committing to implement it.

## Reporting a bug or suggesting a feature

Use an issue template as a guide and include what you know. For bugs,
describe how to reproduce the problem, what you expected, what happened
and the relevant version or deployment details. Distinguish observations
from suspected causes. For features, explain the use case and link related
issues or PRs. Remove passwords, API tokens and private data from examples
and logs.

## Preparing a pull request

1. Work on a focused branch in your fork, or in this repository if you
   have collaborator access. Start from `main` unless a different base has
   been agreed for work that depends on an open PR.
2. Keep the change scoped to one problem. Explain any necessary related
   changes and leave unrelated cleanup for another PR.
3. Follow the existing code style and the architecture guidance in
   [DEVELOPMENT.md](docs/DEVELOPMENT.md). In particular, keep database
   upgrades additive and automated tests independent of external networks.
4. Add or update relevant tests and documentation. For UI changes, build
   the frontend and check the result in a browser.
5. Describe the problem, resulting behavior and validation in the PR.
   Link the relevant issue; use `Closes #N` when the change resolves its
   agreed scope. State which checks passed and which remain unverified.

A draft PR is useful for an early prototype or implementation discussion.
Maintainer review determines whether and how the proposal is integrated.

## Local checks

Install the development dependencies from the repository root:

```sh
uv venv
uv pip install -e ".[dev]" ruff
```

Then run:

```sh
.venv/bin/python -m pytest -q
.venv/bin/ruff check researchshelf tests
```

On Windows, use `.venv\Scripts\python.exe` and `.venv\Scripts\ruff.exe`.
For frontend changes:

```sh
cd web
npm ci
npm run build
```

Optional integrations may need additional dependencies; see
[DEVELOPMENT.md](docs/DEVELOPMENT.md). If a check fails or cannot be run,
report the command, environment and result rather than marking it passed.
For documentation-only changes, check the text and links; application tests
are usually unnecessary.
