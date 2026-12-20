$base = Split-Path -Parent $MyInvocation.MyCommand.Path
$startup = [Environment]::GetFolderPath('Startup')
$shortcut = Join-Path $startup 'Claude Usage Tray.lnk'
$shell = New-Object -ComObject WScript.Shell
$link = $shell.CreateShortcut($shortcut)
$link.TargetPath = "$base\start.vbs"
$link.WorkingDirectory = $base
$link.Description = 'Claude Usage Tray'
$link.Save()
Write-Host "已加入開機啟動：$shortcut"
