# Demo Script, Launch Post & Portfolio Snippet — Python File Organizer v2.0.0

Ready-to-use launch and showcase materials for **Python File Organizer v2.0.0**. *(Nothing here is posted automatically — review and publish manually whenever you choose.)*

---

## 1. LinkedIn Launch Post Draft

> I just shipped **Python File Organizer v2.0.0** — a free, open-source, offline Windows desktop app built with **zero third-party runtime dependencies** (pure Python 3.11+ stdlib + Tkinter).
>
> Most quick file-sorting scripts silently overwrite colliding files, follow symlinks outside the target folder, or delete duplicates with no recovery. I wanted something I'd actually trust with real folders.
>
> **What's inside v2.0.0:**
> - **Safe no-clobber moves:** Atomic rename on same-volume moves, exclusive-create copy across volumes, and symlink/NTFS junction protection below the chosen folder.
> - **7-view desktop UI (Light / Dark / System):** Organize, Storage Analytics, Exact Duplicate Finder, History & Undo, Organization Profiles, Custom Rules, and Settings.
> - **Exact SHA-256 Duplicate Finder:** Streamed 1 MiB chunk hashing, single/multi-folder + optional recursive modes, hard-link alias classification, CSV/JSON exports, and **reversible Quarantine** (zero permanent delete button).
> - **Crash-safe persistent Undo (Windows):** Write-ahead journaling (`history.undo_journal.json`) reconciles interrupted restores on startup instead of losing state.
> - **Quality:** `482 passed, 14 skipped, 524 subtests passed` · `79%` branch coverage · clean Ruff + GitHub Actions CI (`3.11`–`3.13`) · standalone PyInstaller Windows ZIP with SHA-256 verification.
>
> Download v2.0.0 (Windows standalone ZIP, no Python needed) or explore the source on GitHub:
> https://github.com/Rudra070707/Python-File-Organizer/releases/tag/v2.0.0
>
> *(Note: the Windows build is unsigned, so SmartScreen may show an "Unknown publisher" prompt — SHA-256 checksums are published alongside the ZIP.)*
>
> #Python #OpenSource #Windows #DesktopApp #SoftwareEngineering #FileManagement

---

## 2. Practical 2–3 Minute Demo Video Script

**Target runtime:** ~2:30 (`1080p`, synthetic demo folder — never personal files!)

| Time | Screen / Action | Voiceover Cue |
|---|---|---|
| `0:00–0:20` | Show cluttered `DemoFolder` + launch `FileOrganizer.exe` | "This is Python File Organizer v2.0.0 — an offline Windows app built with pure Python standard library and Tkinter. Zero external runtime dependencies, and built so existing files are never overwritten." |
| `0:20–0:50` | **Organize (`Ctrl+1`)** → Browse `DemoFolder` → inspect preview → click `invoice_march.pdf` → click **Explain...** → click **Dry Run** | "Before moving anything, you get a live explainable preview showing which rule matched — here a custom rule sends invoices straight to `Invoices`. Dry Run simulates the whole plan without touching disk." |
| `0:50–1:15` | Click **Organize** → confirm → show **History (`Ctrl+4`)** → **Undo Selected** | "Once you confirm, files move with atomic no-clobber guarantees. On Windows, operations persist across restarts with write-ahead journaling, so you can undo cleanly anytime." |
| `1:15–1:40` | **Storage Analytics (`Ctrl+2`)** → Analyze → switch tabs (`Overview`, `Categories`, `Largest Files`) | "Storage Analytics gives a read-only breakdown of categories, extensions, file ages, and largest files — with CSV and JSON export." |
| `1:40–2:10` | **Duplicate Finder (`Ctrl+3`)** → switch to **Dark** theme → Start Scan → show `DUP-001` SHA-256 match → note Pick checkboxes + Quarantine | "Duplicate Finder uses streamed SHA-256 hashing with size bucketing and hard-link awareness. Notice zero files are auto-selected, and there is no permanent delete button — only reversible Quarantine." |
| `2:10–2:30` | Quick glance at **Rules (`Ctrl+6`)** → **Test Rule**, **Profiles (`Ctrl+5`)** → show GitHub Release URL | "Custom rules, starter profiles, Light/Dark/System themes, and full MIT-licensed source with SHA-256 checksums on GitHub Releases." |

---

## 3. Portfolio Website Card Snippet (Copy-Paste)

```markdown
### Python File Organizer v2.0.0
Offline Windows desktop app for safe file organization, exact SHA-256 duplicate detection, storage analytics, and crash-safe persistent Undo — built with pure Python 3.11+ stdlib & Tkinter (`zero` runtime dependencies).

- **Safety:** Atomic no-clobber moves, symlink/NTFS junction protection, write-ahead-journaled Undo, reversible duplicate quarantine.
- **Scale & Quality:** 482 passed tests (524 subtests), 79% branch coverage, Ruff clean, PyInstaller Windows ZIP + SHA-256 verification.
- **Links:** [GitHub Repo](https://github.com/Rudra070707/Python-File-Organizer) · [Download v2.0.0](https://github.com/Rudra070707/Python-File-Organizer/releases/tag/v2.0.0) · [User Guide](https://github.com/Rudra070707/Python-File-Organizer/blob/development/v2.0/USER_GUIDE.md)
```
