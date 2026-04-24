### Step 11. Build metadata query input  

#### What this step does  

This step prepares a query-ready metadata table for later external-source lookup.  

It does not query any external source by itself. Instead, it standardizes title strings, preserves validation fields, and generates several query variants that can be used in later metadata enrichment steps.  

This step is intended to improve both recall and later validation quality when querying sources such as Readmoo or other public metadata platforms.  

#### Input files  

This step uses:  
`data/processed/holdBooks_tw_corrected.csv`  
`data/processed/bwtw_bookcase_enriched.csv`  

#### How to run  

Run:  
`python scripts/build_metadata_query_input.py`  

#### Output files  

The script produces:  
`data/processed/metadata_query_input.csv`  

A log file is also created:  
`logs/build_metadata_query_input.log`  

#### Output fields  

The output contains:  
- `record_id`  
- `title_raw`  
- `title_normalized`  
- `publisher_canonical`  
- `market_guess`  
- `category_raw`  
- `category_main`  
- `query_title_raw`  
- `query_title_normalized`  
- `query_title_publisher`  
- `normalization_notes`  

Where:  
- `title_raw` = the working title carried forward from the corrected holdBooks table  
- `title_normalized` = a normalized version of the title  
- `category_raw` = full category string, including second-level category when available  
- `category_main` = first-level category extracted from `category_raw`  
- `query_title_raw` = original title query candidate  
- `query_title_normalized` = normalized title query candidate  
- `query_title_publisher` = normalized title combined with canonical publisher as a stricter query candidate  
- `normalization notes` = notes describing which normalization rules were applied  

#### Important note  

Some title-normalization rules in this step are intentionally heuristic.  

For example. lists such as version-related keywords, bracket-preservation keywords, and promotional bracket-removal patterns were developed based on the characteristics of the developer's book list.  

These rules are useful for improving query quality in this project, but they may not generalize perfectly to every personal library.  

If another user works with a different collection, these keyword lists and normalization rules may need to be reviewed and adjusted to fit their own titles and edition patterns.  

[← Previous: Step 10. Correct TW titles using BookWalker TW bookshelf data](step_10_correct_tw_titles.md) | [Next: Step 12. Fetch Readmoo metadata →](step_12_fetch_readmoo_metadata.md)  