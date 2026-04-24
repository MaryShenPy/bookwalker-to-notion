### Step 12. Fetch Readmoo metadata for TW records  

#### What this step does  

This step queries **Readmoo** for Taiwan-market records prepared in `metadata_query_input.csv`, retrieves structured metadata from matched detail pages, and enriches the TW records with external bibliographic fields.  

The workflow uses conservative matching rules to reduce false positives. Records that cannot be matched confidently are not forced and are instead written to a manual review list.  

#### Input files  

This step uses:  
`data/processed/metadata_query_input.csv`  

#### How to run  

Run:  
`python scripts/fetch_readmoo_metadata.py`  

#### Output files  

The script produces:  
`data/processed/readmoo_enriched.csv`  

If unresolved cases remain, it also produces:  
`data/manual/readmoo_missing.csv`  

Progress state is stored in:  
`data/session/readmoo_progress.json`  

Storage state is stored in:  
`data/session/readmoo_storage_state.json`  

A log file is also created:  
`logs/fetch_readmoo_metadata.log`  

#### Output fields  

For matched rows, the script add metadata retrieved from Readmoo, including:  
- `matched_url`  
- `matched_readmoo_id`  
- `readmoo_title`  
- `readmoo_subtitle`  
- `readmoo_original_title`  
- `readmoo_contributors`
- `readmoo_publisher`  
- `readmoo_publish_date`  
- `readmoo_product_format`  
- `readmoo_isbn`  
- `readmoo_eisbn`  
- `readmoo_word_count`  
- `readmoo_page_count`  
- `readmoo_category_path`  

#### Important note  

This step intentionally keeps matching conservative.  

Titles with platform differences, unavailable editions, copyright-expired titles, or ambiguous candidate structures are left in `readmoo_missing.csv` for manual review rather than being matched aggressively.  

Detailed matching logic for Readmoo metadata retrieval is documented [here](readmoo_matching_logic.md).  

#### Reference test result  

A reference run processed: 
- 2,373 queried TW records  
- 2,256 automatically matched records  
- 117 manual review records  

Approximate automatic match rate: **95.1%**  

Reference runtime: **180 minutes**  
Average throughput: **~13 records per minute**  

[← Previous: Step 11. Build metadata query input](step_11_build_metadata_query_input.md) | [Next: Step 13. Manually fix unresolved Readmoo matches →](step_13_manual_fix_readmoo_matches.md)  