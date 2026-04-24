### Step 08. Fetch BookWalker TW bookcase  

#### What this step does  

This step collects all books currently visible in the BookWalker TW personal bookshelf. It extracts the raw platform-side metadata directly from the logged-in account and creates the first BookWalker-TW-side metadata table for later detail enrichment.  

This step only captures bookshelf-visible metadata and does not yet query individual product detail pages.  

#### Input files  

This step uses:  
`data/processed/holdBooks_tagged_market.csv`  

This step can reuses:  
`data/session/bwtw_storage_state.json`  

If no valid login session exists, the script opens a browser window and requires manual login once.  

#### How to run  

Run: 
`python scripts/fetch_bwtw_bookcase.py`  

#### Output files  

The script produces:  
`data/raw/bwtw_bookcase_raw.csv`  
`data/raw/bwtw_bookcase_failed_pages.csv`  

Storage state is stored in:  
`data/session/bwtw_storage_state.json`

A log file is also created:  
`logs/fetch_bwtw_bookcase.log`  

#### Output fields  

The raw output contains:  
- `product_id`  
- `title_raw`  
- `author_raw`  
- `category_raw`  
- `publisher_raw`  
- `publish_date_raw`  
- `purchase_date_raw`  
- `cover_url`  
- `source_market`  

Where:  
- `product_id` = BookWalker TW internal product identifier  
- `category_raw` = category shown in bookshelf view  
- `cover_url` = normalized cover image URL using full-size image path  
- `source_market` = fixed as `TW`  

#### Login behavior  

If no valid storage state is found, the script opens BookWalker TW in a visible browser window. Manual login is required once. After login, the session is saved to `data/session/bwtw_storage_state.json`. This session file is reused in later runs until it expires.  

#### Important note  

This step only captures bookshelf-level metadata.  

Some fields remain incomplete at this stage, including:  
- price  
- full category hierarchy  
- series information  
- tags  

These are supplemented later through product detail page enrichment.  

[← Previous: Step 07. Tag market](step_07_tag_market.md) | [Next: Step 09. Enrich BookWalker TW detail pages →](step_09_enrich_bwtw_detail.md)  