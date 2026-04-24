### BookWalker JP matching logic  

This document explains the matching logic used in:  
`fetch_bwjp_metadata.py`  

This step retrieves metadata from BookWalker JP for JP records and applies conservative matching rules to avoid incorrect assignments. 

The matching process is designed to prioritize precision over aggressive recall. 

A record is only accepted when the candidate is strong enough under title, volume, publisher, and detail-page checks. Otherwise, it is left in `bwjp_missing.csv` for manual review.  

The most important matching modules are:  

#### 1. Query sequence  

Matching is attempted in ordered query rounds rather than relying on a single search string.  

The script queries BookWalker JP in ordered rounds using fields prepared in `metadata_query_input.csv`.  

The query sequence is:  
- `query_title_raw`  
- `query_title_normalized`  
- `query_title_publisher`  

These query forms are tried in order, and duplicate normalized queries are skipped automatically.  

This allows the workflow to begin from the closest title form first, while still providing a broader fallback query if earlier rounds do not return a strong candidate.  

#### 2. Title normalization  

Before comparing titles, the script normalizes several formatting differences that commonly appear across platforms, such as:  
- full-width and half-width spacing  
- decorative punctuation  
- bracket style differences  
- trailing promotional tags on BookWalker JP  
- general spacing differences  

BookWalker-specific tags such as `【最新刊】`, `【無料】`, `【期間限定無料】`, and similar suffix or prefix labels are removed before comparison.  

This allows visually equivalent titles to be compared more consistently even if the storefront title contains extra platform formatting.  

#### 3. Volume extraction  

The script extracts and compares volume-like tokens to avoid matching the wrong installment.  

Examples include:  
- `(1)` / `(01)`
- `第1巻`  
-  `vol.1` / `volume 1`  

If two titles appear similar but the extracted volume does not match, the candidate is strongly penalized or rejected.  

#### 4. Candidate ranking on the search page  

BookWalker JP search results are not accepted directly.  

Each returned candidate is scored using several signals, including:  
- normalized exact-title agreement  
- normalized-title agreement  
- title similarity after punctuation normalization  
- volume consistency  
- title-core agreement  
- whether the candidate title contains extra meaningful suffix text  

This stage is used to rank the search results and identify the strongest candidates for detail-page verification.  

Only the top-ranked candidates are checked further on the detail page.  

#### 5. Detail-page verification  

Top search candidates are then checked against the BookWalker JP detail page.  

The detail page provides structured fields that are more reliable than search-page text, including:  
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

A candidate is rescored using detail-page title agreement, volume agreement, publisher agreement, and query-source priority.  

This second-stage verification is the most important step before final acceptance.  

#### 6. Publisher-based verification  

Publisher is treated as a conservative confidence signal during detail-page scoring.  

If the input publisher and BookWalker JP detail-page publisher agree after normalization, confidence is increased. If publisher does not agree, the candidate is not always rejected immediately, but it loses an important source of confidence. This helps prevent unrelated books with similar titles from being matched together.  

#### 7. Query-source priority  

Not all query sources are treated equally.  

When detail-page scores are calculated, earlier and more direct title forms receive slightly higher priority.  

In practice, the query-source confidence order is:  
- `query_title_raw`  
- `query_title_normalized`  
- `query_title_publisher`  

This means a strong match from the raw prepared title is trusted more than a weaker fallback match found only through a broader query.  

#### 8. Early-stop rule  

If a candidate from `query_title_raw` is already strong enough on the detail page, the script stops early and accepts it without testing later query rounds.  

This happens when:  
- detail-page score reaches the early-stop threshold  
- no volume mismatch is present  

This reduces unnecessary additional searching while preserving conservative matching behavior.  

#### 9. Final candidate selection  

A candidate is accepted only if it remains the strongest option after all ranking and verification steps.  

In practice, this means:  
- the best candidate must have a sufficiently strong final detail-page score  
- candidates below the acceptance threshold are not forced  
- weak or ambiguous candidates are left for manual review  

The final match statuses are interpreted as follows:  

- `matched`  
  A candidate passed the acceptance threshold and is treated as a reliable automatic match.  

- `needs_review`  
  A candidate was found, but confidence was not strong enough for automatic acceptance.  

- `not_found`  
  No acceptable candidate was found.  

- `error`  
  A temporary request, session, or parsing failure prevented automatic resolution.  

#### 10. Missing policy  

If no candidate passes the conservative checks, the record is written to:  
`data/manual/bwjp_missing.csv`  

Typical reasons include:  
- no BookWalker JP result returned  
- weak title agreement  
- volume conflict  
- unresolved candidate ambiguity  
- temporary request or session failure  
- title structure that could not be confirmed safely from the detail page  

These cases are intentionally left for manual review rather than being matched aggressively.  

#### 11. Session and access requirement  

This workflow depends on authenticated browser session state stored in:  
`data/session/bwjp_storage_state.json`  

If restricted or mature-content titles need to appear in search results, browser preferences should be configured before saving storage state. Access to a Japanese IP may also be required depending on title visibility conditions.  

#### Practical interpretation  

In general:  
- exact or near-exact normalized title matches are the strongest  
- volume agreement is essential  
- publisher agreement is an important confidence signal  
- search-page ranking alone is not sufficient  
- detail-page verification is required before acceptance  
- unresolved weak or ambiguous candidates are intentionally sent to `bwjp_missing.csv`  