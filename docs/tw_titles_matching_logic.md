### TW titles matching logic

This document explains the matching logic used in:  
`python scripts/correct_tw_titles_from_bwtw.py`  

This step improves matching accuracy by combining several layers of comparison rather than relying on a single exact-title rule.

The matching process is designed to preserve one-to-one correspondence between holdBooks TW rows and BookWalker TW bookshelf rows.

A single BookWalker TW row can only be used once. After a successful match, that bookshelf row is consumed and cannot be reused for another holdBooks row.

The most important matching modules are:

#### 1. Candidate narrowing by publisher and purchase date

The script first looks for BookWalker TW candidates that share the same:
- publisher
- purchase date

This is the strict matching pool and is the most important first filter.

It prevents unrelated books with similar titles from being compared together.

If no reliable match is found in this strict pool, the script can fall back to a broader publisher-only pool.

#### 2. Title normalization

Before comparing titles, the script normalizes formatting differences that commonly appear across sources, such as:
- full-width and half-width characters
- common punctuation variants
- bracket style differences
- spacing differences

This allows titles that are visually equivalent but formatted differently to be recognized as the same work.

#### 3. Wildcard-style tolerance for corrupted characters

Some holdBooks titles contain corrupted characters such as `?`.

To avoid losing those matches, the script uses a more tolerant comparison layer that treats these corrupted characters as flexible placeholders.

This is especially important for TW rows affected by encoding damage.

#### 4. Volume protection

When fuzzy or wildcard-style matching is used, the script still checks volume-related tokens to avoid matching the wrong installment.

Examples of protected title parts include:
- (01), (02)
- 上, 中, 下
- (全), (完)

This prevents books from being matched across different volumes simply because the base title looks similar.

#### 5. Occurrence-based disambiguation

If multiple candidates still remain within the same publisher and purchase-date group, the script can resolve them by relative occurrence order.

This is useful when several books from the same series were purchased together and ordinary title comparison alone is not enough to distinguish them cleanly.

#### Match methods

Matching is attempted in ordered layers, from stricter comparison to weaker fallback strategies.  

The match_method field records which matching route was used.

Typical values include:
- exact
- wildcard
- punctuation_exact
- punctuation_wildcard
- occurrence
- publisher-fallback variants of the above

These should be interpreted as:
- exact = matched directly with minimal normalization
- wildcard = matched after allowing corrupted placeholder-like characters
- punctuation_* = matched after punctuation normalization
- occurrence = matched by grouped order when multiple candidates existed
- publisher_fallback_* = matched only after relaxing the candidate pool from publisher + purchase date to publisher-only

In general:
- exact-style matches are the strongest
- wildcard and punctuation-based matches are expected for corrupted or inconsistently formatted titles
- occurrence-based matches are useful for grouped purchases
- publisher-fallback matches are acceptable but indicate a weaker initial constraint than strict matching  