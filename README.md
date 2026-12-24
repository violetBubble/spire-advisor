# SpireAdvisor — Slay the Spire 2 AI Advisor & Auto-Play Mod

> **中文简介**：《杀戮尖塔2》（v0.115.0）游戏内实时 AI 决策顾问与可观赏自动爬塔 Mod（**v1.9.0**）。内置零 Python 自动引导本地推理服务（国内多镜像自动测速与防龟速下载），完整支持最新 `Calc6r6`（`reset_flags=268434203`，34 表，100% 动态兼容 `Calc6r4`）、全 6 角色 1207 专精控制架构（v2.2）与恐惧模式（Dread）开源 [SpireNet](https://github.com/YuuLuo/spirenet) 强化学习模型，支持标准/恐惧模式感知自动选模、恐惧模式结算自动重开、F11 自定义速度模板、单语言界面切换、掌机可点击折叠 HUD 与实时缩放，实时展示动作概率、胜率 P(Win)、顶栏实时胜率、局面估值 V 与游戏画面 Top-K 高亮框，支持单步辅助点击（F9）与可观赏自动爬塔（F10）。默认只读、不改游戏规则与存档。
>
> **English Summary**: Real-time AI tactical advisor overlay, native top-bar live win-rate indicator, on-screen Top-K highlights, single-step assist (F9), and watchable auto-play (F10) for **Slay the Spire 2 (v0.115.0)** (**v1.9.0**), backed by an auto-managed pure-Python zero-Python local [SpireNet](https://github.com/YuuLuo/spirenet) inference server with full `Calc6r6` (`reset_flags=268434203`, 100% `Calc6r4` backward compatible), 1207 per-character control modules, & Dread-mode support across all 6 characters, Standard-vs-Dread mode-aware auto model switching, Dread-mode auto-restart, F11 Custom Speed Presets, single-language UI selector, handheld clickable fold/details controls, and live HUD scale / Top-N / Top-P filtering. Strictly fair-play (public screen state only), read-only by default, cross-platform Windows & macOS.

---

## What's New in v1.9.0 / v1.9.0 更新亮点

- **Slay the Spire 2 `v0.115.0` Adaptation / 全面适配官方 `v0.115.0`**：
  - Adapted `mod/HostSrc/` (`MelodyCmd.Walk`, `ConductorsBaton._triggeredCompletions`, `YahPower`, `DamagePreviewTiming.Immediate`, `ValueProp.IsAoe`) and refreshed `vocab/fair-localization-eng.json` (`commit 5b7e59a8`). Zero model ID changes between `v0.114.0` and `v0.115.0`, so all existing SpireNet weights work out of the box.
- **Core Stability, Launcher & Gameplay Bugfixes / 核心稳定性、启动器与对局机制修复**：
  - **Windows Save-File Handle Lock Fix**: Replaced `Process.Start` for managed Windows sidecar launches with documented Win32 `CreateProcessW` + `PROC_THREAD_ATTRIBUTE_HANDLE_LIST` (inheriting only `[NUL, stdout, stderr]` and stripping `SENTRY_GODOT_LIB_PATH`) so `progress.save` / `current_run.save` handles are never locked by background Python processes.
  - **Shop `NMerchantCard.DoRelicFlash` Crash Fix**: Added a read-only Harmony `AsyncActivityTracker` wait for in-flight shop relic flash tweens before purchases and raised `autoplay_delay_shop_open_ms` minimum to `600 ms`.
  - **Port `47800` Collision Protection**: Replaced blind TCP connect checks with a framed `hello` handshake probe; when a foreign app occupies `47800`, SpireAdvisor automatically falls back to a free loopback port.
  - **Installer Self-Check Circuit-Breaker & Store Python Support**: Fixed `start_server.ps1` / `start_server.sh` to recognize Microsoft Store Python & PEP 773 `pymanager`, capture and log real `import torch` errors, immediately circuit-break with actionable guidance on Windows VC++/DLL/pagefile errors (`WinError 126/1114/1455`) instead of retrying across mirrors for 1+ hour, and cap `--force-reinstall` to 1 attempt.
  - **Combat, UXGuard & Apple Silicon MPS Fixes**: Added `TheGambitPower` lethal-cliff awareness in `ObsEncoder.Calc` & `removal-ratings.json`; updated `UXGuard` for `DOLLYS_MIRROR` anti-Curse ban, `FIDDLE`×`GAMBLING_CHIP` 0-discard safeguard, `LAVA_LAMP`/`WING_CHARM` relic-before-card order, `Ectoplasm` gold-deferral skip, and `v0.114`/`v0.115` counter relics (`GALACTIC_DUST`, `ROYALTIES`, `PENDULUM`, etc.); switched `Calc6r6` `scatter_reduce` indices from `int64` to `int32` for Apple M1 MPS safety.
- **UI, Custom Presets, Single-Language & Handheld Improvements / 界面、自定义模板、单语言与掌机优化**：
  - **Mod & Complete Model Version Display**: HUD & F11 Settings display `v1.9.0` and full untruncated model filename + `vXXXXXX` training step + protocol tag (`Calc6r6`/`Calc6r4`).
  - **F11 Custom Speed Presets**: Save, overwrite, load, and delete named custom presets storing all 12 timing & scan parameters (persisted in `SpireAdvisor.config.json`, preserved across Reset Defaults).
  - **Single-Language UI Selector**: Added F11 Language selector (`Follow Game` / `简体中文` / `English`, live refresh, zero bilingual mixing).
  - **Handheld & Display Controls**: Added clickable HUD `[Details]` and `[Fold]` (collapsible draggable mini-pill) buttons, live F11 `HUD Scale` (`65%–180%`), `Top-N`, `Top-P` cumulative filter, combat extra-rows toggle, `HFlowContainer` narrow-screen wrapping, and HUD row scrolling.

---

## Model lookahead / 模型分支推演

**v1.9.0-coop.15** · 游戏版本 **v0.115.0**。一起更新 Mod 和配套推理服务，沿用现有角色权重。F11 选择推演模式，F7 展开估值。单人和联机均可使用。旧服务不支持推演时，仍可使用原推荐。

| F11 模式 | 战斗预算 | 局外预算 | 单席战斗最多连续决策 / 抽样组 |
|---|---:|---:|---:|
| 关闭 Off | 0 | 0 | 0 |
| 快速 Fast | 200 ms | 500 ms | 2 / 1 |
| 均衡 Balanced（默认） | 500 ms | 1500 ms | 7 / 4 |
| 深入 Deep | 2000 ms | 5000 ms | 12 / 16 |

- **A10 双人战斗** 推演补充了部分敌人强化、塞牌、多段攻击、跨席位给药和回合结束效果。遇到流沙时，F7 只显示本人倒计时，无法确认队友倒计时就跳过联合推演。可用[双人实测与回放工具](docs/coop-benchmark.md)复查覆盖范围。
- **纯建议模式** 在 F11 打开「纯建议」会停止自动操作，锁定 F9、F10 和自动重开。建议、高亮、团队分配与推演仍可看，已提交给游戏的动作仍会结算。关闭纯建议后需要手动重新启用自动操作。
- **如何开启** 在 F11 选择「均衡」或「深入」，再开启「战斗树搜索（实验）」。默认关闭，切换后从下一次推理请求生效。快速模式只做一次抽样，仅供查看。战斗中的 F9、高亮和主列表保留上游推荐。树搜索最终选出不同动作时，面板会并列显示「模型首选」和「F10 树搜索」。联机路线和共享宝箱分配独立生效。队友疗愈默认关闭。
- **单席搜索何时改选** 每组假设覆盖所有合法起手，后续用 PUCT 树搜索，模型策略引导探索，在下一回合抽牌后用同一角色模型的 P(Win) 估值回传。至少两组完整比较且估值向量有差异，候选的平均估值最高，并在每组按显示精度都并列或独占第一、严格超过原推荐，才可能改选。没有给攻击、防御、结束回合或任何牌额外加减分。
- **保留原推荐的情况** 上游 UXGuard 干预、强制选择、危险阶段标记、分支不完整、清场或倒下导致估值时间点不同、样本不足或结论不稳定。F7 显示比较组数与结果。主面板出现「自动候选」时，F10 仍会在点击前复核现场，局面变化后重新决策。
- **耗时** 推演与 F10 点击延迟并行。树搜索等待从收到原推荐开始。单席均衡最多 500 ms。联机均衡若首批及时返回且所有起手仍可完整比较，每个尚在行动的席位有 500 ms，合计最多 2 秒。有分支无法继续时 F10 不等剩余预览。深入最多 2 秒。到时没有最终报告就执行原推荐。已开始的模型批次可能稍晚结束，新局面会抢占后续计算。
- **读数**。主列表百分比表示原模型的动作偏好。单席推演显示本机角色估值，联合推演显示各席位估值的平均数。顶栏的团队概览只看局外资源与地图。覆盖数为可展示分支数 / 可选动作数。F7 内的「一步」和「下回合」对应不同时间点，请比较同一时间点的数值。清场只表示当前战斗结束。
- **敌方**。依次显示当前、下一轮、下两轮可见招式的格挡前总伤害和附加意图。多种招式显示可能范围及效果集合，`~` 代表条件或随机，`?` 代表信息不足。后两轮按当前状态分别预测，不保证同时发生。结束掉血取自上游当前回合计算。阶段转换、复活、眩晕阈值、爆炸等按可用的公开标记提示。
- **战斗**。利用手牌消耗、目标预览、多段攻击、格挡、抽弃牌、部分状态、药水与充能球生成假设。单席搜索只推演本机动作，队友实际行动后重新评估。未知抽牌从可见牌池抽样，敌人只使用上游公开的意图和 FORECAST 候选。推演不读取游戏种子、隐藏牌序或未揭晓的随机结果。
- **联机联合推演** F11 默认开启，适用于 2–4 人联机的均衡、深入档。将队友已经拿到的手牌单独发送给配置的推理服务，仅供联合推演。原版队友面板只显示手牌数量、永久牌组和悬停信息，整手牌超出该面板的展示范围。关闭此开关即可停止发送队友手牌。队友无需安装 Mod。
- **当前手牌与后续抽牌** 每个角色模型只看自己的手牌，各起手和各组假设从同一副实际手牌开始。均衡推演 2 组、每席最多 7 轮，深入推演 3 组、每席最多 12 轮。后续未知抽牌仅从公开牌组扣除匹配的手牌后抽样，不读取队友抽牌堆、弃牌堆、消耗堆或未来牌序。临时生成、战斗中升级或已使用的牌可能使剩余牌池有偏差。F7 的出牌顺序和队友响应是模型预测，不会操作队友。
- **状态校验** 每次本机出手前重新核对队友手牌。快照缺失、不匹配或服务版本不支持时回退到单席分析或原推荐。普通战斗推荐、团队胜率、地图和遗物评估不接收这份手牌快照。开启 `dump_frames` 后会在本地额外记录 `.hands` 文件，请勿公开上传对局日志。
- **联合搜索何时改选** 还需开启「战斗树搜索」。全部合法起手在每组都得到全队估值、估值向量有差别，且某一候选每组都领先模型首选并达到当组最高，才允许 F10 改选。清场与未清场混在一起、超时或部分分支缺失时保留原推荐。遇到缺少队友模型、队友都已结束回合、有人阵亡、特殊阶段、充能球或箭矢等无法建立联合推演的情况，沿用单席分析或原推荐。上游强制选择和禁用项仍优先。
- **小啃兽** 标准模式下，当前意图和公开招式编号同时吻合时，模拟「攻击并格挡」（单人、双人）和强化加力量，更新下回合伤害。招式数值参考[小啃兽资料](https://slaythespire.wiki.gg/wiki/Slay_the_Spire_2%3ANibbit)与[联机规则](https://slaythespire.wiki.gg/wiki/Multiplayer)，并用本机 v0.115.0 单人、双人实录核对进阶 0。其他怪物的同名意图不会套用这些数值。
- **提前结束** F7 显示推演中清场或倒下的步数。日志的 `lookahead.search.endings` 记录起手、抽样编号和假设路径，路径里的行号对应每一步各自的局面。单席搜索遇到没有下一回合的路线时，F10 保留上游推荐。
- **稳定性**。多组假设下，只有都能到达下回合的可比分支参与「领先次数」。按界面精度并列时不计领先。没有足够可比数据时不显示次数。这个频次不能当作决策正确率或实测胜率。
- **局外**。选牌与跳过、卡包、已知奖励、商店购买、删牌、升级、休息、公开的确定性预览等按相同地图和库存比较。打铁及商店删牌展示已评估目标的范围。同层估值不包含未结算的额外遗物触发。地图保持资源不变，按单人模型或团队推荐逐层展开可见路径，不提前确定问号房间的内容。
- **覆盖边界**。复杂卡牌脚本、未公开的事件结局、尚未确定数值的敌人行动、特殊阶段及无法可靠模拟的组合可能只显示一步估值、公开提示或原推荐。预算耗尽也会留下未评估的分支。目前没有足够样本证明胜率提升。启用 `log_decisions` 可在决策日志的 `lookahead` 字段查看已返回的分支。

**Experimental combat search** is off by default. Select Balanced or Deep in F11 and enable Combat search to let F10 use it. F7 shows the result. Combat highlights, F9 and the probability list keep the upstream policy. If a completed search changes the F10 pick, both actions appear above the list. Co-op routes and chest allocation work independently. Mend is off by default. Each sweep covers every legal first action. PUCT uses the same model for continuations and backs up its next-turn P(Win) estimates. An alternative must beat the original and share the lead in every complete comparison, with at least two distinct sets of estimates. Upstream guard decisions take priority. Unknown outcomes, insufficient evidence and missing reports keep the original choice. The client checks the live state before acting. Public forecasts and sampled draws are conditional on allies holding. These comparisons do not establish a higher win rate.

### 离线复核

在源码目录运行 `python scripts/compare_combat_search.py --checkpoint <本机角色权重.pt> --mode balanced --details <该角色的帧目录>`。可传入多个目录，帧由 `dump_frames` 生成。工具只比较有多个动作的公开战斗帧，逐帧检查上游动作、概率与估值是否保持一致，并统计搜索候选变化、保留原因与耗时。每帧独立评估，缺少实战历史，同一决策可能包含多次刷新。实际操作请对照 `log_decisions` 的 `chosen`、`top3`、`lookahead.search` 和 `advisor.log` 的 `combat search applied`。

在 v0.115.0、进阶 0 的两场双人首战中，用深入模式独立回放 91 帧。旧版有 58 帧无法完成比较。新版其中 48 帧所有起手均能推到下回合，另外 10 帧沿上游原推荐推演会在本回合清场。每帧均来自小啃兽战斗，结果不能外推到其他敌人或整局胜率。

**实机对照** 参见[Windows 双开测试说明](docs/coop-benchmark.md)。可对比全关闭与开启推演，或只切换联合推演。只统计两组都有明确胜负的同种子对局。

## Co-op Advisor / 联机顾问

The co-op build **v1.9.0-coop.15** targets Slay the Spire 2 **v0.115.0**. The host or guest can install it independently. Update the mod and its bundled server together. You can keep your existing weights.

联机版 **v1.9.0-coop.15** 适配 **v0.115.0**。需要建议的房主或队员安装即可。请同时更新 Mod 和配套推理服务，原有权重可沿用。

- **Team win** averages one estimate per supported seat on a shared view of the map, decks, relics, HP, potions and gold. Each role uses its matching checkpoint. Current hands, private choices and tactical combat state are excluded. This is a run-level estimate with no co-op calibration. Spectators keep receiving estimates while a teammate is alive. Death and revival trigger a fresh evaluation. The last model mean stays visible while the new request is pending. The local character model still chooses actions.
- **团队胜率**按席位等权平均。每个席位由对应角色的模型根据公开地图、牌组、遗物、血量、药水和金币估算。重复角色也分席位计算。这里估的是整局通关前景，不计手牌、私人选项和本回合攻防，尚未用联机样本校准。出牌仍由本机角色模型负责。
- **阵亡观战** 仍有队友存活时，阵亡玩家的顶栏和顾问面板继续更新。角色阵亡或复活时立即请求重新估值，丢弃此前未返回的结果。等待期间保留上一次模型均值。资源分只用于「资源影响」，不会改写胜率。
- Hover over the HUD or top bar to see how many seats were evaluated. Install the same role and mode checkpoints on each client for comparable estimates. Updates are asynchronous. If no compatible model is available or the server predates this feature, the display falls back to **Local estimate**.
- 将鼠标悬停在 HUD、折叠条或顶栏的胜率上，可查看已评估的席位数。建议各端放入相同的全队角色权重和对应模式的模型。权重不全时只平均可评估的席位，全部缺失或服务端版本过旧时显示**本机估算**。各端异步刷新，刚出牌、领奖或切换房间时可能短暂不同。
- Click the estimate to display a seat's **resource impact** in percentage points (pp). It compares the current estimate to replacing the seat's HP, potions and gold score with the other players' mean.
- 点击可切换到**资源影响**。固定模型基准，用其余队友的平均资源分替代该席位的分数，再比较团队估值。例如当前估值 62%，替代后 60%，显示 `+2.0 pp`（高 2 个百分点）。资源分只看血量比例、药水数量和金币，不衡量输出、支援或操作水平。
- **团队路线** 联机地图按坐标对齐路线，用各席位角色模型在公开局面下的动作概率等权平均。每人一票，重复角色也各自计算。F10 只投下一站。推演开启时，后续路线也逐层采用相同方法，F11 的「联机路线」控制预览线显示。团队偏好不代表通关概率。
- **共享宝箱** 列表上方同时显示「个人首选」和「F10 分配」的遗物名称，选中同一件时合并显示。宝箱上用金色标记个人首选，青绿色标记不同的 F10 分配。即使只显示第一名也能看到两项，关闭高亮时只在面板显示。列表百分比始终是个人选择率。F7 可看全队分配、自己的席位和已有投票。
- **为什么两项会不同** F10 保留已投票的选择，枚举剩余席位各拿不同遗物的分配。每种方案把全部遗物放入相应角色的库存，在同一层由各角色模型重新估算通关前景，取席位平均值最高者。F7 显示比较数量和原偏好分配的对照估值。未模拟拾取后的额外触发。估值并列时优先保留原偏好方案，估值不完整、投票冲突或超大宝箱超过预算时沿用偏好分配。投票变化时重新计算，F10 按点击前有效的方案投票。最终归属由游戏结算。个人奖励和商店沿用个人推荐。
- **队友疗愈默认关闭** 火堆保留自己休息回血、锻造等个人操作。顾问不推荐给队友疗愈，F10 不会为疗愈等待或选人。游戏原有的手动疗愈仍可用。需要恢复时可在 F11「功能开关」中打开「队友疗愈」（配置项 `coop_mend`）。
- **开启后的火堆顺序** 若本机首选疗愈且目标尚未行动，各席位模型先比较分别给每人疗愈后的团队估值。更适合接受疗愈的一方先做个人操作，同分按席位顺序，避免双方互等。F10 只会对已经在本次火堆成功完成操作的队友执行疗愈。选牌中、取消选择和等待超时都不算完成。
- **开启后的疗愈复核** 队友操作结算后按实际血量和牌组重算。各席位的模型分别估算疗愈和本机最偏好的个人操作（休息或锻造）之后的通关前景，按席位等权平均。满血目标不追加疗愈。锻造按可模拟升级中最高的团队均值估算，实际选牌仍由本机模型决定。未模拟特殊触发，也没有设定固定血量线或修改模型分数。F7 可查看估值，关闭推演也会复核。
- **显示与执行** 地图和火堆的团队建议排在首位，百分比保留本机模型的原始偏好。各端使用相同的 Mod、服务端和全队角色权重，公开局面相同时才可比较。缺少兼容权重或遇到无法估算的操作时保留个人推荐。若已开启队友疗愈且首选疗愈但无法完成复核，F10 等待手动处理。药水和上游强制操作优先。决策日志的 `party` 字段记录团队建议，`top3` 记录本机原始排序。
- **Team choices** Each seat's model scores the same public positions. Map votes and previews use the mean travel policy. Shared chests show your personal favorite and your F10 allocation by name, combining them when they match. Gold marks the favorite and teal marks a different allocation. Percentages show local preferences. F10 respects votes and compares the mean model win estimate of distinct post-pick inventories, excluding extra pickup triggers. Incomplete comparisons fall back to total policy preference. F7 shows all assignments and votes. Use matching checkpoints for every role on both clients.
- **Campfires** Mend is off by default for recommendations and F10. Rest, Smith and manual targeting remain available. Enable “Mend Teammates” in F11 to opt in. When enabled, F10 waits for a successful choice by the intended recipient. To prevent mutual waits, the player whose hypothetical receipt of Mend yields the higher team estimate takes their personal action first. Seat order breaks ties. After settlement the models compare Mend with the local policy's preferred Rest or Smith on the updated public map. Smith uses the best team mean among projectable upgrades. The local model still chooses the actual card. Extra triggers are omitted. Missing estimates require a manual choice if Mend is preferred. This review works with lookahead off.
- Each game client selects its model independently, including when two clients share one inference server.
- 每个客户端独立选模，本地双开时可共用一个推理服务。服务缓存最近 4 个兼容的角色模型，活跃客户端仍持有正在使用的模型。每个模型最多缓存 16 个公开概览估值。角色相同也不共享对局历史或待处理的推演。
- **Advice only** locks F9, F10 and automatic restarts. Unlocking leaves automation off. **Joint combat** samples public decks and alternates role policies on a shared board. F7 displays hypothetical replies. Automatic changes require combat search, complete paired estimates and consistent agreement. Only the local seat is controlled.
- Recommendations for targeted potions and co-op cards identify teammates by name and seat.
- 药水和团队牌的推荐会标注目标队友的游戏内名称和席位。
- Press F10 during a co-op run to let the advisor play cards, claim rewards, and vote for rooms for your seat. Enable it separately in each client. Auto-restart and F9 single-action assist are single-player features.
- 联机对局内按 F10，可让顾问为本机角色出牌、领奖和投路线票。双开时可分别开启。自动重开和 F9 单步辅助用于单人模式。
- If F10 ended your turn and a teammate gives you playable cards, energy, stars, a usable potion or a helpful effect while you wait, F10 can undo its own End Turn via the game button and reassess. It waits for the effect to resolve and never reopens a turn after the game locks it.
- F10 结束回合后，若队友补费、补星、补牌、给予药水或增益，让本机有机会继续操作，顾问会在效果结算后通过游戏按钮撤销本次结束并重新决策。已全员结束、正在切换回合或游戏禁止撤销时不会操作。手动结束回合不触发这项功能。
- Use the Windows ZIP from this fork or build with the instructions below. Enable one copy of SpireAdvisor and put the matching SpireNet `.pt` checkpoint in the folder opened by F11.
- 使用 fork 的 Windows 安装包，或按下文从源码构建。启用一份 SpireAdvisor，在 F11 打开的模型目录放入对应角色的 SpireNet `.pt` 权重。

## What's New in v1.8.0 / v1.8.0 更新亮点

- **`Calc6r6` Encoder & Model Support (100% `Calc6r4` Backward Compat) / 新增 Calc6r6 编码与纯 Python 推理支持（100% 向后兼容 Calc6r4）**：
  - Upgraded `mod/HostSrc/` + `FrameSource` to `calc6r6` (`reset_flags = 268434203`, 34 tables 0..33) while gating Calc6r5 paths on `UseCalc6r5 => Calc6Truth && Calc6r6Truth` so both `calc6r6` (`268434203`) and all existing `calc6r4` (`134216475`) / legacy checkpoints remain 100% byte-identical dynamically.
  - Added the 6 pure-Python `calc6r6` inference modules (`calc6r6_inputs_v1`, `draw_top_select_v1`, `dominated_and_power_first_v1`, `enchant_select_v1`, `pile_forecast_v2`, `macro_pubrun_fix_v1`).
- **Dread-Mode Auto-Restart Fix & Restart Mode Setting / 修复恐惧模式自动重开切回标准模式并新增重开模式选项**：
  - AutoPlay now tracks each run's `GameMode` and rotating Dread character state (`IsPlayingRotatingCharacter`), restarts Dread runs via `SingleplayerSubmenu/%DreadButton` -> `NDreadScreen` (handling `NDreadInfoDisclaimer`, win-streak chain animation, rotating character/tickbox, and fixed A10 without touching ascension), and falls back cleanly to Standard if Dread is locked.
  - Added `autoplay_game_mode` (`"AUTO"` / `"STANDARD"` / `"DREAD"`) and a live bilingual `Restart Mode` / `重开模式` cycle selector (`Follow Last` / `Standard` / `Dread`) in `F11` Settings.
- **Standard-vs-Dread Mode-Aware Auto Model Selection / 修复标准进阶 10 自动选模误优先恐惧权重**：
  - Separated Standard vs Dread checkpoint discovery (preferring Standard checkpoints on startup and on Standard A0–A10 runs, and auto-switching cleanly between Standard <-> Dread weights on the same character using `game_mode` / `G.GAME_MODE`).
  - Model list in `F11` Settings marks Dread checkpoints with `[Dread]` / `[恐惧]`, and shows a non-blocking hint if a manually pinned model's mode disagrees with the active run.
- **Cross-PyTorch & Localization Parity Gate / 跨 PyTorch 与英文词表基线一致性校验**：
  - Verified zero-flip fp32 parity across PyTorch 2.11–2.15 (`max_logit_diff <= 1.22e-5` over 30 full games / 24,956 frames) with `vocab/fair-localization-eng.json` bound on Windows & macOS.
- **Includes All v1.7.5 Parity, Live-Sync & UXGuard Fixes / 完整保留 v1.7.5 全部对拍与同步修复**：
  - Preserves `M-01` `ShrinkPower` per-instance `StackType` cache split, `M-02` `LocText` English baseline + `HasVar` guards, `M-03` 7 `FromDeck` source attributions, `M-04` `Stratagem` `AfterShuffle` `ClearOp`, `M-05`–`M-22` live-sync (`prev_step_id`, `UiConfirmOnly`, `MapPeek`, `InputLog`, `DeferAutoGoldFor`, quiescence, `UXGuard` pre-inference), `v1.7.4` top-bar live win-rate, and Pandora's Box RNG safety.

---

## What's New in v1.7.5 / v1.7.5 更新亮点

- **Training-Engine Parity & Live Sync Fixes / 训练引擎观测逐位对齐与实时同步修复**：
  - **Shared Encoder (`mod/HostSrc/`, synced 1:1 with `calc6r4-cand`)**：Fixed `Templates.PrintedVars` cross-run `ShrinkPower` `StackType` cache pollution (`M-01`), loaded English `fair-localization-eng.json` baseline in `LocText` with `HasVar` duplicate-VARS crash guards (`M-02`), and added `Hook.AfterShuffle` `ClearOp` so `StratagemPower` mid-draw shuffles never corrupt `DrawPileKnowledge` (`M-04`).
  - **SpireAdvisor Client & Server**：Restored `InferDeckSourceModel` + `?? enchantment` across all 7 `FromDeck*` deck-selection entries (`M-03`); added `prev_step_id` & `reset_flags` request validation (`M-05`/`M-20`), fixed `UiConfirmOnly` preview-cancel CycleBan self-loop (`M-06`), preserved room trackers when pressing `M` to peek at the map (`M-07`), filtered ineffective shop/reward clicks from `InputLog` (`M-08`), aligned `DeferAutoGoldFor` gold-relic deferral (`M-09`), added async reward/treasure/FakeMerchant quiescence & preview-clone event isolation (`M-10`/`M-11`/`M-19`), and fixed `UXGuard` pre-inference `PUB_PARENT_MENU` / mutating-relic invalidation, `select_model` same-step tracker preservation, and `poison_lethal` `delta_logit` sign (`M-21`/`M-22`).
  - **Modelib.SpireNet v1.6.3**：Enabled Calc5 (`67107611`) & Calc6 (`134216475`) reset flags (`M-13`), ported Pandora's Box `ref IEnumerable` RNG-safety guard (`M-14`), fixed `UiConfirmOnly` cancel-loop, headless CardReward/Bundle translation, `FoulPotion` & terminal loss `WinHistory`, and runner `poison_lethal`/`advise` leak/`reset_flags_mismatch` cache fixes (`M-15`–`M-18`).
- **Includes All v1.7.4 / v1.7.3 / v1.7.2 / v1.7.1 / v1.7.0 Features / 包含全部 v1.7.4–v1.7.0 特性**：Native top-bar live win-rate indicator (`show_topbar_winrate`), Pandora's Box RNG double-evaluation fix, full 6-role 1207 control modules (`fool_control_v1`, `defect_detail_v1` + 12L Defect, `ironclad/silent/regent/necro_control_v1+v2`, bit-exact `max_logit_diff == 0.0`), Apple M1 MPS zero-`int64`-atomic guarantee & `--device auto` reload/infer CPU fallback, Wave3Ult (`Calc5`/`Calc6`/`Calc6r4`) & Dread (`orb_control_v1`), and 100% backward compatibility (`1130all` / `v2.0` / `v2.1` / `rf=795`).

---

## Features / 核心功能

- **Real-Time AI HUD (`F8` / `F7`)**: Ranked Top-8 legal actions (plus End Turn / Potions), run win probability `P(Win)`, value `V`, combat post-fight HP prediction, remaining floors estimate, and millisecond inference latency. Left-drag to move (position saved automatically).
- **In-Game Settings Menu (`F11` or HUD `⚙` button)**: Adjust all 12 timing/delay settings (combat card, end turn, card select, map travel, macro choices, shop open wait, auto-proceed, game-over pause, menu auto-start, scan interval, hover-tooltip auto-clear, anti-double-click guard) with sliders + `-`/`+` step buttons, 4 speed presets, quick toggles, live real-time application, automatic persistence, and one-click Reset Defaults.
- **On-Screen Top-K UI Highlights (`F6`)**: Pulsing gold frame + percentage badge on the #1 recommended card, map node, potion, shop slot, event option, rest option, reward, or card selection (with red target marker on the targeted enemy), plus #2/#3 blue badges. Purely mouse-transparent.
- **Single-Step Assist (`F9`, OFF by default)**: Enable via the in-game Settings menu (`F11`) or `"assist_click_enabled": true` in config to execute the #1 recommended action one click at a time.
- **Watchable Auto-Play (`F10`, OFF by default)**: Human-paced automatic play through the game's normal UI entry points, with configurable delays, hover-tooltip anti-blocking hygiene (never hijacks OS cursor), automatic shop inventory opening before purchases, `CardSelect` anti-stall handling, Fairy-in-a-Bottle / Lizard Tail revival guard, Trial event popup guard, duplicate-card argmax parity, optional `auto_restart` (OFF by default; defaults to `AUTO` / `-1` follow-last-run), and optional `background_keep_alive` while auto-play is active.
- **UXGuard (ON by default, `--no-ux-guard` to disable)**: Zero-win-rate-loss polish that ends turn immediately on guaranteed safe poison lethal, prevents re-opening skipped card rewards on the same floor, and blocks pointless potion discards across Combat, Map, Rest, Reward, Shop (including protecting potions bought during the current shop visit), and Event (including post-victory `THE_ARCHITECT` and Sozu checks).
- **Multi-Character & Mode-Aware Auto Model Switching / Hot-Add**: Place multiple Standard & Dread character checkpoints across all 6 roles (Ironclad, Silent, Defect, Regent, Necrobinder, Fool) in `models/` — or drop new `.pt` files in while running — and the server automatically switches models by character and game mode (Standard vs Dread) and negotiates `reset_flags` (`795` / `6939` / `16775963` / `33553179` / `67107611` / `134216475` / `268434203`) when you start a run (or pin one via `F11` Settings / `--model` / `--ckpt`).
- **Fair-Play & Safe**: Uses the exact public observation encoder (`mod/HostSrc/`) — never reads draw order, RNG seeds, or unrevealed rooms; never mutates game rules or save files.

---

## Repository Layout / 目录结构

```text
spire-advisor/
├── mod/                     # C# (.NET 9) STS2 Mod source + SpireAdvisor.json manifest (v1.9.0)
│   ├── src/                 # Entry, Config, AdvisorLoop, AutoPlay, Assist, Hud, Highlighter, Scanner, Net
│   ├── HostSrc/             # Unmodified fair-play ObsEncoder (PublicInputsV2 + Calc3..Calc6r6) & Driver types
│   ├── Shim/                # Compile-time access shims
│   └── refs/                # Compile-time game reference DLLs (gitignored; see mod/refs/README.md)
├── server/                  # Lightweight local Python TCP inference server (no web/broadcast bloat)
│   ├── advisor_server.py    # TCP server CLI (default 127.0.0.1:47800)
│   ├── infer.py             # Checkpoint loader, CycleBan + PublicHistory, SpireNet forward, UXGuard v6
│   ├── mirror_probe.py      # Pure-stdlib parallel PyPI/PyTorch mirror speed probe & SHA-256 wheel verifier
│   ├── protocol.py          # Length-prefixed TCP wire protocol
│   ├── ux_guard.py          # UXGuard v6 zero-loss inference polish
│   ├── spire/               # Pure-Python SpireNet, Tokenizer, Wave3Ult (Calc5/Calc6/MacroObs/CombatTacticalV2/PileForecast/CrystalMechV2/OrbControlV1) & legacy modules
│   ├── tests/               # Self-contained automated server & UXGuard tests
│   ├── requirements.txt     # torch>=2.2, numpy>=1.26
│   ├── start_server.ps1     # Windows zero-Python auto-bootstrap launcher
│   └── start_server.sh      # macOS / Linux zero-Python auto-bootstrap launcher
├── vocab/                   # STS2 v0.115.0 / v0.114.0 vocab.json, catalog.json, removal-ratings.json, fair-localization-eng.json (+ v01131/)
├── models/                  # Place downloaded .pt checkpoints here (*.pt is gitignored)
├── scripts/                 # build_mod.ps1, package_workshop.ps1, package_release_zip.ps1, install_mac.sh, uninstall_mac.sh
└── workshop/                # Steam Workshop upload guide, BBCode descriptions, cover & banner images
```

---

## Quickstart / 快速开始

### 1. Subscribe & Drop Model Weights / 订阅 Mod 并放入模型权重（推荐方式）
The Steam Workshop package bundles the local Python inference server (`server/`) and vocabulary tables directly inside the mod:
1. Subscribe to **SpireAdvisor** on Steam Workshop and enable it in **Settings → Mods**.
2. Download one or more `.pt` checkpoints from **https://github.com/YuuLuo/spirenet/releases** (compatible with STS2 v0.115.0 / v0.114.0): supports all 6 characters (**Ironclad**, **Silent**, **Defect**, **Regent**, **Necrobinder**, **Fool**), including the 6-role v2.2 1207-control EMA checkpoints (`DEFECT-s48d12-h15-v104813-ema.pt`, `SILENT-s59r4-h18-v244774-ema.pt`, `REGENT-s58r4-h15-v64618-ema.pt`, `NECROBINDER-s50r4-h12-v107696-ema.pt`, `IRONCLAD-s49r4-h18-v97070-ema.pt`, `FOOL-s44fr4-h15-v255133-ema.pt`), `Calc6r6` / Dread checkpoints, and earlier `v2.1` / `v2.0` / `v1.1` weights — one file per character/mode; multiple characters hot-switch automatically.
3. Launch the game and click **📂 Open Models Folder** on the HUD (or in `F11` Settings) to open `%LOCALAPPDATA%\SpireAdvisor\models\` and drop the `.pt` file(s) in.
   - **Zero-Python auto-start & auto-stop**: The mod automatically starts the local Python inference server on game launch (reusing 64-bit system Python 3.10–3.13 in `~/.spireadvisor/venv` if available, or auto-downloading an isolated **~11 MB** portable Python 3.11 into `~/.spireadvisor/py311` on Windows / `~/.spireadvisor/python` on macOS & Linux, then installing `torch` + `numpy` on first run with self-healing mirror fallback) and automatically terminates the entire process tree when the game exits (guarded by a Windows `KILL_ON_JOB_CLOSE` Job Object + `--parent-pid` watchdog).
   - **External server friendly**: If you already run an external server on `127.0.0.1:47800`, the mod passively connects to it without starting a duplicate or stopping your external server.

模型权重（`.pt`）不在 git 仓库或创意工坊包体中分发；将下载好的对应角色 `.pt` 权重放入 `%LOCALAPPDATA%\SpireAdvisor\models\` 即可（游戏内点击「📂 打开模型目录」一键定位，放好后几秒内自动拉起，运行中也可热添加新角色权重，无需重启游戏）。完整支持全部 6 个角色（铁甲战士 / 静默猎手 / 故障机器人 / 储君 / 亡灵契约师 / 愚者）新版 19M EMA 权重，并 100% 向后兼容 [SpireNet Releases](https://github.com/YuuLuo/spirenet/releases) 的 v2.0 / v1.1 权重。

### 2. Optional: Manual Local Python Inference Server / 可选：手动启动本地推理服务

**Windows (PowerShell):**
```powershell
powershell -ExecutionPolicy Bypass -File server\start_server.ps1
```

**macOS / Linux:**
```sh
sh server/start_server.sh
```

On first launch, the launcher sets up `~/.spireadvisor/venv` (or `~/.spireadvisor/py311` portable Python 3.11 if no system Python 3.10–3.13 is present) and installs `torch` + `numpy`. Wait until you see:
```text
listening on tcp://127.0.0.1:47800
```

Useful CLI options:
```powershell
server\start_server.ps1 -Model silent               # pin Silent model in models\
server\start_server.ps1 -Model defect               # pin Defect model in models\
server\start_server.ps1 -Ckpt models\other.pt -Device cpu -Port 47800
server\start_server.ps1 -NoUxGuard                 # disable UXGuard
server\start_server.ps1 -NoAutoSwitch              # disable automatic multi-character switching
server\start_server.ps1 -Weights online            # use online weights instead of EMA
```

### 3. Install the Mod / 安装 Mod
- **Via Steam Workshop (recommended)**: Subscribe to SpireAdvisor on the Slay the Spire 2 Steam Workshop, then enable it in **Settings → Mods** (restart once on first-time mod activation).
- **Build from source (Windows)**:
  ```powershell
  # Build & package only -> dist\SpireAdvisor\ (never touches your game install)
  powershell -ExecutionPolicy Bypass -File scripts\build_mod.ps1

  # Explicitly install into your Steam STS2 install (preserves config & models\; or pass -GameDir "<path>")
  powershell -ExecutionPolicy Bypass -File scripts\build_mod.ps1 -Install

  # Uninstall (<GameDir>\mods\SpireAdvisor only)
  powershell -ExecutionPolicy Bypass -File scripts\build_mod.ps1 -Uninstall
  ```
- **Stage Steam Workshop upload folder (`workshop/upload/`)**:
  ```powershell
  powershell -ExecutionPolicy Bypass -File scripts\package_workshop.ps1
  ```
  See [workshop/WORKSHOP_UPLOAD_GUIDE.md](workshop/WORKSHOP_UPLOAD_GUIDE.md) for the full Steam Workshop specification and upload walkthrough.

---

## Hotkeys / 快捷键

| Key | Action (EN) | 作用（中文） |
|---|---|---|
| **F6** | Toggle on-screen Top-K highlights (default ON) | 开 / 关游戏画面 Top-K 高亮框（默认开） |
| **F7** | Toggle details (Δlogit, entropy, legal count, step, encode ms) | 展开 / 收起详情 |
| **F8** | Show / hide HUD overlay | 显示 / 隐藏 HUD 面板 |
| **F9** | Single-step assist click (requires `assist_click_enabled: true`) | 单步辅助点击（需设置或配置开启） |
| **F10** | Toggle watchable auto-play ON / OFF (default OFF) | 开 / 关自动爬塔（默认关） |
| **F11** | Open / close in-game Settings menu (also via HUD `⚙` button; `Esc` closes) | 打开 / 关闭游戏内设置菜单（也可点 HUD 右上角 `⚙ 设置`） |
| **Left-drag HUD** | Move HUD panel (saved automatically) | 拖动 HUD 面板（自动保存位置） |

---

## Configuration (`SpireAdvisor.config.json`) / 配置说明

Most timing & behavior settings can be adjusted live in-game via **`F11`** (or the HUD **`⚙ 设置`** button) and are saved automatically. Config file location:
- **Steam Workshop install**: `%LOCALAPPDATA%\SpireAdvisor\SpireAdvisor.config.json` (macOS: `~/Library/Application Support/SpireAdvisor/SpireAdvisor.config.json`) — survives Steam Workshop updates!
- **Local `mods/SpireAdvisor/` install**: `<GameDir>\mods\SpireAdvisor\SpireAdvisor.config.json`

| Field | Default | Description |
|---|---|---|
| `server_host` / `server_port` | `127.0.0.1` / `47800` | Inference server address |
| `auto_manage_server` | `true` | Auto-start bundled Python server on game launch and auto-stop on game exit (passive if an external server is already listening) |
| `models_dir` | `""` (auto) | Custom directory for `.pt` checkpoints (empty = `%LOCALAPPDATA%\SpireAdvisor\models`) |
| `selected_model` | `"auto"` | `"auto"` (auto-match by character) or a manually pinned `.pt` filename (changeable live in `F11` Settings) |
| `server_device` / `server_python` | `"auto"` / `""` | Device (`auto`/`cuda`/`mps`/`cpu`) & optional explicit `python.exe`/`python3` override for managed server |
| `language` | `"auto"` | `"auto"` (follow game language), `"zh"`, or `"en"` |
| `scan_interval_ms` | `100` | Decision-point scan interval in ms |
| `top_n` / `top_p` / `show_combat_extra_rows` | `8` / `1.0` / `true` | Max ranked actions, cumulative probability cutoff (always keeps #1), and combat End-Turn/Potion extra rows |
| `custom_speed_presets` | `[]` | User-saved named timing templates (all 12 delay/scan values; managed in `F11` Settings) |
| `hud_scale` / `hud_x` / `hud_y` / `start_visible` / `start_detailed` / `hud_collapsed` | `1.0` / `-1` / `132` / `true` / `false` / `false` | HUD scale (`0.65–1.80`), position, and initial / collapsed mini-pill state |
| `highlight_key` / `detail_key` / `toggle_key` / `assist_key` / `autoplay_key` / `settings_key` | `F6` / `F7` / `F8` / `F9` / `F10` / `F11` | Hotkeys (Godot `Key` names) |
| `lookahead` | `"balanced"` | Choose `off`, `fast`, `balanced` or `deep`. |
| `advice_only` | `false` | F11 纯建议模式保留模型建议、高亮和团队分析，锁定单人及联机 F9、F10 和自动重开。关闭后需手动重新启用自动操作。已提交的游戏动作仍由游戏结算。 |
| `joint_combat` | `true` | Send dealt teammate hands to the configured inference server for balanced/deep co-op planning. F10 reranking also requires combat search. |
| `combat_search` | `false` | Experimental F10 combat search with `balanced` or `deep`. |
| `show_coop_map_route` | `true` | Show the projected co-op map route. Toggle it under **Co-op Route** in F11 settings. |
| `highlight_enabled` / `highlight_top_k` | `true` / `3` | On-screen UI highlight toggle & count |
| `assist_click_enabled` | `false` | Opt-in gate for `F9` single-step assist click |
| `autoplay_enabled` | `false` | Start with auto-play enabled (`F10` toggles live) |
| `autoplay_auto_restart` | `false` | Automatically start next solo run after Game Over (resumes saved runs safely) |
| `autoplay_game_mode` | `"AUTO"` | Target game mode for `autoplay_auto_restart` (`"AUTO"` follows last played run, including Dread & rotating Dread; or pin `"STANDARD"` / `"DREAD"`) |
| `autoplay_character` / `autoplay_ascension` | `"AUTO"` / `-1` | Target character & ascension for `autoplay_auto_restart` (`"AUTO"` / `-1` follows last played run; or pin e.g. `"SILENT"` / `10`) |
| `autoplay_delay_combat_card_ms` | `650` | Delay before playing a combat card or potion (ms) |
| `autoplay_delay_combat_end_turn_ms` | `800` | Delay before ending turn (ms) |
| `autoplay_delay_map_ms` | `1500` | Delay before clicking a map node (ms) |
| `autoplay_delay_macro_ms` | `1500` | Delay for shop / event / rest / reward choices (ms) |
| `autoplay_delay_card_select_ms` | `900` | Delay per pick in card selection screens (ms) |
| `autoplay_delay_shop_open_ms` | `800` | Wait after opening the merchant inventory before buying (ms) |
| `autoplay_delay_auto_proceed_ms` | `500` | Delay for single-action / auto-gold steps (ms) |
| `autoplay_delay_game_over_ms` | `4000` | Pause on Game Over summary before auto-restart (ms) |
| `autoplay_delay_menu_start_ms` | `2500` | Wait on main menu before auto-starting next run (ms) |
| `autoplay_hover_clear_ms` | `1000` | Idle delay before auto-clearing lingering hover tooltips during Auto-Play (`0` = off) |
| `autoplay_double_click_guard_ms` | `3500` | Anti-double-click cooldown for identical decision signature (ms) |
| `background_keep_alive` | `true` | Keep full FPS & audio while unfocused **only while Auto-Play is active** |
| `log_decisions` / `dump_frames` | `false` / `false` | Optional JSONL review logs / raw OBS frame dumps in `%LOCALAPPDATA%\SpireAdvisor\` |

---

## Architecture / 架构

```text
Game Main Thread (Godot / C#)                        Background Thread            Local Python Server
─────────────────────────────                        ─────────────────            ───────────────────
process_frame ─► Scanner (Combat/Rewards/Map/Shop/
                 Rest/Event/Treasure/CardSelect)
              ─► ObsEncoder (public state only) ─► OBS Frame ─► TCP (47800) ──► Tokenizer + PublicHistory
                                                                                 + CycleBan + SpireNet
              ◄─ HUD + Settings + Top-K + AutoPlay ◄─────────── JSON reply ◄──── + UXGuard
```

- The game's main thread **never waits** for TCP I/O or server restarts.
- If the inference server starts late or restarts mid-run, `AdvisorClient` detects idle disconnects and auto-reconnects, immediately re-querying the active decision via `ConnectGeneration`.

---

## Running Automated Tests / 运行自动化测试

```powershell
python -B server\tests\test_server.py
```

Tests bind an ephemeral localhost port (`0`), run self-contained synthetic `SpireNet` TCP protocol checks (`hello`, `infer`, caching, `CycleBan`, error recovery, `reset`), and validate UXGuard rules against the real v0.114.0 `vocab/vocab.json`.

---

## FAQ / 常见问题

- **HUD shows "not connected" / 未连接推理服务**: Click **📂 Open Models Folder** on the HUD to verify `.pt` weights are placed (first-time PyTorch install takes 1–3 min; click **📄 View Setup Log** to inspect `server_bootstrap.log`). If using a manual server, verify `start_server.ps1` (or `start_server.sh`) is running on the configured host/port.
- **HUD does not appear in-game**: Verify SpireAdvisor is enabled in **Settings → Mods**; on first-ever mod enablement STS2 prompts you to approve mods and restart once. Check `%LOCALAPPDATA%\SpireAdvisor\advisor.log`.
- **Game updated past v0.115.0**: The vocabulary and observation encoder are pinned to STS2 `v0.115.0`. Update the mod & vocab when a new game patch releases.

## License

[MIT](LICENSE)
