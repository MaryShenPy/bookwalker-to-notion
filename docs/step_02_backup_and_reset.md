### Step 02. Back up and reset working files  

#### What this step does  

This step creates a backup of the current working files before a new metadata run begins.  

The backup is stored under `data/history/` using a timestamped folder so that previous runs remain traceable.  

After backup:  
- temporary working folders are cleared  
- final export files are cleared  
- logs are backed up and reset  
- selected manual reference files are preserved    

This helps prevent old intermediate files from affecting new results.  

#### How to run  

Run:  
`python scripts/backup_and_reset_data.py`  

#### Backup scope  

The script checks the following folders under `data/`:  
- `raw/`  
- `processed/`  
- `session/`  
- `manual/`  
- `final/`  

It also checks:  
- `logs/`  

Only folders containing files are included in the backup.   

#### Backup output  

If files are found, a new folder is created:  
`data/history/backup_YYYYMMDDHHMMSS/`  

For example:  
`data/history/backup_20260418192021/`  

The backup folder keeps the same internal structure.  

A log file is also created:  
`logs/backup_and_reset_data.log`  

#### Folder behavior after backup  

After backup:  
- `data/raw/` is cleared  
- `data/processed/` is cleared  
- `data/session/` is cleared  
- `data/manual/` is cleared except `publisher_alias_manual.csv`  
- `data/final/` is cleared  
- `logs/` is cleared  

Only folder contents are removed. Folder structure itself is preserved.  

#### Important note  

`data/manual/` is backed up but not cleared because manual reference tables are intended to accumulate across runs.  

`data/session/` is treated as temporary runtime state. This includes login-related files such as storage state, because authentication may expire and should not be assumed reusable across later runs.  

The existing contents of `logs/` are backed up first, then removed. After that, a fresh `backup_and_reset_data.log` is created for the current run so that the new reset process always writes into a clean log file.  

[← Previous: Step 01. Clone and install](step_01_clone_and_install.md) | [Next: Step 03. Download holdBooks.csv →](step_03_download_holdbooks.md)  