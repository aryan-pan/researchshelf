# Manual ISBN test plan

## Scope

Entries can carry one optional ISBN-10 or ISBN-13. Enter it when creating
an entry manually from a library, or edit it from the paper details page.
Spaces and hyphens are removed; a final ISBN-10 `x` becomes `X`.
The server checks the length, allowed characters, ISBN-13 prefix and check
digit. An empty value clears the ISBN; omitting it in a PATCH preserves it.

No automatic metadata lookup, ISBN duplicate matching, book entry type,
ISBN search, or citation-export changes are included.

## Automated checks

From the repository root on Linux:

```sh
uv venv
uv pip install -e '.[dev]' ruff
.venv/bin/pytest -q tests/test_isbn.py
.venv/bin/pytest -q
.venv/bin/ruff check researchshelf tests
cd web
npm ci
npm run build
```

On Windows, use `.venv\Scripts\pytest.exe` and `.venv\Scripts\ruff.exe`.

For a run that exhausts file descriptors across the full suite, run each
test file in a separate process. This still executes every test file and
does not raise the descriptor limit:

```sh
bash -ec '
  for test_file in tests/test_*.py; do
    .venv/bin/pytest -q -x -p no:cacheprovider "$test_file"
  done
'
```

The ISBN tests cover normalization, invalid check digits, create/read/update,
partial updates, clearing, request validation before writes, library roles,
upgrading an existing schema without changing `papers`, deletion cleanup,
and preserving the ISBN when merging into an entry without one.

## Server trial

Use a separate image, container, port and writable data directory. Copy
the existing SQLite database with SQLite's backup API, or copy it with
the source application stopped; do not copy a live WAL database file alone.
Copy the library folders as well and mount those copies at the paths the
copied database expects. Review copied watch-folder and Zotero sync schedules
before starting the trial. Do not mount the production data directory or
production library folders into the trial container.

Build the image from the exact source revision under review. Run the
automated checks above before the trial, then verify the built UI in a
real browser. Record the revision, image tag, check results and observations.

## Browser acceptance checklist

- Existing entries open normally and have no ISBN by default.
- As an editor, choose **Add entry** in a library. Create a titled entry
  with ISBN `978-0-306-40615-7` and no PDF. The details page shows
  `9780306406157`; reloading preserves it.
- Edit the ISBN to `0-8044-2957-x`. Saving shows `080442957X`.
- Enter `9780306406158`. Saving shows an actionable error and preserves
  the previously saved details after a reload.
- Change another field without changing the ISBN. The ISBN persists.
- Clear the ISBN, save and reload. It is no longer displayed.
- Create a titled entry with no ISBN. It saves normally.
- A viewer can read the ISBN but cannot create an entry or edit details.
- Check the add form and details page at desktop and phone widths.
- Restart the trial container and verify the stored ISBN again.
- Open the production instance separately and confirm its data is unchanged.

Passing the automated checks and this checklist is required before promoting
the change. Ending the trial consists of stopping its separate container;
the production instance continues using its original image and data.

## Verification record

The source bundle tested on 2026-12-03 was based on commit
`e3b3dd434626bbb7cbf2e6fb8520d62863aacc9b`, with the manual ISBN changes
included as uncommitted source files. Its SHA-256 is
`735e95dfb566e770d6d5ac5466be44933391ccce3778d22cb4a50e2991f71bdd`.
`TESTFLIGHT_SOURCE.json` inside the bundle records the individual file hashes.

- Docker built the application image, including the Vue production build.
- Ruff reported `All checks passed!` on the server.
- The single-process suite encountered `OSError: [Errno 24] Too many open files`.
- The server run of every test file in a separate Python process finished
  without failures, including `tests/test_isbn.py`.
- The tester reported that the separate browser trial, using a copy of an
  existing library, worked and appeared stable.

These results were reported by the tester from the server. The complete
test log and individual results for every browser checklist item were not
retained here; the broad browser report does not certify every checklist item.
