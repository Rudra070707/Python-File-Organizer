"""Beginner-friendly, accurate Help & Learn knowledge base and contextual help."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class HelpBlock:
    """Typed content block rendered by ``HelpView``."""

    kind: str  # "h2", "p", "steps", "bullets", "callout", "code", "diagram", "term"
    content: str | tuple[str, ...]
    title: str = ""
    tone: str = "info"  # for callout: "info", "success", "warning"


@dataclass(frozen=True)
class HelpArticle:
    """Single searchable Help & Learn article grounded in actual v3.0.0 behavior."""

    article_id: str
    category: str
    title: str
    summary: str
    keywords: tuple[str, ...]
    blocks: tuple[HelpBlock, ...]
    related: tuple[str, ...] = ()
    action_label: str | None = None
    action_view: str | None = None


@dataclass(frozen=True)
class ContextHelpEntry:
    """Five-part contextual help entry shown by each screen's ``?`` button."""

    screen_name: str
    what_it_does: str
    why_it_exists: str
    how_to_use: tuple[str, ...]
    what_happens: str
    precautions: str
    article_id: str


HELP_CATEGORIES: tuple[str, ...] = (
    "Getting Started",
    "Organize Files",
    "Duplicate Finder",
    "Undo and History",
    "Analytics",
    "Profiles and Rules",
    "Settings",
    "Privacy and Safety",
    "Troubleshooting",
    "Glossary",
)


# Single source of truth for actual implemented bindings in app.py, views/*.py, and dialogs.py.
KEYBOARD_SHORTCUTS: tuple[tuple[str, str, str, str], ...] = (
    ("Navigation", "Ctrl+1", "App window*", "Open Home / Dashboard."),
    ("Navigation", "Ctrl+2", "App window*", "Open Organize Files."),
    ("Navigation", "Ctrl+3", "App window*", "Open Duplicate Finder."),
    ("Navigation", "Ctrl+4", "App window*", "Open Storage Analytics."),
    ("Navigation", "Ctrl+5", "App window*", "Open History & Undo."),
    ("Navigation", "Ctrl+6", "App window*", "Open Profiles."),
    ("Navigation", "Ctrl+7", "App window*", "Open Custom Rules."),
    ("Navigation", "Ctrl+8", "App window*", "Open Help & Learn."),
    ("Navigation", "Ctrl+9", "App window*", "Open Settings."),
    ("Operations", "Ctrl+O", "App window*", "Browse folder to organize."),
    (
        "Operations",
        "Ctrl+R",
        "App window*",
        "Refresh the active screen (Organize preview, History, Analytics scan, or Duplicate scan).",
    ),
    (
        "Operations",
        "Ctrl+D",
        "App window*",
        "Run non-mutating Dry Run simulation for the selected Organize folder.",
    ),
    ("Help", "F1", "App window", "Open contextual help for the active screen."),
    ("Focused Views", "Tab / Shift+Tab", "Active view", "Move keyboard focus forward or backward."),
    (
        "Focused Views",
        "Enter / Space",
        "Focused control",
        "Activate focused sidebar item, button, or checkbox.",
    ),
    (
        "Focused Views",
        "Enter / Double-click",
        "List rows",
        "Inspect details (Organize, History, Duplicates), edit rule (Rules), or apply profile (Profiles).",
    ),
    (
        "Focused Views",
        "Enter",
        "Rules tester inputs",
        "Run the rule test against the sample filename/size.",
    ),
    (
        "Focused Views",
        "Space",
        "Duplicates table row",
        "Toggle quarantine selection checkbox (single-folder non-recursive scans only).",
    ),
    (
        "Focused Views",
        "Delete",
        "Duplicates folder list",
        "Remove the highlighted folder from the scan queue (never deletes files on disk).",
    ),
    (
        "Dialogs",
        "Escape",
        "Open dialog",
        "Close the active dialog without applying changes (skips the Welcome tour).",
    ),
)


def _format_shortcut_group(group: str) -> tuple[str, ...]:
    return tuple(
        f"{keys}  —  {desc}  [{scope}]" for g, keys, scope, desc in KEYBOARD_SHORTCUTS if g == group
    )


