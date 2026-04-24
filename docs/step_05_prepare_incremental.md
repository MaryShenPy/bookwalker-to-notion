### Step 05. Prepare incremental input  

#### What this step does  

This step prepares the standard working input for all later processing steps.  

It compares the current `data/raw/holdBooks.csv` with the most recent historical `holdBooks.csv` stored under `data/history/`, keeps only newly added rows, removes archived items, and creates:  
`data/processed/holdBooks_incremental.csv`  

On the first run, when no historical `holdBooks.csv` is available, the current file is treated as the initial full batch. On later runs, only newly added rows are kept.  

#### Input files  

This step uses:  
`data/raw/holdBooks.csv`   
`data/history/backup_YYYYMMDDHHMMSS/raw/holdBooks.csv`  
`data/history/backup_YYYYMMDDHHMMSS/processed/holdBooks_incremental.csv`  
The historical files are selected automatically from the most recent backup folder under `data/history/`.  

#### How to run  

Run:  
`python scripts/prepare_holdbooks_input.py`  

#### Output files  

This script produces:  
`data/processed/holdBooks_incremental.csv`  

A log file is also created:  
`logs/prepare_holdbooks_input.log`  

#### Output fields  

The output keeps all original columns (except `アーカイブかどうか` and `レーベル名`) from `holdBooks.csv` and adds:  
- `record_id`  

Where:  
- `record_id` = stable ID assigned according to effective row order after archive filtering  

If no historical file exists, `record_id` starts from `1`. If a historical file exists, new records continue from the latest historical max `record_id`.  

#### Archive handling  

This step excludes rows whose archive-related field indicates that the book has already been archived.  

According to [BookWalker JP help](https://help.bookwalker.jp/faq/80), archived books are items moved out of the visible MyBook list and can later be restored from the archive list if needed (see [this guide](https://help.bookwalker.jp/faq/885) for more information). A similar archive mechanism (封存) also exists on BookWalker TW.    

#### Important note  

This step assumes that `holdBooks.csv` remains in reverse chronological order and that newly purchased books appear at the top of the file.  

Under this assumption, the incremental batch can be obtained by comparing the row count of the current file with the latest historical backup and keeping the newest rows at the top.  

This step also assumes that archived books should be excluded from later enrichment.  

If BookWalker changes the export order or archive-related field behavior in the future, this assumption should be rechecked.  

[← Previous: Step 04. Convert encoding to UTF-8](step_04_convert_encoding.md) | [Next: Step 06. Build publisher mapping →](step_06_build_publisher_mapping.md)  