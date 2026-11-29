# Script Library

`list.txt` is the author registry. Keep one author profile URL per line. Both the Android app and the site read the current `android-script-library` branch; removing a line removes that author on the next successful refresh.

The Android source is in [`android-library/`](android-library/). Its build instructions and release requirements are in [`android-library/README.md`](android-library/README.md). The web source is maintained separately in a private repository; the public Pages repository contains the built site.

The command line client lives in [`cli/`](cli/). It browses the same catalog, shows
and downloads code, configures a battle and builds the same `nullsbrawl://` link as
the app. Install it from the latest release (see below); it runs on Windows,
Linux and macOS on Node 18 or newer.

## Releases

Android, Windows and the CLI share one version (the [`VERSION`](VERSION) file)
and one changelog ([`CHANGELOG.md`](CHANGELOG.md)). Pushing a tag `vX.Y.Z` that
matches `VERSION` runs the **Release** workflow, which builds the signed APK,
the Windows app and installer (from `script-library-windows`) and the CLI, and
publishes all of them in a single release whose notes are the changelog section
for that version. Install the CLI with
`npm install -g https://github.com/Patrick-9936/nb-scripts-authors/releases/latest/download/script-library-cli.tgz`.

To release: add a `## X.Y.Z — date` section to `CHANGELOG.md`, set `VERSION`
and `cli/package.json` to `X.Y.Z`, commit, then tag `vX.Y.Z` and push the tag.

## Shared core

[`shared/`](shared/) holds the protocol every client must agree on (endpoints,
the `nullsbrawl://` link format, the 32 battle parameters) and reference
vectors. The Android, CLI and web tests all check themselves against it.

## Catalog and author list (no server)

The project VPS is retired. Everything public now comes from GitHub:

- **Catalog** — the `Catalog` workflow rebuilds `catalog.json` and
  `parameters.json` every 20 minutes (and after every author-list change) and
  force-pushes them to the `catalog` branch. All clients read
  `https://raw.githubusercontent.com/Patrick-9936/nb-scripts-authors/catalog/catalog.json`
  first and fall back to the API when it is older than three hours.
- **Author list** — the `Sync authors` workflow runs every six hours. It signs in
  with a service account, reads `GET /api/scripts`, adds authors with confirmed
  scripting access and removes authors whose access was revoked. Manual choices
  in [`authors-overrides.json`](authors-overrides.json) always win (`include` keeps
  an author, `exclude` keeps one out); the `Manage authors` workflow and the
  owner screen in the apps update that file. A run that would remove more than
  a third of the list stops and asks for a manual run with `force`.
  Required secrets: `NULLS_USERNAME`, `NULLS_PASSWORD`.
- **Login proxy** — sign-in and private requests from the site and the Windows
  app go through the `library-proxy` Supabase Edge Function (source in the web
  repository), because the API sends no CORS headers to browsers. It also
  commits owner edits of the author list through the GitHub API.

The `API contract check` workflow watches the API schema, the freshness of the
published catalog and the proxy health, and opens an issue when any of them
breaks.
