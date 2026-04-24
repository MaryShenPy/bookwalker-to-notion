### Step 14. Fetch BookWalker JP metadata for JP records  

#### What this step does  

This step queries BookWalker JP for records prepared in `metadata_query_input.csv`, retrieves structured metadata from matched detail pages, and enriches the JP records with BookWalker JP-side bibliographic fields.  

The workflow uses conservative matching rules to reduce false positives. Records that cannot be matched confidently are not forced and are instead written to a manual review list.  

#### Input files  

This step uses:  
`data/processed/metadata_query_input.csv`  

#### How to run  

Run:  
`python scripts/fetch_bwjp_metadata.py`  

#### Output files  

The script produces:  
`data/processed/bwjp_enriched.csv`  

If unresolved cases remain, it also produces:  
`data/manual/bwjp_missing.csv`  

Progress state is stored in:  
`data/session/bwjp_progress.json`  

Session state is stored in:  
`data/session/bwjp_storage_state.json`  

A log file is also created:  
`logs/fetch_bwjp_metadata.log`  

#### Output fields  

For matched rows, the script writes the following BookWalker JP metadata fields into `bwjp_enriched.csv`:  
- `record_id`  
- `bwjp_search_term`  
- `bwjp_match_status`  
- `bwjp_detail_url`  
- `bwjp_product_id`  
- `bwjp_title`  
- `bwjp_series`  
- `bwjp_authors`  
- `bwjp_label`  
- `bwjp_publisher`  
- `bwjp_category`  
- `bwjp_tags`  
- `bwjp_release_date`  
- `bwjp_base_publication_date`  
- `bwjp_page_count`  
- `bwjp_price_tax_included`  
- `bwjp_price_tax_excluded`  
- `bwjp_cover_url`  

#### Important note  

This step intentionally keeps matching conservative.  

The script tries multiple prepared query forms from `metadata_query_input.csv`, ranks search-page candidates, and then verifies them again using the BookWalker JP detail page.  

Records with weak title agreement, unclear candidate structure, or unresolved ambiguity are left in `bwjp_missing.csv` for manual review rather than being matched aggressively.  

If restricted or mature-content titles need to appear in search results, browser preferences should be configured before saving storage state. Access to a Japanese IP may also be required depending on title visibility conditions.  

Detail matching logic for BookWalker JP metadata retrieval is documented [here](bwjp_matching_logic.md).  

#### Reference test result  

A reference run processed: 
- 453 queried JP records  
- 452 automatically matched records  
- 1 manual review record  

Approximate automatic match rate: **99.8%**  

Reference runtime: **40 minutes**  
Average throughput: **~11 records per minute** 

[← Previous: Step 13. Manually fix unresolved Readmoo matches](step_13_manual_fix_readmoo_matches.md) | [Next: Step 15. Manually fix unresolved BookWalker JP matches →](step_15_manual_fix_bwjp_matches.md)  