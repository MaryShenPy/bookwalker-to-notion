### Step 01. Clone the repository and install requirements  

#### What this step does  

This step prepares the local working environment for the workflow.  

It ensures that the project files, directory structure, and Python dependencies are available before any metadata processing begins.  

#### How to do it  

1. Clone the repository:  
   `git clone https://github.com/MaryShenPy/bookwalker-to-notion.git`  
2. Enter the project folder:  
   `cd bookwalker-to-notion`  
3. Create a virtual environment (for example `.venv`):  
   `python -m venv .venv`  
4. Activate the virtual environment according to your local environment:  
   `.venv\Scripts\activate`  
5. Install required packages:  
   `pip install -r requirements.txt`
6. Install Playwright browser support if needed (required for scripts that use browser login or page rendering):  
   `python -m playwright install chromium`  


[Next: Step 02. Backup and reset →](step_02_backup_and_reset.md)  