# S7m-2c-13c FLUX.3 klein 真出图（ComfyUI 升版 + 补丁体系）

> 上一份：[S7m-2c-13 引擎运行环境](S7m-2c-13-引擎运行环境.md)。
> 13b 交付时留的缺口是「ComfyUI 能起不能出图」：它的 `models/` 是空的、权重在
> `D:\AI-Models`，而且源码是 2024-08 的 b334605，不认新模型。当时给了 A/B 两条
> 路让用户拍板，用户回单个字母 **B** = 升源码。

## 一、目标与判据

目标：把 ComfyUI 源码升到认 FLUX.3 的版本，用**本机已有**的三件权重量出一张图。

判据（全部要同时成立）：
1. `/system_stats` 返回 200，且 `/object_info` 里能看到 `UnetLoaderGGUF` / `CLIPLoaderGGUF`
2. `CLIPLoader` 的 `type` 选项里有 `flux3`
3. 三件权重出现在对应下拉列表里（说明额外模型路径被读到了）
4. 真落一张 1024×1024 的图
5. 零下载、零付费

## 二、改动清单

入库（已提交）：`b9a0811` / tag `s7m2c13c-2026-12-30`

| 文件 | 改了什么 |
|---|---|
| `core/infra/engine/runtime_env.py` | `-r` 指向的文件加指纹（`stamps`）做增量判断；通用条目一次挂全部镜像当 extra-index；装完调补丁模块，结果写进 `state.patches`；`state()` 透传 `patches` |
| `core/infra/engine/patches/comfyui.py` | **新增**。三处源码补丁，各自幂等，对不上源码只报不动 |
| `core/infra/engine/patches/__init__.py` | **新增**。说明为什么补丁必须放版本库里 |
| `core/infra/engine/manifest.py` | `Runtime` 加 `patches` / `model_root`，`parse_runtime` 透传 |
| `core/infra/engine/manifests/comfyui.json` | pip 加 `gguf>=0.13.0`、`protobuf`；加 `patches: "comfyui"`、`model_root: "D:/AI-Models/image"` |
| `tests/test_engine_env.py` | 42 → **49** 项，补 7 项：补丁装完自动打、重装幂等不叠加、源码变了不硬改 |

不入库（`engines/` 在 gitignore，靠补丁重打）：

| 位置 | 状态 |
|---|---|
| `engines/comfyui/src/ComfyUI` | `b334605` → **`b1236404`（v0.50.0）**，完整克隆，139.9MB（原 16.2MB，新版含前端资源） |
| `engines/comfyui/src/ComfyUI/custom_nodes/ComfyUI-GGUF` | city96，depth=1 |
| `engines/comfyui/src/ComfyUI/extra_model_paths.yaml` | 已改为由补丁生成 |
| `engines/comfyui/runtime` | 补装 22 个包（前端包 / 9 个 workflow-templates / alembic / av / comfy-kitchen / comfy-angle / gguf …） |

## 三、决策与真坑

**决策 1：选 B（升源码）而不是 A（补个 SDXL 当天出图）。**
A 只是让服务能出图，不等于能用用户的 klein 权重。B 一次到位，代价是踩版本兼容。

**决策 2：认知修正——手上不是 FLUX.2，是 FLUX.3 Image Klein。**
这条改了后面全部判断：
- 编码器是 **Qwen3-VL-4B**，不是 gemma-3-12b
- 之前「klein + gemma-3-12b 张量形状不匹配（期望 ~1024 维、实测 2048/3840）」的根因
  就在这里：**gemma 根本不是 klein 的编码器**
- 官方要求 ComfyUI ≥ v0.41.3

**决策 3：补丁放版本库里，不放 engines/。**
`engines/` 不入版本控制，补丁写在那儿一重装、一 `git pull` 就没了，等于把
「能起不能出图」这个坑重新埋回去。所以补丁做成 `core/infra/engine/patches/<名>.py`，
manifest 写 `runtime.patches`，每次装完自动重打。

**真坑 1：增量安装只看命令串会漏掉 requirements 内容变化。**
`-r requirements.txt` 这条命令一个字没变，内容却从 v0.41 涨到 v0.50（多了前端包、
9 个工作流模板、SQLAlchemy、alembic、av、comfy-aimdo、comfy-kitchen、simpleeval、
blake3、pydantic-settings、PyOpenGL、comfy-angle）→ 只比字符串就「全都装过了」直接
跳过 → 起服务 ImportError。用 `size + st_mtime_ns` 的 sha1 指纹修掉（用 ns 是因为
同一秒内改两次文件，秒级精度看不出变化）。

**真坑 2：整条换源重试，撞上阿里源某个 whl 的 CDN 卡死。**
清华缺 `comfyui-workflow-templates-media-assets-02==0.1.36`，自动退到阿里源；阿里源
有这个包，但卡在 `comfyui_frontend_package-1.62.4`（15MB）下载上，**5 分钟一个字不
输出**，进程 55MB / CPU 1s 空转。实测同一台机器：官方源 5 秒下完、清华 1 秒（缓存），
所以不是包坏了，是那个源的 CDN。改成**一次把其余镜像都挂成 `--extra-index-url`**，
让 pip 自己挑，不再整条重来。自带索引的条目（cu126 的 torch）不许挂 extra，否则会
静默装回 CPU 版。

