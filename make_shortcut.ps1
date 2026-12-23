# Creates the "Deep" desktop shortcut and starts Deep with Windows (Startup folder).
$root = $PSScriptRoot
$ws = New-Object -ComObject WScript.Shell
foreach ($dir in @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Startup'))) {
    $lnk = $ws.CreateShortcut((Join-Path $dir 'Deep.lnk'))
    $lnk.TargetPath = Join-Path $root '.venv\Scripts\pythonw.exe'
    $lnk.Arguments = '-m vani --supervise'
    $lnk.WorkingDirectory = $root
    $lnk.IconLocation = (Join-Path $root 'assets\vani.ico') + ',0'
    $lnk.Description = 'Deep - voice assistant for Windows'
    $lnk.Save()
    "Created $(Join-Path $dir 'Deep.lnk')"
}
