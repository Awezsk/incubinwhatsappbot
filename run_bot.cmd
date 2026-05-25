@echo off
setlocal
cd /d "%~dp0"

if not exist logs mkdir logs

python run_all_scrapers.py >> logs\scheduled_run.log 2>&1
