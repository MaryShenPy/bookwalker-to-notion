### Step 19. Manual fix unresolved JP book cover matches  

#### What this step does  

This step resolves remaining unmatched or manually reviewable records left after Step 18 by manually supplying a confirmed cover source.  

It is designed for records that could not be matched automatically under the conservative rules used in `fetch_jp_book_covers.py`, but where a correct cover can still be confirmed manually.  

Instead of running another keyword search, this step writes a manually confirmed cover record back into the existing enriched table.  

Confirmed records are inserted into `jp_book_covers_enriched.csv` using the original `record_id`, and the corresponding unresolved row is removed from `jp_book_covers_missing.csv`.  

#### Input files  

This step uses:  
`data/processed/jp_book_covers_enriched.csv`  
`data/manual/jp_book_covers_missing.csv`  

#### How to run  

Run:  
`python scripts/manual_fix_jp_book_covers_matches.py`  

#### Interactive workflow  

The script processes unresolved rows one by one from `jp_book_covers_missing.csv`.  

For each unresolved row, it displays:  
- `record_id`  
- `query_title_raw`  

You may then input one of the following:  
- an **Apple Books product ID**  
- an **Amazon ASIN**  
- a direct **image URL**  
- `skip` to leave the record unchanged  
- `quit` to stop the session  

If an Apple Books product ID is provided, the script uses the Apple lookup API to resolve the corresponding Apple cover URL before showing the parsed result for confirmation.  

If an Amazon ASIN is provided, the script generates the standard Amazon cover image URL automatically.  

If a direct image URL is provided, the script writes that URL directly as the confirmed cover.  

Before any record is written, the script shows the resolved cover fields for confirmation. After confirmation, the result is written into `jp_book_covers_enriched.csv`, and the corresponding unresolved row is removed from `jp_book_covers_missing.csv`.  

After all unresolved rows are processed, the script also allows additional manual correction by entering any existing `record_id` directly. This can be used when a record already present in `jp_book_covers_enriched.csv` needs to be replaced manually even if it is no longer in the missing list.  

#### Output files  

The script updates:  
`data/processed/jp_book_covers_enriched.csv`  

It also updates:  
`data/manual/jp_book_covers_missing.csv`  

If all unresolved rows are processed and no missing records remain, `jp_book_covers_missing.csv` is deleted automatically.  

A log file is also created:  
`logs/manual_fix_jp_book_covers_matches.log`  

#### Output fields  

For manually confirmed matches, the same cover fields used in Step 18 are written into `jp_book_covers_enriched.csv`.  

#### Important note  

In addition to the Itunes Search API and Amazon, there are many other reliable ways to retrieve high-resolution book covers, including Google Books APIs, Rakuten Books APIs, and Calibre plug-ins.  

These sources are no included in either `fetch_jp_book_covers.py` or `manual_fix_jp_book_covers_matches.py`, because they may require additional setup before use (for example, obtaining an API key or installing Calibre), and may also be subject to daily query limits.  

However, they are generally considered reliable sources for bulk cover retrieval, so users who wish to extend the fetching and matching strategy may freely integrate them into the scripts.  

The script writes results progressively after each confirmed record. You may stop and resume later without losing previously confirmed matches.  

#### Reference test result  

A reference manual session processed:  
- 22 unresolved records from Step 18  
- 22 manually confirmed records, using Apple IDs, Amazon ASINs, or direct image URLs    
- 0 records remained unmatched  

Final overall matched records after Step 18 + Step 19:  
- 453 / 453 records  

Final overall match rate: **100%**  

[← Previous: Step 18. Fetch JP book covers for JP records](step_18_fetch_jp_book_covers.md) | [Next: Step 20 Build final Notion import table →](step_20_build_notion_import_table.md)  