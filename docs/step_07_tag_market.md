### Step 07. Tag market  

#### What this step does  

This step assigns a market hint to each row in `holdBooks_incremental.csv` by matching publisher information against the publisher mapping table.  

It is the first step that separates mixed BookWalker JP / TW input into later market-specific processing paths.  

#### Input files  

This step uses:  
`data/processed/holdBooks_incremental.csv`  
`data/processed/publisher_map_master.csv`  
`data/manual/publisher_alias_manual.csv`  

Where:  
- `holdBooks_incremental.csv` = the current batch of effective records to process  
- `publisher_map_master.csv` = the merged publisher reference table built from BookWalker JP and BookWalker TW  
- `publisher_alias_manual.csv` = optional manual override table for publisher names that cannot be matched directly  

#### How to run  

Run:  
`python scripts/tag_market.py`  

#### Output files  

The script produces:  
`data/processed/holdBooks_tagged_market.csv`  
`data/manual/publisher_alias_candidates.csv`  

A log file is also created:  
`logs/tag_market.log`  

#### Output fields  

The output table contains market-tagging fields such as:  
- `record_id`    
- `title_raw`  
- `purchase_date`  
- `publisher_raw`   
- `publisher_canonical`  
- `market_guess`  
- `match_source`  
- `match_status`  

Where:  
- `record_id` = stable ID inherited from `holdBooks_incremental.csv`  
- `publisher_raw` = publisher name from the original export  
- `publisher_canonical` = canonical publisher name used for matching, either directly matched or manually assigned  
- `market_guess` = market hint such as `JP`, `TW`, or `UNKNOWN`  
- `match_source` = where the match came from, such as `BOOKWALKER_JP`, `BOOKWALKER_TW`, or `MANUAL`  
- `match_status` = result of the matching step  

#### Manual intervention  

This step may need to be run more than once.  

Typical workflow:  
1. Run `tag_market.py` once.  
2. Check which records remain unmatched.  
3. Add manual rules to:  
   `data/manual/publisher_alias_manual.csv`  
4. Run `tag_market.py` again.  

This is expected behavior when the original `holdBooks_incremental.csv` contains:  
- publisher names that do not match the actual BookWalker metadata  
  e.g. `星巡文化` → `深空出版`, `寸田文化` → `留守番工作室`  
- shortened publisher names  
  e.g. `遠流` → `遠流出版公司`, `大辣` → `大辣出版`  
- naming variants  
  e.g. `聯經出版` → `聯經`  
- encoding corruption  
  e.g. `獨?文化` → `獨步文化`, `?頭鷹` → `貓頭鷹`

The candidate file (`publisher_alias_candidates.csv`) lists unmatched publishers detected during the current run and can be used as reference when updating `publisher_alias_manual.csv`.  

#### Important note  

Some publishers appear in both BookWalker JP and BookWalker TW.  

In this workflow, the default assumption is that Japanese books are purchased from BookWalker JP, while traditional Chinese books are purchased from BookWalker TW.  

For that reason, if the same publisher appears in both sources, BookWalker JP is used as the preferred market hint unless a manual alias rule specifies otherwise.  

This step is intended to support the common case. Records that do not follow this common purchase pattern may still require manual review.  

[← Previous: Step 06. Build publisher mapping](step_06_build_publisher_mapping.md) | [Next: Step 08. Fetch BookWalker TW bookcase →](step_08_fetch_bwtw_bookcase.md)  