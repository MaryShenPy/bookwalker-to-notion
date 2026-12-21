# BookWalker-to-Notion

> [!WARNING]
> **This project is deprecated.**
>
> Due to changes in BookWalker's website structure, the existing data extraction methods are no longer reliable.
>
> This repository is retained for historical and educational purposes and will no longer receive updates.

## Purpose

This project is designed to enrich metadata for personal ebook collections and build a clearer, more structured metadata layer before importing books into a personal library system such as Notion.

It is primarily designed for users who purchase both **BOOK☆WALKER TAIWAN** and **BOOK☆WALKER JAPAN** books under the same account.

It may also be useful for users who mainly purchase books from only one side, but the current workflow has been tested and refined around mixed TW + JP purchase records.

In the following sections:

* **BOOK☆WALKER JAPAN** is referred to as **BookWalker JP** (or **bwjp** in file and field names)
* **BOOK☆WALKER TAIWAN** is referred to as **BookWalker TW** (or **bwtw** in file and field names)

This project supplements metadata that is usually missing from exported purchase records, including:

* ISBN
* publisher information
* release date
* cover image
* category
* contributors
* series
* volume
* page count or word count
* platform-side metadata for ebook editions

---

## Main Data Sources

Depending on market and availability, metadata is retrieved from:

* BookWalker TW
* BookWalker JP
* Readmoo
* honto
* Apple Books API

Different sources serve different roles:

* **Readmoo** → TW-side ebook metadata
* **honto** → ISBN retrieval
* **Apple Books API** → JP cover supplementation

---

## Current Workflow Boundary

This project currently assumes:

* TW and JP purchases belong to the same account
* records marked as archived in BookWalker exports are excluded from downstream processing
* publisher tagging uses JP-first preference when publisher names appear in both TW and JP ecosystems

If a publisher appears in both TW and JP sources, current market tagging prioritizes **JP** unless manually corrected through alias mapping.

The current workflow has been tested mainly on:

* Japanese manga
* Japanese light novels
* translated Traditional Chinese editions

---

## Final Output

The final output is:

`data/final/notion_import_books.csv`

This CSV is designed for direct import into a Notion database.

Main output fields include:

* Title
* Subtitle
* Original Title
* Contributors
* Publisher
* Category
* Series
* Volume
* Purchase Date
* Publish Date
* Length
* Price
* Tags
* ISBN
* Cover Image
* Market

Field origins vary by market:

* TW metadata mainly comes from BookWalker TW + Readmoo
* JP metadata mainly comes from BookWalker JP + honto + Apple Books

Some fields such as **Volume**, **Series**, and **Original Title** rely partly on heuristic extraction and may still require manual review depending on title complexity.

---

## Pipeline Philosophy

Although `run_pipeline.py` groups multiple scripts into four command stages, this project remains semi-automated rather than fully unattended.

Some stages intentionally stop when manual review is required.

Typical cases include:

* unresolved publisher aliases
* unmatched metadata records
* ambiguous title correction
* missing external search results

When this happens, review files generated under:

`data/manual/`

before continuing.

---

## How to Run the Project

The full workflow from repository setup to final Notion import can be completed through the following sequence.

---

### 1. Clone the repository and prepare environment

Clone the project:

```bash
git clone https://github.com/MaryShenPy/bookwalker-to-notion.git
cd bookwalker-to-notion
```

Install dependencies:

```bash
pip install -r requirements.txt
playwright install chromium
```

Python 3.10 or above is recommended.

For underlying setup details, see:

* `docs/step_01_clone_and_install.md`

---

### 2. Start a new batch

Run:

```bash
python scripts/run_pipeline.py start_batch
```

This stage includes:

* backup and reset workspace
* prepare incremental input
* build publisher mapping
* market tagging

Before running:

* manually download latest `holdBooks.csv` from BookWalker archive
* place it into the expected input folder
* convert file encoding if necessary

If unresolved publishers are found, the pipeline writes:

