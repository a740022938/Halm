<#
.SYNOPSIS
    在 VirtualBox 干净虚拟机上跑一遍 Halm 安装包，出验收报告。

.DESCRIPTION
    发版最怕的不是装不上，是「自己机器上装得上、别人机器上装不上」。
    这台虚拟机就扮演「别人的电脑」：全新 Windows、没有 Python、没有开发环境。
    流程是 拷包 → 静默装 → 查文件与注册表 → 起主程序 → 看进程/端口/启动日志，
    最后一张表告诉你哪一关没过。

    前置：虚拟机里已装 Guest Additions（guestcontrol 能往里面跑命令）。
    日常用 -Reset 先还原到 clean 快照，保证每次测的都是「首次安装」现场。

.PARAMETER Exe
    要测的安装包路径。相对路径按仓库根算。

.PARAMETER Reset
    测试前先关机并还原到 clean 快照（推荐）。没有 clean 快照会直接报错退出。

.PARAMETER MakeSnapshot
    测完把当前机器状态存成 clean 快照。
    注意：存之前机器必须是干净的（没装过 Halm），否则下次还原出来的不是首次安装现场。

.PARAMETER TestUninstall
    装完再跑一次卸载，验证 config 与用户数据目录被保留。

.PARAMETER KeepVm
    测完不关机。配合手动点击、拍照留证时用。

.EXAMPLE
    pwsh -NoProfile -File scripts\ops\vm-test.ps1 -Exe build\exe\Halm-Setup-1.1.0.exe -Reset

.EXAMPLE
    pwsh -NoProfile -File scripts\ops\vm-test.ps1 -Exe build\exe\Halm-Setup-1.2.0.exe -Reset -MakeSnapshot
