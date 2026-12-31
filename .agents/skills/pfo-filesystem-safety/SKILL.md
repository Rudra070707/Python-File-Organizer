---
name: pfo-filesystem-safety
description: Enforce Python File Organizer's filesystem safety, atomic no-clobber moves, NTFS symlink/junction protection, persistent Undo WAL journaling, duplicate quarantine, and data-integrity invariants. Use only when reading, reviewing, testing, or modifying src/core/safe_fs.py, executor.py, planner.py, duplicates.py, quarantine.py, rules.py, infrastructure/storage.py, or history/quarantine services.
---

# PFO Filesystem Safety

Protect user data above performance or convenience. **Always inspect the existing implementation and corresponding tests before proposing any change.**

## Use this skill when
- Working on `src/core/safe_fs.py`, `executor.py`, `planner.py`, `duplicates.py`, `quarantine.py`, `rules.py`, `infrastructure/storage.py`, `services/history_service.py`, `services/quarantine_service.py`, or `services/export_service.py`.
- Reviewing Undo recovery, NTFS reparse points, locked files, long/Unicode paths, cross-volume moves, or TOCTOU risks.

## Do not use this skill when
- Editing purely visual Tkinter layout, themes, icons, or documentation unrelated to filesystem behavior.

## Mandatory Safety Checklist

1. **Inspect first:** Read the target helper in `src/core/safe_fs.py` and existing tests (`tests/test_wp3_c1_safety.py`, `tests/test_wp3_c3_safety.py`, `tests/test_wp6_c2_duplicates.py`, `tests/test_wp6_c3_quarantine.py`, `tests/test_wp6_c6_hardening.py`).
2. **No-clobber guarantee:** Never replace `safe_fs` primitives with `shutil.move()` or overwriting `os.replace()` on user data files. Destination collisions must rename or fail closed cleanly.
3. **Verified Windows handles:** Preserve `CreateFileW` with `FILE_FLAG_OPEN_REPARSE_POINT` (omitting `FILE_SHARE_DELETE`), handle-level `GetFileInformationByHandleEx` reparse checks, and `SetFileInformationByHandle` (`FileRenameInfo`, `ReplaceIfExists=False`) with UTF-16-LE sizing for non-BMP Unicode.
4. **Python 3.11 compatibility:** Keep the `os.lstat()` `IO_REPARSE_TAG_MOUNT_POINT` fallback in `_is_junction()` (`Path.is_junction()` requires Python 3.12+).
5. **Cross-volume & interruption safety:** Verify `O_CREAT | O_EXCL` + `os.fsync()` + size/identity check before identity-verified source cleanup. Confirm partial failures leave no silent loss.
6. **Links & hard links:** Reject descendant symlinks/NTFS junctions below the selected root. Exclude hard-link aliases from duplicate reclaimable counts and quarantine selection.
7. **Long, Unicode, and reserved Windows names:** Check trailing dots/spaces, case-insensitive collisions, reserved names (`CON`, `PRN`, `NUL`, `COM1`..`LPT9`), and non-BMP Unicode paths.
8. **Persistent Undo & WAL:** Treat `history.undo_journal.json` as fail-closed. Never auto-delete or bypass unresolved journal state; verify `(st_dev, st_ino, st_size, st_mtime_ns)` identity continuity.
9. **Quarantine rules:** Windows-only, single-folder non-recursive only, zero auto-selection, at least one physically distinct copy kept unselected, `.file_organizer_quarantine\<operation_id>\` excluded from future scans.
10. **POSIX honesty:** Keep persistent Undo and Quarantine disabled (`NOT_UNDOABLE`) on POSIX.
11. **Zero destructive commands:** Never suggest or run permanent file deletion on user folders; use disposable `tmp_path` directories for every test.
12. **Privacy & exports:** Log basenames only (`redact_path()`). Guard CSV exports against formula injection.

## Verification

Run relevant safety tests in `.venv` after any authorized change:

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_wp3_c1_safety.py tests\test_wp3_c3_safety.py tests\test_wp6_c6_hardening.py -ra
```

Document privileged skips (`WinError 1314` / `WinError 5`) honestly — never report skipped tests as passed.
