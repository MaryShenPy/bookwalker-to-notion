### Step 13. Manually fix unresolved Readmoo matches  

#### What this step does  

This step resolves remaining unmatched records left after Step 12 by manually supplying confirmed Readmoo detail-page URLs.  

It is designed for records that could not be matched automatically under the conservative matching rules used in `fetch_readmoo_metadata.py`, but where a correct Readmoo title can still be identified manually.  

Instead of running another keyword search, this step directly retrieves metadata from a manually confirmed Readmoo detail page and writes the result back into the existing enriched table.  

Matched records are inserted into `readmoo_enriched.csv` using the original `record_id`, and the corresponding unresolved row is removed from `readmoo_missing.csv`.  

#### Input files  

This step uses:  
`data/processed/readmoo_enriched.csv`  
`data/manual/readmoo_missing.csv`  

It also uses session state stored in:  
`data/session/readmoo_storage_state.json`  

#### How to run  

Run:  
`python scripts/manual_fix_readmoo_matches.py`  

#### Interactive workflow  

The script processes unresolved rows one by one from `readmoo_missing.csv`.  

For each record, it displays:  
- `record_id`  
- `title_raw`  
- `publisher_canonical`  

You may then input:  
- a confirmed Readmoo detail-page URL  
- `skip` to leave the record unchanged  
- `no luck` if no valid Readmoo title exists  
- `quit` to stop the session  

If a valid URL is provided, the script retrieves the detail-page metadata and shows the parsed result for confirmation before writing it into the enriched table.  

After all unresolved rows are processed, the script also allows additional manual correction by entering any existing `record_id` directly.  

This can be used when a record in `readmoo_enriched.csv` needs to be replaced manually even if it was not in the missing list.  

#### Output files  

The script updates:  
`data/processed/readmoo_enriched.csv`  

It also updates:  
`data/manual/readmoo_missing.csv`  

If all unresolved rows are processed and no missing records remain, `readmoo_missing.csv` is deleted automatically.  

A log file is also created:  
`logs/manual_fix_readmoo_matches.log`  

#### Output fields  

For manually confirmed matches, the same Readmoo metadata fields used in Step 12 are written into `readmoo_enriched.csv`.  

#### Important note  

This step is intended for cases where manual confirmation is available and a direct Readmoo URL can be trusted. Records that genuinely do not exist on Readmoo should remain unresolved rather than being forced into incorrect matches.  

#### Reference test result  

A reference manual session processed:  
- 117 unresolved records from Step 12  
- 112 manually confirmed records  
- 5 records remained unmatched  

Final overall matched records after Step 12 + Step 13:  
- 2,368 / 2,373 records  

Final overall match rate: **99.8%**  

The remaining unmatched records were confirmed to be platform-unavailable cases rather than matching failures.  

[← Previous: Step 12. Fetch Readmoo metadata for TW records](step_12_fetch_readmoo_metadata.md) | [Next: Step 14. Fetch BookWalker JP metadata →](step_14_fetch_bwjp_metadata.md)