`data/manual/publisher_alias_candidates.csv`

The current run stops here.

You should:

* review candidate rows
* add confirmed mappings into `data/manual/publisher_alias_manual.csv`

Then rerun:

```bash
python scripts/tag_market.py
```

Repeat until no unresolved publisher candidates remain.

For underlying script behavior and file-level details, see:

* `docs/step_02_backup_and_reset.md`
* `docs/step_03_download_holdbooks.md`
* `docs/step_04_convert_encoding.md`
* `docs/step_05_prepare_incremental.md`
* `docs/step_06_build_publisher_mapping.md`
* `docs/step_07_tag_market.md`

---

### 3. Run TW metadata pipeline

Run:

```bash
python scripts/run_pipeline.py run_tw_pipeline
```

This stage includes:

* fetch BookWalker TW bookshelf
* enrich TW detail pages
* correct TW titles
* build metadata query input
* fetch Readmoo metadata

Possible manual stops:

* failed TW detail fetch
* unresolved title corrections
* missing Readmoo matches

Manual files may appear under:

`data/manual/`

If needed, complete manual fixes before continuing.

For underlying script behavior and file-level details, see:

* `docs/step_08_fetch_bwtw_bookcase.md`
* `docs/step_09_enrich_bwtw_detail.md`
* `docs/step_10_correct_tw_titles.md`
* `docs/step_11_build_metadata_query_input.md`
* `docs/step_12_fetch_readmoo_metadata.md`
* `docs/step_13_manual_fix_readmoo_matches.md`

---

### 4. Run JP metadata pipeline

Run:

```bash
python scripts/run_pipeline.py run_jp_pipeline
```

This stage includes:

* fetch BookWalker JP metadata
* fetch honto metadata
* fetch JP cover images

Possible manual stops:

* unresolved BWJP matches
* unresolved honto matches
* unresolved cover matches

Manual fixes are handled step by step before rerunning the related script.

For underlying script behavior and file-level details, see:

* `docs/step_14_fetch_bwjp_metadata.md`
* `docs/step_15_manual_fix_bwjp_matches.md`
* `docs/step_16_fetch_honto_metadata.md`
* `docs/step_17_manual_fix_honto_matches.md`
* `docs/step_18_fetch_jp_book_covers.md`
* `docs/step_19_manual_fix_jp_book_covers_matches.md`

---

### 5. Build final import table

Run:

```bash
python scripts/run_pipeline.py run_final_export
```

This stage generates:

`data/final/notion_import_books.csv`

Before export, the script asks which JP price mode should be used:

* `1` = tax included
* `2` = tax excluded

For underlying script behavior and file-level details, see:

* `docs/step_20_build_notion_import_table.md`

---

### 6. Import into Notion

Create or open a Notion database.

Import:

`data/final/notion_import_books.csv`

Recommended property types:

* Title → title
* Contributors → text
* Tags → multi-select
* Volume → number
* Price → number
* Cover Image → files / URL handling depending on workflow

---

## Repository Structure

```text
bookwalker-to-notion/
├── scripts/
├── docs/
├── data/
│   ├── raw/
│   ├── processed/
│   ├── manual/
│   ├── final/
│   └── session/
├── logs/
├── requirements.txt
├── LICENSE
├── .gitignore
└── README.md
```

Runtime-generated files under:

* `data/processed/`
* `data/final/`
* `logs/`
* `data/session/`

are usually excluded by `.gitignore`.

---

## Limitations and Disclaimer

This project depends on external websites and public APIs.

Changes in:

* page layout
* search behavior
* authentication logic
* API response format

may affect whether scripts continue to work.

Metadata generated by scripts should always be treated as preliminary results and manually reviewed when accuracy matters.

---

## Development Note

Parts of this project were developed with AI-assisted coding support and then refined through repeated testing on real datasets.

Script behavior should always be validated against actual output rather than assumed to be universally correct.

---

## License

MIT License
