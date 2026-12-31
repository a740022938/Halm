<#
.SYNOPSIS
    Halm 发版一条龙：改版本号 → 打包 → 编译安装器 → 算哈希 → 打 tag → 建 Release → 传包。

.DESCRIPTION
    把「发一个版本」压成一条命令。每一步都断言，中途任何一步不对就停——
    发版最怕的不是失败，是发出去一个自己都没验证过的包。

    版本号要写两处：core/infra/config.py 的 APP_VERSION（界面和日志显示用）
    和 packaging/installer.nsi 的 APP_VER（安装器靠它判升级方向）。两边不一致
    就会出现「装的是 1.2.0、日志说 1.1.0」这种最难查的错，所以这里一起改。

.PARAMETER Ver
    版本号，三段数字，如 1.2.0。

.PARAMETER Notes
    Release 说明的 Markdown 文件。里面写 __SIZE__ / __SHA__ 会被替换成安装包
    的真实体积与哈希；不传就用一段兜底说明。

.PARAMETER Draft
    发成草稿，不公开。

.PARAMETER SkipBuild
    跳过 PyInstaller，直接用 build\exe\dist\Halm 现成产物编译。
    改过代码却没重打包时不要用这个，否则装出去的是旧壳。

.PARAMETER DryRun
    只做前置检查并打印计划：版本号格式、工作区是否干净、makensis 在不在、
    tag 是否被占用。一个文件都不改，一条网络请求都不发。

.EXAMPLE
    pwsh -NoProfile -File scripts\ops\release.ps1 -Ver 1.2.0 -Notes docs\release\v1.2.0.md

.EXAMPLE
    pwsh -NoProfile -File scripts\ops\release.ps1 -Ver 1.2.0 -DryRun
