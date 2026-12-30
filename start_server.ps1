$ErrorActionPreference = 'Continue'
Set-Location 'D:\BookTTS\server'
$env:HF_HUB_OFFLINE = '1'
$env:TRANSFORMERS_OFFLINE = '1'
$env:PYTHONUNBUFFERED = '1'
if (-not (Test-Path 'D:\BookTTS\logs')) { New-Item -ItemType Directory 'D:\BookTTS\logs' | Out-Null }
& 'D:\BookTTS\.venv\Scripts\python.exe' -m uvicorn main:app --host 0.0.0.0 --port 8000 *>> 'D:\BookTTS\logs\server.log'
