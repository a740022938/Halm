# S10-5-YouTube 组件不进包

- 阶段：S10
- 日期：2027-01-02
- 状态：已完成
- 执行：助手 · 拍板：用户

## 1. 目标

交付包不再背 YouTube 那套 140 MB（pot 43.7 + deno 96.5），默认只带 yt-dlp + ffmpeg；谁要下 YouTube，谁在 FreeDL 页点「🧩 YouTube 组件」按需补，或自带代理。

## 2. 改动清单

| 类型 | 路径 | 说明 |
|---|---|---|
| 修改 | `packaging/build.ps1` | 新增 `-YouTubeCore` 开关；默认铺内核时 `/XD pot deno` 剔掉这两个目录，开关打开才带，并把它们列入必检 |
| 修改 | `tests/test_packaging_guards.py` | 31 → 33：钉住「默认不带 YouTube 那套」与「开关存在」 |
| 新增 | `docs/ops/施工日志/S10-5-YouTube组件不进包.md` | 本日志 |

## 3. 验证命令与真实输出

```powershell
Set-Location D:\Halm; pwsh -NoProfile -File packaging\build.ps1 -Engines None -NoSmoke
```

```
== 带下载内核（yt-dlp / ffmpeg） ==
已带下载内核：180.4 MB（yt-dlp + ffmpeg（YouTube 组件按需补））
== 瘦身（剔用不上的部件） ==
瘦身省下 81.1 MB（599.6 → 518.5 MB）
壳目录 518.5 MB
```

```powershell
Get-ChildItem D:\Halm\build\exe\dist\Halm\engines\freedl\tools
Test-Path ...\tools\pot ; Test-Path ...\tools\deno
```

```
Mode  Name           MB
d---- ffmpeg     157.80
-a--- yt-dlp.exe  22.60
pot=False  deno=False
```

```powershell
# 少了 pot/deno 还能不能下东西（10 MB 本地直链，产物自己的后端）
probe_freedl.py <dist> 18792
```

```
PING {'ok': True, 'app': 'FreeDL', 'pid': 15920}
CFG {"download_dir": "C:\\Users\\卷王\\Downloads\\FreeDL", "ffmpeg_dir": "", "port": 18787, "hf_dir": ""}
ADD {"ok": true, "ids": ["d88dc7f06c"], "skipped": [], "invalid": []}
JOB {"id": "d88dc7f06c", "status": "done", "size": "10.00MiB", ...}
FILE ...\probe.bin exists=True size=10485760
RESULT PASS
```

```powershell
python -X utf8 tests\test_packaging_guards.py
python -X utf8 D:\Halm\build\make_zip.py ...slim.zip
```

```
打包护栏：33/33 通过
完成 229.3 MB  用时 22s  -> ...Halm-1.1.6-20270102-x64-slim.zip
zip: 条目 2618 坏块 None；pot/deno 是否混进来: False；主壳 config.json 是否被带: False
```

结论：通过。壳 518.5 MB（原 658.6）、zip 229.3 MB（原 288.0），下载主链路不受影响。

## 4. 遗留与风险

- 遗留：`pot` 缺席时 YouTube 只能拿到 storyboard（缩略图级），页面上按钮的 `confirm` 已写明「不补的话 YouTube 只能下到缩略图」；这一条不改。
- 风险：用户在**无代理**的机器上点「🧩 YouTube 组件」会失败（虚拟机实测就是这一条）。已经和用户确认「谁要用谁自己解决代理」，故不在本轮改文案；将来要改就是「失败时摊开真实原因 + 提示离线可用」。
- 遗留（不是软件问题）：虚拟机走 VirtualBox NAT、不吃手机那台 Shadowrocket 的 `192.168.31.128:1082`，所以 GitHub / gh-proxy 都超时。要给虚拟机联网：在 guest 里设系统代理，或把网卡从 NAT 改桥接。

## 5. 回滚方式

```powershell
cd D:\Halm; git revert --no-edit <本刀 sha>
# 或者自用打包时带上 YouTube 组件：
pwsh -NoProfile -File packaging\build.ps1 -Engines None -NoSmoke -YouTubeCore
```
