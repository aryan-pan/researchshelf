# Upgrading ResearchShelf

## Before upgrading

- Read the [release notes](https://github.com/aryan-pan/researchshelf/releases).
- Record your current server version.
- Keep a current backup of your data directory, library folders,
  and deployment configuration.

See [Backups](admin.md#backups) for the built-in backup options.
For a complete filesystem backup, stop the server before copying
its data directory and library folders.

## Docker Compose

The supplied Compose file builds ResearchShelf from source.
From your existing checkout, check for local changes:

```sh
git status --short
```

Keep any custom configuration or overrides, then fetch and select
the desired release:

```sh
git fetch --tags
git switch --detach vX.Y.Z
docker compose up -d --build researchshelf
```

Replace `vX.Y.Z` with the desired release tag.

The existing data mounts must remain unchanged. There is no need
to remove volumes or recreate the data directory.

## Python installations

Stop the running server and upgrade using the same installation
method you originally used:

```sh
# uv
uv tool upgrade researchshelf

# pipx
pipx upgrade researchshelf

# pip (in the existing Python environment)
python -m pip install --upgrade researchshelf
```

Run only the command that matches your installation method.
Preserve any optional extras and version constraints.

Restart ResearchShelf using the same working directory and
environment variables, especially `RESEARCHSHELF_DATA_DIR`.

## Verify the upgrade

Check the running server version:

```sh
curl -fsS http://localhost:8340/api/health
```

Adjust the address and port if needed. For Docker installations,
check the server logs:

```sh
docker compose logs --tail 50 researchshelf
```

Sign in and verify that your libraries, papers and projects are
accessible.

Database schema upgrades are applied automatically when the
server starts.

## Rollback

If an upgrade fails, stop the server before restoring your
backup and deploying the previous release.

Do not assume that an older release can safely use a database
that has already been upgraded.

For restoration instructions, see [Backups](admin.md#backups).
