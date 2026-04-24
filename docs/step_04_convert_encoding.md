### Step 04. Convert encoding to UTF-8  

#### What this step does  

The downloaded `holdBooks.csv` file may contain encoding issues when opened directly, depending on the local environment and how the file encoding is interpreted.  

Converting the file to UTF-8 improves consistency in later processing, especially when using Python scripts, CSV handling, and JSON output.  

#### Why this matters  

The original export is usually encoded in a Japanese encoding such as Shift JIS rather than UTF-8.  

If the file is opened incorrectly, mojibake (garbled text) may appear.  

#### Recommended method (using Visual Studio Code)  

1. Open `holdBooks.csv` in VS Code.  
2. Open **Show and Run Commands** (`Ctrl + Shift + P`).  
3. Type **Change File Encoding**.  
4. Choose **Reopen with Encoding**.  
5. Select **Japanese (Shift JIS)**.  
6. Confirm that the Japanese text becomes readable.  
7. Open **Change File Encoding** again.  
8. Choose **Save with Encoding**.  
9. Select **UTF-8**.  

#### Typical raw fields  

The exported `holdBooks.csv` contains multiple columns, including:  
- `書誌名` (title)  
- `購入日` (purchase date)  
- `レーベル名` (label)  
- `出版社名` (publisher)  
- `アーカイブかどうか` (archive status)  

Not every field is required in every step, but title and publisher are especially important for later metadata matching.  

#### Important note  

This is one verified method, but any tool is acceptable as long as the file is correctly reopened in a compatible Japanese encoding first and then saved as UTF-8.  

Some traditional Chinese characters may still remain partial corrupted even after conversion, but Japanese text is usually restored correctly.  

[← Previous: Step 03. Download `holdBooks.csv`](step_03_download_holdbooks.md) | [Next: Step 05. Prepare incremental input →](step_05_prepare_incremental.md)  