### Step 10. Correct TW titles using BookWalker TW bookshelf data  

#### What this step does  

This step corrects title corruption in the TW rows of `holdBooks_tagged_market.csv` by matching them against the titles captured from BookWalker TW bookshelf data.  

It keeps the original holdBooks-based table structure unchanged, preserves all existing `record_id` values, and only updates `title_raw` for rows where `market_guess = TW`.  

The corrected title is replaced with the corresponding title from BookWalker TW bookshelf data so that later metadata enrichment steps can use a cleaner and more reliable title string.  

#### Input files  

This step uses:  
`data/processed/holdBooks_tagged_market.csv`  
`data/processed/bwtw_bookcase_enriched.csv`  

#### How to run  

Run:  
`python scripts/correct_tw_titles_from_bwtw.py`  

#### Output files  

The script produces:  
`data/processed/holdBooks_tw_corrected.csv`  

If unresolved cases remain, it also produces:  
`data/manual/tw_title_unmatched.csv`  
`data/manual/tw_title_ambiguous.csv`  

A log file is also created:  
`logs/correct_tw_titles_from_bwtw.log`  

#### Output fields  

This step keeps the original holdBooks table length unchanged.  

For matched rows:  
- `title_raw` is replaced with the matched title from BookWalker TW  
- `title_original_holdbooks` is added to preserve the original title before correction  
- `match_method` is added to record how the correction was matched  

#### Important note  

This step is designed to improve title quality for later TW-side enrichment, especially searches against external sources such as Readmoo.  

Because the table structure and `record_id` values remain unchanged, later steps can continue using the corrected holdBooks table without breaking the original workflow. 

Detailed matching logic for TW title corrections is documented [here](tw_titles_matching_logic.md).  

[← Previous: Step 09. Enrich BookWalker TW detail pages](step_09_enrich_bwtw_detail.md) | [Next: Step 11. Build metadata query input →](step_11_build_metadata_query_input.md)  