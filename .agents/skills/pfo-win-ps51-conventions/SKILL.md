---
name: pfo-win-ps51-conventions
description: Provide Windows PowerShell 5.1-compatible read-only diagnostics, safe filesystem inspection, process checks, Git verification, tool version checks, and secret-redaction rules. Use when writing or executing PowerShell commands in this Windows environment.
---

# Windows PowerShell 5.1 Conventions

The default local shell is **Windows PowerShell 5.1** (`Desktop`), NOT PowerShell 7+ (`pwsh`) and NOT bash.

## Use this skill when
- Running terminal commands, writing diagnostic scripts, checking Git/process/file states, or inspecting configs on Windows.

## Do not use this skill when
- Writing pure Python module logic or Linux-only CI YAML examples.

## Syntax Rules (Avoid PS 7 / POSIX Failures)

- **No `&&` or `||`:** Use `;` and check `$LASTEXITCODE` (native executables) or `$?` (cmdlets).
- **No bash utilities/flags:** Do not use `head`, `tail`, `grep`, `rm -rf`, `export VAR=x`, or `cat <<EOF`. Use `Select-Object -First/-Last`, `Select-String`, `Remove-Item`, `$env:VAR = 'x'`, and PowerShell here-strings (`@' ... '@`).
- **No PS 7-only operators:** Avoid ternary `?:`, null-coalescing `??`, `ForEach-Object -Parallel`, or `Get-FileHash` pitfalls without `-LiteralPath`.
- **Literal paths with spaces/brackets:** Always quote paths and prefer `-LiteralPath` for inspection of arbitrary filenames.

## Safety & Read-Only Rules

1. **Explain side effects** before any command that writes, moves, installs, or stops processes. Default to read-only inspection (`Get-ChildItem`, `Get-Item`, `Select-String`, `Get-FileHash`, `git status`, `git rev-parse`).
2. **Never expose secrets:** Do not dump raw `.env`, `config.json`, tokens, headers, or `Get-ChildItem Env:` values. Print env-var **names** only when auditing config, and scrub patterns matching `token|secret|password|key|auth|bearer|cookie`.
3. **Safe Git verification (PowerShell 5.1):**
   ```powershell
   git status --short --branch
   git rev-parse HEAD development/v3.0 main development/v2.0 v2.0.0
   git diff --check
   ```
4. **Tool & PE version checks:**
   ```powershell
   .\.venv\Scripts\python.exe --version
   [System.Diagnostics.FileVersionInfo]::GetVersionInfo('path\to\FileOrganizer.exe') | Select-Object FileVersion, ProductVersion, OriginalFilename
   ```
5. **Reversible temp operations:** Create disposable test folders under `Join-Path $env:TEMP ('pfo-' + [guid]::NewGuid().ToString('N'))` and verify exact path containment before any cleanup. Never target user folders (`Desktop`, `Documents`, `Downloads`).
6. **Process inspection (non-destructive):** `Get-Process -Name 'FileOrganizer' -ErrorAction SilentlyContinue | Select-Object Id, ProcessName, StartTime, Path`. Confirm PID and path before stopping a test-spawned process.
7. **Access restrictions:** If a command returns `Access is denied` or `EPERM`, record it honestly as inaccessible rather than bypassing security controls.