HELP_ARTICLES: tuple[HelpArticle, ...] = (
    # --- A. Getting Started ---
    HelpArticle(
        article_id="gs-welcome",
        category="Getting Started",
        title="Welcome to Python File Organizer",
        summary="What this app is, who it is built for, and how it keeps your files safe.",
        keywords=("welcome", "intro", "overview", "offline", "beginner", "start"),
        blocks=(
            HelpBlock(
                "p",
                "Python File Organizer is a free, offline Windows desktop application that helps "
                "you tidy up messy folders (like Downloads or Desktop), understand what takes up "
                "storage space, detect exact duplicate files, and undo changes safely.",
            ),
            HelpBlock(
                "bullets",
                (
                    "100% offline — your files never leave your computer and nothing is uploaded.",
                    "Safe by default — existing files are never overwritten.",
                    "No permanent delete button — Duplicate Finder only offers reversible Quarantine.",
                    "Built for beginners — every action is previewed before anything moves.",
                ),
            ),
            HelpBlock(
                "callout",
                "Tip: Start with a small test folder or click Dry Run on the Organize screen to "
                "see what the app would do without touching a single file.",
                title="Try safely first",
                tone="success",
            ),
        ),
        related=("gs-first-org", "ps-offline", "org-dry-run"),
        action_label="Open Home Dashboard",
        action_view="dashboard",
    ),
    HelpArticle(
        article_id="gs-what-is-org",
        category="Getting Started",
        title="What does file organization mean?",
        summary="How loose files are sorted into neat subfolders without deleting anything.",
        keywords=("organize", "sorting", "subfolders", "top-level", "categories"),
        blocks=(
            HelpBlock(
                "p",
                "File organization groups loose files inside one folder into clearly named "
                "subfolders based on each file's type (or your custom rules). For example, "
                "vacation.jpg moves into Images\\vacation.jpg and report.pdf moves into "
                "Documents\\report.pdf.",
            ),
            HelpBlock(
                "diagram",
                "Before: Downloads\\\n"
                "  photo.jpg   report.pdf   backup.tar.gz   song.mp3\n\n"
                "After:  Downloads\\\n"
                "  ├── Images\\photo.jpg\n"
                "  ├── Documents\\report.pdf\n"
                "  ├── Archives\\backup.tar.gz\n"
                "  └── Music\\song.mp3",
            ),
            HelpBlock(
                "callout",
                "Only files directly inside the folder you choose are organized. Existing "
                "subfolders and files nested inside them are left untouched.",
                title="Top-level only",
                tone="info",
            ),
        ),
        related=("gs-first-org", "org-categories"),
        action_label="Open Organize Files",
        action_view="organize",
    ),
    HelpArticle(
        article_id="gs-first-org",
        category="Getting Started",
        title="Organizing files for the first time",
        summary="A simple 5-step walkthrough from choosing a folder to reviewing results.",
        keywords=("first time", "tutorial", "walkthrough", "step by step", "browse"),
        blocks=(
            HelpBlock(
                "steps",
                (
                    "Open Organize Files from the left sidebar (or click Organize Files on Home).",
                    "Step 1 — Click Browse... and pick the folder you want to tidy up.",
                    "Step 2 — Check the duplicate handling option (Rename is the safe default).",
                    "Step 3 — Review the Preview table. Click any file and press Explain... to see why it lands in that folder.",
                    "Optional — Click Dry Run to simulate the entire plan with zero changes to disk.",
                    "Step 4 — Click Organize and confirm the dialog. Watch live progress in the bottom bar.",
                    "Step 5 — Review results, or open History anytime to Undo (Windows).",
                ),
            ),
            HelpBlock(
                "callout",
                "If a file with the same name already exists in the destination folder, Rename "
                "saves the incoming file as photo_1.jpg (preserving compound extensions like "
                "backup_1.tar.gz). Skip leaves it untouched.",
                title="Zero overwrites",
                tone="success",
            ),
        ),
        related=("org-preview", "org-dry-run", "uh-restore"),
        action_label="Try Organize Files",
        action_view="organize",
    ),
    HelpArticle(
        article_id="gs-results",
        category="Getting Started",
        title="Understanding organization results",
        summary="What Ready, Renamed, Excluded, Skipped, and Invalid statuses mean.",
        keywords=("results", "status", "renamed", "excluded", "skipped", "invalid"),
        blocks=(
            HelpBlock(
                "bullets",
                (
                    "Ready — the file will move cleanly into its planned category folder.",
                    "Renamed — another file already uses that name, so _1, _2, etc. will be added.",
                    "Excluded — matched one of your custom Exclude rules and will stay where it is.",
                    "Skipped — duplicate policy is Skip (or the file cannot safely move right now).",
                    "Invalid — the destination path is unsafe (for example a file blocks a folder name or a symlink/junction was detected).",
                ),
            ),
            HelpBlock(
                "p",
                "After organizing completes, check the History view to review every moved file "
                "or undo the operation if you change your mind.",
            ),
        ),
        related=("uh-history", "ps-no-clobber"),
        action_label="Open History",
        action_view="history",
    ),
    # --- B. Organize Files ---
    HelpArticle(
        article_id="org-categories",
        category="Organize Files",
        title="How extensions and categories work",
        summary="How the 7 built-in category folders classify files automatically.",
        keywords=(
            "extensions",
            "categories",
            "images",
            "documents",
            "videos",
            "music",
            "archives",
            "programs",
            "others",
        ),
        blocks=(
            HelpBlock(
                "p",
                "A file extension is the ending after the last dot (such as .pdf or .jpg). "
                "Built-in compound extensions like .tar.gz or .tar.xz are kept intact so archives "
                "never lose their full extension.",
            ),
            HelpBlock(
                "bullets",
                (
                    "Images — .jpg, .jpeg, .png, .gif, .bmp, .webp, .svg, .ico, .heic, RAW formats.",
                    "Documents — .pdf, .doc, .docx, .txt, .xls, .xlsx, .csv, .ppt, .pptx, .md, .log.",
                    "Videos — .mp4, .mkv, .avi, .mov, .wmv, .webm, .m4v, .mpeg.",
                    "Music — .mp3, .wav, .aac, .flac, .ogg, .m4a, .opus, .aiff.",
                    "Archives — .zip, .rar, .7z, .tar, .gz, .bz2, .xz, plus .tar.gz / .tar.bz2 / .tar.xz / .tar.zst.",
                    "Programs — scripts, code, installers, web files, JSON/XML/YAML.",
                    "Others — unrecognized extensions or files without an extension.",
                ),
            ),
        ),
        related=("pr-rules", "org-preview"),
        action_label="View Built-in Rules",
        action_view="rules",
    ),
    HelpArticle(
        article_id="org-preview",
        category="Organize Files",
        title="Using Preview and Explain...",
        summary="Inspect every planned move before a single file changes location.",
        keywords=("preview", "explain", "search", "filter", "export", "csv", "json"),
        blocks=(
            HelpBlock(
                "p",
                "Whenever you choose a folder, Python File Organizer builds a deterministic "
                "OrganizationPlan and shows every planned action in the preview table. Execution "
                "uses that exact plan rather than guessing later.",
            ),
            HelpBlock(
                "bullets",
                (
                    "Select any row and click Explain... (or double-click / press Enter) to see the exact rule or fallback that matched.",
                    "Expand Search, Filter & Export to filter by text, status, or category, or save CSV/JSON preview reports.",
                    "If you edit custom rules while a preview is open, the preview warns you and refreshes so stale plans never execute.",
                ),
            ),
        ),
        related=("org-dry-run", "pr-rules"),
        action_label="Open Organize Files",
        action_view="organize",
    ),
    HelpArticle(
        article_id="org-dry-run",
        category="Organize Files",
        title="What Dry Run means",
        summary="Run a complete zero-change simulation before organizing real files.",
        keywords=("dry run", "simulate", "safe", "test", "preview", "ctrl+d"),
        blocks=(
            HelpBlock(
                "p",
                "Dry Run (shortcut: Ctrl+D) runs through the full organization plan and checks "
                "every file and destination path without creating folders or moving anything on disk.",
            ),
            HelpBlock(
                "callout",
                "No files are modified, moved, renamed, or deleted during a Dry Run.",
                title="100% non-destructive",
                tone="success",
            ),
        ),
        related=("gs-first-org", "org-execution"),
        action_label="Open Organize Files",
        action_view="organize",
    ),
    HelpArticle(
        article_id="org-execution",
        category="Organize Files",
        title="What happens during Organize",
        summary="No-clobber moves, cooperative cancellation, and automatic rollback.",
        keywords=("execute", "cancel", "rollback", "no-clobber", "cross-volume", "progress"),
        blocks=(
            HelpBlock(
                "bullets",
                (
                    "Same-drive moves use atomic no-clobber rename so existing files can never be overwritten.",
                    "Cross-drive moves use exclusive file creation with verification before removing the source.",
                    "Click Cancel anytime to stop cooperatively between files.",
                    "If an unexpected error occurs mid-operation, completed moves are rolled back automatically where safe.",
                    "On Windows, the completed operation is persisted to History with file identity metadata for safe Undo.",
                ),
            ),
        ),
        related=("ps-no-clobber", "uh-persistent"),
    ),
    # --- C. Duplicate Finder ---
    HelpArticle(
        article_id="dup-overview",
        category="Duplicate Finder",
        title="What duplicate files are & why they matter",
        summary="How identical copies quietly consume storage and how read-only detection works.",
        keywords=("duplicates", "copies", "storage", "reclaimable", "sha-256"),
        blocks=(
            HelpBlock(
                "p",
                "Duplicate files are separate files whose contents are byte-for-byte identical, "
                "even if they have completely different names (for example photo.jpg and "
                "photo_backup.jpg).",
            ),
            HelpBlock(
                "p",
                "Duplicate Finder scans strictly in read-only mode. It never deletes, moves, or "
                "modifies your files during scanning.",
            ),
        ),
        related=("dup-sha256", "dup-modes", "dup-quarantine"),
        action_label="Open Duplicate Finder",
        action_view="duplicates",
    ),
    HelpArticle(
        article_id="dup-sha256",
        category="Duplicate Finder",
        title="How SHA-256 exact matching works",
        summary="Why two files are only marked duplicates when their contents match completely.",
        keywords=("sha256", "sha-256", "hash", "fingerprint", "size bucket", "exact", "hard link"),
        blocks=(
            HelpBlock(
                "steps",
                (
                    "Step 1 — Group files by exact byte size. Files with a unique size are skipped without reading their contents (fast!).",
                    "Step 2 — Stream remaining candidates in 1 MiB chunks to compute each file's SHA-256 fingerprint.",
                    "Step 3 — Verify file identity before and after reading so files changed mid-scan are flagged safely.",
                    "Step 4 — Classify hard-link aliases separately so two names pointing to the same physical disk data are not miscounted as extra reclaimable copies.",
                ),
            ),
            HelpBlock(
                "callout",
                "Names and dates are never used to guess duplicates — only exact file content.",
                title="Exact content comparison",
                tone="info",
            ),
        ),
        related=("dup-overview", "gl-sha256", "gl-hardlink"),
    ),
    HelpArticle(
        article_id="dup-modes",
        category="Duplicate Finder",
        title="Single-folder, multi-folder & recursive scanning",
        summary="Understanding the four scan modes and when Quarantine is available.",
        keywords=("recursive", "subfolders", "multi-folder", "modes", "scan"),
        blocks=(
            HelpBlock(
                "p",
                "Non-recursive scanning (top-level files only) is the default. Check Include "
                "subfolders when you intentionally want nested folders included.",
            ),
            HelpBlock(
                "bullets",
                (
                    "Single-folder, non-recursive — Quarantine available on Windows.",
                    "Single-folder, recursive — Read-only reporting & exports (Quarantine disabled).",
                    "Multi-folder, non-recursive — Finds duplicates across 2+ folders (Quarantine disabled).",
                    "Multi-folder, recursive — Deep cross-folder reporting & exports (Quarantine disabled).",
                ),
            ),
            HelpBlock(
                "callout",
                "If a subfolder cannot be read or a link/junction is skipped, the scan is marked "
                "PARTIAL. Always check Diagnostics before assuming nothing else matched.",
                title="Check Diagnostics on PARTIAL scans",
                tone="warning",
            ),
        ),
        related=("dup-quarantine", "ts-skipped"),
        action_label="Open Duplicate Finder",
        action_view="duplicates",
    ),
    HelpArticle(
        article_id="dup-quarantine",
        category="Duplicate Finder",
        title="Safe reversible Quarantine",
        summary="Moving selected duplicate copies aside safely instead of permanently deleting them.",
        keywords=("quarantine", "delete", "restore", "undo", "safe", "checkbox", "pick"),
        blocks=(
            HelpBlock(
                "p",
                "Python File Organizer intentionally has NO permanent delete button. On Windows, "
                "eligible duplicates from a single-folder, non-recursive scan can be moved to a "
                "quarantine folder inside that directory.",
            ),
            HelpBlock(
                "steps",
                (
                    "Every scan starts with zero files checked — nothing is ever auto-selected.",
                    "Use the Pick column (or Space / Toggle Select) to check only the extra copies you want moved aside.",
                    "At least one physically distinct verified copy must remain unselected in every group.",
                    "Click Quarantine Selected and confirm. Files move to <folder>\\.file_organizer_quarantine\\<operation_id>\\.",
                    "To bring them back anytime, open History, select the Quarantine operation, and click Undo Selected.",
                ),
            ),
        ),
        related=("uh-restore", "ts-quarantine"),
        action_label="Open History & Undo",
        action_view="history",
    ),
    HelpArticle(
        article_id="gs-shortcuts",
        category="Getting Started",
        title="Keyboard shortcuts",
        summary="Every implemented shortcut grouped by navigation, operations, focused views, and dialogs.",
        keywords=("keyboard", "shortcuts", "hotkeys", "keys", "ctrl", "f1", "escape", "tab"),
        blocks=(
            HelpBlock(
                "p",
                "All shortcuts below match the live bindings in this application. "
                "Entries marked [App window*] are ignored while typing inside text boxes "
                "or dropdowns so normal editing is never interrupted. No shortcut permanently "
                "deletes files or triggers real Organize moves.",
            ),
            HelpBlock("h2", "Navigation"),
            HelpBlock("bullets", _format_shortcut_group("Navigation")),
            HelpBlock("h2", "Operations"),
            HelpBlock("bullets", _format_shortcut_group("Operations")),
            HelpBlock("h2", "Help"),
            HelpBlock("bullets", _format_shortcut_group("Help")),
            HelpBlock("h2", "Focused Views & Lists"),
            HelpBlock("bullets", _format_shortcut_group("Focused Views")),
            HelpBlock("h2", "Dialogs"),
            HelpBlock("bullets", _format_shortcut_group("Dialogs")),
            HelpBlock(
                "callout",
                "Delete inside the Duplicate Finder folder list only removes that folder from "
                "the scan list — it never touches or deletes files on your drive.",
                title="Safe shortcuts only",
                tone="success",
            ),
        ),
        related=("gs-first-org", "org-dry-run", "uh-restore"),
        action_label="Open Settings",
        action_view="settings",
    ),
    # --- D. Undo and History ---
    HelpArticle(
        article_id="uh-history",
        category="Undo and History",
        title="Using Operation History",
        summary="Search, filter, inspect, open verified folders, and export past operations.",
        keywords=("history", "records", "search", "filter", "export", "details", "folder"),
        blocks=(
            HelpBlock(
                "p",
                "History lists completed organization and quarantine operations stored in "
                "%LOCALAPPDATA%\\FileOrganizer\\history\\history.json. Select any record to see "
                "a compact summary below the table, or click View Details (or double-click) to "
                "inspect every moved file and recovery note.",
            ),
            HelpBlock(
                "bullets",
                (
                    "Open Source — Opens the verified source folder recorded for the selected operation.",
                    "Open Quarantine / Open Destination — Enabled only when a single unambiguous destination or quarantine folder exists and passes link/junction safety checks.",
                    "Search, Filter, Export CSV, and Export JSON help audit past activity without reloading disk on every keystroke.",
                ),
            ),
        ),
        related=("uh-persistent", "uh-restore"),
        action_label="Open History",
        action_view="history",
    ),
    HelpArticle(
        article_id="uh-persistent",
        category="Undo and History",
        title="How persistent Undo & crash recovery work",
        summary="Why Undo still works after closing and reopening the app on Windows.",
        keywords=("persistent undo", "journal", "recovery", "wal", "restart", "windows", "posix"),
        blocks=(
            HelpBlock(
                "p",
                "On Windows, Python File Organizer records the root folder's identity and every "
                "moved file's identity before saving history. Before Undo moves anything back, it "
                "writes a write-ahead recovery journal (history.undo_journal.json).",
            ),
            HelpBlock(
                "bullets",
                (
                    "If the app closes unexpectedly mid-Undo, the next launch automatically reconciles completed moves from real disk identities.",
                    "If the recovery journal is corrupted or unresolved, a warning banner blocks further Undo until inspected — never delete the journal file blindly.",
                    "On Linux and macOS, persistent Undo and Quarantine are intentionally disabled (NOT_UNDOABLE) until directory-descriptor-relative restoration is implemented.",
                ),
            ),
        ),
        related=("uh-cannot-undo", "ts-journal"),
    ),
    HelpArticle(
        article_id="uh-restore",
        category="Undo and History",
        title="How to restore files with Undo",
        summary="Step-by-step instructions to revert an organization or quarantine operation.",
        keywords=("undo", "restore", "revert", "move back", "conflict"),
        blocks=(
            HelpBlock(
                "steps",
                (
                    "Open History from the left sidebar.",
                    "Select an operation marked Available in the Undo Status column.",
                    "Check the summary strip below the table, then click Undo Selected and review the confirmation dialog (operation ID, folder, file count, and journal note).",
                    "If an original path is occupied, moved, locked, or deleted externally, Undo skips that file instead of overwriting it and marks the operation Partially Undone.",
                ),
            ),
        ),
        related=("uh-cannot-undo", "ps-conflicts"),
        action_label="Open History",
        action_view="history",
    ),
    HelpArticle(
        article_id="uh-cannot-undo",
        category="Undo and History",
        title="When an operation cannot be reversed",
        summary="Honest reasons why Undo may be unavailable or skip individual files.",
        keywords=("not undoable", "blocked", "modified", "deleted", "replaced", "posix"),
        blocks=(
            HelpBlock(
                "bullets",
                (
                    "The file was moved, renamed, edited, or deleted outside the app (identity no longer matches).",
                    "Another file now sits at the original destination path (no-clobber protection prevents overwriting it).",
                    "The root folder itself was replaced or turned into a symlink/junction.",
                    "You are running on Linux or macOS (persistent Undo is Windows-only).",
                    "An unresolved history.undo_journal.json exists and must be reviewed first.",
                ),
            ),
        ),
        related=("uh-persistent", "ts-journal"),
    ),
    # --- E. Analytics ---
    HelpArticle(
        article_id="an-overview",
        category="Analytics",
        title="Understanding Storage Analytics",
        summary="What each metric, chart, and tab means — completely read-only and local.",
        keywords=(
            "analytics",
            "charts",
            "size",
            "logical",
            "categories",
            "extensions",
            "age",
            "largest",
        ),
        blocks=(
            HelpBlock(
                "p",
                "Storage Analytics inspects the top-level files directly inside a chosen folder "
                "without modifying or moving anything. It helps you spot large files, cluttered "
                "extensions, and older files before organizing.",
            ),
            HelpBlock(
                "bullets",
                (
                    "Overview — visual horizontal bar charts for Categories, Age Distribution, and Top Extensions.",
                    "Categories — file counts and logical bytes grouped by category (including custom rules).",
                    "Extensions — searchable breakdown by file extension.",
                    "Largest Files — biggest top-level files, filterable by category and extension.",
                    "Age Distribution — buckets based on last modified date (under 7 days up to over 365 days).",
                    "Export CSV / Export JSON — save analytics snapshots locally.",
                ),
            ),
            HelpBlock(
                "callout",
                "Analytics reports logical file size (st_size). Disk allocation on compressed or "
                "sparse drives may differ slightly.",
                title="Logical size note",
                tone="info",
            ),
        ),
        related=("gl-logical-size", "org-categories"),
        action_label="Open Analytics",
        action_view="analytics",
    ),
    # --- F. Profiles and Rules ---
    HelpArticle(
        article_id="pr-profiles",
        category="Profiles and Rules",
        title="What Organization Profiles are",
        summary="Save, switch, share, import, and export reusable sets of rules and categories.",
        keywords=("profiles", "presets", "starter", "import", "export", "json", "switch"),
        blocks=(
            HelpBlock(
                "p",
                "A Profile bundles your custom rules and custom category folders under a single "
                "name — ideal if you switch between Work, Study, and Personal folders.",
            ),
            HelpBlock(
                "bullets",
                (
                    "Click + Starter Profiles to add ready-made Work, Study, and Personal templates.",
                    "Importing a profile JSON file never auto-activates it — you explicitly choose when to click Apply.",
                    "If you edit rules after applying a profile, the UI notes that active rules differ from the saved profile.",
                ),
            ),
        ),
        related=("pr-rules",),
        action_label="Open Profiles",
        action_view="profiles",
    ),
    HelpArticle(
        article_id="pr-rules",
        category="Profiles and Rules",
        title="Custom Rules & Evaluation Order",
        summary="How include/exclude rules, priority numbers, and built-in defaults work together.",
        keywords=(
            "rules",
            "include",
            "exclude",
            "priority",
            "glob",
            "regex",
            "size range",
            "hidden",
            "test rule",
        ),
        blocks=(
            HelpBlock(
                "p",
                "Custom rules let you tell Python File Organizer exactly how to handle specific "
                "extensions, filenames, hidden files, or file sizes without touching any code.",
            ),
            HelpBlock(
                "steps",
                (
                    "1. Exclusions (E#) run FIRST — any match skips the file safely.",
                    "2. Custom Include rules (I#) run next by priority (lower number runs first).",
                    "3. Built-in Defaults run last as a fallback for anything unmatched.",
                ),
            ),
            HelpBlock(
                "bullets",
                (
                    "Rule types: extension, filename_exact, filename_contains, filename_glob, hidden_file, size_range.",
                    "Use + Temp Exclusions to add *.tmp, *.part, *.crdownload, and *.download quickly.",
                    "Use the Test Rule tab to test any sample filename and size before organizing.",
                ),
            ),
        ),
        related=("org-categories", "pr-profiles"),
        action_label="Open Rules",
        action_view="rules",
    ),
    # --- G. Settings ---
    HelpArticle(
        article_id="set-all",
        category="Settings",
        title="Every setting explained",
        summary="Appearance, Duplicate Handling, Reduced Motion, Onboarding, and Last Folder.",
        keywords=(
            "settings",
            "theme",
            "dark",
            "light",
            "system",
            "reduced motion",
            "animations",
            "rename",
            "skip",
            "last folder",
        ),
        blocks=(
            HelpBlock(
                "bullets",
                (
                    "Appearance (Theme) — System (recommended default; follows Windows Light/Dark mode), Light, or Dark.",
                    "Reduce Animations — Disables smooth transitions and chart animations for instant updates and accessibility.",
                    "Duplicate Handling — Rename (recommended default; appends _1, _2) or Skip (leaves collisions untouched).",
                    "Quick Tour & Onboarding — Replay the welcome walkthrough or reset the Getting Started checklist.",
                    "Last Folder — Remembers your most recently organized folder for convenience (clear anytime).",
                ),
            ),
        ),
        related=("ps-storage",),
        action_label="Open Settings",
        action_view="settings",
    ),
    # --- H. Privacy and Safety ---
    HelpArticle(
        article_id="ps-offline",
        category="Privacy and Safety",
        title="Offline processing & privacy",
        summary="Zero internet required, zero uploads, zero telemetry, path-redacted logs.",
        keywords=("privacy", "offline", "internet", "telemetry", "upload", "logs", "redacted"),
        blocks=(
            HelpBlock(
                "p",
                "Python File Organizer runs entirely on your own computer. It requires no account, "
                "contains no telemetry or update pings, and uses only the Python standard library "
                "at runtime.",
            ),
            HelpBlock(
                "p",
                "Rotating application logs (%LOCALAPPDATA%\\FileOrganizer\\logs\\file-organizer.log, "
                "max 1 MiB × 3 backups) redact user paths down to filenames for extra privacy.",
            ),
        ),
        related=("ps-storage", "ps-no-clobber"),
    ),
    HelpArticle(
        article_id="ps-no-clobber",
        category="Privacy and Safety",
        title="No-clobber & link protection",
        summary="How existing files, symlinks, and Windows NTFS junctions are protected.",
        keywords=("safety", "no-clobber", "overwrite", "symlink", "junction", "reparse"),
        blocks=(
            HelpBlock(
                "bullets",
                (
                    "Existing destination files are never overwritten during organization, rollback, or Undo.",
                    "Symbolic links and Windows NTFS junctions below your selected folder are rejected so files cannot be redirected outside the folder.",
                    "Even if a competing file appears at the exact millisecond of a move, atomic no-clobber semantics preserve both files.",
                    "Keep backups of irreplaceable files before reorganizing important directories.",
                ),
            ),
        ),
        related=("uh-cannot-undo", "gl-junction"),
    ),
    HelpArticle(
        article_id="ps-conflicts",
        category="Privacy and Safety",
        title="What happens when conflicts occur",
        summary="Safe handling of duplicate filenames during Organize and Undo.",
        keywords=("conflict", "duplicate name", "collision", "rename", "skip"),
        blocks=(
            HelpBlock(
                "p",
                "During Organize, Rename adds _1, _2, etc. (before compound extensions like "
                ".tar.gz), while Skip leaves the file in its original folder.",
            ),
            HelpBlock(
                "p",
                "During Undo, if a different file now occupies an original path, that file is "
                "never overwritten. The quarantined/organized copy stays safe and the operation is "
                "marked Partially Undone.",
            ),
        ),
        related=("uh-restore", "gs-results"),
    ),
    HelpArticle(
        article_id="ps-storage",
        category="Privacy and Safety",
        title="Where application data is stored",
        summary="Exact Windows and Linux/macOS locations for settings, rules, history, and logs.",
        keywords=(
            "data",
            "appdata",
            "localappdata",
            "settings.json",
            "history.json",
            "logs",
            "uninstall",
        ),
        blocks=(
            HelpBlock(
                "code",
                "%LOCALAPPDATA%\\FileOrganizer\\\n"
                "  ├── settings\\settings.json\n"
                "  ├── history\\history.json\n"
                "  ├── history\\history.undo_journal.json  (recovery only)\n"
                "  ├── rules\\rules.json\n"
                "  ├── profiles\\profiles.json\n"
                "  └── logs\\file-organizer.log",
            ),
            HelpBlock(
                "p",
                "On Linux/macOS source runs, data is stored under $XDG_DATA_HOME/FileOrganizer "
                "(defaulting to ~/.local/share/FileOrganizer). Corrupt JSON files are automatically "
                "backed up as .corrupt.<timestamp>.bak instead of crashing.",
            ),
        ),
        related=("ts-logs", "set-all"),
    ),
    # --- I. Troubleshooting ---
    HelpArticle(
        article_id="ts-skipped",
        category="Troubleshooting",
        title="Why files are skipped or fail to move",
        summary="Common causes: permissions, open files, symlinks/junctions, and conflicts.",
        keywords=("skipped", "failed", "permission", "denied", "in use", "locked", "access"),
        blocks=(
            HelpBlock(
                "bullets",
                (
                    "File is open in another program — close Word, Excel, media players, or editors and retry.",
                    "Permission denied — avoid protected Windows system folders; pick a folder your account owns.",
                    "Symlink or NTFS junction — links below the selected root are intentionally skipped for safety.",
                    "Duplicate policy set to Skip — switch to Rename if you want colliding files kept under _1, _2.",
                ),
            ),
        ),
        related=("ps-no-clobber", "ts-logs"),
    ),
    HelpArticle(
        article_id="ts-quarantine",
        category="Troubleshooting",
        title="Restoring quarantined duplicate files",
        summary="Two ways to bring back files moved into .file_organizer_quarantine.",
        keywords=("restore", "quarantine", "undo", "missing file", "recover"),
        blocks=(
            HelpBlock(
                "steps",
                (
                    "Open History from the left sidebar.",
                    "Select the Quarantine operation and click Undo Selected (recommended — restores exact original paths safely).",
                    "Alternatively, click Open Quarantine inside Duplicate Finder to inspect <folder>\\.file_organizer_quarantine\\<operation_id>\\ manually.",
                ),
            ),
        ),
        related=("dup-quarantine", "uh-restore"),
        action_label="Open History",
        action_view="history",
    ),
    HelpArticle(
        article_id="ts-journal",
        category="Troubleshooting",
        title="SmartScreen, Already Running & Recovery warnings",
        summary="Quick answers for Windows startup prompts and recovery banners.",
        keywords=(
            "smartscreen",
            "unsigned",
            "already running",
            "single instance",
            "journal",
            "warning",
        ),
        blocks=(
            HelpBlock(
                "bullets",
                (
                    "SmartScreen 'Unknown publisher' — unsigned open-source builds may trigger SmartScreen reputation warnings. Always download from the official GitHub Release and verify SHA256SUMS.txt (SHA-256 checks file integrity, not publisher identity; antivirus scanning is separate).",
                    "'Already Running' dialog — Windows single-instance protection stops two windows from corrupting saved history/settings at once. Close the open window first.",
                    "Recovery journal warning — do NOT delete history.undo_journal.json. Check the banner text and logs first so recovery evidence is preserved.",
                ),
            ),
        ),
        related=("uh-persistent", "ts-logs"),
    ),
    HelpArticle(
        article_id="ts-logs",
        category="Troubleshooting",
        title="Finding application logs",
        summary="Where diagnostic logs live and how to share redacted excerpts safely.",
        keywords=("logs", "log file", "debug", "error", "report bug"),
        blocks=(
            HelpBlock(
                "p",
                "Open About (bottom of the sidebar) and click Open Logs Folder, or navigate directly "
                "to %LOCALAPPDATA%\\FileOrganizer\\logs\\file-organizer.log.",
            ),
            HelpBlock(
                "p",
                "User file paths in logs are redacted to basenames. Still avoid sharing private "
                "filenames when posting a bug report.",
            ),
        ),
        related=("ps-storage", "ps-offline"),
        action_label="Open Settings & Data",
        action_view="settings",
    ),
    # --- J. Glossary ---
    HelpArticle(
        article_id="gl-glossary",
        category="Glossary",
        title="Plain-English Glossary",
        summary="Simple definitions for every technical term used in File Organizer.",
        keywords=(
            "glossary",
            "dictionary",
            "terms",
            "extension",
            "sha256",
            "junction",
            "symlink",
            "hardlink",
            "dry run",
            "quarantine",
            "no-clobber",
            "journal",
            "logical size",
        ),
        blocks=(
            HelpBlock(
                "term",
                "The ending of a filename after the dot (like .pdf or .jpg) that indicates what kind of file it is.",
                title="File Extension",
            ),
            HelpBlock(
                "term",
                "A multi-part archive ending such as .tar.gz or .tar.xz. Preserved intact when renaming duplicates (backup_1.tar.gz).",
                title="Compound Extension",
            ),
            HelpBlock(
                "term",
                "A mathematical fingerprint computed from a file's exact bytes. Two identical files share the same SHA-256 digest.",
                title="SHA-256",
            ),
            HelpBlock(
                "term",
                "A zero-change practice run that previews everything without moving or modifying any files on disk.",
                title="Dry Run",
            ),
            HelpBlock(
                "term",
                "A safety rule guaranteeing an existing file is never overwritten by a move, rename, or Undo.",
                title="No-Clobber",
            ),
            HelpBlock(
                "term",
                "A reversible holding subfolder (.file_organizer_quarantine) where selected duplicate copies are moved instead of deleted.",
                title="Quarantine",
            ),
            HelpBlock(
                "term",
                "Two directory entries pointing to the exact same physical data on disk. Removing one does not free extra bytes.",
                title="Hard Link",
            ),
            HelpBlock(
                "term",
                "A special pointer file or folder that redirects to another location. Rejected below the selected folder for safety.",
                title="Symbolic Link (Symlink)",
            ),
            HelpBlock(
                "term",
                "A Windows folder shortcut (reparse point) that transparently points to another directory. Blocked below the chosen folder.",
                title="NTFS Junction",
            ),
            HelpBlock(
                "term",
                "A safety record (history.undo_journal.json) written BEFORE Undo modifies files so interrupted restores recover cleanly.",
                title="Write-Ahead Journal",
            ),
            HelpBlock(
                "term",
                "The exact byte count stored in a file (st_size), before filesystem cluster padding or compression.",
                title="Logical Size",
            ),
            HelpBlock(
                "term",
                "A saved, shareable bundle of custom rules and custom category folders.",
                title="Organization Profile",
            ),
        ),
        related=("dup-sha256", "uh-persistent", "ps-no-clobber"),
    ),
)


