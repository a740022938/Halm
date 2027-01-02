# 本地回归：一条命令把该跑的都跑一遍。
#
#   .\tests\regress.ps1            只跑本地组（不花一分钱、不联网）
#   .\tests\regress.ps1 -Cloud     连云端脚本一起跑（会消耗线上余额，想清楚再敲）
#   .\tests\regress.ps1 -Only resume,verify    只跑某几个（按文件名匹配）
#   .\tests\regress.ps1 -Smoke     跑完再补一刀「真机冒烟」：真窗口 + 真模型 + 看退出码
#   .\tests\regress.ps1 -NoSkip    环境不对也硬跑（默认按自检结果跳过，跳过必写理由）
#
# 为什么要有这个：跳过名单写在人脑子里，迟早漏。漏一个云端脚本，
# 一晚上就把线上余额烧掉一截（真发生过）。名单写进脚本，机器替你记。
param(
    [switch]$Cloud,
    [switch]$Smoke,
    [switch]$NoSkip,
    [string[]]$Only = @()
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

try {
    [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
    $OutputEncoding = [System.Text.Encoding]::UTF8
} catch { }

# 跑前先记一份临时目录的名单：跑完只删「这一趟新冒出来的」。
# 不记的话，85 个脚本每跑一次就在 TEMP 里留几十个目录，跑几十次就是几百个，
# 谁也不会没事去清它——所以让脚本自己收。
$tmpRoot = $env:TEMP
if (-not $tmpRoot -or -not (Test-Path -LiteralPath $tmpRoot)) { $tmpRoot = $env:TMP }
$tempBefore = @()
if ($tmpRoot -and (Test-Path -LiteralPath $tmpRoot)) {
    $tempBefore = @(Get-ChildItem -LiteralPath $tmpRoot -ErrorAction SilentlyContinue |
        Select-Object -ExpandProperty Name)
}

# data\flows 是用户自己的流程库（进了库的资产），测试写进去就是脏了两处：
# 用户面板里多一条假流程、git status 里多一个 ??。所以也记名单，跑完只删新冒的。
$flowsDir = Join-Path $root "data\flows"
$flowsBefore = @()
if (Test-Path -LiteralPath $flowsDir) {
    $flowsBefore = @(Get-ChildItem -LiteralPath $flowsDir -File -ErrorAction SilentlyContinue |
        Select-Object -ExpandProperty Name)
}

# data\attachments 同理：测试截个图、存张图就落一张按哈希命名的孤儿，
# 界面上的「没人认领」多半就是这么攒出来的。记名单，跑完只删新冒的。
$attDir = Join-Path $root "data\attachments"
$attBefore = @()
if (Test-Path -LiteralPath $attDir) {
    $attBefore = @(Get-ChildItem -LiteralPath $attDir -File -ErrorAction SilentlyContinue |
        Select-Object -ExpandProperty Name)
}

$py = Join-Path $root "venv\Scripts\python.exe"
if (-not (Test-Path $py)) {
    Write-Host "找不到 venv，先把环境装好：$py" -ForegroundColor Red
    exit 2
}

# 日志也得改道（这条是 2026-12-21 补的）：测试会**故意**造错误——模型返 500、
# 命令失败、收尾落盘失败——这些句子以前原样写进 data\logs\agent-YYYYMMDD.log，
# 跟真运行混在一起。真出问题时翻日志，半屏是 mock 的账。
# 这一趟的日志、任务账（jobs.json）、跑批产物全落到临时目录，跑完连目录一起删。
$logTmp = Join-Path $tmpRoot ("agent-logs-test-" + [guid]::NewGuid().ToString("N").Substring(0, 8))
New-Item -ItemType Directory -Path $logTmp -Force | Out-Null
$env:AGENT_LOG_DIR = $logTmp
# 流程目录同理改道：以前测试往用户真实的 data\flows 里存流程，
# 每个碰流程的脚本都得自己备份还原，漏一个就留垃圾。
$env:FLOWS_DIR = Join-Path $logTmp "flows"
New-Item -ItemType Directory -Path $env:FLOWS_DIR -Force | Out-Null
# 退出确认（点 X 那个三选框）在回归里一律不弹：有些界面测试会真 show 窗、跑完
# 再 `w.close()`，那一刻没有人能点按钮，模态框一弹就把整支挂在循环里等超时。
# 真要验那条路的是 test_close_choice，它在自己文件里把这个变量摘掉再测。
$env:HALM_NO_CLOSE_ASK = "1"

# 会连云端、会烧 token 的，默认一律不碰
$cloudScripts = @(
    "test_deepseek.py",
    "test_deepseek_plan.py",
    "test_deepseek_tools.py",
    "test_deepseek_thinking.py",
    "test_restore_live.py"
)

# ---------------------------------------------------------------------------
# 跑前环境自检（2026-12-27 加）
#
# 起因：有几条测试的「红灯」其实不是代码问题，而是这台机当下的状态：
#   · Clash 听在 127.0.0.1:7897 → test_proxy 拿 7897 当「死代理」样本，
#     test_offline 拿 .invalid 当「没网」现场，两者都被代理解析走，必红；
#   · 前台有个全屏播放器 / 音乐软件盖着 → test_see 的真窗口点击被系统拒、
#     test_approval 的弹窗等不到焦点，偶发红。
# 红得不明不白，最伤的是一次次去排查「这红灯是不是真的」。所以跑前先探一遍，
# 命中了就**显式跳过并写清理由**——跳过是已知噪声，红是未知问题，两者不能混。
# 想硬跑（比如专门验代理分支）：加 -NoSkip。
# ---------------------------------------------------------------------------

$skip = @{}          # 文件名 -> 跳过理由
$envNotes = @()      # 自检看到的事实，照实打印

# 判据只有一份：core\health.py（待修 #57）。
#
# 这一大段探针以前就活在这里——壳里想看同一件事（代理在不在、前台是不是全屏、
# 配了哪些端点通不通）就得回命令行敲一遍。最怕的不是没有这功能，是有两份：
# 脚本一份、界面一份，改了一处另一处悄悄谎报。现在规则全搬进 core\health.py，
# 设置页那颗「体检」按钮和这里调的是**同一个函数**。
#
# 脚本这边只剩两件事：把结果翻成「事实行 + 跳过表」；-Cloud 那项留在这儿（它跟
# 这一趟的参数有关，不是机器状态）。
$health = $null
try {
    $hjson = & $py -X utf8 -m core.health --json 2>$null
    $hcode = $LASTEXITCODE
    if ($null -ne $hjson -and $hcode -le 1) {
        $health = (($hjson -join "") | ConvertFrom-Json)
    }
} catch { $health = $null }

if ($health) {
    $envNotes = @($health.notes)
    if ($health.skips) {
        foreach ($prop in $health.skips.PSObject.Properties) {
            $skip[$prop.Name] = "$($prop.Value)"
        }
    }
    $epBad = @($health.items | Where-Object { $_.id -eq "endpoints" -and $_.state -eq "bad" })
    if ($Smoke -and $epBad.Count -gt 0) {
        $envNotes += "  · -Smoke 大概率也起不来（同一个端点）"
    }
} else {
    $envNotes += "环境自检跑不起来（core\health.py 没回话），这一趟照跑——红了先怀疑环境"
}

# 云端脚本：没 key 就别让 5 个脚本一个个报「缺 Key」。
# 这一项留在脚本里而不是进 core\health.py——它判的是「这一趟要不要花钱」，
# 跟机器状态无关，体检页上摆一个「有没有买 deepseek key」没有意义。
if ($Cloud) {
    $hasKey = $false
    if ($env:DEEPSEEK_API_KEY) { $hasKey = $true }
    $cfgPath = Join-Path $root "config\config.json"
    if (Test-Path -LiteralPath $cfgPath) {
        try {
            $cfgJson = Get-Content -LiteralPath $cfgPath -Raw -Encoding utf8 | ConvertFrom-Json
            if ($cfgJson.providers -and $cfgJson.providers.deepseek -and $cfgJson.providers.deepseek.api_key) {
                $hasKey = $true
            }
        } catch { }
    }
    if ($hasKey) {
        $envNotes += "云端：DeepSeek key 在（-Cloud 会真花钱）"
    } else {
        $envNotes += "云端：没有 DeepSeek key"
        foreach ($c in $cloudScripts) {
            $skip[$c] = "没配 DeepSeek API Key（config.json 的 providers.deepseek.api_key 或 DEEPSEEK_API_KEY）"
        }
    }
}

# -Only 允许 "resume,verify" 这种写法
$picks = @()
foreach ($o in $Only) {
    $picks += ($o -split "," | ForEach-Object { $_.Trim() } | Where-Object { $_ })
}

$files = @(Get-ChildItem (Join-Path $root "tests") -Filter "test_*.py" | Sort-Object Name)
if (-not $Cloud) {
    $files = @($files | Where-Object { $cloudScripts -notcontains $_.Name })
}
if ($picks.Count -gt 0) {
    $files = @($files | Where-Object {
        $n = $_.Name
        @($picks | Where-Object { $n -like "*$_*" }).Count -gt 0
    })
}

# 自检命中的从这一趟里摘出去（-NoSkip 时不摘），单独记着好在结尾说清楚
$skipped = @()
$picked = @($files)
if (-not $NoSkip -and $skip.Count -gt 0) {
    $files = @($picked | Where-Object { -not $skip.ContainsKey($_.Name) })
    $skipped = @($picked | Where-Object { $skip.ContainsKey($_.Name) })
}

Write-Host ""
Write-Host "环境自检" -ForegroundColor Cyan
foreach ($n in $envNotes) { Write-Host "  · $n" -ForegroundColor DarkGray }
if ($skipped.Count -gt 0) {
    Write-Host "  跳过 $($skipped.Count) 个（已知环境噪声，不是绿灯）" -ForegroundColor Yellow
    foreach ($s in $skipped) { Write-Host ("  SKIP  {0}  —— {1}" -f $s.Name, $skip[$s.Name]) -ForegroundColor Yellow }
} elseif (-not $NoSkip) {
    Write-Host "  没有需要跳过的" -ForegroundColor DarkGray
}

Write-Host ""
if ($NoSkip -and $skip.Count -gt 0) {
    Write-Host "-NoSkip 已开：明知是环境噪声也照跑，红了先看环境自检那段" -ForegroundColor Yellow
}
Write-Host "本地回归：$($files.Count) 个脚本" -ForegroundColor Cyan
if ($Cloud) { Write-Host "  · -Cloud 已开：会连云端，会花钱" -ForegroundColor Yellow }
Write-Host ""

$bad = @()
$flaked = @()      # 第一次红、重跑绿：环境抖动，不算失败但要留痕
$suspended = @()   # 撞上锁屏这类「物理上不可能成功」的状态，记环境不记红
$t0 = Get-Date

# 前台是谁——失败时现问一次，比开跑前探一次准（跑到一半换人是常态）
function Get-ForegroundProcName {
    try {
        $h = [WinApi]::GetForegroundWindow()
        if ($h -eq [IntPtr]::Zero) { return "" }
        $fgPid = 0
        [void][WinApi]::GetWindowThreadProcessId($h, [ref]$fgPid)
        return [string](Get-Process -Id $fgPid -ErrorAction SilentlyContinue).ProcessName
    } catch { return "" }
}

# 锁屏/登录界面：合成点击在这种状态下必然被拒，跟代码无关
$lockNames = @("LockApp", "LogonUI", "WindowsSecurity")
# 这几条要点真窗口，失败时先按上面两条判一次再定它红不红
# （test_desk 也在这个名单里：它点的是自己建的窗口，必须自己在最上面——
#  批量跑到它那儿时若正好有别的窗口抢了前台，点下去命中的是人家的窗口。
#  置顶只保「建窗那一刻」，管不住两秒之后被抢，所以按环境抖动处理一次）
$foregroundSensitive = @("test_see.py", "test_approval.py", "test_desk.py")

foreach ($f in $files) {
    $out = & $py -X utf8 $f.FullName 2>&1
    $code = $LASTEXITCODE
    $txt = ($out -join "`n")
    # 末尾这段可能是 ErrorRecord（脚本把 stderr 也接进来了）：直接留着，后面一拼字符串就炸，
    # 会把「这次红了哪几个」整张清单吞掉（13m 真踩过）。所以当场转成字符串。
    $tail = ((@($out) | Where-Object { "$_".Trim() } | Select-Object -Last 1) -join " ")

    $n = [regex]::Match($txt, "FAIL\s*(\d+)")
    # 只看两个硬信号：进程退出码、明确的 FAIL 计数。
    # 别拿 "Traceback" 当失败依据——有脚本专门测异常分支，正文里就会打印堆栈
    # （test_browser.py 就是），真崩了进程必然非 0 退出，跑不掉。
    $failed = ($code -ne 0) -or ($n.Success -and [int]$n.Groups[1].Value -gt 0)

    if ($failed -and ($foregroundSensitive -contains $f.Name)) {
        $fg = Get-ForegroundProcName
        if ($lockNames -contains $fg) {
            $suspended += $f.Name
            Write-Host ("  SUSP  {0}  {1}（前台是锁屏 {2}——合成点击不可能成功，记环境不记红）" -f $f.Name, $tail, $fg) -ForegroundColor Yellow
            continue
        }
        # 不是锁屏：隔两秒让窗口系统缓一下，重跑一次。两次都红才当真红。
        Start-Sleep -Seconds 2
        $out2 = & $py -X utf8 $f.FullName 2>&1
        $code2 = $LASTEXITCODE
        $txt2 = ($out2 -join "`n")
        $tail2 = ((@($out2) | Where-Object { "$_".Trim() } | Select-Object -Last 1) -join " ")
        $tail = "$tail"
        $tail2 = "$tail2"
        $n2 = [regex]::Match($txt2, "FAIL\s*(\d+)")
        $failed2 = ($code2 -ne 0) -or ($n2.Success -and [int]$n2.Groups[1].Value -gt 0)
        if (-not $failed2) {
            $flaked += "$($f.Name)（第一次红时前台是 $(if ($fg) { $fg } else { '未知' })）"
            Write-Host ("  RETRY {0}  第一次红（前台 {1}），重跑通过：{2}" -f $f.Name, $(if ($fg) { $fg } else { "未知" }), $tail2) -ForegroundColor DarkYellow
            continue
        }
        $failed = $true
        $tail = "第一次红（前台 $fg）→ 重跑仍红：$tail2"
    }

    if ($failed) {
        $bad += $f.Name
        # 红要留得住证据：终端里只打最后一行，事后想查「到底哪条断言红了」就没了。
        # 全量跑时红过几支是靠上下文猜出来的（13g 那次 test_engine_presets 就查不到），
        # 所以把整段输出落到 var\tmp 下，跑完还在。
        # 落仓库的 var\tmp 而不是系统 TEMP：脚本收尾会把 TEMP 下本次新增的东西清掉，
        # 放那儿等于白写。
        $dumpDir = Join-Path (Split-Path -Parent $PSScriptRoot) "var\tmp"
        if (-not (Test-Path -LiteralPath $dumpDir)) { New-Item -ItemType Directory -Path $dumpDir -Force | Out-Null }
        $dumpName = "regress-fail-" + [IO.Path]::GetFileNameWithoutExtension($f.Name) + ".txt"
        $dump = Join-Path $dumpDir $dumpName
        try { [IO.File]::WriteAllText($dump, $txt, (New-Object Text.UTF8Encoding $false)) } catch { }
        $tail = $tail + "（全文 var\tmp\" + $dumpName + "）"
        Write-Host ("  FAIL  {0}  {1}" -f $f.Name, $tail) -ForegroundColor Red
    } else {
        Write-Host ("  ok    {0}  {1}" -f $f.Name, $tail) -ForegroundColor DarkGray
    }
}

# 可选：真机冒烟。88 个脚本都是无头跑，验不出「测试全绿、进程退出却崩了」
# 这类 Qt/COM 生命周期的问题（以前真踩过 0xC0000005）。要真窗口 + 真模型，
# 所以默认不跑，-Smoke 才跑；引擎没起它自己会打印「跳过」并退 0。
$smokeName = $null
if ($Smoke) {
    Write-Host ""
    Write-Host "— 真机冒烟（真窗口 + 真模型 + 看退出码）—" -ForegroundColor Cyan
    $smokePy = Join-Path $root "scripts\dev\try_smoke_live.py"
    $smokeOut = & $py -X utf8 $smokePy 2>&1
    $smokeCode = $LASTEXITCODE
    $smokeTail = (@($smokeOut) | Where-Object { "$_".Trim() } | Select-Object -Last 1)
    $smokeName = "scripts\dev\try_smoke_live.py"
    if ($smokeCode -ne 0) {
        $bad += $smokeName
        Write-Host ("  FAIL  {0}  {1}" -f $smokeName, $smokeTail) -ForegroundColor Red
    } else {
        Write-Host ("  ok    {0}  {1}" -f $smokeName, $smokeTail) -ForegroundColor DarkGray
    }
}

# 收尾：把这一趟测试自己建的临时目录清掉（锁住的跳过，不报错）
$cleaned = 0
if ($tmpRoot -and (Test-Path -LiteralPath $tmpRoot)) {
    foreach ($it in @(Get-ChildItem -LiteralPath $tmpRoot -ErrorAction SilentlyContinue)) {
        if ($tempBefore -contains $it.Name) { continue }
        Remove-Item -LiteralPath $it.FullName -Recurse -Force -ErrorAction SilentlyContinue
        if (-not (Test-Path -LiteralPath $it.FullName)) { $cleaned++ }
    }
}

# 流程库里这一趟新冒出来的 .json 也收掉（同名旧文件不动，那是用户自己的）
if (Test-Path -LiteralPath $flowsDir) {
    foreach ($f in @(Get-ChildItem -LiteralPath $flowsDir -File -ErrorAction SilentlyContinue)) {
        if ($flowsBefore -contains $f.Name) { continue }
        Remove-Item -LiteralPath $f.FullName -Force -ErrorAction SilentlyContinue
        if (-not (Test-Path -LiteralPath $f.FullName)) { $cleaned++ }
    }
}

# 附件库里这一趟新冒出来的图也收掉（跑前就在的一张不碰）
if (Test-Path -LiteralPath $attDir) {
    foreach ($f in @(Get-ChildItem -LiteralPath $attDir -File -ErrorAction SilentlyContinue)) {
        if ($attBefore -contains $f.Name) { continue }
        Remove-Item -LiteralPath $f.FullName -Force -ErrorAction SilentlyContinue
        if (-not (Test-Path -LiteralPath $f.FullName)) { $cleaned++ }
    }
}

$sec = [int]((Get-Date) - $t0).TotalSeconds
$total = $files.Count + $(if ($smokeName) { 1 } else { 0 })
$smokeNote = $(if ($smokeName) { "（含真机冒烟）" } else { "" })
# 跳过要一直说出来：全绿那行不写清楚，下次谁都会以为跑满了
$skipNote = $(if ($skipped.Count -gt 0) { "，环境噪声跳过 $($skipped.Count) 个（$((@($skipped.Name)) -join '、')）" } else { "" })
$suspNote = $(if ($suspended.Count -gt 0) { "，锁屏中跳过 $($suspended.Count) 个（$($suspended -join '、')）" } else { "" })
$flakeNote = $(if ($flaked.Count -gt 0) { "，第一次红重跑绿 $($flaked.Count) 个（$($flaked -join '；')）" } else { "" })
Write-Host ""
if ($bad.Count -eq 0) {
    Write-Host "全绿：$total 个脚本$smokeNote$skipNote$suspNote$flakeNote，用时 ${sec}s，清掉 $cleaned 项测试残留" -ForegroundColor Green
    exit 0
}
Write-Host "有失败（$($bad.Count) 个$skipNote$suspNote$flakeNote，用时 ${sec}s，清掉 $cleaned 项测试残留）：" -ForegroundColor Red
$bad | ForEach-Object { Write-Host "  - $_" -ForegroundColor Red }
exit 1
