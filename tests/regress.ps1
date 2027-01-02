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

function Test-PortListening([int]$Port, [string]$HostName = "127.0.0.1") {
    $c = New-Object System.Net.Sockets.TcpClient
    try {
        $c.Connect($HostName, $Port)
        return $true
    } catch {
        return $false
    } finally {
        $c.Dispose()
    }
}

# 1) 本机代理：端口有人听，或环境变量把流量导走
$proxyHit = ""
foreach ($port in @(7897, 7890, 10808, 8889)) {
    if (Test-PortListening $port) { $proxyHit = "127.0.0.1:$port 有服务在听"; break }
}
$proxyEnv = @($env:HTTP_PROXY, $env:HTTPS_PROXY, $env:ALL_PROXY) |
    Where-Object { $_ -and "$_".Trim() } | Select-Object -First 1

# 系统代理（WinINET）：ProxyEnable=1 且那个地址真在听，就等于「有代理在接流量」。
# 2027-01-02 补的盲区：手机 Shadowrocket 共享 192.168.31.128:1082，ProxyEnable=1，
# 可上面四个本地端口、三个环境变量、下面的 TUN 网卡三路全探不到——自检照样说
# 「未在听」，test_proxy / test_offline 却双双红了（实测这两条红跟代码无关）。
# 系统代理不是本机端口，得单独问一次注册表。
$sysProxy = ""
try {
    $ieSet = Get-ItemProperty -LiteralPath "HKCU:\Software\Microsoft\Windows\CurrentVersion\Internet Settings" -ErrorAction Stop
    if ([int]$ieSet.ProxyEnable -eq 1 -and "$($ieSet.ProxyServer)".Trim()) {
        $addr = ("$($ieSet.ProxyServer)" -split ";")[0].Trim()      # 可能是 http=h:p;https=h:p
        if ($addr -match "=") { $addr = ($addr -split "=", 2)[1].Trim() }
        if ($addr -match "^(?<h>[^:\s]+):(?<p>\d+)$") {
            $ph = $Matches.h
            $pp = [int]$Matches.p
            if (Test-PortListening $pp $ph) { $sysProxy = "$ph`:$pp" }
        }
    }
} catch { }

# TUN 型代理（Clash Meta / mihomo / WireGuard）：端口不一定在听、系统代理也可能是关的，
# 但流量照样被隧道接走——上面四个端口和三个环境变量全都探不到它。
# 实测 2026-12-27：Meta Tunnel 在、7897 没听、ProxyEnable=0，test_proxy 的
# 「https 兜底用同一个活端点」被隧道接成活端点、test_offline 的 .invalid 回 502，
# 两条假红，而自检说「未在听、无代理环境变量」——最伤的就是这种「红得不明不白」。
$tunCards = @()
try {
    $tunCards = @(Get-NetAdapter -ErrorAction Stop |
        Where-Object {
            $_.Status -eq "Up" -and
            ("$($_.Name) $($_.InterfaceDescription)" -match "TUN|Tunnel|TAP|Clash|mihomo|Meta|WireGuard")
        } |
        ForEach-Object { $_.Name })
} catch { }

if ($sysProxy) {
    $envNotes += "本机代理：系统代理（WinINET）开着并在听 → $sysProxy"
    $skip["test_proxy.py"] = "系统代理 $sysProxy 在接流量，它拿本地死端口当「死代理」样本，会被真代理接走"
    $skip["test_offline.py"] = "系统代理 $sysProxy 在接流量，.invalid 域名会被代理接走、回 502 而不是 DNS 失败"
    $skip["test_netdiag.py"] = "系统代理 $sysProxy 在接流量，它拿 .invalid 域名验「解析失败」，域名被接走就不算解析失败"
} elseif ($proxyHit) {
    $envNotes += "本机代理：$proxyHit"
    $skip["test_proxy.py"] = "本机有代理在听（$proxyHit），它把 7897 当「死代理」样本，会被真代理接走"
    $skip["test_offline.py"] = "本机有代理在听（$proxyHit），.invalid 域名会被代理接走、回 502 而不是 DNS 失败"
    $skip["test_netdiag.py"] = "本机有代理在听（$proxyHit），它拿 .invalid 域名验「解析失败」，域名被接走就不算解析失败"
} elseif ($proxyEnv) {
    $envNotes += "代理环境变量：$proxyEnv"
    $skip["test_proxy.py"] = "HTTP(S)_PROXY 已设置（$proxyEnv），代理探活结论不可信"
    $skip["test_offline.py"] = "HTTP(S)_PROXY 已设置（$proxyEnv），「断网」现场被代理接管"
    $skip["test_netdiag.py"] = "HTTP(S)_PROXY 已设置（$proxyEnv），.invalid 域名被代理接手，解析不会失败"
} elseif ($tunCards.Count -gt 0) {
    $envNotes += "本机代理：无端口在听、无代理环境变量，但有 TUN 虚拟网卡 $($tunCards -join '、')"
    $tunNote = "TUN 虚拟网卡在（$($tunCards -join '、')）"
    $skip["test_proxy.py"] = "$tunNote，它把「死端口」接成活端点，代理探活结论不可信"
    $skip["test_offline.py"] = "$tunNote，.invalid 域名被隧道接走、回 502 而不是 DNS 失败"
    $skip["test_netdiag.py"] = "$tunNote，它那条「解析失败」被隧道接走、变成了回包"
} else {
    $envNotes += "本机代理：未在听、无代理环境变量、无 TUN 网卡"
}

