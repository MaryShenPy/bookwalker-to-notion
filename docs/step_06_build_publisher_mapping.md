### Step 06. Build publisher mapping  

#### What this step does  

This step builds a unified publisher reference table using publisher lists collected directly from BookWalker JP and BookWalker TW.  

The resulting mapping is used later as a market hint during metadata enrichment and market tagging.  

#### Input files  

This script does not require any manual input file.  

Publisher lists are fetched directly from:  
- [BOOK☆WALKER Japan publisher page](https://bookwalker.jp/company/)  
- [BOOK☆WALKER Taiwan publisher page](https://www.bookwalker.com.tw/vendor_list)  

#### How to run  

Run:  
`python scripts/build_publisher_mapping.py`

#### Output files  

The script produces three files:  
`data/raw/jp_publishers_bwjp.csv`  
`data/raw/tw_publishers_bwtw.csv`  
`data/processed/publisher_map_master.csv`  

A log file is also created:  
`logs/build_publisher_mapping.log`  

#### Output fields  

The merged publisher table contains:  
- `publisher_name`
- `source`  
- `market`  

Where:  
- `publisher_name` = publisher name as displayed on the source site  
- `source` = source platform (`BOOKWALKER_JP` or `BOOKWALKER_TW`)  
- `market` = market hint (`JP` or `TW`)  

#### Important note  

Some publishers appear in both BookWalker JP and BookWalker TW.  

This is expected because certain publishers distribute titles in both markets.  

At this stage, both records are preserved in the mapping table.  

Later market tagging uses BookWalker JP as the preferred source when the same publisher appears in both lists under the default assumption that Japanese books are purchased from BookWalker JP and Traditional Chinese books from BookWalker TW.  

[← Previous: Step 05. Prepare incremental input](step_05_prepare_incremental.md) | [Next: Step 07. Tag market →](step_07_tag_market.md)  