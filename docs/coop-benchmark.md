# Windows 联机实机对照

这套工具在独立目录启动游戏、联机大厅和本机 CPU 推理服务，使用真实 F10 走地图、战斗和领奖。固定进阶 0、房主铁甲战士、队员静默猎手。只在测试驱动中设置大厅种子、核对开局，顾问不会得到种子或隐藏随机结果。测试驱动不进入玩家安装包。

## 准备

在 Windows 上安装游戏 v0.115.0、.NET 9 SDK 和 Python，按照 [mod/refs 的说明](../mod/refs/README.md) 放好三个编译引用。用自己的游戏路径、可信的标准模式角色权重目录替换下面两个变量，目录需要同时有战士和静默的模型。每个游戏副本预留数 GB，普通模式需要两个副本，并行模式需要四个。运行期间保持代码、游戏版本和权重不变。

在仓库根目录用 PowerShell 执行

```powershell
$game = 'E:\Steam\steamapps\common\Slay the Spire 2'
$models = "$env:LOCALAPPDATA\SpireAdvisor\models"
python -m pip install -r server/requirements.txt
dotnet build mod/SpireAdvisor.csproj -c Release
dotnet build scripts/CoopBench -c Release
python scripts/bench_coop.py --game $game --models $models --check --mode deep --timeout 300
```

快速验证会在两个客户端打开 F11，先启动自动操作，开启纯建议，检查面板和 F10 均无法恢复自动操作。解除锁定后检查没有自行重启，再用 F10 跑实战。快速验证在首场战斗暂停自动出牌最多 8 秒，让两端获得稳定的初始局面，完整对照无此暂停。两端都收到最终联合推演报告且至少有一个完整覆盖时返回 `verified`，只验证功能，不计入胜率。高负载下决策可能因队友先出牌而中断，可从两端的 `run.jsonl` 和 `advisor` 日志核对。

## 跑完整对局

```powershell
python scripts/bench_coop.py --game $game --models $models --mode balanced --seeds C00PTEST1234 C00PTEST1235
python scripts/bench_coop.py --game $game --models $models --baseline solo --mode deep --seeds C00PTEST1234 C00PTEST1235
```

第一条命令比较关闭推演与开启全套推演。第二条让两组都开战斗树搜索，只给实验组开启联机联合推演，适合测联合推演的增量。两组都保留团队路线、遗物分配与上游规则。每个种子执行两局，在相邻种子间交换执行顺序。

| 选项 | 作用 |
| --- | --- |
| `--seeds` | 1 至 12 位大写英文字母或数字，字母 O 按游戏规则转换为 0，拒绝重复种子 |
| `--speed 2` | 游戏时间倍率，允许 1 至 8。两组相同，推理仍按实际时间限时 |
| `--timeout 5400` | 每局的实际秒数上限，超时单独列出 |
| `--port 47931 --udp 33791` | 本机推理 TCP 端口和游戏 UDP 端口 |
| `--parallel` | 同时跑两组，各自有独立服务、游戏副本和存档，额外使用相邻的下一个 TCP 与 UDP 端口。适合检查流程，比较延迟建议串行 |
| `--frames` | 额外保存本机决策帧，会占用更多磁盘空间 |

## 看结果

输出目录为 `mod/obj/CoopBench/<UDP 端口>/<时间戳>/`。游戏副本按端口复用，存档和日志按本次运行、种子、组别及席位隔离。测试复制游戏文件，不向 Steam 安装目录写入内容。请勿上传游戏副本、权重或个人日志。

- `manifest.json` 记录游戏版本、代码及模型的 SHA-256、种子与参数。每个客户端的 `settings.json` 保留启动配置。
- `<种子>/<base 或 search>/result.json` 记录终局、层数和耗时。两端开局、角色、种子和终局需对应，双方都要有实际战斗操作。断线退出、弃局、两端结局不一致、超时、缺失动作等都不算输赢。
- `joint_reports` 统计已执行战斗动作中附有联合推演报告的次数。其中 `joint_responses` 有队友首步样例，`joint_complete` 有全部配对估值。`confirmed_search_changes` 统计与模型首选不同且与搜索候选一致的实选，`joint_changes` 只计其中来自联合搜索的部分。它们不能直接说明改选有益。
- `summary.json` 每结束一组就更新一次。只有两组均确认胜负才计入 `pairs`，其余计入 `excluded`。两组的 `win_rate` 为 0 到 1 的比例，`win_delta_pp` 为实验组减基线组的百分点。无有效配对时不输出胜率。有无效配对时返回非零退出码。
- 同一种子仍可能因操作时序和路线选择走出不同分支。应预先固定多个种子，关注各自独赢的配对数量、排除局数、实选变化和耗时。单个种子或一次实选无法证明胜率改善。