# 2) 前台抢焦点的东西：全屏窗口，或已知的播放器/音乐软件在跑
# 名字判据先摆出来：下面判断前台窗口是谁时就要用它，放到后面会因为「变量还没定义」
# 变成空模式——`-match $null` 对任何进程都为真，等于把每条都当播放器（踩过）。
$playerRe = "player|music|hifi|spotify|foobar|potplayer|vlc|mpv|kugou|kwmusic|cloudmusic|qqmusic"
$winApiOk = $true
try {
    if (-not ("WinApi" -as [type])) {
        Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public struct RECT { public int Left; public int Top; public int Right; public int Bottom; }
public static class WinApi {
    [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr hWnd, out RECT r);
    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint pid);
    [DllImport("user32.dll")] public static extern int GetSystemMetrics(int n);
}
'@ -ErrorAction Stop
    }
} catch {
    $winApiOk = $false
    $envNotes += "前台检测：拿不到 Win32 接口，跳过这一项自检"
}

$fgNote = ""
if ($winApiOk) {
    try {
        $h = [WinApi]::GetForegroundWindow()
        if ($h -ne [IntPtr]::Zero) {
            $r = New-Object RECT
            if ([WinApi]::GetWindowRect($h, [ref]$r)) {
                $sw = [WinApi]::GetSystemMetrics(0)
                $sh = [WinApi]::GetSystemMetrics(1)
                $w = $r.Right - $r.Left
                $hh = $r.Bottom - $r.Top
                $fgPid = 0
                [void][WinApi]::GetWindowThreadProcessId($h, [ref]$fgPid)
                $fgProc = (Get-Process -Id $fgPid -ErrorAction SilentlyContinue).ProcessName
                if ($sw -gt 0 -and $sh -gt 0 -and $w -ge $sw * 0.95 -and $hh -ge $sh * 0.95) {
                    $fgNote = "前台：全屏窗口 $fgProc"
                } elseif ($fgProc -and $fgProc -match $playerRe) {
                    # 播放器不一定铺满全屏（这台机上 hifiplayer 就是窗口化的），
                    # 但它压在最上面时，test_see / test_desk / test_approval 一样抢不到台上
                    $fgNote = "前台：播放器 $fgProc"
                }
            }
        }
    } catch { }
}

$playerNames = @(
    "QQMusic", "QQMusicSvr", "CloudMusic", "NeteaseCloudMusic", "KwMusic", "KuGou",
    "PotPlayerMini64", "PotPlayerMini", "vlc", "foobar2000", "Music.UI", "Spotify",
    "wmplayer", "mpc-hc64", "mpv"
)
# 名单式探测的毛病是**总会漏一个**：2026-12-27 这台机上跑的是 `hifiplayer-app`，
# 不在上面任何一条里，于是自检说「无播放器」，test_see / test_desk 两条照跑、
# 两条假红。所以上面那条 $playerRe 宽判据要一起用（不写 "audio"——`audiodg`
# 是系统常驻，那样等于这几条测试永远跳过）。
$players = @(Get-Process -ErrorAction SilentlyContinue |
    Where-Object { ($playerNames -contains $_.ProcessName) -or ($_.ProcessName -match $playerRe) } |
    Select-Object -ExpandProperty ProcessName -Unique)