**真坑 3：GGUF 节点不认 flux3 架构。**
`flux3-image-klein-Q8_0.gguf` 是 **sd.cpp 生态**量化的，**不带 `general.architecture`
字段**。节点此时退回 `detect_arch` 去猜，而 `IMG_ARCH_LIST` 里连 `flux2` 都没有 →
`This model is not currently supported - (Unknown model architecture!)`。
但键名 `content_mode_blocks.image.0.q_proj.weight` / `txt_mode_blocks.4.mlp_in.weight`
**就是 ComfyUI 自己 `comfy/ldm/flux3/model.py` 的模块名**，改按键名认领即可。

**真坑 4：编码器被认错型号，采样时报张量维度错。**
先报 `mat1 and mat2 shapes cannot be multiplied (89x2560 and 20480x3072)`：
模型要 20480 维文本特征，CLIP 只给了 2560。挖到底是 `sd.py` 认 Qwen3-VL 型号靠
`model.visual.deepstack_merger_list.0.norm.weight` —— **视觉塔**的键；而 gguf 把视觉塔
单独放进 mmproj 文件，只加载语言部分时这个键不存在 → 认不出型号 → 不走 `flux3_te`
那条分支 → 输出裸的最后一层 2560。

**关键发现（省了 4.5GB 下载）**：`Flux3Qwen3VLModel` 是
`layer=[4,8,12,16,20,24,28,32]` 的 **8 层 tap**（8 × 2560 = **20480**），
**只用语言部分、不需要视觉塔**。所以不用去下官方
`qwen3vl_4b_int8_convrot.safetensors`，把型号判定改成「缺视觉塔时按 hidden 反推」
就够了（2560→4B、2048→2B、4096→8B）。

## 四、遗留风险

1. **补丁靠字符串匹配上游代码**。上游把 `IMG_ARCH_LIST` 那行或 `detect_te_model`
   那几行改了，补丁会报「对不上」而不硬改——能力退化但不会把文件写坏。日志里有提示。
2. **`sd.py` 那个 fallback 偏宽**：纯文本 Qwen3（hidden 2560、有 `q_norm`）也会被
   判成 QWEN3VL_4B。只有在拿纯 Qwen3 gguf 当 flux3 编码器时才会走到，实际不会这么用。
3. **`common/` 同时挂 `text_encoders` 与 `vae`**，下拉列表里混出 gemma、ltx 的 vae、
   Qwen_Image-VAE 等。按文件名选，选错在加载时报维度不对。要更干净得建子目录或软链，
   本轮没做。
4. **只验证了 t2i base 路径**。`image_flux3_klein_distilled_t2i`、`image_flux3_klein_image_edit`
   两个官方模板没验；lora 叠加、更大分辨率（OOM 边界）也没验。
5. **全量回归没跑**，只跑了 `-Only engine` 13 支（152s）。上一刀全量 209 支全绿，
   本轮改动集中在 engine 层，但保守起见下次改动前应补一次全量。
6. **代理只在需要时挂**。本轮 git 走 GitHub 用的是
   `git -c http.proxy=http://192.168.31.128:1082`（手机 Shadowrocket 共享），
   用 `$env:HTTPS_PROXY` 会 schannel 握手失败。

## 五、验证输出

```
服务起来：True  9s          # 另一次 16s（首启做数据库迁移）
/system_stats HTTP 200
节点总数 1185
  UnetLoaderGGUF   有       CLIPLoaderGGUF   有
CLIPLoaderGGUF.type 选项： … 'flux3' …        # v0.50 认 flux3
UnetLoaderGGUF.unet_name： [['flux3-image-klein-Q8_0.gguf']]
CLIPLoaderGGUF.clip_name： … ['Qwen3VL-4B-Instruct-Q4_K_M.gguf', 'flux2-vae.safetensors', …]
VAELoader.vae_name： … ['flux2-vae.safetensors', …]

提示词：雪原日出 · 蒸汽机车
steps 15 / cfg 1 / er_sde / simple / denoise 1 / 1024×1024
跑完 55s，产出 1 个文件 → flux3_klein_test.png  1901 KB
```

补丁验证（把两处源码 `git checkout` 复原成上游原版后，让补丁模块自己打）：

```
· GGUF 架构白名单：已加 flux2 / flux3
· GGUF 按键名认领架构：已打上
· Qwen3-VL 语言-only 也能认型号：已打上
· extra_model_paths.yaml：已指向 D:/AI-Models/image
第二次：{'gguf': '已打过', 'sd': '已打过', 'yaml': '已存在'}     # 幂等
```

测试与回归：

```
test_engine_env.py  全绿：49/49
regress.ps1 -Only engine → 全绿：13 个脚本，152s，清掉 12 项测试残留
```

## 六、回滚

| 要退什么 | 怎么做 |
|---|---|
| 退源码版本 | `git -C D:\Halm\engines\comfyui\src\ComfyUI reset --hard b334605` |
| 退补丁机制 | 删 `core/infra/engine/patches/`，去掉 manifest 的 `patches` / `model_root`；补丁打进去的源码改动也会随下一条 reset 消失 |
| 退整个环境 | `envm.remove(mgr, "comfyui")`——删 `engines/comfyui/runtime`（4.2GB），不影响 `D:\AI-Models` |
| 退代码提交 | `git reset --hard 7bb7fca`（13b 那笔），tag `s7m2c13c-2026-12-30` 删掉 |

**`D:\AI-Models` 全程只读挂载，没有任何写入**：没有复制、没有改名、没有删。
