### Honto matching logic  

This document explains the matching logic used in:  
`fetch_honto_metadata.py`  

This step retrieves ISBN metadata from Honto for JP records and applies conservative matching rules to avoid incorrect assignments.  

The matching process is designed to prioritize precision over aggressive recall.  

A record is only accepted when the candidate is strong enough under title, volume, publisher, and detail-page checks. Otherwise, it is left in `honto_missing.csv` for manual review.  

The most important matching modules are:  

#### 1. Query sequence  

Matching is attempted in ordered query rounds rather than relying on a single search string. The script queries Honto in ordered rounds using fields prepared in `metadata_query_input.csv`.  

The query sequence is:  
- `query_title_raw`  
- `query_title_normalized`  

Duplicate normalized queries are skipped automatically.  

This allows the workflow to begin from the closest title form first, while still providing a broader fallback query if the first round does not return a strong candidate.  

#### 2. Title normalization  

Before comparing titles, the script normalizes several formatting differences that commonly appear across platforms, such as:  
- full-width and half-width spacing  
- decorative punctuation  
- bracket style differences  
- spacing around separators  
- general punctuation differences  

This normalization allows visually equivalent titles to be compared more consistently even when storefront formatting differs slightly.  

#### 3. Volume extraction  

The script extracts and compares volume-like tokens to avoid matching the wrong installment.  

If two titles appear similar but the extracted volumes do not match, the candidate is strongly penalized or rejected.  

#### 4. Search-page candidate ranking  

Honto search results are not accepted directly.  

Each returned candidate is scored using several signals, including:  
- normalized exact-title agreement  
- normalized-title similarity  
- title-core agreement  
- title-core containment  
- volume consistency  
- publisher agreement  

This stage is used to rank search results and identify the strongest candidates for detail-page verification.  

Only the top-ranked candidates are checked further on the detail page.  

#### 5. Direct detail-page detection  

Some Honto searches redirect directly to a detail page instead of returning a normal search-result page.  

When this happens, the script detects the detail-page structure automatically and treats the redirected page as a direct candidate.  

This avoids unnecessary search-result parsing when Honto already resolves the query directly to a unique title.  

#### 6. Detail-page verification  

Top candidates are then checked against the Honto detail page.  

The detail page provides structured fields that are more reliable than search-page text, including:  
- `honto_detail_url`  
- `honto_product_id`  
- `honto_isbn`  

The script also rechecks detail-page title agreement and publisher agreement before final acceptance.  

A candidate receives additional confidence when:  
- ISBN is present  
- detail-page title remains highly consistent  
- publisher agreement is preserved  

This second-stage verification is the most important step before final acceptance.  

#### 7. ISBN as confidence signal  

ISBN itself is not only treated as output metadata, but also as an additional confidence signal during final scoring.  

If a detail page contains a valid ISBN, confidence increases because the page is more likely to represent a complete bibliographic record rather than an incomplete storefront entry.  

Titles without ISBN are not automatically rejected, but they are scored more conservatively.  

For books that exist only as digital editions, an ISBN may not always be available.   

#### 8. Final candidate selection  

A candidate is accepted only if it remains the strongest option after all ranking and detail-page verification steps.  

In practice, this means:  
- the best candidate must reach the final score threshold  
- the score gap to the second candidate must also be sufficient  
- weak or ambiguous candidates are not forced  

The final match statuses are interpreted as follows:  
- `matched`  
  A candidate passed the acceptance threshold and contains ISBN metadata.  
- `matched_no_isbn`  
  A candidate passed title verification but the detail page does not provide ISBN.  
- `needs_review`  
  A candidate was found, but confidence was not strong enough for automatic acceptance.  
- `not_found`  
  No acceptable candidate was found.  
- `error`  
  A temporary request, session, or parsing failure prevented automatic resolution.  

#### 9. Missing policy  

If no candidate passes the conservative checks, the record is written to:  
`data/manual/honto_missing.csv`  

Typical reasons include:  
- no Honto result returned  
- weak title agreement  
- volume conflict  
- unresolved candidate ambiguity  
- temporary request failure  
- detail page missing sufficient structured information  

These cases are intentionally left for manual review rather than being matched aggressively.  

#### Practical interpretation  

In general:  
- exact or near-exact normalized title matches are the strongest  
- volume agreement remains essential  
- publisher agreement improves confidence  
- ISBN strengthens final acceptance  
- direct detail-page hits are trusted only after verification  
- unresolved weak or ambiguous candidates are intentionally sent to `honto_missing.csv`  