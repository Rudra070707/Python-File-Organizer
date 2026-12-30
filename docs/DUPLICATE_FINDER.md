# Duplicate Finder Guide (v2.0 Development Preview)

> **Status:** Included in **File Organizer `v2.0.0`**. *(On unreleased `development/v3.0` / `3.0.0.dev0`, History is `Ctrl + 5` instead of `Ctrl + 4`; see [`docs/USER_GUIDE_V3.md`](USER_GUIDE_V3.md).)*
> **Safety guarantee:** Duplicate scanning is strictly **read-only**. Scanning never deletes, moves, renames, copies, or modifies files.

---

## Overview

The **Duplicate Finder** (`Ctrl + 3`) locates exact content duplicates using a staged pipeline:

1. Enumerate eligible regular files (no-follow; symlinks, NTFS junctions, and Windows reparse points are never followed).
2. Group candidates by exact byte length (`st_size`) and skip files whose size is unique.
3. Stream candidate file contents in bounded chunks (default `1 MiB`) through **SHA-256** while verifying `(st_dev, st_ino, st_size, st_mtime_ns)` identity continuity before, during, and after reading.
4. Group verified identical files deterministically (largest potentially reclaimable logical bytes first) and classify hard-link aliases separately from physically distinct copies.

Reclaimable space is reported as theoretical logical redundancy:

```text
potentially_reclaimable_bytes = (N - 1) × S
```

where `N` is the number of physically distinct verified files in a group and `S` is the logical file byte length. Hard-link aliases are excluded from `N` and from reclaimable calculations.

---

## Supported Scan Modes

**Non-recursive scanning is the default.** Subfolders are included only when you explicitly check **Include subfolders**.

| Mode | Folder Selection | `Include subfolders` | Grouping & Root Rules | Diagnostics | Quarantine |
|---|---|---|---|---|---|
| **1. Single-folder, non-recursive** | 1 folder | Off (default) | Top-level regular files directly inside the folder only. Subfolders are skipped. | Root outcome, skipped/inaccessible/unstable files | **Enabled** (Windows only, explicit selection) |
| **2. Single-folder, recursive** | 1 folder | On | Iterative stack-based traversal of the selected folder and eligible non-link subdirectories. Root and nested files are grouped together. | Full directory diagnostics (`scanned`, `skipped_link`, `skipped_quarantine`, `skipped_overlap`, `failed`, `unstable`) | **Disabled** |
| **3. Multi-folder, non-recursive** | 2+ folders | Off (default) | Scans top-level regular files in each selected folder. Duplicate paths (case-insensitive on Windows) and identical physical `(dev, ino)` directories are scanned once. Nested roots (e.g., `D:\Data` and `D:\Data\Photos`) remain separate top-level scopes with an overlap warning. | Per-root outcomes + overlap/failure warnings | **Disabled** |
| **4. Multi-folder, recursive** | 2+ folders | On | Scans all selected folders and eligible nested subdirectories iteratively. Shallowest enclosing roots are traversed first; physical directory identities are tracked across roots so overlapping trees are scanned once and never double-counted. | Per-root and per-directory diagnostics + truncation count | **Disabled** |

### Selecting Folders

