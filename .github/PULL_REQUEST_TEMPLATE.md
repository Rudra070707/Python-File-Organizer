## Summary

<!-- Briefly describe what changed and why. -->

## Type of Change

- [ ] Bug fix
- [ ] New feature / UX improvement
- [ ] Refactor / maintainability
- [ ] Documentation / packaging / CI

## Safety & Architecture Checklist

- [ ] Zero new third-party runtime dependencies under `src/` (stdlib + Tkinter/ttk `8.6` only)
- [ ] No network, telemetry, `subprocess`, or `assert` added under `src/`
- [ ] Filesystem safety preserved (no-clobber, no `Path.resolve()` on safety paths, symlink/junction checks, fail-closed WAL Undo)
- [ ] Frozen `v2.0.0` release references and docs remain untouched
- [ ] Tests use disposable temp dirs (`tmp_path`) — never real user folders

## Verification

- [ ] `pytest -ra`
- [ ] `ruff check .` and `ruff format --check .`
- [ ] `pyrefly check --config pyrefly.toml`
- [ ] `bandit -c bandit.yaml -r src -ll`
- [ ] `git diff --check`
- [ ] Screenshots attached (if UI changed)
