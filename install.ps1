$ErrorActionPreference = 'Stop'
$base = Split-Path -Parent $MyInvocation.MyCommand.Path
$python = (Get-Command py -ErrorAction SilentlyContinue)
if ($python) {
    & py -3 -m venv "$base\.venv"
} else {
    & python -m venv "$base\.venv"
}
& "$base\.venv\Scripts\python.exe" -m pip install -r "$base\requirements.txt"
if ($LASTEXITCODE -ne 0) { throw '安裝依賴失敗' }
Write-Host '安裝完成。執行 start.vbs 即可啟動系統匣程式。'
