# endlessinvok-ci

Public GitHub Actions runner repository for private `CodeEagle/EndlessInvok` (zero source code stored here).

## Security & Confidentiality Design
- No `pull_request` / `pull_request_target` triggers; runs only on `push` to `main` (`source-target.json` / workflow changes) or explicit `workflow_dispatch`.
- Private source is cloned ephemerally via `ENDLESSINVOK_SOURCE_SSH_KEY` into `$RUNNER_TEMP/work` and deleted in `if: always()` cleanup steps.
- Build/test logs, screenshots, and failure diagnostics are pushed back exclusively to private `CodeEagle/EndlessInvok` orphan branches (`ci-unit-status`, `ci-e2e-status`, `ci-synthesis-qa`, `ci-release-guest`, `ci-release-android`, `ci-release-ios`, `ci-release-ota` metadata audit only).
- Inter-job OTA bundles are encrypted with AES-256-CBC (`ENDLESSINVOK_CI_ARTIFACT_KEY`). Public Releases on `endlessinvok-ci` contain only encrypted `.apk.enc` metadata/payloads (unless `publish_public_ota=true`). Signed OTA deliverables are automatically published to public mirror `CodeEagle/endlessinvok-releases` via **GitHub Releases only** (GitHub Pages disabled, zero source code).

## Workflows
- `.github/workflows/ci.yml`: Static compliance, unit suite, 100-fusion QA, Cloud QJBC/PAK build, Pocket E2E, and Flutter host gate.
- `.github/workflows/synthesis-qa.yml`: 100-fusion visual synthesis QA.
- `.github/workflows/release-mobile.yml`: Guest gate, signed OTA publish, encrypted Android APK release, and iOS TestFlight upload.

## Triggering
```bash
./scripts/trigger_ci.sh ci main [optional-40-char-sha]
./scripts/trigger_ci.sh qa main [optional-40-char-sha]
./scripts/trigger_ci.sh release main [optional-40-char-sha] [optional-release-tag]
```

Or update `source-target.json` and push to `main`.

## Required Repository Secrets
- `ENDLESSINVOK_SOURCE_SSH_KEY`: Deploy key (write-enabled on `CodeEagle/EndlessInvok`)
- `ENDLESSINVOK_RELEASES_SSH_KEY`: Deploy key (write-enabled on public OTA mirror `CodeEagle/endlessinvok-releases`)
- `ENDLESSINVOK_CI_ARTIFACT_KEY`: Symmetric passphrase for inter-job encrypted OTA transfer
- `SHANHAI_APK_KEY`, `SHANHAI_OTA_SIGNING_JSON`
- `ASC_KEY_ID`, `ASC_ISSUER_ID`, `ASC_PRIVATE_KEY_BASE64`
- `IOS_BUILD_CERTIFICATE_BASE64`, `IOS_P12_PASSWORD`, `IOS_KEYCHAIN_PASSWORD`, `IOS_PROVISION_PROFILE_BASE64`
- Optional: `SHANHAI_OTA_PRIVATE_KEY_PEM`, `SHANHAI_OTA_KEY_ID`, `SHANHAI_ANDROID_KEYSTORE_BASE64`, `SHANHAI_ANDROID_KEYSTORE_PASSWORD`, `SHANHAI_ANDROID_KEY_ALIAS`, `SHANHAI_ANDROID_KEY_PASSWORD`
