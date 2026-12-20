$shortcut = Join-Path ([Environment]::GetFolderPath('Startup')) 'Claude Usage Tray.lnk'
if (Test-Path $shortcut) { Remove-Item $shortcut; Write-Host '已移除開機啟動' } else { Write-Host '尚未設定開機啟動' }
