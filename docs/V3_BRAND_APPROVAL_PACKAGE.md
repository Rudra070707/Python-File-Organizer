# v3.0 Product Brand Approval Package

**Status:** **B-7 OPTION 3 OWNER-APPROVED FOR INITIAL FREE MIT `v3.0.0` — NO LEGAL TRADEMARK CLEARANCE CLAIMED**

- **Approved Product Name:** `Python File Organizer` (short name: `File Organizer`)
- **Approved Publisher:** `Rudra Bandekar`
- **Approved Policy:** Retain existing product identity with Python Software Foundation (PSF) trademark attribution and non-endorsement notice (`TRADEMARK_NOTICE` in `src/brand.py`, `AboutDialog`, `README.md`, `SECURITY.md`). Do not purchase a domain or rename compatibility-locked identifiers.
- **Commercial / Store Trigger:** Any commercial use of `"Python"` in a product name requires prior written PSF approval (`https://www.python.org/psf/trademarks/`). Revisit Option 2 (distinctive rebrand after live IP India / WIPO / USPTO / EUIPO clearance) before monetizing or submitting to Microsoft Store.

---

## 1. Historical Screening Record (34 Candidates — Retained for Future Reference)

Previously disqualified due to software/package/product/trademark collisions:
- **Ordinex** — overlapping software-name collisions.
- **FoldKeep** — existing PyPI package (`foldkeep`) + App Store game.
- **VaultSort** — existing commercial desktop file-management product.
- **FileHarbor** — existing file-related products + Indian trademark record.

Top-3 lower-conflict shortlist (prior web/GitHub/PyPI/npm screening only — **not** legal clearance):

| Rank | Candidate | Notes / Residual Caution |
|---:|---|---|
| 1 | **Balework** *(provisional preference)* | Subtitle candidate: *Offline File Organizer*. No exact software/PyPI collision seen in initial screening. Live trademark registries NOT queried. |
| 2 | **Aldrow** | Phonetic similarity caution vs *Aldro*. |
| 3 | **Lornik** | Phonetic similarity caution vs *Lornix* / *Lornic* (pharma). |

---

## 2. Compatibility-Locked Identifiers (Do NOT Rename Without Migration)

Changing public branding in `src/brand.py` must **not** rename these identifiers unless a tested migration ships:
- `APP_DATA_DIR_NAME = "FileOrganizer"` (`%LOCALAPPDATA%\FileOrganizer\`)
- `LOG_FILE_NAME = "file-organizer.log"`
- `QUARANTINE_DIR_NAME = ".file_organizer_quarantine"`
- `MUTEX_PREFIX = "Global\\PythonFileOrganizer"`
- `EXPORT_FORMAT = "python-file-organizer-export"`
- Fixed Inno Setup `AppId` GUID in `packaging/installer.iss`: `{{8C3A7E4B-5D21-4E69-9A14-2B8F6C0D7E52}`

---

## 3. Required External Clearance Steps Before Finalizing Any Name

Live official registry checks could not be performed offline/in sandbox. Complete these manually (or via trademark counsel) before renaming:

1. **IP India Trademark Public Search** (Class 9 — downloadable desktop software; Class 42 — related software services), exact + phonetic + prefix/suffix variants.
2. **WIPO Global Brand Database** (international Class 9 / 42).
3. **USPTO Trademark Search** (US Class 9 / 42).
4. **EUIPO eSearch Plus** (EU Class 9 / 42).
5. **Domain & Store checks:** live WHOIS/registrar availability (`.com`, `.app`, `.dev`, `.org`), Microsoft Store, GitHub org/repo handle, PyPI, npm.
6. **Final sign-off:** Update only `src/brand.py` public display constants, `packaging/version_info.txt`, `packaging/installer.iss` defines, screenshots, and release docs after written user approval.