# Aliases so related links resolve cleanly.
_ARTICLE_BY_ID: dict[str, HelpArticle] = {article.article_id: article for article in HELP_ARTICLES}
_ALIASES: dict[str, str] = {
    "gl-sha256": "gl-glossary",
    "gl-hardlink": "gl-glossary",
    "gl-logical-size": "gl-glossary",
    "gl-junction": "gl-glossary",
}


def get_article(article_id: str) -> HelpArticle | None:
    resolved = _ALIASES.get(article_id, article_id)
    return _ARTICLE_BY_ID.get(resolved)


def search_articles(query: str, *, category: str | None = None) -> list[HelpArticle]:
    """Filter articles by optional category and case-insensitive substring query."""
    needle = query.strip().lower()
    results: list[HelpArticle] = []
    for article in HELP_ARTICLES:
        if category and category != "All Topics" and article.category != category:
            continue
        if not needle:
            results.append(article)
            continue
        haystack = " ".join(
            [
                article.category,
                article.title,
                article.summary,
                " ".join(article.keywords),
                " ".join(
                    (
                        b.title
                        + " "
                        + (b.content if isinstance(b.content, str) else " ".join(b.content))
                    )
                    for b in article.blocks
                ),
            ]
        ).lower()
        if needle in haystack:
            results.append(article)
    return results