- **Add Folder...** appends one directory via the native folder chooser (duplicate paths, symlinks, junctions, and reparse points are rejected).
- **Add Multiple...** loops the native folder chooser so you can add several folders in sequence (click **Cancel** when finished; Tkinter 8.6's native dialog selects one folder per invocation).
- **Remove** (or `Delete` key) removes the highlighted folder from the list.
- **Clear Folders** empties the scan-root list.
- Changing selected folders or toggling **Include subfolders** clears/invalidates previous results immediately so stale results are never shown, exported, or quarantined under the wrong configuration.

---

## Safe Duplicate Quarantine and Persistent Undo

> **Important:** Quarantine is **not** permanent deletion. There is no Delete, Purge, or Auto-clean feature.

Quarantine is available **only** for **Mode 1 (single-folder, non-recursive)** results on **Windows**:

1. Every scan starts with **zero files selected** (no auto-selection).
2. Explicitly check copies using the **Pick** column (`☐` / `☑`), `Space`, or **Toggle Select**.
3. **At least one physically distinct verified copy must remain unselected** in every affected duplicate group. This invariant is enforced in both the GUI and `QuarantineService`.
4. **Hard-link aliases** (marked `—` in the `Pick` column and `group_id*`) cannot be selected as independent duplicate copies.
5. Click **Quarantine Selected**, review the confirmation dialog, and confirm to move selected copies to:

   ```text
   <source_root>\.file_organizer_quarantine\<operation_id>\<filename>
   ```

6. The move uses the verified-handle no-clobber engine with write-ahead journaling (`history.undo_journal.json`).
7. Quarantined files are excluded from future duplicate scans (`.file_organizer_quarantine` is skipped automatically).
8. To restore quarantined files, open **History** (`Ctrl + 4` in `v2.0.0` / `Ctrl + 5` in `v3.0.0.dev0`), select the **Quarantine** entry, and click **Undo**. Existing files at original paths are never overwritten, and restoration is skipped if the original parent directory was replaced or the quarantined file was altered.

### When Quarantine Is Disabled

- **Multi-folder scans** (Modes 3 and 4): disabled to preserve single-root, same-volume pinning, WAL recovery, and Undo safety.
- **Recursive scans** (Modes 2 and 4): disabled because recursive quarantine is not supported.
- **POSIX platforms:** disabled because persistent Undo is Windows-only.
- **Unresolved recovery journal:** disabled until recovery succeeds or is resolved.
- **Stale results:** disabled after quarantine completes or when roots/mode change.

---

## Partial Results and Diagnostics

A scan is marked **`PARTIAL`** whenever any of the following occurs:

- One or more selected roots are missing, unreadable, replaced, or rejected (while at least one other root succeeded).
- One or more nested directories fail permission checks, cannot be inspected, or change identity during scanning.
- One or more candidate files are inaccessible or change/disappear during hashing (unstable files are excluded from duplicate groups).

> **Warning:** Partial results must **not** be treated as proof that no other duplicates exist in the selected folders.

Click **Diagnostics** to inspect:

- Scan status (`COMPLETED` / `PARTIAL`) and mode (`Non-recursive` / `Recursive`).
- Root counts (`completed`, `failed`, `overlapping`).
- Directory counts (`scanned`, `skipped`, `failed`, `unstable`).
- Per-root outcomes (`scanned`, `skipped_duplicate`, `failed`).
- Non-`scanned` directory records (`skipped_overlap`, `skipped_link`, `skipped_quarantine`, `failed`, `unstable`) with relative paths and failure details.
- Truncation notice if more than `500` directory diagnostic records occurred (non-`scanned` records are prioritized so errors/skips are kept first).

---

## Exports (CSV and JSON)

Exports use the hardened `ExportService` (atomic no-clobber writes, parent-directory pinning, identity-checked authorized overwrite confirmation, and CSV spreadsheet formula mitigation). Exports are **disabled when results are stale** (e.g., after quarantine or configuration changes).

### CSV Schema (`DUPLICATES_CSV_HEADERS`, UTF-8 with BOM)

| Index | Column | Description |
|---:|---|---|
| 0 | `group_id` | Deterministic group ID (e.g., `DUP-001`), blank for unstable entries |
| 1 | `sha256` | Full 64-character lowercase SHA-256 hex digest |
| 2 | `filename` | File basename (formula-sanitized) |
| 3 | `path` | Full absolute file path |
| 4 | `size_bytes` | Exact logical byte length |
| 5 | `modified_timestamp` | ISO 8601 UTC modification time |
| 6 | `group_file_count` | Number of physically distinct verified files in the group |
| 7 | `potentially_reclaimable_bytes` | `(N - 1) × S` for verified copies; `0` for aliases/unstable rows |
| 8 | `status` | `verified`, `hard_link_alias`, `unstable`, or `inaccessible` |
| 9 | `detail` | Diagnostic detail (if applicable) |
| 10 | `source_root` | Selected root folder that owns the entry |
| 11 | `relative_path` | Path relative to `source_root` |
| 12 | `found_recursively` | `true` if discovered inside a subfolder, else `false` |

### JSON Schema (`schema_version: 1`, `export_type: "duplicates"`)

Top-level keys:

- `format`: `"python-file-organizer-export"`
- `schema_version`: `1`
- `export_type`: `"duplicates"`
- `exported_at`: ISO 8601 UTC timestamp
- `definitions`: plain-text definitions of logical size, reclaimable bytes, and SHA-256
- `scan_metadata`: `root_folder`, `root_folders`, `scan_mode` (`"single_folder"` / `"multi_folder"`), `is_multi_folder`, `recursive`, `roots_completed`, `roots_failed`, `directories_scanned`, `directories_failed`, `directories_unstable`, `directory_outcomes_truncated`, `has_overlapping_roots`, `root_outcomes`, `directory_outcomes`, `scan_timestamp`, `status`, `scope` (`"top_level_files_only"` / `"recursive_files"`), `hash_algorithm`, `hash_chunk_bytes`, `enumeration_duration_seconds`, `hashing_duration_seconds`, `total_duration_seconds`
- `summary`: `files_examined`, `unique_size_skipped_count`, `candidate_files_count`, `candidate_bytes`, `files_hashed`, `files_skipped`, `files_inaccessible`, `directories_skipped`, `hard_link_alias_count`, `duplicate_group_count`, `duplicate_file_count`, `potentially_reclaimable_bytes`
- `groups`: grouped records with `files` and `hard_link_aliases`
- `files`: flattened array of all verified and hard-link alias entries (each carrying `group_id`, `sha256`, `filename`, `path`, `containing_directory`, `source_root`, `relative_path`, `found_recursively`, `extension`, `size_bytes`, `modified_timestamp`, `status`, `status_detail`, `identity`)
- `unstable_files`: inaccessible or mid-scan modified/replaced entries
- `warnings`: scan warning messages

---

## Troubleshooting & Known Limitations

- **Why is `Quarantine Selected` disabled?** Quarantine is enabled only on Windows for single-folder, non-recursive scans when at least one distinct physical copy remains unselected per group and no unresolved recovery journal exists.
- **Why was a folder skipped or marked `FAILED`?** Symlinks, NTFS junctions, and reparse points are intentionally never followed. Check **Diagnostics** for exact per-directory reasons.
- **Why does `Add Multiple...` open one dialog at a time?** Tkinter 8.6's native Windows directory chooser selects one directory per invocation. Click **Cancel** once you have finished adding folders.
- **Path races (TOCTOU):** User-space checks cannot eliminate every concurrent OS-level swap between directory inspection and handle open. Identity re-checks mitigate this by discarding unstable files/directories.
- **No permanent deletion or recursive/multi-folder quarantine:** Intentional safety boundaries in v2.0.