if ($fgNote) {
    $envNotes += $fgNote
    $skip["test_see.py"] = "$fgNote 盖着，真窗口点击会被系统拒（有失败样本 work\see-fail.txt）"
    $skip["test_approval.py"] = "$fgNote 盖着，确认弹窗抢不到焦点，会等到超时"
    $skip["test_desk.py"] = "$fgNote 盖着，它那条「点在自己窗口上、被点前台」抢不回前台"
} elseif ($players.Count -gt 0) {
    $envNotes += "前台：播放器在跑（$($players -join '、')）"
    $skip["test_see.py"] = "播放器在跑（$($players -join '、')），它的窗口会盖住测试台、点击被拒"
    $skip["test_approval.py"] = "播放器在跑（$($players -join '、')），弹窗抢不到焦点"
    $skip["test_desk.py"] = "播放器在跑（$($players -join '、')），它盖住测试台，「点自己窗口」拿不回前台"
} else {
    $envNotes += "前台：无全屏窗口、无播放器"
}

# 3) 云端脚本：没 key 就别让 5 个脚本一个个报「缺 Key」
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

# 4) 模型端点：把**配了的每个**都探一遍，而不是只报当前那一个。
#    2027-01-02 修：以前只念 config.provider 一条，而这台机的 provider 是 local
#    → http://127.0.0.1:8686/v1（Qwen4 官方那套早删了），于是一行「模型端点：local → … 连不上」
#    天天挂着，实际用的是 strata 8080 的 qwen4-35b-a3b-balanced——提示和现实对不上，
#    看多了就没人信这一行了。现在逐条列，当前那个标「（当前）」。
#    仍保留原有作用：当前指向的端点连不上时，跳过跟随配置跑的 test_restore_live。
#    （2026-12-27 的起因：test_restore_live 跟随当前配置，配置指 local 而本地模型没起，
#      它拿不到工具回合，报「用了 restore=False」——看着像回退坏了，其实是端点没开。）
$cfgAll = $null
$cfgPath2 = Join-Path $root "config\config.json"
if (Test-Path -LiteralPath $cfgPath2) {
    try { $cfgAll = Get-Content -LiteralPath $cfgPath2 -Raw -Encoding utf8 | ConvertFrom-Json } catch { }
}

function Test-HttpReachable([string]$Url, [int]$TimeoutMs = 1500) {
    try {
        $u = [Uri]$Url
        $port = if ($u.Port -gt 0) { $u.Port } else { if ($u.Scheme -eq "https") { 443 } else { 80 } }
        $c = New-Object System.Net.Sockets.TcpClient
        try {
            $ok = $c.ConnectAsync($u.Host, $port).Wait($TimeoutMs)
            return [bool]$ok
        } finally { $c.Dispose() }
    } catch { return $false }
}

$activeName = if ($cfgAll -and $cfgAll.provider) { $cfgAll.provider } else { "" }
$activeUrl = ""
$activeReach = $false
$probeNote = @()
if ($cfgAll -and $cfgAll.providers) {
    foreach ($pp in $cfgAll.providers.PSObject.Properties) {
        $pu = "$($pp.Value.base_url)".Trim()
        if (-not $pu) { continue }
        $reach = Test-HttpReachable $pu
        $mark = $(if ($pp.Name -eq $activeName) { "（当前）" } else { "" })
        $probeNote += ("$($pp.Name)$mark → $pu " + $(if ($reach) { "可达" } else { "连不上" }))
        if ($pp.Name -eq $activeName) {
            $activeUrl = $pu
            $activeReach = $reach
        }
    }
}
if ($probeNote.Count -gt 0) {
    $envNotes += "模型端点：" + ($probeNote -join "；")
    if (-not $activeReach -and $activeUrl) {
        # 跟随当前配置跑的脚本（不是自己硬指服务商的那些）
        if ($skip.ContainsKey("test_restore_live.py") -eq $false) {
            $skip["test_restore_live.py"] = "当前配置的服务商 $activeName（$activeUrl）连不上——本地模型没启动时它会拿不到工具回合，报出来像「回退坏了」"
        }
        if ($Smoke) { $envNotes += "  · -Smoke 大概率也起不来（同一个端点）" }
    }
} else {
    $envNotes += "模型端点：配置里没读到任何服务商，跳过这项自检"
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
