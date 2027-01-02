# Security Policy

## Scope & Design Guarantees

Python File Organizer is an **offline**, standard-library-only desktop application:

- **No network access:** Runtime source modules contain zero third-party or network-client imports.
- **No-clobber file operations:** Organization, rollback, and Undo refuse to overwrite existing destination files.
- **Link & junction protection:** Descendant symlinks and Windows NTFS junctions below the selected root are rejected.
- **Fail-closed persistence:** Corrupt history/settings files are quarantined without silent data loss; corrupt write-ahead Undo journals (`history.undo_journal.json`) block mutations until reconciled.
- **Privacy-aware logging:** Rotating logs redact user file paths to basenames.
- **Unsigned Windows distribution:** Initial public Windows releases (`v1.0.0`, `v2.0.0`, and planned initial `v3.0.0`) are **not digitally signed**. Windows may display an **"Unknown publisher"** prompt and Windows Defender SmartScreen reputation warnings.
  - **Integrity vs. publisher identity:** Published `SHA256SUMS.txt` hashes verify **file integrity only** (matching bytes against the GitHub Release manifest), **not** publisher identity, and checksums do **not** eliminate SmartScreen warnings.
  - **Antivirus vs. code signing:** Antivirus detection/false positives and code-signing status are separate mechanisms.
  - **Official source only:** Download releases exclusively from `https://github.com/Rudra070707/Python-File-Organizer/releases`.
  - **Verify locally (PowerShell):**
    ```powershell
    Get-FileHash -LiteralPath "PATH_TO_FILE" -Algorithm SHA256
    ```
    Replace `PATH_TO_FILE` with your downloaded archive path and compare the output against the matching line in `SHA256SUMS.txt` published alongside that release.
  - **Future signing:** Zero-cost open-source code signing via **SignPath Foundation** remains a future investigation (subject to eligibility, review, and a separate implementation task; not yet applied or configured).

## Publisher & Trademark Notice

- **Publisher:** Rudra Bandekar
- **Trademark attribution:** "Python" is a trademark or registered trademark of the Python Software Foundation. Python File Organizer is an independent open-source project by Rudra Bandekar and is not affiliated with, sponsored by, endorsed by, or certified by the Python Software Foundation. See `https://www.python.org/psf/trademarks/`. No legal trademark clearance is claimed.

## Supported Versions

| Version | Status |
|---|---|
| `1.0.0` | Historical release (superseded by `2.0.0`) |
| `2.0.0` | Current published stable release (`v2.0.0` / `development/v2.0`) |
| `3.0.0` | Version-synchronized on `development/v3.0`; pending final production build & publication (Scope A portable ZIP-only) |

## Reporting a Vulnerability

Please report suspected security, data-loss, or filesystem-safety issues privately to the repository maintainer before opening a public issue with exploit details. Include:

1. Affected version (`1.0.0`, `2.0.0`, or `3.0.0` commit hash)
2. Operating system and Python version (if running from source)
3. Minimal reproduction steps using disposable temporary files (never real user data)
4. Expected versus actual filesystem state

## Residual Risks

User-space path checks cannot eliminate every concurrent OS-level TOCTOU race with another process modifying directories during an active operation. Always keep backups of critical data before organizing or quarantining files.
