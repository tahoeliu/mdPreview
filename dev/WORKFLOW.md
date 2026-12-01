# mdPreview development workflow

Source, resources, tests (`tests/`), CI (`.github/`) and developer docs are committed.
`WorkSpace/` and `outputs/` are git-ignored scratch space: build products, caches, logs, probe PDFs and local evidence only. Nothing under them is ever committed; one-off probes, ad-hoc checks and working notes stay there too. `tests/test_repo_contents.py` fails if local-only material is committed, and [RELEASE.md](RELEASE.md#what-belongs-in-the-repository) lists what is reviewed before each release.

- Use Python 3.13 and Node 22+; install `requirements/lock.txt`, `requirements/dev.txt` and run `npm ci --ignore-scripts`.
- Default local validation is `scripts/verify-all.sh`: static checks, JavaScript tests, headless browser regression, and browser performance/accessibility. It does not launch the native app. Full Python suites and native export/update acceptance run in GitHub Actions; the local quiet result does not claim those checks passed.
- Avoid running `.venv/bin/python scripts/test-python.py` on an active work desktop: some suites create native Cocoa/WebKit windows. Test data remains isolated via `MDPREVIEW_DATA_DIR`, but data isolation does not prevent focus changes.
- Build with `scripts/build.sh` or `scripts/build_dmg.sh`; outputs default to `WorkSpace/build` and `WorkSpace/dist`.
- Keep packaged native export/update checks in CI. Hidden windows do not guarantee no Dock or focus effects on macOS.
- Visible native acceptance and cold-start measurements are opt-in: `scripts/verify-all.sh --allow-visible-windows` requires `MDPREVIEW_VERIFY_APP` and `MDPREVIEW_VERIFY_ARCH`. Use a dedicated desktop session only after the user explicitly agrees to foreground tests. Direct `scripts/verify-native.py` and `scripts/measure-cold-start.py` invocations also require `--allow-visible-windows`.
- Keep cold-start samples in fresh processes. Do not automatically rerun them, start comparison builds, wake the display, or activate apps during ordinary local validation. Editing/saving checks already share one test window; batching native exports needs separate reset/isolation and CLI-startup coverage before replacing per-export tests.
- Build roots get Spotlight exclusion markers before producing application bundles.
- Do not replace `/Applications` during development tests.
- Distribution policy: ad-hoc code signature, GitHub Releases, plus our own ECDSA release signature (the public key is pinned in `mdpreview_core/release_sig.py`). Apple Developer ID / notarization are not used.
- Never claim an architecture or OS version works unless it was actually tested.
- Updates require a signed `SHA256SUMS`, the matching archive digest and the GitHub asset digest, and roll back on failure.