CONTEXT_HELP: dict[str, ContextHelpEntry] = {
    "dashboard": ContextHelpEntry(
        screen_name="Home Dashboard",
        what_it_does="Gives you an instant overview of your real file-organization stats, recent activity, quick actions, and optional getting-started checklist.",
        why_it_exists="So you can jump straight into organizing files or finding duplicates without hunting through menus.",
        how_to_use=(
            "Click Organize Files to tidy a folder, or Find Duplicates to scan for exact copies.",
            "Click any Explore Features card to learn and open Analytics, Rules, Profiles, or Help.",
            "Use the Getting Started checklist at your own pace — dismiss or reset it anytime in Settings.",
        ),
        what_happens="Viewing the dashboard is strictly read-only. Every number comes directly from your real saved history or current session scan.",
        precautions="Duplicate count and reclaimable bytes show '—' until you run a duplicate scan in the current session — nothing is invented.",
        article_id="gs-welcome",
    ),
    "organize": ContextHelpEntry(
        screen_name="Organize Files",
        what_it_does="Sorts loose top-level files inside a chosen folder into category subfolders (Images, Documents, Videos, Music, Archives, Programs, Others) or your custom rules.",
        why_it_exists="To turn messy Downloads or Desktop folders into tidy, predictable folders safely.",
        how_to_use=(
            "Step 1: Click Browse... and pick a folder.",
            "Step 2: Choose Rename (safe default) or Skip for colliding filenames.",
            "Step 3: Review the Preview table (double-click any row or click Explain... for details).",
            "Optional: Click Dry Run to simulate without moving anything.",
            "Step 4–5: Click Organize, confirm, and inspect results or Undo in History.",
        ),
        what_happens="Files directly inside the chosen folder move via no-clobber atomic operations. Subfolders stay untouched. On Windows, operations save to History for Undo.",
        precautions="Existing files are never overwritten. Unexpected symlinks/NTFS junctions below your selected folder are refused. Keep backups of irreplaceable files.",
        article_id="gs-first-org",
    ),
    "analytics": ContextHelpEntry(
        screen_name="Storage Analytics",
        what_it_does="Analyzes top-level file sizes, categories, extensions, largest files, and modification-age buckets for any folder.",
        why_it_exists="To help you understand what takes up space before organizing or cleaning up.",
        how_to_use=(
            "Choose a folder with Browse... and click Analyze.",
            "Switch between Overview, Categories, Extensions, Largest Files, and Age Distribution tabs.",
            "Export CSV or JSON reports if you want to save the snapshot.",
        ),
        what_happens="Scanning is 100% read-only and offline. No files are moved, renamed, or deleted.",
        precautions="Only top-level files are counted, and sizes reflect logical byte length (st_size).",
        article_id="an-overview",
    ),
    "duplicates": ContextHelpEntry(
        screen_name="Duplicate Finder",
        what_it_does="Detects exact byte-for-byte duplicate files using streamed SHA-256 hashing across one or multiple folders (optional recursive scan).",
        why_it_exists="To safely reclaim wasted storage without risking permanent deletion or guessing by filename.",
        how_to_use=(
            "Add one or more folders (optionally check Include subfolders).",
            "Click Start Scan and inspect duplicate groups and Diagnostics.",
            "For single-folder non-recursive scans on Windows, check only extra copies in Pick and click Quarantine Selected.",
        ),
        what_happens="Scanning is strictly read-only. Quarantine moves checked copies into .file_organizer_quarantine\\<operation_id>\\ — nothing is permanently deleted.",
        precautions="At least one physically distinct copy must remain unselected per group. Always check Diagnostics if a scan is marked PARTIAL.",
        article_id="dup-overview",
    ),
    "history": ContextHelpEntry(
        screen_name="History & Undo",
        what_it_does="Lists past organization and quarantine operations stored locally and lets eligible Windows operations be reversed safely.",
        why_it_exists="To give you complete transparency and peace of mind after organizing or quarantining files.",
        how_to_use=(
            "Browse, search, or filter past operations.",
            "Select a row and click View Details (or double-click) to see every moved file.",
            "On Windows, select an Available operation and click Undo Selected to restore files.",
        ),
        what_happens="Undo writes a recovery journal first, verifies file identities, and moves files back without overwriting anything currently at the original path.",
        precautions="Persistent Undo is Windows-only. Do not delete history.undo_journal.json if a recovery banner appears.",
        article_id="uh-history",
    ),
    "profiles": ContextHelpEntry(
        screen_name="Organization Profiles",
        what_it_does="Saves reusable bundles of custom rules and custom category folders, with Import/Export JSON support.",
        why_it_exists="So you can switch effortlessly between Work, Study, and Personal organization setups without rebuilding rules.",
        how_to_use=(
            "Click + Starter Profiles or New Profile to get started.",
            "Select a profile and click Apply to activate its rules.",
            "Export any profile as JSON to share or back up.",
        ),
        what_happens="Applying a profile updates your active custom rules atomically. Importing never auto-activates a profile.",
        precautions="Any open Organize preview clears automatically when active rules change so stale plans never execute.",
        article_id="pr-profiles",
    ),
    "rules": ContextHelpEntry(
        screen_name="Custom Rules",
        what_it_does="Lets you define custom Include and Exclude rules (extension, filename, glob, hidden flag, size range) and custom category folders.",
        why_it_exists="To give you full control over how files are categorized or skipped without editing code.",
        how_to_use=(
            "Add rules using Add Rule or + Temp Exclusions, and reorder priorities with Move Up / Move Down.",
            "Switch to the Test Rule tab to check what rule matches any sample file before organizing.",
        ),
        what_happens="Exclusions (E#) run first, then Include rules (I#) by priority (lower first), then Built-in Defaults.",
        precautions="Double-check broad glob exclusions so important files aren't unintentionally skipped — Test Rule helps verify safely.",
        article_id="pr-rules",
    ),
    "help": ContextHelpEntry(
        screen_name="Help & Learn",
        what_it_does="Your complete built-in searchable guide covering every feature, workflow, privacy safeguard, troubleshooting tip, and glossary term.",
        why_it_exists="So anyone can understand and use File Organizer confidently — completely offline.",
        how_to_use=(
            "Type any word into Search, pick a category, or browse related article links.",
            "Use Back / Forward arrows to retrace articles, or click quick-action buttons to jump straight to a feature.",
        ),
        what_happens="Purely informational and offline — no network calls or file changes.",
        precautions="None — explore freely!",
        article_id="gs-welcome",
    ),
    "settings": ContextHelpEntry(
        screen_name="Settings",
        what_it_does="Manages persisted preferences: Theme (System/Light/Dark), Reduced Motion, Duplicate Handling default, Onboarding tour/checklist, and Last Folder.",
        why_it_exists="To let you tailor appearance, motion comfort, and defaults across restarts.",
        how_to_use=(
            "Change any radio button or toggle — preferences save atomically right away.",
            "Click Replay Quick Tour or Reset Checklist to revisit onboarding anytime.",
            "Click About File Organizer or Open Data Folder to inspect versions and logs.",
        ),
        what_happens="Changes write atomically to %LOCALAPPDATA%\\FileOrganizer\\settings\\settings.json.",
        precautions="Clearing saved folder does not delete any files on disk. Turning on Reduce Animations disables smooth UI transitions immediately.",
        article_id="set-all",
    ),
}


__all__ = [
    "CONTEXT_HELP",
    "HELP_ARTICLES",
    "HELP_CATEGORIES",
    "ContextHelpEntry",
    "HelpArticle",
    "HelpBlock",
    "get_article",
    "search_articles",
]
