### Step 18. Fetch JP book covers for JP records  

#### What this step does  

This step queries **Apple Books through the iTunes Search API** for JP records prepared in `metadata_query_input.csv`, retrieves matched cover-page metadata, and enriches the JP records with cover-related fields.  

The workflow uses conservative matching rules to reduce false positives. It combines title normalization, volume checks, suffix handling, and auxiliary BookWalker JP metadata signals to improve candidate ranking while keeping ambiguous results out of the final enriched table.  

Records that cannot be matched confidently are not forced and are instead written to a manual review list.  

#### Input files  

This step uses:  
`data/processed/metadata_query_input.csv`  
`data/processed/bwjp_enriched.csv`  

#### How to run  

Run:  
`python scripts/fetch_jp_book_covers.py`  

#### Output files  

The script produces:  
`data/processed/jp_book_covers_enriched.csv`  

If unresolved cases remain, it also produces:  
`data/manual/jp_book_covers_missing.csv`  

Progress state is stored in:  
`data/session/jp_book_covers_progress.json`  

A log file is also created:  
`logs/fetch_jp_book_covers.log`  

#### Output fields  

For matched rows, the script writes the following cover fields into `jp_book_covers_enriched.csv`:  
- `record_id`  
- `cover_source`  
- `cover_search_term`  
- `cover_match_status`  
- `cover_detail_url`  
- `cover_product_id`  
- `cover_title`  
- `cover_url`  

For unresolved rows written to `jp_book_covers_missing.csv`, the script keeps manual-review helper fields, including:  
- `record_id`  
- `query_title_raw`  
- `publisher_canonical`  
- `cover_search_term`  
- `missing_reason`  
- `candidate_title`  
- `candidate_detail_url`  
- `candidate_product_id`  
- `candidate_cover_url`  
- `candidate_best_score`  

#### Important note  

This step intentionally keeps matching conservative.  

The script queries Apple Books using the prepared raw title field, expands the returned candidate pool, and then ranks candidates using normalized-title similarity, core-title similarity, volume agreement, suffix checks, and BookWalker JP-side category and series hints.  

Only candidates that pass the conservative auto-match rules are written into `jp_book_covers_enriched.csv`. Records that remain ambiguous, weakly matched, or platform-unavailable are left in `jp_book_covers_missing.csv` for manual review rather than being matched aggressively.  

This step is designed to build a trusted JP cover table, not merely a loose candidate list.  

#### Matching logic note  

The matching logic used here is broadly similar in spirit to the conservative ranking-and-verification approach used in `fetch_honto_metadata.py`, but with additional modifications for cover retrieval, larger candidate collection, and stronger use of BookWalker JP-side category and series hints.  

#### Candidate pool tuning  

The current Apple candidate-pool parameter is `APPLE_RESULT_LIMIT`, which is set to `50` in the script.  

For large long-running series with many released volumes, the most relevant volume may not always appear near the top of the returned Apple candidate list. In those cases, it can be reasonable to increase `APPLE_RESULT_LIMIT` further so that more candidates are collected before ranking. Increasing this limit may improve difficult series matching, but will also increase runtime and may introduce more noisy candidates for weak titles.  

#### Manual verification helper  

If you want to check whether a title is likely to be retrievable from Apple before adjusting the script or doing a manual fix, Ben Dodson's [iTunes Artwork Finder](https://bendodson.com/projects/itunes-artwork-finder/) can be a useful visual helper.  

The site states that it retrieves artwork directly from the iTunes Search API and provides a searchable web interface for Apple-side artwork lookup. When using this helper, make sure you choose **iBooks** as the media type and **Japan** as the storefront before searching.  

This helper is only a visual troubleshooting tool. The project workflow itself should still treat `fetch_jp_book_covers.py` and `manual_fix_jp_book_covers_matches.py` as the authoritative operational steps.  

#### Reference test result  

A reference run processed:  
- 453 queried JP records  
- 431 automatically matched records  
- 22 manual review records  

Approximate automatic match rate: **95.1%**  

Average throughput:  **~19 records per minute**  

[← Previous: Step 17. Manually fix unresolved Honto matches](step_17_manual_fix_honto_matches.md) | [Next: Step 19. Manual fix unresolved JP book cover matches →](step_19_manual_fix_jp_book_covers_matches.md)  