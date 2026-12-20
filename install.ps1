# harness 一行安装（Windows PowerShell）：克隆仓库、建虚拟环境、装依赖、把 harness 命令加进 PATH。
# 用法：irm https://raw.githubusercontent.com/Dloading666/agent-harness/main/install.ps1 | iex
# 再次运行同一行命令即可更新到最新版。
$ErrorActionPreference = "Stop"

$RepoUrl = "https://github.com/Dloading666/agent-harness.git"
$InstallDir = if ($env:HARNESS_HOME) { $env:HARNESS_HOME } else { Join-Path $env:LOCALAPPDATA "agent-harness" }
$BinDir = Join-Path $HOME ".local\bin"
$ConfigFile = Join-Path $HOME ".harness\config.toml"

if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
    Write-Host "需要先安装 git：https://git-scm.com/download/win"
    exit 1
}

$Python = $null
foreach ($candidate in @("py", "python", "python3")) {
    if (Get-Command $candidate -ErrorAction SilentlyContinue) {
        $version = & $candidate -c "import sys; print('.'.join(map(str, sys.version_info[:2])))" 2>$null
        if ($version -and ([version]$version -ge [version]"3.11")) {
            $Python = $candidate
            break
        }
    }
}
if (-not $Python) {
    Write-Host "需要 Python 3.11+：https://www.python.org/downloads/windows/（安装时勾选 Add python.exe to PATH）"
    exit 1
}

if (Test-Path (Join-Path $InstallDir ".git")) {
    Write-Host "更新已有安装：$InstallDir"
    git -C $InstallDir pull --ff-only
} else {
    Write-Host "下载 harness 到 $InstallDir"
    git clone --depth 1 $RepoUrl $InstallDir
}

$VenvPython = Join-Path $InstallDir ".venv\Scripts\python.exe"
if (-not (Test-Path $VenvPython)) {
    & $Python -m venv (Join-Path $InstallDir ".venv")
}
& $VenvPython -m pip install -q -e $InstallDir

New-Item -ItemType Directory -Force -Path $BinDir | Out-Null
$HarnessExe = Join-Path $InstallDir ".venv\Scripts\harness.exe"
Set-Content -Path (Join-Path $BinDir "harness.cmd") -Value "@echo off`r`n`"$HarnessExe`" %*" -Encoding ASCII

$userPath = [Environment]::GetEnvironmentVariable("Path", "User")
if (($userPath -split ";") -notcontains $BinDir) {
    [Environment]::SetEnvironmentVariable("Path", "$userPath;$BinDir", "User")
    $env:Path = "$env:Path;$BinDir"
    Write-Host "已把 $BinDir 加入用户 PATH（新开的终端生效）。"
}

if (-not (Test-Path $ConfigFile) -and -not (Test-Path (Join-Path $InstallDir "harness.toml"))) {
    New-Item -ItemType Directory -Force -Path (Split-Path $ConfigFile) | Out-Null
    Copy-Item (Join-Path $InstallDir "harness.toml.example") $ConfigFile
    Write-Host "已生成配置文件：$ConfigFile"
    Write-Host "请编辑它，把 api_key 填成你的密钥。"
}

Write-Host "安装完成。填好 API Key 后，在任意终端运行：harness"
