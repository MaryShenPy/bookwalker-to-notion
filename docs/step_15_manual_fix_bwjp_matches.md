### Step 15. Manually fix unresolved BookWalker JP matches  

#### What this step does  

This step resolves unmatched records left after Step 14 by manually supplying confirmed BookWalker JP detail-page URLs.  

It is designed for records that could not be matched automatically under the conservative matching rules used in `fetch_bwjp_metadata.py`, but where a correct BookWalker JP title can still be identified manually.  

Instead of running another keyword search, this step directly retrieves metadata from a manually confirmed BookWalker JP detail page and writes the result back into the existing enriched table.  

Matched records are inserted into `bwjp_enriched.csv` using the original `record_id`, and the corresponding unresolved row is removed from `bwjp_missing.csv`.  

#### Input files  

This step uses:  
`data/processed/bwjp_enriched.csv`  
`data/manual/bwjp_missing.csv`  

Session state is stored in:  
`data/session/bwjp_storage_state.json`  

#### How to run  

Run:  
`python scripts/manual_fix_bwjp_matches.py`  

#### Interactive workflow  

The script processes unresolved rows one by one from `bwjp_missing.csv`.  

For each row, it displays:  
- `record_id`  
- `title_raw`  
- `publisher_canonical`  

You may then input:  
- a confirmed BookWalker JP detail-page URL  
- `skip` to leave the record unchanged  
- `no luck` if no valid BookWalker JP title exists  
- `quit` to stop the session  

If a valid URL is provided, the script retrieves the detail-page metadata and shows the parsed result for confirmation before writing it into the enriched table.  

After all unresolved rows are processed, the script also allows additional manual correction by entering an existing `record_id` directly.  

This can be used when a record in `bwjp_enriched.csv` needs to be replaced manually even if it was not in the missing list.  

#### Output files  

The script updates:  
`data/processed/bwjp_enriched.csv`  

It also updates:  
`data/manual/bwjp_missing.csv`  

If all unresolved rows are processed and no missing records remain, `bwjp_missing.csv` is deleted automatically.  

A log file is also created:  
`logs/manual_fix_bwjp_matches.log`  

#### Output fields  

For manually confirmed matches, the same BookWalker JP metadata fields used in Step 14 are written into `bwjp_enriched.csv`.  

#### Important note  

This step is intended for cases where manual confirmation is available and a direct BookWalker JP URL can be trusted.  

Records that genuinely do not exist in BookWalker JP, or cannot be safely confirmed, should remain unresolved rather than being forced into incorrect matches.  

The script writes results progressively after each confirmed record. You may stop and resume later without losing previously confirmed matches.  

#### Reference test result  

A reference manual session processed:  
- 1 unresolved records from Step 14  
- 1 manually confirmed records  
- 0 records remained unmatched  

Final overall matched records after Step 14 + Step 15:  
- 453 / 453 records  

Final overall match rate: **100%**  

[← Previous: Step 14. Fetch BookWalker JP metadata for JP records](step_14_fetch_bwjp_metadata.md) | [Next: Step 16. Fetch Honto metadata →](step_16_fetch_honto_metadata.md)  