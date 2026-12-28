# Releasing mdPreview

Distribution is GitHub Releases with an **ad-hoc code signature** (no Apple Developer ID, no notarization) plus our own **ECDSA release signature** over `SHA256SUMS`. The pinned public key (`mdpreview_core/release_sig.py`, also `scripts/get.sh` and `scripts/release-pubkey.pem`) is what protects the install and update path; its fingerprint is published in [SECURITY.md](../.github/SECURITY.md).

## One-time setup

1. **Signing key.** It already exists at `~/.mdpreview-release/release-key.pem` (P-256, mode 0600) with its public half pinned in the repository. **Back it up somewhere safe and private** — if it is lost, existing installs can never be updated automatically again, because they only trust this key. Never commit it.
2. **GitHub Actions secrets** (Settings → Secrets and variables → Actions):
   - `RELEASE_SIGNING_KEY` — the full contents of `release-key.pem`. Used only by the `publish` job of `release.yml`.
   - `HOMEBREW_TAP_TOKEN` — optional; a fine-grained token with *Contents: read and write* on `tahoeliu/homebrew-tap`. See `packaging/homebrew-tap/README.md`.
3. **Repository settings:** enable *Private vulnerability reporting* (referenced by SECURITY.md), enable GitHub Pages from `/docs`, and add topics (`markdown`, `macos`, `markdown-viewer`, `pdf`).
4. **Homebrew tap (optional):** create the empty public repository `tahoeliu/homebrew-tap`. Until it exists, remove the Homebrew lines from the README or the first `brew install` will fail.

## Cutting a release

1. Bump the version in `VERSION`, `Info.plist` (both keys) and `package.json`/`package-lock.json`; write the section `## [X.Y.Z] - date` in `CHANGELOG.md` (the release notes are extracted from it).
2. Review what is about to be published (see [What belongs in the repository](#what-belongs-in-the-repository)): list the files added since the last release and make sure each one belongs on GitHub.
   ```bash
   git diff --stat --diff-filter=A "$(git describe --tags --abbrev=0)" HEAD
   ```
3. Run quiet local checks, then let the existing GitHub release workflow build and verify both native architectures:
   ```bash
   scripts/verify-all.sh
   ```
   Quiet local checks cover static and supply-chain checks, JavaScript tests, headless browser regression, and browser performance/accessibility. The ordinary CI workflow verifies Python, browser tests, packaged exports and the update pipeline on both arm64 and Intel without publishing. The release workflow repeats its own checks. A local quiet pass is not full native acceptance.

   Visible-window acceptance and cold-start profiling remain separate checks. They must not run automatically on the maintainer's active desktop. When the user explicitly agrees to a dedicated desktop test session, build the candidate and opt in once:
   ```bash
   scripts/build_dmg.sh
   MDPREVIEW_VERIFY_APP="$PWD/WorkSpace/dist/release-$(cat VERSION)/mdPreview.app" MDPREVIEW_VERIFY_ARCH=arm64 scripts/verify-all.sh --allow-visible-windows
   ```
   This explicit mode includes all original local gates, real window acceptance and five fresh-process cold-start samples. Do not repeat cold-start sampling or launch older comparison builds without a separately agreed session. Without this mode, record visible acceptance and cold start as deferred or retain evidence already collected for the exact bundle; do not report them as passed. No mode installs or publishes the app.
4. Commit, then tag with exactly `v` + the contents of `VERSION` and push the tag:
   ```bash
   git tag "v$(cat VERSION)" && git push origin "v$(cat VERSION)"
   ```
5. `release.yml` builds arm64 (`macos-15`) and x86_64 (`macos-15-intel`) natively, runs headless export and update checks on each, packages `mdPreview-<version>-<arch>.zip` and `.dmg`, signs `SHA256SUMS` in a separate job that holds the only write permission, re-verifies the signature against the published key, creates the GitHub release and (if configured) updates the Homebrew tap. Visible-window acceptance remains a separate local check.
6. After it finishes, install the published release on a clean user account with the one-line installer and open a document. `mdPreview.dmg` (arm64) is also attached because releases up to 1.5.0 look for that asset name.

## What belongs in the repository

The repository is public. Before every release, check that it holds only what a user or contributor needs:

| Published | Kept on the maintainer's machine only |
|---|---|
| App source, resources, `vendor/`, packaging | Build products, caches, logs, screenshots and other evidence (`WorkSpace/`, `outputs/`) |
| Tests that a runner executes: `tests/test_*.py`, `tests/test_*.js`, `tests/e2e/*.spec.js`, and the helpers and fixtures they load | One-off probes, migration scripts and ad-hoc checks that nothing runs |
| Scripts used by the build, CI, the release or the documentation | Working notes, plans, review and delivery records |
| The website (`docs/`), README, CHANGELOG, contributor and release docs | Anything with a personal path, a real document, a token or a private key |

`tests/test_repo_contents.py` enforces the mechanical part in the full Python suite and in quiet `scripts/verify-all.sh` checks: nothing committed under the local-only folders, no logs, backups or keys, no personal home-folder paths, and no file in `scripts/` or `tests/` that nothing runs or mentions. A helper that is published on purpose without being referenced goes into the `STANDALONE` list in that file, with the reason. The review in step 2 covers what a script cannot judge: whether a new file is useful to anyone but the person who wrote it.

Removing a file from the repository does not remove it from earlier commits. If something sensitive was ever pushed, treat it as disclosed (rotate the key or token) rather than relying on deletion.

## What is and is not verified

| Area | Verified automatically | Not independently verified |
|---|---|---|
| Output (print, PDF, Word, HTML, PNG, TXT, rich text) | Native acceptance on the built app: pagination, page numbers, bookmarks, searchable Chinese text, Word heading styles/tables/footnotes (also parsed by macOS `textutil`), self-contained HTML, no leaked dark theme | Opening the files in Word (Mac/Windows), Pages, WPS, Google Docs, LibreOffice, Feishu, DingTalk, WeChat; pasting rich text into specific apps |
| Install / update | Installer and updater against real archives with a real key: tamper, wrong key, wrong bundle, downgrade, size limits; byte-identical staged app | A fresh-account run of the published release; macOS 13/14/15 (development is on macOS 26); Intel hardware (CI builds and smoke-tests on an Intel runner) |
| Performance | WebKit budgets on realistic documents (1 MB < 1.5 s), cold start (median of 5, budget 1.5 s) | Very low-end hardware |
| Accessibility | axe (serious/critical) in light and dark for reading, settings, find, empty and source views | Manual VoiceOver passes |
| Quick Look | The preview page in Chromium and WebKit; the extension is embedded in the build | Finder launching the extension on other macOS versions (see `quicklook/README.md`) |

If you do verify cross-app compatibility by hand, record it in a JSON matrix (see `scripts/verify-matrix.mjs` for the schema: every target needs `status: "passed"`, an environment, a timestamp and an evidence screenshot hash) and pass it as `MDPREVIEW_COMPAT_MATRIX`; `verify-all.sh` then validates it. Without it the script says so explicitly.

## Promotion (manual)

GitHub topics, an awesome-mac pull request, Show HN, r/macapps, V2EX, 少数派, 即刻 and Product Hunt. Do not post automatically.

## If something goes wrong

- **A bad release is published:** delete the GitHub release and tag (updates only ever see the latest non-draft, non-prerelease release), fix, and publish a higher version. Do not re-use a version number.
- **The signing key is compromised:** generate a new key, publish a release signed with the *old* key whose `release_sig.py` pins the new key (so existing installs can migrate), announce it in SECURITY.md and the release notes, then retire the old key.
