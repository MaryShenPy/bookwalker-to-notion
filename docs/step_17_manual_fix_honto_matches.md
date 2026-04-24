### Step 17. Manual fix unresolved Honto matches  

#### What this step does  

This step resolves unmatched records left after Step 16 by manually supplying confirmed Honto detail-page URLs.  

It is designed for records that could not be matched automatically under the conservative matching rules used in `fetch_honto_metadata.py`, but where a correct Honto title can still be identified manually.  

Instead of running another keyword search, this step directly retrieves metadata from a manually confirmed Honto detail page and writes the result back into the existing enriched table.  

Matched records are inserted into `honto_enriched.csv` using the original `record_id`, and the corresponding unresolved row is removed from `honto_missing.csv`.  

#### Input files  

This step uses:  
`data/processed/honto_enriched.csv`  
`data/manual/honto_missing.csv`  

#### How to run  

Run:  
`python scripts/manual_fix_honto_matches.py`  

#### Interactive workflow  

The script processes unresolved rows one by one from `honto_missing.csv`.  

For each record, it displays:  
- `record_id`  
- `title_raw`  
- `publisher_canonical`  

You may then input:  
- a confirmed Honto detail-page URL  
- `skip` to leave the record unchanged  
- `no luck` if no valid Honto title exists  
- `quit` to stop the session  

If a valid URL is provided, the script retrieves the detail-page metadata and shows the parsed result for confirmation before writing it into the enriched table.  

After all unresolved rows are processed, the script also allows additional manual correction by entering `record_id` directly.  

This can be used when a record in `honto_enriched.csv` needs to be replaced manually even if it was not in the missing list.  

#### Output files  

The script updates:  
`data/processed/honto_enriched.csv`  

It also updates:  
`data/manual/honto_missing.csv`  

If all unresolved rows are processed and no missing records remain, `honto_missing.csv` is deleted automatically.  

A log file is also created:  
`logs/manual_fix_honto_matches.log`  

#### Output fields  

For manually confirmed matches, the same Honto metadata fields used in Step 16 are written into `honto_enriched.csv`.  

#### Important note  

This step is intended for cases where manual confirmation is available and a direct Honto URL can be trusted.  

Records that genuinely do not exist on Honto, or cannot be safely confirmed, should remain unresolved rather than being forced into incorrect matches.  

Parsed detail metadata is shown before confirmation so that incorrect replacements can be avoided.  

The script writes results progressively after each confirmed record. You may stop and resume later without losing previously confirmed matches.  

#### Reference test result  

A reference manual session processed:  
- 22 unresolved records from Step 16  
- 22 manually confirmed records  
- 0 records remained unmatched  

Final overall matched records after Step 16 + Step 17:  
- 453 / 453 records  

Final overall match rate: **100%**  

[← Previous: Step 16. Fetch Honto metadata for JP records](step_16_fetch_honto_metadata.md) | [Next: Step 18. Fetch JP book covers for JP records →](step_18_fetch_jp_book_covers.md)  