### Readmoo matching logic  

This document explains the matching logic used in:  
`python scripts/fetch_readmoo_metadata.py`  

This step retrieves metadata from Readmoo for TW records and applies conservative matching rules to avoid incorrect assignments.  

The matching process is designed to prioritize precision over aggressive recall.  

A record is only accepted when the candidate is strong enough under title, volume, publisher, and category-based checks. Otherwise, it is left in `readmoo_missing.csv` for manual review.  

The most important matching modules are:  

#### 1. Query sequence  

Matching is attempted in ordered query rounds rather than relying on a single search string.  

The script queries Readmoo in ordered rounds using fields prepared in `metadata_query_input.csv`.  

The main query starts from:  
- `query_title_raw`  

If no reliable candidate is found in earlier rounds, the script retries with limited category suffixes derived from `category_main`.  

Typical suffix mapping includes:  
- comic → `漫畫`  
- light novel → `輕小說`, sometimes `小說`  
- literature / novel → `文學`, sometimes `小說`  
- practical / unknown → no suffix    

The full query order is:  
- `query_title_raw`  
- `query_title_raw + category suffix`  
- `query_title_normalized`  
- `query_title_normalized + category suffix`  

This suffix is only used as a fallback layer and is intentionally limited to short category hints rather than full category labels. This allows the workflow to start from the closest title form first, while still giving Readmoo a slightly more explicit query if the plain title does not return a strong candidate.  

#### 2. Title normalization  

Before comparing titles, the script normalizes several formatting differences that commonly appear across platforms, such as:  
- full-width and half-width digits  
- decorative punctuation  
- Roman numerals  
- spacing differences  
- bracket style differences  

This allows visually equivalent titles to be compared more consistently even when platform formatting is not identical.  

#### 3. Volume protection  

The script extracts and compares volume-like tokens to avoid matching the wrong installment.  

Leading zero differences are normalized, so `(1)` and `(01)` are treated as the same volume.  

If two titles appear similar but the extracted volume does not match, the candidate is strongly penalized or rejected.  

#### 4. Candidate ranking on the search page  

Readmoo search results are not accepted directly.  

Each returned candidate is scored using several signals, including:  
- normalized exact-title similarity  
- title-core similarity after removing trailing volume markers  
- substring-level title overlap  
- volume consistency  
- publisher consistency  

This stage is used to rank the search results and identify the strongest candidates for detail-page verification.  

#### 5. Publisher-based filtering  

Publisher is treated as a strict matching signal, but it is used as a filter rather than a query keyword.  

If the Readmoo candidate publisher is available:  
- publisher match increases confidence  
- publisher mismatch is strongly penalized  

This helps prevent unrelated books with similar titles from being matched together.  

#### 6. Detail-page verification  

Top-ranked search candidates are then checked against the Readmoo detail page.  

The detail page provides structured fields that are more reliable than search-page text, including:  
- `readmoo_title`  
- `readmoo_subtitle`  
- `readmoo_publisher`  
- `readmoo_product_format`  
- `readmoo_word_count`  
- `readmoo_page_count`  

This stage is especially useful when the search-result title contains extra subtitle text, but the detail page still preserves a clean main title.  

#### 7. Category-based validation  

Category is used as a conservative post-search validation rule.  

Comic records remain strict:  
- comic-like inputs should not match clearly text-based products  

For text-based books, the workflow is slightly relaxed:  
- `light_novel` and `literature` are allowed to cross-match  
- this is necessary because Readmoo sometimes labels light novels simply as `小說`  

The script uses signals such as:  
- `fixed-layout` vs `reflowable`  
- presence of word count  
- presence of page count  

to estimate whether a candidate behaves more like a comic or a text-based book.  

#### 8. Final candidate selection  

A candidate is accepted only if it remains the strongest option after all ranking and validation steps.  

In practice, this means:  
- the best candidate must have a sufficiently strong total score  
- it must also be clearly better than the next candidate  

This prevents the workflow from forcing uncertain matches when multiple plausible books remain.  

#### 9. Missing policy  

If no candidate passes the conservative checks, the record is written to:  
`data/manual/readmoo_missing.csv`  

Typical reasons include:  
- no Readmoo result returned  
- title returned but publisher did not match  
- category conflict  
- strong ambiguity between multiple candidates  
- platform-unavailable or copyright-expired titles  
- title asymmetry where the BookWalker title is longer than the Readmoo title and the difference cannot be resolved safely  

These cases are intentionally left for manual review rather than being matched aggressively.  

#### Practical interpretation  

In general:  
- exact or near-exact normalized title matches are the strongest  
- volume agreement is essential  
- publisher mismatch is a major warning sign  
- category validation is used to prevent comic / text confusion  
- subtitle-aware detail-page verification helps recover some safe matches  
- unresolved asymmetry or ambiguity is intentionally sent to `readmoo_missing.csv`  