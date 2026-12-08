$ErrorActionPreference = "Continue"
Set-Location "C:\jobs"
$env:GIT_AUTHOR_NAME = "DaecheolHur"
$env:GIT_AUTHOR_EMAIL = "DaecheolHur@users.noreply.github.com"
$env:GIT_COMMITTER_NAME = "DaecheolHur"
$env:GIT_COMMITTER_EMAIL = "DaecheolHur@users.noreply.github.com"
$env:PYTHONIOENCODING = "utf-8"

& "C:\Users\ainde\AppData\Local\Python\bin\python.exe" "C:\jobs\scripts\update_jobs.py"
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

& "C:\Program Files\Git\cmd\git.exe" add -- "data/jobs.json"
& "C:\Program Files\Git\cmd\git.exe" diff --cached --quiet
if ($LASTEXITCODE -eq 0) { exit 0 }

& "C:\Program Files\Git\cmd\git.exe" commit -m "chore: refresh domestic job list"
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& "C:\Program Files\Git\cmd\git.exe" push origin HEAD
exit $LASTEXITCODE
