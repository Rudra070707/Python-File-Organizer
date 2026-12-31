# Contributing to Python File Organizer

Thank you for your interest in contributing to **Python File Organizer**!

## Core Project Principles

- **Zero third-party runtime dependencies:** All application code under `src/` must use the Python `3.11+` standard library and Tkinter / ttk `8.6` only.
- **Safety first:** Never overwrite existing files, never follow unexpected symlinks/NTFS junctions below a user-selected root, and never add permanent deletion without explicit reversible safeguards.
- **Platform honesty:** Persistent Undo and Duplicate Quarantine are intentionally disabled (`NOT_UNDOABLE`) on POSIX until directory-descriptor-relative restoration exists.

## Local Setup

```powershell
git clone https://github.com/Rudra070707/Python-File-Organizer.git
cd Python-File-Organizer
python -m pip install -e ".[dev]"
```

Run the app from source:

```powershell
python src\main.py
```

## Verification Checks

Before opening a pull request, run:

```powershell
pytest -ra
ruff check .
ruff format --check .
git diff --check
```

If you also installed the pinned analysis tools from `requirements-dev-toolkit.txt` (used by GitHub Actions CI), run:

```powershell
pyrefly check --config pyrefly.toml
bandit -c bandit.yaml -r src -ll
```

*(Optionally run `pip_audit` when online to check dev/CI dependency advisories; `src/` itself has zero third-party runtime dependencies.)*

## Reporting Issues & Proposing Features

- Use the [Bug Report](.github/ISSUE_TEMPLATE/bug_report.yml) template for bugs (never paste private file listings or sensitive paths).
- Use the [Feature Request](.github/ISSUE_TEMPLATE/feature_request.yml) template for enhancements.
- For security issues, follow [`SECURITY.md`](SECURITY.md) rather than opening a public issue.

## Pull Request Guidelines

1. Keep PRs focused and well-scoped.
2. Add or update automated tests in `tests/` for any behavioral change (use `tmp_path`, never touch real user folders).
3. Update documentation (`README.md`, `USER_GUIDE.md`, `CHANGELOG.md`) if user-visible behavior changes.
4. Confirm CI checks pass across Python `3.11`, `3.12`, and `3.13`.

## License

By contributing, you agree that your contributions are licensed under the **MIT License** (see [`LICENSE`](LICENSE)).
