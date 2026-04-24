### Step 03. Download `holdBooks.csv`  

#### What this step does  

This step exports the original purchase records from BookWalker JP and serves as the starting point of the JP metadata enrichment workflow.  

The exported file contains the raw purchase list associated with the currently logged-in account.  

#### How to do it  

1. Log in to your personal account on BookWalker JP.  
2. Open the [purchased books page](https://bookwalker.jp/holdBooks/) (or click the **購入済み** button from the site interface).  
3. Scroll to the bottom of the page.  
4. Click **購入済み書籍一覧のダウンロード（CSV形式）**.  
5. Save the downloaded `holdBooks.csv` file into:  
   `data/raw/`.  

#### Important note  

The downloaded file is usually not encoded in UTF-8 and needs conversion before further processing.  

[← Previous: Step 02. Backup and reset](step_02_backup_and_reset.md) | [Next: Step 04. Convert encoding →](step_04_convert_encoding.md)  