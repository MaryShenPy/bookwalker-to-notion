### Step 16. Fetch Honto metadata for JP records  

#### What this step does  

This step queries **Honto** for JP records prepared in `metadata_query_input.csv`, retrieves ISBN metadata from matched detail pages, and enriches the JP records with Honto-side identifier fields.  

The workflow uses conservative matching rules to reduce false positives. Records that cannot be matched confidently are not forced and are instead written to a manual review list.  

This step is intentionally lightweight. Unlike the Readmoo and BookWalker JP enrichment steps, Honto is used here mainly as a supplementary metadata source for ISBN retrieval.  

#### Input files  

This step uses:  
`data/processed/metadata_query_input.csv`  

#### How to run  

Run:  
`python scripts/fetch_honto_metadata.py`  

#### Output files  

The script produces:  
`data/processed/honto_enriched.csv`  

If unresolved cases remain, it also produces:  
`data/manual/honto_missing.csv`  

Progress state is stored in:  
`data/session/honto_progress.json`  

A log file is also created:  
`logs/fetch_honto_metadata.log`  

#### Output fields  

For matched rows, the script writes the following Honto metadata fields into `honto_enriched.csv`:  
- `record_id`  
- `honto_search_term`  
- `honto_match_status`  
- `honto_detail_url`  
- `honto_product_id`  
- `honto_isbn`  

#### Important note  

This step intentionally keeps matching conservative.  

The script queries Honto using prepared title fields from `metadata_query_input.csv`, ranks search-page candidates, and then verifies them again using the Honto detail page.  

If the Honto search request redirects directly to a detail page, the script detects that structure and treats it as a direct candidate instead of forcing search-result parsing.  

Records with weak title agreement, volume conflict, unclear candidate structure, or unresolved ambiguity are left in `honto_missing.csv` for manual review rather than being matched aggressively.  

This step is intended primarily to supplement ISBN metadata. It does not attempt to build a full bibliographic metadata table from Honto.  

Detailed matching logic for Honto metadata retrieval is documented [here](honto_matching_logic.md).  

#### Reference test result  

A reference run processed:  
- 453 queried JP records  
- 431 automatically matched records  
- 22 manual review records  

Approximate automatic match rate: **95.1%**  

Reference runtime: **26 minutes**  
Average throughput: **~17 records per minute**  

[← Previous: Step 15. Manually fix unresolved BookWalker JP matches](step_15_manual_fix_bwjp_matches.md) | [Next: Step 17. Manually fix unresolved Honto matches →](step_17_manual_fix_honto_matches.md)  