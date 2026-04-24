### Step 20. Build final Notion import table  

#### What this step does  

This step combines all previously enriched metadata into one final table ready for direct import into Notion.  

It uses `holdBooks_tw_corrected.csv` as the core record table and merges additional metadata from TW and JP enrichment outputs according to market type.  

The final output is written as a clean import-ready CSV with unified field names and normalized display formats.  

#### Input files  

This step uses:  
`data/processed/holdBooks_tw_corrected.csv`  
`data/processed/bwtw_bookcase_enriched.csv`  
`data/processed/readmoo_enriched.csv`  
`data/processed/bwjp_enriched.csv`  
`data/processed/honto_enriched.csv`  
`data/processed/jp_book_covers_enriched.csv`  

#### How to run  

Run:  
`python scripts/build_notion_import_table.py`  

#### Interactive option  

Before export, the script asks which JP price mode should be used:  
- `1` = tax included  
- `2` = tax excluded  

#### Merge logic  

`holdBooks_tw_corrected.csv` provides the base records and stable keys:  
- `record_id`  
- `title_raw`  
- `purchase_date`  
- `market_guess`  
- `publisher_canonical`  

TW and JP records are then enriched differently according to `market_guess`.  

#### TW records  

For `market_guess = TW`:  

- BookWalker TW data is matched by `title_raw`  
- Readmoo data is matched by `record_id`  

Fields are taken from:  

From `bwtw_bookcase_enriched.csv`:  
- category  
- publish date  
- purchase date  
- cover image  
- price  
- series  
- tags  

From `readmoo_enriched.csv`:  
- title  
- subtitle  
- original title  
- contributors  
- ISBN  
- length  
- category supplement  

For TW records, `title` is taken from `readmoo_title` when available, and falls back to `title_raw` if Readmoo title is missing.  

#### JP records  

For `market_guess = JP`:  
- all enrichment sources are matched by `record_id`  

Fields are taken from:  

From `bwjp_enriched.csv`:  
- series  
- contributors  
- category  
- tags  
- publish date  
- page count  
- price  

From `honto_enriched.csv`:  
- ISBN  

From `jp_book_covers_enriched.csv`:  
- cover image  

#### Output file  

The script writes:  
`data/final/notion_import_books.csv`  

A log file is also created:  
`logs/build_notion_import_table.log`  

#### Output fields  

The final CSV contains:  
- Title  
- Subtitle  
- Original Title  
- Contributors  
- Publisher  
- Category  
- Series  
- Volume  
- Purchase Date  
- Publish Date  
- Length  
- Price  
- Tags  
- ISBN  
- Cover Image  
- Market  

#### Normalization rules  

Before writing output, several formatting rules are applied:  
- all dates are normalized to `YYYY/MM/DD`  
- length is written as either `xxx words` or `xxx pages`  
- price is exported as numeric value only, without currency prefix  
- tags are exported as comma-separated values so they can be imported as multi-select options in Notion  
- volume is exported as a numeric helper field for sorting; when no clear volume marker is detected, the script defaults it to `1`  
- record identifiers are not included in final export  

#### Volume note  

`Volume` is intended as a practical helper field for sorting and basic series ordering in Notion.  

It is generated from title- and series-based heuristics rather than from a separately validated metadata source. Because of that, it should be treated as a convenient placeholder field rather than a strictly verified bibliographic value. Some edge cases may still remain unmatched or imperfectly interpreted.  

[← Previous: Step 19. Manual fix unresolved JP book cover matches](step_19_manual_fix_jp_book_covers_matches.md) | [End of workflow]  