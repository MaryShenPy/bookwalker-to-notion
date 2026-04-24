### Step 09. Enrich BookWalker TW detail pages  

#### What this step does  

This step enriches the raw BookWalker TW bookshelf export by visiting each product detail page using its `product_id`.  

It supplements metadata that is not reliably available from bookshelf view alone, including:  
- price  
- full category hierarchy  
- series information  
- tags  

The result is a more complete BookWalker-TW-side metadata table for later matching and import.  

#### Input files  

This step uses:  
`data/raw/bwtw_bookcase_raw.csv`  

#### How to run  

Run:  
`python scripts/enrich_bwtw_detail.py`  

#### Output files  

The script produces:  
`data/processed/bwtw_bookcase_enriched.csv`  
`data/processed/bwtw_detail_failed.csv`  
`data/session/bwtw_detail_progress.json`  

A log file is also created:  
`logs/enrich_bwtw_detail.log`  

#### Output fields  

The enriched output contains:  
- `product_id`  
- `title_raw`  
- `author_raw`  
- `category_raw`  
- `publisher_raw`  
- `publish_date_raw`  
- `cover_url`  
- `price`  
- `series_name`  
- `tags_raw`  
- `source_market`  

Where:  
- `category_raw` = category hierarchy from the product detail page, formatted like `漫畫 > 青年漫畫`  
- `series_name` = series name shown on the product detail page  
- `tags_raw` = semicolon-separated tag list from the product detail page  

#### Progress and resume behavior  

This step supports resume through:  
`data/session/bwtw_detail_progress.json`  

The script records progress using `product_id` so interrupted runs can continue without restarting from the beginning.  

#### Important note  

The `cover_url` is normalized to use full-size image path rather than the `_1` thumbnail-style variant.  

The resulting `bwtw_bookcase_enriched.csv` can then be matched against the TW rows from `holdBooks_tagged_market.csv`  

[← Previous: Step 08. Fetch BookWalker TW bookcase](step_08_fetch_bwtw_bookcase.md) | [Next: Step 10. Correct TW titles →](step_10_correct_tw_titles.md)  