#>
param(
    [Parameter(Mandatory = $true)][string]$Ver,
    [string]$Notes = "",
    [switch]$Draft,
    [switch]$SkipBuild,
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
Set-Location -LiteralPath $Root

$Repo     = "a740022938/Halm"
$ExeName  = "Halm-Setup-$Ver.exe"
$ExePath  = Join-Path $Root "build\exe\$ExeName"
$Nsi      = Join-Path $Root "packaging\installer.nsi"
$CfgPy    = Join-Path $Root "core\infra\config.py"
$Makensis = "E:\AI\tools\NSIS\nsis-3.10\makensis.exe"

function Step($m) { Write-Host ""; Write-Host "== $m ==" -ForegroundColor Cyan }
function Die($m)  { Write-Host ""; Write-Host "!! $m" -ForegroundColor Red; exit 1 }

# 推 ref 也要能重来。2027-01-01 发 1.1.3 时，包都编好了（100.4 MB、sha 已算出），
# 就卡在 `git push origin refs/tags/vX` 一句上——GitHub 连接抽风是全链路的，
# 光给上传步加锁没用，推代码/tag 一样会断。所以推也走重试。
function Push-Ref($ref, $n = 8) {
    for ($i = 1; $i -le $n; $i++) {
        git push origin $ref 2>&1 | Out-Null
        if ($LASTEXITCODE -eq 0) { return $true }
        Write-Host ("    推 {0} 第 {1} 次没成，等 8 秒再试" -f $ref, $i) -ForegroundColor Yellow
        Start-Sleep -Seconds 8
    }
    return $false
}

# ---------------------------------------------------------------- 1. 前置检查
Step "前置检查"

if ($Ver -notmatch '^\d+\.\d+\.\d+$') { Die "版本号要三段数字，比如 1.2.0（收到 '$Ver'）" }

$dirty = @(git status --porcelain)
if ($dirty.Count -gt 0) {
    Die ("工作区不干净，先提交或丢弃：`n  " + ($dirty -join "`n  "))
}

if (-not (Test-Path -LiteralPath $Makensis)) { Die "找不到 makensis：$Makensis" }

# 只拦「远程已有」：本地留着 tag、远程没有，那是上次推到一半断了，属于可续跑的情形。
# （网络不通时 ls-remote 也会返回空 → 当作没占用，真占用了后面推 tag 会撞回来，不吃亏。）
$remoteTag = @(git ls-remote --tags origin "refs/tags/v$Ver" 2>$null)
if ($remoteTag.Count -gt 0) { Die "远程 tag v$Ver 已存在，版本号不能复用（要改用新版本号）" }

if ($Notes -and -not (Test-Path -LiteralPath $Notes)) { Die "说明文件不存在：$Notes" }

Write-Host "  版本 $Ver · 工作区干净 · makensis 在 · tag 未占用" -ForegroundColor DarkGray

if ($DryRun) {
    Write-Host ""
    Write-Host "DryRun：检查都过，没有改任何文件。" -ForegroundColor Yellow
    exit 0
}

# ---------------------------------------------------------------- 2. 改版本号
Step "改版本号 → $Ver"

$py = [IO.File]::ReadAllText($CfgPy)
$curPy = [regex]::Match($py, 'APP_VERSION\s*=\s*"(.*?)"')
if (-not $curPy.Success) { Die "config.py 里没找到 APP_VERSION" }

# 变压器名：PowerShell 变量名大小写不敏感，$Nsi 和 $nsi 是同一个变量。
# 以前这里写成 $nsi = ReadAllText($Nsi)，读完全文就把路径覆盖了，
# 下一行 WriteAllText 收到的是整篇 .nsi 正文，报「文件名、目录名或卷标语法不正确」。
$nsiText = [IO.File]::ReadAllText($Nsi)
$curNsi = [regex]::Match($nsiText, '!define\s+APP_VER\s+".*?"')
if (-not $curNsi.Success) { Die "installer.nsi 里没找到 APP_VER" }

if ($curPy.Groups[1].Value -eq $Ver) {
    # 续跑：上次跑到一半断在推 tag / 上传，版本号早就是目标值了，别再提交一遍空的 bump
    Write-Host "  版本号已经是 $Ver（续跑），跳过改版本与提交" -ForegroundColor Yellow
} else {
    $py2 = [regex]::Replace($py, 'APP_VERSION\s*=\s*".*?"', "APP_VERSION = `"$Ver`"")
    # config.py 原本无 BOM：保持无 BOM，别让一次发版把首行搞成不可见的 BOM 开头
    [IO.File]::WriteAllText($CfgPy, $py2, (New-Object System.Text.UTF8Encoding($false)))

    $nsi2 = [regex]::Replace($nsiText, '!define\s+APP_VER\s+".*?"', "!define APP_VER   `"$Ver`"")
    # .nsi 必须 UTF-8 带 BOM，否则 makensis 报 Bad text encoding —— 这个坑踩过
    [IO.File]::WriteAllText($Nsi, $nsi2, (New-Object System.Text.UTF8Encoding($true)))

    Write-Host "  config.py → $Ver" -ForegroundColor DarkGray
    Write-Host "  installer.nsi → $Ver（BOM 保留）" -ForegroundColor DarkGray

    git add "core/infra/config.py" "packaging/installer.nsi"
    git commit -q -m "chore(release): bump version to $Ver"
    if ($LASTEXITCODE -ne 0) { Die "提交版本号失败" }
    Write-Host "  已提交 $(git log --oneline -1)" -ForegroundColor DarkGray
}

# ---------------------------------------------------------------- 3. 打包
if ($SkipBuild) {
    Step "跳过打包（用现成产物）"
    if (-not (Test-Path -LiteralPath (Join-Path $Root "build\exe\dist\Halm\Halm.exe"))) {
        Die "没有现成产物 build\exe\dist\Halm，不能 SkipBuild"
    }
} else {
    Step "PyInstaller 打包（约 3 分钟）"
    & pwsh -NoProfile -File (Join-Path $Root "packaging\build.ps1") -NoSmoke
    if ($LASTEXITCODE -ne 0) { Die "打包失败，看上面的 PyInstaller 输出" }
}

# ---------------------------------------------------------------- 4. 编译安装器
Step "编译安装器（LZMA，约 4 分钟）"
& $Makensis /V2 $Nsi
if ($LASTEXITCODE -ne 0) { Die "makensis 失败" }
if (-not (Test-Path -LiteralPath $ExePath)) { Die "没产出 $ExePath" }

$sizeBytes = (Get-Item -LiteralPath $ExePath).Length
$sizeMb    = [math]::Round($sizeBytes / 1MB, 1)
$sha       = (Get-FileHash -LiteralPath $ExePath -Algorithm SHA256).Hash.ToLower()
Write-Host "  $ExeName  $sizeMb MB" -ForegroundColor DarkGray
Write-Host "  SHA256 $sha" -ForegroundColor DarkGray

# ---------------------------------------------------------------- 5. 说明
Step "准备 Release 说明"
if ($Notes) {
    $body = Get-Content -LiteralPath $Notes -Raw -Encoding utf8
    $body = $body.Replace("__SIZE__", "$sizeMb MB（$($sizeBytes.ToString('N0')) 字节）").Replace("__SHA__", $sha)
} else {
    $body = "## Halm v$Ver`n`n安装包 ``$ExeName``，双击安装，不需要管理员权限。`n`n``````n文件    $ExeName`n大小    $sizeMb MB`nSHA256  $sha`n``````"
}
Write-Host "  说明 $($body.Length) 字符" -ForegroundColor DarkGray

# ---------------------------------------------------------------- 6. 打 tag 推送
Step "打 tag v$Ver 并推送"
# 本地已有同一个 tag 就复用（续跑），不重复打
if (@(git tag --list "v$Ver").Count -eq 0) {
    git tag -a "v$Ver" -m "Halm v$Ver"
}
foreach ($ref in @("HEAD", "HEAD:main", "refs/tags/v$Ver")) {
    if (-not (Push-Ref $ref)) { Die "推送 $ref 连试 8 次都没成——网络稳住后重跑同一条命令即可续" }
}
Write-Host "  tag 已推（feature + main + tag）" -ForegroundColor DarkGray

# ---------------------------------------------------------------- 7. 建 Release + 传包
Step "建 Release 并上传"
$env:GIT_TERMINAL_PROMPT = "0"
$cred = "protocol=https`nhost=github.com`n`n" | git credential fill 2>$null
$tok = ($cred | Where-Object { $_ -like "password=*" }) -replace "^password=", ""
if (-not $tok) { Die "取不到 GitHub token（git credential fill 返回空）" }

$h = @{ Authorization = "token $tok"; Accept = "application/vnd.github+json"; "User-Agent" = "Halm" }
$payload = @{
    tag_name   = "v$Ver"
    name       = "Halm v$Ver"
    body       = $body
    draft      = [bool]$Draft
    prerelease = $false
} | ConvertTo-Json -Depth 3

# 同 tag 的 Release 已经建过（上次断在上传）就复用，别建出两个抢同一个 tag
$rel = $null
try {
    $rel = Invoke-RestMethod -Uri "https://api.github.com/repos/$Repo/releases/tags/v$Ver" -Headers $h -TimeoutSec 60
    Write-Host "  复用已有 Release（续跑）：$($rel.html_url)" -ForegroundColor Yellow
} catch {
    $rel = Invoke-RestMethod -Uri "https://api.github.com/repos/$Repo/releases" -Method Post -Headers $h `
           -Body ([Text.Encoding]::UTF8.GetBytes($payload)) -ContentType "application/json; charset=utf-8" -TimeoutSec 90
    Write-Host "  Release: $($rel.html_url)" -ForegroundColor DarkGray
}

$up = "https://uploads.github.com/repos/$Repo/releases/$($rel.id)/assets?name=$ExeName"
# 上传不留单次机会：100 MB 单发实测会在 260 s 上下被对端掐掉（curl 56 Recv failure），
# 掐了以后 Release 建好了、包里却没东西，最坏是留下一个半截资产占着同一个名字。
# 所以：失败就删半截、退避、重发；连失四次才认输，并且把 Release 地址打出来。
$asset = $null
$sw = [Diagnostics.Stopwatch]::StartNew()
for ($try = 1; $try -le 4; $try++) {
    try {
        $asset = Invoke-RestMethod -Uri $up -Method Post `
                 -Headers @{ Authorization = "token $tok"; Accept = "application/vnd.github+json"; "User-Agent" = "Halm" } `
                 -ContentType "application/octet-stream" -InFile $ExePath -TimeoutSec 1800
        break
    } catch {
        Write-Host "  第 $try 次上传失败：$($_.Exception.Message)" -ForegroundColor Yellow
        if ($try -ge 4) { Die "上传连失 4 次——Release 已建但包里没东西，去这里收尾：$($rel.html_url)" }
        try {
            $list = Invoke-RestMethod -Uri "https://api.github.com/repos/$Repo/releases/$($rel.id)/assets" `
                    -Headers $h -TimeoutSec 60
            foreach ($a in @($list | Where-Object { $_.name -eq $ExeName })) {
                Invoke-RestMethod -Uri "https://api.github.com/repos/$Repo/releases/assets/$($a.id)" `
                    -Method Delete -Headers $h -TimeoutSec 60 | Out-Null
                Write-Host "  已删掉半截资产 $($a.name)（id $($a.id)）" -ForegroundColor DarkGray
            }
        } catch {
            Write-Host "  清半截资产时出错（继续重发）：$($_.Exception.Message)" -ForegroundColor DarkYellow
        }
        Start-Sleep -Seconds 10
    }
}
$sw.Stop()
Write-Host "  已上传 $($asset.name) $([math]::Round($asset.size/1MB,1)) MB，用时 $([math]::Round($sw.Elapsed.TotalSeconds,0)) s" -ForegroundColor DarkGray

# ---------------------------------------------------------------- 8. 收尾
Step "完成"
Write-Host "  版本    v$Ver" -ForegroundColor Green
Write-Host "  安装包  $ExePath" -ForegroundColor Green
Write-Host "  SHA256  $sha" -ForegroundColor Green
Write-Host "  下载    $($asset.browser_download_url)" -ForegroundColor Green
Write-Host ""
Write-Host "  提醒：机器上要是还开着源码态的壳，记得重开一次才看得见新版本号。" -ForegroundColor DarkGray
