# Security Policy

## Scope & Design Guarantees

Python File Organizer is an **offline**, standard-library-only desktop application:

- **No network access:** Runtime source modules contain zero third-party or network-client imports.
- **No-clobber file operations:** Organization, rollback, and Undo refuse to overwrite existing destination files.
- **Link & junction protection:** Descendant symlinks and Windows NTFS junctions below the selected root are rejected.
- **Fail-closed persistence:** Corrupt history/settings files are quarantined without silent data loss; corrupt write-ahead Undo journals (`history.undo_journal.json`) block mutations until reconciled.
- **Privacy-aware logging:** Rotating logs redact user file paths to basenames.
- **Unsigned Windows builds:** Standalone Windows executables are currently unsigned; verify download integrity using the published SHA-256 checksum when available.

## Supported Versions

| Version | Status |
|---|---|
| `1.0.0` | Historical release (superseded by `2.0.0`) |
| `2.0.0` | Current published stable release (`v2.0.0` / `development/v2.0`) |
| `3.0.0.dev0` | Unreleased development pre-release (`development/v3.0`) |

## Reporting a Vulnerability

Please report suspected security, data-loss, or filesystem-safety issues privately to the repository maintainer before opening a public issue with exploit details. Include:

1. Affected version (`1.0.0` or `2.0.0` commit hash)
2. Operating system and Python version (if running from source)
3. Minimal reproduction steps using disposable temporary files (never real user data)
4. Expected versus actual filesystem state

## Residual Risks

User-space path checks cannot eliminate every concurrent OS-level TOCTOU race with another process modifying directories during an active operation. Always keep backups of critical data before organizing or quarantining files.
