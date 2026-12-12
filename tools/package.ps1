# 打包成可以上传到 AstrBot 面板的 zip
# 用法：pwsh tools/package.ps1        产物输出到仓库根目录
param([string]$OutDir = "")

$root = Split-Path $PSScriptRoot -Parent
$name = Split-Path $root -Leaf
$work = Join-Path $env:TEMP "ark6515_pack"

if (-not $OutDir) { $OutDir = $root }

# 版本号从 metadata.yaml 读，省得手改文件名
$ver = 'unknown'
foreach ($line in Get-Content (Join-Path $root 'metadata.yaml')) {
    if ($line -match '^version\s*:\s*(.+)$') { $ver = $Matches[1].Trim(); break }
}

$out = Join-Path $OutDir "${name}_${ver}.zip"
if (Test-Path $work) { Remove-Item $work -Recurse -Force }
if (Test-Path $out) { Remove-Item $out -Force }
New-Item -ItemType Directory -Path $work -Force > $null

# 数据库、日志、缓存不打进包：面板覆盖安装时就动不到线上数据
robocopy $root (Join-Path $work $name) /E /XD __pycache__ .git /XF *.db *.db-journal *.pyc *.log > $null

Compress-Archive -Path (Join-Path $work $name) -DestinationPath $out -CompressionLevel Optimal
Remove-Item $work -Recurse -Force

$size = [math]::Round((Get-Item $out).Length / 1024, 1)
Write-Host "打包完成：$out（$size KB）"
Write-Host '上传：面板 → 插件 → 安装插件 → 从文件安装 → 选这个 zip'
exit 0
