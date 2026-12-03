# circuit-svg-trace 一键安装(Windows)
# 步骤:Limn CLI(官方 prerelease) -> limn engine install -> limn models download -> pip 依赖
# 用法:  ./install.ps1              # 默认 q8_0(>=8GB 显存)
#        ./install.ps1 -Quant q4_k_m # 6GB 档显存
param(
    [ValidateSet("q8_0", "q4_k_m")]
    [string]$Quant = "q8_0",
    [string]$InstallDir = "$env:LOCALAPPDATA\limn"
)
$ErrorActionPreference = "Stop"

# --- 1. Limn CLI(注意:上游全是 prerelease,/releases/latest 会 404,必须列列表取第一个) ---
$rel = Invoke-RestMethod "https://api.github.com/repos/NairoDorian/Limn_Image_to_SVG/releases?per_page=1"
$tag = $rel[0].tag_name                       # 形如 v0.1.0-dev.4
$ver = $tag.TrimStart('v')
$asset = "Limn_${ver}_win-x64.zip"
$url = "https://github.com/NairoDorian/Limn_Image_to_SVG/releases/download/$tag/$asset"
Write-Host "[1/4] Limn $tag -> $InstallDir"
New-Item -ItemType Directory -Force $InstallDir | Out-Null
$zip = Join-Path $env:TEMP $asset
Invoke-WebRequest $url -OutFile $zip
Expand-Archive $zip -DestinationPath $InstallDir -Force
Remove-Item $zip
$limn = Join-Path $InstallDir "limn.exe"
if (-not (Test-Path $limn)) {
    # 有的压缩包多一层目录,找一下
    $limn = Get-ChildItem $InstallDir -Recurse -Filter limn.exe | Select-Object -First 1 -ExpandProperty FullName
}
if (-not $limn) { throw "limn.exe not found after unzip" }
# 加入用户 PATH(幂等)
$userPath = [Environment]::GetEnvironmentVariable("Path", "User")
$limnDir = Split-Path $limn
if ($userPath -notlike "*$limnDir*") {
    [Environment]::SetEnvironmentVariable("Path", "$userPath;$limnDir", "User")
    $env:Path = "$env:Path;$limnDir"
}
& $limn --version

# --- 2. 引擎(按机器自动选构建) ---
Write-Host "[2/4] limn engine install"
& $limn engine install

# --- 3. 模型(sha256 校验、可续传;国内被重置就改用 scripts/download_model_cn.py 后 limn models import) ---
Write-Host "[3/4] limn models download $Quant"
& $limn models download $Quant

# --- 4. Python 依赖 ---
Write-Host "[4/4] pip install numpy opencv-python-headless"
python -m pip install --user numpy opencv-python-headless

Write-Host "`nOK. 试跑: limn trace <图片> --preset exact --quant $Quant -o out\"
Write-Host "去水印: python scripts\clean_watermark.py <输入> <输出> --trim-border"
