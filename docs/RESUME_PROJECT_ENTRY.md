# Resume Project Entry — Python File Organizer v2.0.0

**Python File Organizer** | *Python 3.11+, Tkinter, PyInstaller, pytest, Ruff, GitHub Actions* | [GitHub](https://github.com/Rudra070707/Python-File-Organizer)

- Architected an offline, zero-runtime-dependency Windows desktop file organizer using a layered `core / services / infrastructure / presentation` architecture with 7 themed views, custom priority-based rules, reusable JSON profiles, storage analytics, and streamed SHA-256 exact duplicate detection across single/multi-folder recursive scans.
- Engineered a no-clobber filesystem safety engine replacing `shutil.move()` with atomic Windows `os.rename()`, POSIX `os.link()`, verified-handle cross-volume `O_CREAT | O_EXCL` copy with `fsync` and `(st_dev, st_ino)` identity-checked cleanup, descendant symlink/NTFS-junction rejection, write-ahead-journaled persistent Undo, and Windows cross-process single-instance locking.
- Delivered reproducible packaging and release engineering: PyInstaller `onedir` Windows build with bundled MIT/CPython/OpenSSL/Tcl-Tk/PyInstaller notices, custom pure-stdlib 7-resolution `.ico` generator, PEP 639 SPDX `pyproject.toml`, `SHA256SUMS.txt` integrity manifest, and GitHub Actions CI matrix (Python `3.11`–`3.13`).
- Verified quality with **`482` passing automated tests (`524` subtests, `14` privilege-gated NTFS skips), `79%` branch coverage** across `11,919` statements, zero Ruff lint/format errors, and clean secret/leak-audited release artifacts.