#>
param(
    [Parameter(Mandatory = $true)][string]$Exe,
    [string]$VmName = "Halm-Test-Win10",
    [string]$GuestUser = "halm",
    [string]$GuestPass = "Halm2026",
    [string]$Snapshot = "clean",
    [int]$BootTimeoutSec = 300,
    [int]$InstallTimeoutSec = 420,
    [switch]$Reset,
    [switch]$MakeSnapshot,
    [switch]$TestUninstall,
    [switch]$KeepVm,
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
Set-Location -LiteralPath $Root

$VBox = "C:\Program Files\Oracle\VirtualBox\VBoxManage.exe"
$Base = "C:\Users\$GuestUser\AppData\Local\Programs\Halm"
$GuestExe = "C:\Users\$GuestUser\Downloads\" + (Split-Path $Exe -Leaf)
$TmpDir = Join-Path $Root "var\tmp\vmt"
$LogDump = Join-Path $TmpDir "guest-logs"

$results = [System.Collections.Generic.List[object]]::new()

function Step($m) { Write-Host ""; Write-Host "== $m ==" -ForegroundColor Cyan }
function Die($m) { Write-Host ""; Write-Host "!! $m" -ForegroundColor Red; exit 1 }
function Say($m) { Write-Host "   $m" -ForegroundColor DarkGray }
function Pass($m) { Write-Host "   [PASS] $m" -ForegroundColor Green }
function Fail($m) { Write-Host "   [FAIL] $m" -ForegroundColor Red }

# 一条验收项：名字、是否通过、附注
function Check($name, $ok, $note = "") {
    $results.Add([pscustomobject]@{ 检查项 = $name; 结果 = $(if ($ok) { "PASS" } else { "FAIL" }); 附注 = $note })
    if ($ok) { Pass "$name $note" } else { Fail "$name $note" }
}

# 统一封装 guestcontrol run。参数必须逐项传，别让 PowerShell 把数组摊平。
function GuestRun {
    param([string]$GuestExePath, [string[]]$ArgList = @(), [switch]$WantStdout, [int]$TimeoutSec = 120)
    $argv = @("guestcontrol", $VmName, "run", "--exe=$GuestExePath",
              "--username=$GuestUser", "--password=$GuestPass",
              "--timeout=$($TimeoutSec * 1000)")
    if ($WantStdout) { $argv += "--wait-stdout" }
    $argv += "--"
    $argv += $ArgList
    $out = & $VBox @argv 2>&1
    return [pscustomobject]@{ code = $LASTEXITCODE; out = ($out -join "`n") }
}

function GuestCmd {
    param([string]$CommandLine, [switch]$WantStdout, [int]$TimeoutSec = 120)
    return GuestRun -GuestExePath "C:\Windows\System32\cmd.exe" -ArgList @("/c", $CommandLine) -WantStdout:$WantStdout -TimeoutSec $TimeoutSec
}

function VmRunning {
    $list = & $VBox list runningvms 2>&1
    return (($list -join "`n") -match [regex]::Escape("`"$VmName`""))
}

# ---------------------------------------------------------------- 1. 前置检查
Step "前置检查"

if (-not (Test-Path -LiteralPath $VBox)) { Die "找不到 VBoxManage：$VBox" }

$ExeFull = if (Test-Path -LiteralPath $Exe) { (Resolve-Path -LiteralPath $Exe).Path } else { Join-Path $Root $Exe }
if (-not (Test-Path -LiteralPath $ExeFull)) { Die "安装包不存在：$Exe" }
$ExeSizeMb = [math]::Round((Get-Item -LiteralPath $ExeFull).Length / 1MB, 2)
$ExeName = Split-Path $ExeFull -Leaf

$vms = (& $VBox list vms 2>&1) -join "`n"
if ($vms -notmatch [regex]::Escape("`"$VmName`"")) { Die "虚拟机 $VmName 没注册（用 VBoxManage list vms 看有什么）" }

# 7.2 的 snapshot list 默认打 "Name: clean (UUID: ...)"，要 --machinereadable 才有 SnapshotName="clean"
$snaps = (& $VBox snapshot $VmName list --machinereadable 2>&1) -join "`n"
$hasSnap = $snaps -match [regex]::Escape("SnapshotName=`"$Snapshot`"")

if ($Reset -and -not $hasSnap) {
    Die "没有名为 '$Snapshot' 的快照，-Reset 无从还原。先手工清一台干净的机器，再用 -MakeSnapshot 存一张。"
}

Say "包 $ExeName · $ExeSizeMb MB"
Say "虚拟机 $VmName · 快照 $Snapshot：$(if ($hasSnap) { '有' } else { '没有' })"
Say "当前状态：$(if (VmRunning) { '运行中' } else { '已关机' })"

if ($DryRun) {
    Write-Host ""
    Write-Host "DryRun：检查都过，没有动虚拟机。" -ForegroundColor Yellow
    exit 0
}

New-Item -ItemType Directory -Force -Path $TmpDir | Out-Null

# ---------------------------------------------------------------- 2. 还原干净现场
if ($Reset) {
    Step "还原快照 $Snapshot"
    if (VmRunning) {
        & $VBox controlvm $VmName acpipowerbutton 2>&1 | Out-Null
        $deadline = (Get-Date).AddSeconds(90)
        while ((VmRunning) -and (Get-Date) -lt $deadline) { Start-Sleep -Seconds 2 }
        if (VmRunning) { Die "虚拟机 90 秒没关掉，别强杀，先看一眼是不是卡在关机确认上" }
    }
    & $VBox snapshot $VmName restore $Snapshot 2>&1 | Out-Null
    if ($LASTEXITCODE -ne 0) { Die "还原快照失败" }
    Say "已还原到 $Snapshot"
}

# ---------------------------------------------------------------- 3. 开机并等 Guest Additions
Step "启动虚拟机"
if (-not (VmRunning)) {
    & $VBox startvm $VmName --type headless 2>&1 | Out-Null
    if ($LASTEXITCODE -ne 0) { Die "虚拟机起不来" }
    Say "headless 启动"
} else {
    Say "已在运行，直接用"
}

$deadline = (Get-Date).AddSeconds($BootTimeoutSec)
$gaVer = $null
while ((Get-Date) -lt $deadline) {
    $gp = (& $VBox guestproperty get $VmName "/VirtualBox/GuestAdd/Version" 2>&1) -join " "
    if ($gp -match 'Value:\s*([\d\.]+)') {
        $gaVer = $Matches[1]
        # 版本号出来不代表服务已就绪，再探一次命令确认
        $probe = GuestCmd "echo GUEST_READY" -WantStdout -TimeoutSec 20
        if ($probe.out -match "GUEST_READY") { break }
    }
    Start-Sleep -Seconds 4
}
if (-not $gaVer) { Die "等了 $BootTimeoutSec 秒 Guest Additions 还没就绪，看看虚拟机是不是卡在登录界面" }
Check "Guest Additions 就绪" $true "版本 $gaVer"

# ---------------------------------------------------------------- 4. 拷包
Step "拷贝安装包进虚拟机"
$sw = [Diagnostics.Stopwatch]::StartNew()
& $VBox guestcontrol $VmName copyto $ExeFull $GuestExe --username $GuestUser --password $GuestPass 2>&1 | Out-Null
$copyCode = $LASTEXITCODE
$sw.Stop()
if ($copyCode -ne 0) { Die "copyto 失败（exit=$copyCode），检查目标路径是否已存在同名目录" }
Say "拷贝完成 $( [math]::Round($sw.Elapsed.TotalSeconds,1) ) s"

# copyto 一返回就去查大小读到的是 0（客户机那边还没真正落盘），这里轮询到对上为止
$hostSize = (Get-Item -LiteralPath $ExeFull).Length
$guestSize = 0
$szDeadline = (Get-Date).AddSeconds(180)
while ((Get-Date) -lt $szDeadline) {
    $sz = GuestCmd "for %I in ($GuestExe) do @echo SIZE=%~zI" -WantStdout
    $now = if ($sz.out -match "SIZE=(\d+)") { [long]$Matches[1] } else { 0 }
    $guestSize = $now
    if ($now -eq $hostSize) { break }
    Start-Sleep -Seconds 2
}
Check "包体完整" ($guestSize -eq $hostSize) "$guestSize / $hostSize 字节"

# ---------------------------------------------------------------- 5. 静默安装
Step "静默安装（/S）"
# 先把上一次的日志清掉，这样后面读到的日志一定属于这一次启动
GuestCmd "if exist $Base\data\logs rmdir /s /q $Base\data\logs" | Out-Null

$sw = [Diagnostics.Stopwatch]::StartNew()
$inst = GuestRun -GuestExePath $GuestExe -ArgList @("/S") -TimeoutSec $InstallTimeoutSec
$sw.Stop()
$installSec = [math]::Round($sw.Elapsed.TotalSeconds, 1)
Check "静默安装退出码" ($inst.code -eq 0) "exit=$($inst.code) 用时 $installSec s"
if ($inst.code -ne 0) {
    Say $inst.out
    Die "安装器返回非 0，后面不用测了"
}

# ---------------------------------------------------------------- 6. 落地检查
Step "落地检查"

# 铁律：传给客户机的命令里不能出现双引号。PowerShell 会把内嵌引号转成 \"，
# VBoxManage 原样交给客户机 cmd，于是 \"C:\...\" 一律被判成不存在——全部检查假红。
# 好在这些路径都没有空格，直接裸写即可；需要计数的改成本机数行数。
$exeOk = GuestCmd "if exist $Base\Halm.exe (echo EXE_OK) else (echo EXE_MISSING)" -WantStdout
Check "主程序在位" ($exeOk.out -match "EXE_OK")

$reg = GuestRun -GuestExePath "C:\Windows\System32\reg.exe" -ArgList @("query", "HKCU\Software\Halm", "/v", "Version") -WantStdout
$regVer = if ($reg.out -match "Version\s+REG_SZ\s+(\S+)") { $Matches[1] } else { "" }
$wantVer = if ($ExeName -match '(\d+\.\d+\.\d+)') { $Matches[1] } else { "" }
Check "注册表版本号" ($regVer -eq $wantVer) "注册表 '$regVer' / 文件名 '$wantVer'"

$cfg = GuestCmd "dir /b $Base\config" -WantStdout
$cfgCount = @($cfg.out -split "`r?`n" | Where-Object { $_.Trim().Length -gt 0 }).Count
# 出厂态只有 3 件模板（components/defaults/models.manifest），config.json 要等主程序首次运行才生成
Check "config 模板数" ($cfgCount -ge 3) "$cfgCount 个"

$dirs = GuestCmd "for %D in (data engines models tools var) do @if exist $Base\%D echo DIR_%D" -WantStdout
$dirOk = @("data", "engines", "models", "tools", "var") | Where-Object { $dirs.out -match "DIR_$_" }
Check "用户目录建齐" ($dirOk.Count -eq 5) "$($dirOk.Count)/5"

$lnk = GuestCmd "if exist C:\Users\$GuestUser\Desktop\Halm.lnk (echo LNK_OK) else (echo LNK_MISSING)" -WantStdout
Check "桌面快捷方式" ($lnk.out -match "LNK_OK")

# ---------------------------------------------------------------- 7. 启动
Step "启动主程序"
# 不 wait：GUI 常驻，等它退出等于等到超时
# 不能直接 GuestRun -GuestExePath 去拉：那是 vsv 服务的子进程，
# VBoxManage 一到 --timeout 就把它 terminate 掉，进程检查永远抓到 0 个。
# 走 start 让它脱离这个进程树，cmd 立即返回。
GuestCmd "start $Base\Halm.exe" | Out-Null
Start-Sleep -Seconds 25

$proc = GuestCmd "tasklist" -WantStdout
$procCount = @($proc.out -split "`r?`n" | Where-Object { $_ -match "Halm\.exe" }).Count
Check "进程常驻" ($procCount -ge 1) "Halm.exe 实例 $procCount 个"

# 手机服务默认不开（phone.enabled 默认 false），8765 不监听才是干净的首次安装现场
$port = GuestCmd "netstat -ano" -WantStdout
$listening = ($port.out -match ":8765" -and $port.out -match "LISTENING")
Check "手机服务默认未开" (-not $listening) "8765 未监听（符合出厂默认）"

# 日志：本次启动后 logs 下应该只有一个文件
New-Item -ItemType Directory -Force -Path $LogDump | Out-Null
$logName = GuestCmd "dir /b $Base\data\logs" -WantStdout
$logFile = ($logName.out -split "`r?`n" | Where-Object { $_ -match '^agent-\d{8}\.log$' } | Select-Object -First 1)
$bootLine = ""
if ($logFile) {
    $localLog = Join-Path $LogDump $logFile
    & $VBox guestcontrol $VmName copyfrom "$Base\data\logs\$logFile" $localLog --username $GuestUser --password $GuestPass 2>&1 | Out-Null
    if (Test-Path -LiteralPath $localLog) {
        $bootLine = (Select-String -LiteralPath $localLog -Pattern '\[启动\] Halm' | Select-Object -First 1).Line
    }
}
Check "启动日志有版本行" ([bool]($bootLine -match 'Halm \d+\.\d+\.\d+ · 打包 · Python')) "$($bootLine -replace '^\[[^\]]+\]\s*', '')"

# 截一张图存档，人手复核界面用
$shot = Join-Path $TmpDir "shot-$wantVer.png"
& $VBox controlvm $VmName screenshotpng $shot 2>&1 | Out-Null
if (Test-Path -LiteralPath $shot) { Say "截图 $shot" }

# ---------------------------------------------------------------- 8. 卸载（可选）
if ($TestUninstall) {
    Step "卸载并验证保数据"
    # 先关掉主程序：运行中的 Halm.exe 被文件锁占着，卸载器删不掉（正常用户也是先退程序再卸）
    GuestCmd "taskkill /f /im Halm.exe" | Out-Null
    Start-Sleep -Seconds 3
    GuestRun -GuestExePath "$Base\Uninstall.exe" -ArgList @("/S") -TimeoutSec $InstallTimeoutSec | Out-Null
    Start-Sleep -Seconds 12

    $goneExe = GuestCmd "if exist $Base\Halm.exe (echo STILL) else (echo GONE)" -WantStdout
    # 只有「前面确实装上了、卸载后没有」才算过。否则这台机器本来就没装，会空跑出假通过。
    $installedBefore = ($exeOk.out -match "EXE_OK")
    Check "卸载删掉主程序" ($installedBefore -and ($goneExe.out -match "GONE")) $(if (-not $installedBefore) { "前面就没装上，这条不算数" } else { "" })

    $keepCfg = GuestCmd "if exist $Base\config\config.json (echo CFG_KEPT) else (echo CFG_LOST)" -WantStdout
    Check "卸载保留 config 数据" ($keepCfg.out -match "CFG_KEPT")

    $keepDirs = GuestCmd "for %D in (data models engines tools) do @if exist $Base\%D echo KEPT_%D" -WantStdout
    $keptCount = @("data", "models", "engines", "tools") | Where-Object { $keepDirs.out -match "KEPT_$_" }
    Check "卸载保留用户目录" ($keptCount.Count -eq 4) "$($keptCount.Count)/4"
}

# ---------------------------------------------------------------- 9. 收尾
if ($MakeSnapshot) {
    Step "存干净快照 $Snapshot"
    if ($hasSnap) {
        Say "已有 $Snapshot，跳过（要换就手工删掉旧快照再存）"
    } else {
        if (VmRunning) {
            & $VBox controlvm $VmName acpipowerbutton 2>&1 | Out-Null
            $deadline = (Get-Date).AddSeconds(90)
            while ((VmRunning) -and (Get-Date) -lt $deadline) { Start-Sleep -Seconds 2 }
        }
        & $VBox snapshot $VmName take $Snapshot 2>&1 | Out-Null
        if ($LASTEXITCODE -eq 0) { Say "已存快照 $Snapshot" } else { Say "存快照失败" }
    }
}

if (-not $KeepVm -and (VmRunning)) {
    & $VBox controlvm $VmName acpipowerbutton 2>&1 | Out-Null
    Say "已发关机信号"
}

# ---------------------------------------------------------------- 10. 报告
Step "验收报告"
$results | Format-Table -AutoSize | Out-String -Width 200 | Write-Host

$bad = @($results | Where-Object { $_.结果 -eq "FAIL" })
$total = $results.Count
Write-Host ""
if ($bad.Count -eq 0) {
    Write-Host "  $total/$total 全过 · $ExeName · 安装 $installSec s" -ForegroundColor Green
    exit 0
} else {
    Write-Host "  $($total - $bad.Count)/$total 通过，$($bad.Count) 项没过：" -ForegroundColor Red
    $bad | ForEach-Object { Write-Host "    - $($_.检查项) $($_.附注)" -ForegroundColor Red }
    exit 1
}
