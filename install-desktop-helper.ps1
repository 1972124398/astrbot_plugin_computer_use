param([string] $Python = 'python')

$ErrorActionPreference = 'Stop'
$pythonExe = & $Python -c 'import sys; import PIL, jsonschema; print(sys.executable)'
if ($LASTEXITCODE -ne 0) {
    throw '请用 -Python 指定 AstrBot 的 python.exe，或先在选定的 Python 中安装 Pillow 和 jsonschema。'
}
$pythonw = Join-Path (Split-Path -Parent $pythonExe) 'pythonw.exe'
if (-not (Test-Path -LiteralPath $pythonw)) { throw '找不到 pythonw.exe。' }

$destination = Join-Path $env:LOCALAPPDATA 'AstrBot-ComputerUse'
$package = Join-Path $destination 'computer_use_helper'
New-Item -ItemType Directory -Path $package -Force | Out-Null
foreach ($file in @('desktop.py', 'windows.py', 'desktop_bridge.py')) {
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot $file) -Destination $package -Force
}

$startup = [Environment]::GetFolderPath('Startup')
$shortcut = (New-Object -ComObject WScript.Shell).CreateShortcut(
    (Join-Path $startup 'AstrBot Computer Use.lnk')
)
$shortcut.TargetPath = $pythonw
$shortcut.Arguments = '-m computer_use_helper.desktop_bridge'
$shortcut.WorkingDirectory = $destination
$shortcut.Save()

Push-Location -LiteralPath $destination
try {
    & $pythonExe -m computer_use_helper.desktop_bridge --status 2>$null
    if ($LASTEXITCODE -ne 0) {
        Start-Process -FilePath $pythonw -ArgumentList '-m computer_use_helper.desktop_bridge' -WorkingDirectory $destination -WindowStyle Hidden
        for ($attempt = 0; $attempt -lt 10; $attempt++) {
            Start-Sleep -Milliseconds 300
            & $pythonExe -m computer_use_helper.desktop_bridge --status 2>$null
            if ($LASTEXITCODE -eq 0) { break }
        }
        if ($LASTEXITCODE -ne 0) { throw '桌面助手启动失败，请在已登录的 Windows 用户桌面运行此脚本。' }
    }
} finally {
    Pop-Location
}
