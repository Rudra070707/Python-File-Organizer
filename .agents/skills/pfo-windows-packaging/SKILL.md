---
name: pfo-windows-packaging
description: Guide PyInstaller one-folder Windows builds, bundled license/resource checks, PE version metadata, isolated executable smoke verification, and release integrity checks for Python File Organizer. Use only when modifying or auditing FileOrganizer.spec, packaging/, src/version.py, pyproject.toml version fields, or Windows executable builds.
---

# PFO Windows Packaging

Keep builds reproducible, isolated from `dist/`/`build/` during verification, and strictly free of signing or publishing unless explicitly authorized.

## Use this skill when
- Inspecting or updating `FileOrganizer.spec`, `packaging/version_info.txt`, `packaging/THIRD_PARTY_NOTICES.txt`, `packaging/generate_icon.py`, or `src/version.py`.
- Building or verifying the standalone PyInstaller one-folder bundle (`FileOrganizer.exe` + `_internal\`).

## Do not use this skill when
- Doing routine feature work, UI styling, or unit testing that does not touch packaging or version metadata.

## Packaging Checklist

1. **Version parity:** Confirm `src/version.py` (`__version__`), `pyproject.toml` (`project.version`), and `packaging/version_info.txt` (`filevers`, `prodvers`, `flags`, `FileVersion`, `ProductVersion`) all match. Use `flags=0x2` (`VS_FF_PRERELEASE`) for `.dev*` builds and `flags=0x0` for final releases.
2. **One-folder spec rules:** Keep `exclude_binaries=True` + `COLLECT(...)`, `console=False`, `upx=False` (reduces AV false positives), `icon="assets/icon.ico"`, and `version="packaging/version_info.txt"`.
3. **Bundled notices & zero bloat:** Confirm `LICENSE`, `packaging/THIRD_PARTY_NOTICES.txt`, Python's `LICENSE.txt`, and PyInstaller's `COPYING.txt` are bundled in `_internal\`. Verify `src/` imports remain pure stdlib (`0` third-party runtime packages).
4. **Isolated validation build:** Build into temp directories so existing `dist\` / `build\` / `artifacts\` are never overwritten:
   ```powershell
   $d = Join-Path $env:TEMP 'pfo-pyi\dist'
   $w = Join-Path $env:TEMP 'pfo-pyi\work'
   .\.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean --distpath $d --workpath $w FileOrganizer.spec
   ```
5. **PE metadata & icon check (PowerShell 5.1):** Verify `FileOrganizer.exe` > 0 bytes, `_internal\` exists, `FileVersion` / `ProductVersion` == `__version__`, `OriginalFilename` == `FileOrganizer.exe`, and embedded icon extracts cleanly.
6. **Isolated runtime smoke test:** Set `LOCALAPPDATA` to a disposable temp folder before launching `FileOrganizer.exe` so real user data and the single-instance mutex are isolated. Confirm startup, clean shutdown, and log output.
7. **Integrity & signing boundaries:** Compute SHA-256 checksums (`Get-FileHash -Algorithm SHA256`) for release ZIPs. Remind users executables are unsigned until SignPath/Authenticode is authorized. **Never sign, upload, tag, or publish without explicit authorization.**
8. **Clean-environment check:** Distinguish dev-host smoke testing from true clean Windows 10/11 VM testing (no Python installed).

## Limitation Reminder

Never claim Windows 10 compatibility or clean-VM verification based solely on running on Windows 11 with dev tools installed.
