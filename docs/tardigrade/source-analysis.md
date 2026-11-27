# Tardigrade 原版图形与运动分析

分析对象为本机 `D:\CODES\CS\rw_src` 中的 Watcher 水熊虫实现，核对日期为 2026-11-13。本文记录原版规则及其对后续桌宠的含义，不代表已实现的 Python 功能。外观和动态结论来自源码静态分析，尚未通过原游戏运行画面逐项对照。

本轮确定的桌宠范围：优先完成正常状态的基础外观与运动；外观由用户直接调整；通过槽位创建多个同时存在、状态独立的个体；暂不实现 dry 状态、生物 ID 外观兼容、slayer 标签及个体间互动。White Lizard 降低优先级，不在本轮修改其实现。

水熊虫的核心是四个物理身体块、四点跟随轨迹、八只寻地脚，以及带惯性尖端的曲线装饰。身体轮廓、腿和装饰分别生成网格，耳朵与背刺共用装饰类。

## 源码入口

| 文件 | 负责内容 |
| --- | --- |
| [Tardigrade.cs](D:/CODES/CS/rw_src/Watcher/Tardigrade.cs:138) | 个体参数、物理构造、轨迹跟随、移动、dry 和游戏状态 |
| [TardigradeGraphics.cs](D:/CODES/CS/rw_src/Watcher/TardigradeGraphics.cs:10) | 脊线、身体、眼睛、腿、装饰装配及绘制层级 |
| [TardigradeLimb.cs](D:/CODES/CS/rw_src/Watcher/TardigradeLimb.cs:21) | 对侧下一对腿的延迟触发 |
| [TardigradeAI.cs](D:/CODES/CS/rw_src/Watcher/TardigradeAI.cs:86) | 游荡、逃离威胁、避雨和目的地选择 |
| [Spikes.cs](D:/CODES/CS/rw_src/Watcher.TardigradeCosmetics/Spikes.cs:39) | 背刺和耳朵的布局、惯性、曲线轮廓、渐变、遮挡 |
| [Template.cs](D:/CODES/CS/rw_src/Watcher.TardigradeCosmetics/Template.cs:28) | 长度分布和宽度轮廓函数 |
| [Limb.cs](D:/CODES/CS/rw_src/Limb.cs:75)、[BodyPart.cs](D:/CODES/CS/rw_src/BodyPart.cs:41) | 寻找抓点、脚端追赶、地形排斥和伸展约束 |
| [PhysicalObject.cs](D:/CODES/CS/rw_src/PhysicalObject.cs:60)、[StaticWorld.cs](D:/CODES/CS/rw_src/StaticWorld.cs:1643) | 身体连接约束、地形通行和水中能力 |

`Watcher.TardigradeCosmetics` 是源码根目录下的独立目录，并非 `Watcher/TardigradeCosmetics`。其中 `Plume.cs`、`TestTardiCos.cs` 没有被当前水熊虫构造器实例化；实际只装配两组 `Spikes`。

## 单位与更新顺序

原版二维坐标 y 向上，长度使用游戏世界单位。下文的速度、阻尼和倒计时均按逻辑 tick 解释。普通游戏速度下为 40 Hz，绘制通过 `timeStacker` 插值上一 tick 与当前 tick；慢动作等机制可以改变更新频率。依据：[MainLoopProcess.cs](D:/CODES/CS/rw_src/MainLoopProcess.cs:7)。

主体先执行基类物理更新，再执行水熊虫自己的状态、附着和移动逻辑。基类依次更新身体块与五条身体连接。图形更新驱动脚和装饰状态，绘制阶段再采样这些状态。因此脚与尖端并非在每次绘制时重新随机生成。

```mermaid
flowchart LR
    A[AI 选择目的地] --> B[移动 posOnTrail]
    B --> C[四点 bodyTrail 跟随]
    C --> D[四身体块追随与物理约束]
    D --> E[脊线与身体网格]
    C --> F[腿寻找抓点和交错触发]
    D --> F
    D --> G[背刺与耳朵尖端惯性]
    E --> H[插值绘制及前后遮挡]
    F --> H
    G --> H
```

图表示依赖关系；具体 `Act()` 内先按已有参考点更新轨迹和身体，再调用移动函数推进参考点，新的推进量在后续 tick 进入跟随链。

## 个体参数

`GenerateIVars()` 暂存 Unity 全局随机状态，用 `abstractCreature.ID.RandomSeed` 设种子，生成参数后恢复随机状态。体型还依赖由个体 ID 生成的 `personality.dominance`。后续随机初始 `flip` 和运动随机数不属于这段受保护的外观抽样。

以下范围是普通个体的生成范围，不是已经确定的桌宠输入限制。记 `s = scale`；长度、宽度另有全身缩放。

| 参数 | 普通个体生成范围 | 图形含义 |
| --- | --- | --- |
| `scale` | 理论包络约 0.46～0.70，非均匀分布 | 身体块、连接距离及多数附肢尺寸 |
| `bodyColor` | HSL：H 0.3～0.9，S 0.3～0.47，L 0.5～0.8 | 身体及腿、装饰根部的底色 |
| `secondaryColor` | HSL：H 0～1，S 0.75～1，L 0.5～0.7 | 脚端、背刺和耳朵末端颜色 |
| `spikesInRow` | 整数 2～6，`Random.Range(2, 7)` | 每排背刺数量；普通个体固定两排 |
| `spikeWidth` | 0～1 | 背刺宽度基数 `1.5 + 3.7 × 参数` |
| `spikeLength` | 0～1 | 背刺长度基数 `10 + 35 × 参数` |
| `spikeLayBack` | 0.3～1 | 沿身体后方倾斜的分量，不是角度值 |
| `spikePuffOut` | 0～0.8 | 沿整排前后位置增加向前／向后的发散 |
| `earWidth` | 0～1 | 耳朵宽度基数 `1.5 + 2.5 × 参数` |
| `earLength` | 0～1 | 耳朵长度基数 `10 + 17 × 参数` |

原始体型公式为 `s = 0.55 + [0.6 × (dominance − r1²) + 0.4 × (1 − r2²)] × 0.15`。表中的体型包络按各输入处于 0～1 推得，并不意味着所有极值组合一定能由真实 ID 取到。参数来源：[Tardigrade.cs](D:/CODES/CS/rw_src/Watcher/Tardigrade.cs:170)。

## 身体结构与绘制

从头到尾为 `C0 → C1 → C2 → C3`，四块半径均为 `8s`，每块质量为 `0.1s`，总质量为 `0.4s`。

| 连接 | 类型 | 目标距离 | 弹性系数 |
| --- | --- | --- | --- |
| C0—C1、C1—C2、C2—C3 | Normal | `12s` | 1 |
| C0—C2、C1—C3 | Push | `24s` | 0.7 |

Normal 同时纠正过长和过短的距离；Push 仅在两块过近时推开。两条跨段 Push 使身体有展开和抗折叠倾向，同时允许受到轨迹、地形和惯性影响时弯曲。连接求解同时修正位置和速度。不能把 Push 当作始终拉回 `24s` 的弹簧。

正常状态的物理参数为：空气速度保留 0.99、重力 0.9、反弹 0.1、表面摩擦参数 0.35、水中速度保留 0.9、浮力参数 0.5、水流影响系数 0.4。来源：[Tardigrade 构造器](D:/CODES/CS/rw_src/Watcher/Tardigrade.cs:138)。

图形脊线以插值后的四块位置构造一条三次 Bézier 曲线：

- 起点 C0，终点 C3。
- 控制点 H0 = `2C1 − (C0+C2)/2`。
- 控制点 H1 = `2C2 − (C1+C3)/2`。
- `f=0` 在头端，`f=1` 在尾端。C1、C2 用来推导控制点，并非曲线必须穿过的插值点。
- `SpineData.dir` 朝向头部：大部分位置用当前采样点指向 `f−0.05` 的点；头端附近直接用 C1→C0。`perp` 为该方向的单位垂线。

身体由四张同色 `Circle20` 和一条 6 段长网格共同形成。网格半宽恒为 `8s`，没有逐节缩放的腹节半径、环纹或独立分节贴图。完整状态从尾到头取 6 个等参数间距采样；不是等弧长采样。四张圆形补足身体块及端部轮廓。

直线展开时，主体几何长度约为 `52s`、厚度约为 `16s`，不包括腿、耳朵和背刺；例如 `s=0.6` 时约为 31.2 × 9.6 世界单位。这是从连接距离和半径推导的量级，不是全身包围盒。

眼睛只有一个 `pixel` sprite，scale 固定为 2，颜色来自调色板黑色；本类没有独立瞳孔、眨眼或注视目标逻辑。定义

`q = (1−abs(flip)) × (flip > 0 ? −1 : 1)`，

眼睛位于 `C0 + perp(C1→C0) × 8s × q`。因此眼睛会随身体滚侧投影在头部横向移动，而非仅随行进方向翻转贴图。眼睛尺寸本身没有乘 `s`。水下还有特殊近黑色处理。来源：[Spine](D:/CODES/CS/rw_src/Watcher/TardigradeGraphics.cs:16)、[DrawSprites](D:/CODES/CS/rw_src/Watcher/TardigradeGraphics.cs:199)。

## 八条腿的构造与步态

### 连接位置与轮廓

`legs[4,2]` 表示四对、每对两侧。各对关联的物理块索引为 `[1,2,2,3]`；腿根并不全部落在块中心：

| 腿对索引 | 未加横向偏移的腿根 | 关联物理块 |
| --- | --- | --- |
| 0 | C1 | C1 |
| 1 | C1→C2 的 70% 位置 | C2 |
| 2 | C2→C3 的 50% 位置 | C2 |
| 3 | C3 | C3 |

横向偏移沿关联块指向前一块的垂线，为 `q × sideSign × 8s`，两侧 `sideSign` 分别为 −1 和 +1。`abs(flip)=1` 时腿根投影重合到身体中线；接近 0 时两侧分开。注意第 2 对腿虽然挂在 C2—C3 中间，计算腿根垂线仍采用关联块 C2→C1。

腿不是带独立膝盖物理块的骨架。每只脚端有位置和速度，绘制时用腿根、脚端和一个随前后伸展及 `flip` 偏移的中间控制点构造二次 Bézier 曲线，再生成 4 段网格。

沿脚端到腿根的参数 `u∈[0,1]`，宽度函数是：

`[0.5 − 2.5u + (1 + (u−1)³) × 3.5 × (1−e)] × s`

其中 `e = min(distance(root,foot) / 70 × s, 1)²`。这里原式是先除以 70 再乘 `s`，不是除以 `70s`。伸展程度影响肉感与粗细。颜色由脚端的 `secondaryColor` 过渡到根部的 `bodyColor`。来源：[LimbConnectionPoint](D:/CODES/CS/rw_src/Watcher/TardigradeGraphics.cs:151)、[腿网格](D:/CODES/CS/rw_src/Watcher/TardigradeGraphics.cs:244)。

### 找抓点与追赶

每条腿初始化为脚端半径 1、表面摩擦参数 0.5、空气速度保留 0.98、追赶速度 10、速度转向插值系数 0.8。这几个数值没有统一乘体型。

`FindGrip()` 从腿根出发，在 `30s` 半径内，以身体轨迹前向 `20s × multiplier` 的位置为优先目标。通用 `Limb.FindGrip` 搜索周围 3×3 格的实体表面、单向平台、斜坡和横竖杆，以及额外 terrain 表面；`behindWalls=false`，没有把普通背景墙当作任意抓点。

找到有效点后设为世界坐标 `absoluteHuntPos`。脚端距目标小于追赶速度时直接补齐差值，否则将速度向“目标方向 × 10”按 0.8 插值。这里没有预设的抬脚抛物线或固定步长动画。脚端随后处理地形排斥，并限制与腿根的距离不超过 `40s`；无意识时上限为 `20s`。

`ConnectToPoint(... adaptVel=1)` 最后把脚端速度适配为关联身体块的速度，所以不能只照搬 `Limb.Update` 的追赶公式而忽略后续约束。腿没有把支撑反作用力回写到身体块；主体推进来自轨迹跟随。

### 交错触发

腿的触发链接形成两条从前向后的链：

```text
0侧0 → 1侧1 → 2侧0 → 3侧1
0侧1 → 1侧0 → 2侧1 → 3侧0
```

每条腿**成功选到抓点时**，通用 `Limb.FindGrip` 就调用 `GrabbedTerrain()`，令自己的计数器设为 5；倒计时结束后，为链上的下一条腿调用 `graphics.FindGrip()`。触发时机不是 `reachedSnapPosition` 变为 true，也不是检测到脚实际落地。

5 次腿更新在正常 40 Hz 下约为 0.125 秒；由于同一 tick 内逐腿更新，新计数器可能在设置当次就递减，不能等同于严格的落地后 125 毫秒。

第一对腿负责重新发起换步：当两脚都已到达目标，而且 `bodyTrail[1]` 在两抓点连线上的投影越过线段范围，就选相对前方参考点更靠后的脚重新找抓点。还会依据前向点积选择向前或向后搜索。

其他修复入口包括初始 `HuntRelativePosition`，或抓点距 `bodyTrail[1 + pair/2]` 超过 `40s`；此时使用随机 0～1 的前伸倍率重找。这里用于距离检查的轨迹点索引为 `[1,1,2,2]`，与关联身体块 `[1,2,2,3]` 不同。

因此原版呈现的是受抓点、身体越过支撑范围和延迟传播共同驱动的交错步态。停止推进后，已经启动的传播链仍可能完成少量换步；没有单独的“全体立即停止抬脚”开关。来源：[图形 Update](D:/CODES/CS/rw_src/Watcher/TardigradeGraphics.cs:109)、[TardigradeLimb](D:/CODES/CS/rw_src/Watcher/TardigradeLimb.cs:21)、[抓点成功回调](D:/CODES/CS/rw_src/Limb.cs:227)。

## 背刺和耳朵

### 两组装饰的布局

| 项目 | 普通背刺 | 普通耳朵 |
| --- | --- | --- |
| 共用类 | `Spikes` | `Spikes` |
| 排数 × 每排数量 | `2 × spikesInRow`，合计 4～12 根 | `2 × 1`，合计 2 根 |
| 脊线参数范围 | 0.35～1 | 构造参数 0～0.125 |
| 实际纵向分布 | 按数量均分脊线参数 | 每排仅 1 根，归一化索引为 0，实际均取 `f=0` |
| `wrap` | 0.55 | 0.7 |
| 长度基数 | `10 + 35 × spikeLength` | `10 + 17 × earLength` |
| 宽度基数 | `1.5 + 3.7 × spikeWidth` | `1.5 + 2.5 × earWidth` |
| 后倾与发散 | 来自两个个体参数 | 均为 0 |
| 沿整排的长度分布 | FlatOne，全部为 1 | FlatOne，全部为 1 |
| 单根宽度轮廓 | SharpCurve | RoundedCurve |

耳朵的 `endPoint=0.125` 在每排仅一根时并没有把两只耳朵分放在 0 和 0.125；它们的区别来自环绕排号及根部偏移。这是单看构造器容易误解的地方。来源：[装饰装配](D:/CODES/CS/rw_src/Watcher/TardigradeGraphics.cs:95)、[GetConnectionPos](D:/CODES/CS/rw_src/Watcher.TardigradeCosmetics/Spikes.cs:58)。

### 环绕与朝向

设排数为 R，背后排数 B=`ceil(R/2)`，`sigma=(flip>0 ? 1 : −1)`。每排的横向投影量 `roll` 为：

- 背后排 `r<B`：`clamp(sigma − flip × (r+1)/B × wrap, −1, 1)`。
- 前景排 `r>=B`：`flip − sigma × (r−B+1)/(R−B) × wrap`。

根部位于脊线上，沿垂线偏移 `roll × 8s`，再沿身体轴加入最多 `4s` 的排号错位。`roll` 同时控制根部投影、伸出方向和投影长度，不是单纯的透明度或绕轴角度。

记排内归一化位置为 `t`，头向单位切线为 d、垂线为 n，前景排取 `a=0.8`、背后排取 `a=0.5`。目标尖端相对根部的向量为：

`normalize(n × roll − d × [a × layBack + (t−0.5) × puffOut])`

乘以

`length × lengthCurve(t) × (0.7 + 0.3 × abs(roll)) × s`。

`layBack` 增大使附肢向尾部倾斜；`puffOut` 使整排前半部相对前张、后半部相对后张。两者都会参与方向归一化，不能直接理解为线性增加多少像素或多少度。

### 尖端惯性与宽度

每根附肢只保存尖端当前位置、上次位置和速度；没有多节碰撞链。正常状态每 tick：

1. 保存旧位置，尖端位置加上速度。
2. 速度乘 0.8。
3. 计算 `correction = (root + goal − tip) × 0.1`。
4. 尖端位置和速度都加上 correction。

因此身体转向和移动会让耳朵、背刺滞后并回弹。本段不加独立重力、随机摇摆或尖端地形碰撞。静止后会向目标收敛，不会持续执行自带的周期摇摆。

单根装饰为 5 段长网格，沿根到尖端渐变：根部 `bodyColor`，末端 `secondaryColor`。沿根到尖的参数 `u` 对应半宽：

- 背刺：`[(1−u⁴) × 0.7 + sin(πu) × 0.3] × width × s`。
- 耳朵：`(1−u⁷) × width × s`。

两者尖端宽度最终均到 0，但 RoundedCurve 在大部分长度上保留宽度，到末端才快速收窄；配合曲线形成圆钝的耳形。不是给耳朵另外添加一个圆形贴图。

装饰的中间弯曲控制点还受理想伸出方向和沿头向的固定 `5` 单位影响。实际中心线使用嵌套 Lerp：`lerp(root, lerp(control, tip, u), u)`，不要误写成普通二次 Bézier 的双重首尾插值形式。`length` 决定理想根尖向量长度，不直接等于弯曲后的弧长。

`flip<=0` 时更新和绘制会反向映射排号，以维持身体换侧时的前后投影。`flip` 的正负分支及眼睛用的 q 在 0 附近有特殊换侧行为，不宜直接替换成整只生物的水平镜像。

来源：[GetRoll 与 GetSpikeGoal](D:/CODES/CS/rw_src/Watcher.TardigradeCosmetics/Spikes.cs:69)、[尖端 Update](D:/CODES/CS/rw_src/Watcher.TardigradeCosmetics/Spikes.cs:91)、[DrawSprites](D:/CODES/CS/rw_src/Watcher.TardigradeCosmetics/Spikes.cs:149)、[轮廓曲线](D:/CODES/CS/rw_src/Watcher.TardigradeCosmetics/Template.cs:28)。

## 颜色与绘制层级

普通状态身体实际颜色为 `lerp(iVars.bodyColor, palette.fogColor, 0.15)`；副色直接使用 `iVars.secondaryColor`；眼睛采用调色板黑色。桌宠若直接显示用户输入的 RGB，会比原版经雾色混合后的结果不同，需要明确选择颜色含义。

由后到前的层级为：

1. 背后排背刺、背后排耳朵。
2. side 0 的四条腿。
3. 四个身体圆形、身体网格、眼睛。
4. side 1 的四条腿。
5. 前景排背刺、前景排耳朵。

同一背后排按头到尾添加，前景排按尾到头添加；固定容器顺序配合排号映射处理换侧，不是每帧做真实三维深度排序。普通个体 sprite 总数为 `14 + 2N + 2 = 16 + 2N`，即 N=2～6 时为 20～28。

多数尺寸乘 `s`，但眼睛大小、脚端半径和追赶速度、装饰控制点的 `5` 单位头向偏移等保留固定值。因此原版 `scale` 并不是对最终图像做严格等比缩放；若桌宠另有整体显示倍率，应与这种生物体型参数区分。

当前生物专用图形只用 `Circle20`、`pixel` 及程序网格，没有专用的身体、腿、耳朵或背刺动画贴图。来源：[InitiateSprites](D:/CODES/CS/rw_src/Watcher/TardigradeGraphics.cs:172)、[ApplyPalette](D:/CODES/CS/rw_src/Watcher/TardigradeGraphics.cs:285)、[装饰层级](D:/CODES/CS/rw_src/Watcher.TardigradeCosmetics/Spikes.cs:225)。

## 主体移动与转向

### 轨迹和附着状态

`posOnTrail` 是可空的移动参考点，`bodyTrail[4]` 是四点虚拟跟随链；它们与真正的四个碰撞身体块分开。

每次清醒时的 `Act()`：轨迹头取 `posOnTrail`，若没有则取实际 C0；后续轨迹点沿前一点方向修正距离，使相邻点保持对应连接的 `12s`。这是一条逐点跟随链，并非记录固定时间间隔的历史位置数组。

`timeOffground` 每 tick 增加；任一轨迹点所在位置被 AI 地图判为可通行时重置为 0。清醒、离开可通行区域不超过 5 tick 且找到候选点时，可以重新建立 `posOnTrail`；超过 5 tick 则清除。头部离参考点超过 `27s` 也会清除，头部在水下时距离阈值再乘 1.5。

这里的“附着”依据是地图可通行性和参考点距离，不是“至少几只脚落地”的计数。没有参考点时，原版没有在 `MoveTowards()` 中施加空中前进推力，身体主要遵循基类物理。来源：[附着检测](D:/CODES/CS/rw_src/Watcher/Tardigrade.cs:313)、[Act](D:/CODES/CS/rw_src/Watcher/Tardigrade.cs:375)。

### 前进与身体波动

正常状态下，移动函数先计算 `v = clampMagnitude(moveTo − posOnTrail, 10) / 10`。未到目的地格子时，参考点每 tick 增加 `v × runSpeed × 1.75s`，因此靠近路径点的 10 单位范围内会减速。

同时 `walkBob += length(v) × runSpeed`。各身体块相对轨迹的法向目标偏移为：

`[flip × K + sin(0.3 × walkBob + 7 × i/3)] × s`

其中 i=0～3，轨迹点有杆时 K=12，否则 K=`−8 + 10s`。这是每段相位错开的轻微横向波动；振幅为 `s`。`walkBob` 由移动函数推进，没有持续增加的独立呼吸时钟。

记目标偏移位置与实际身体块的差值乘 `runSpeed` 得到 D，头部浸没比例为 w，则主体响应为：速度先乘 `0.9−0.2w`，位置和速度都加 `D × (0.1+0.3w)`，最后按该身体块自身的浸没比例补回基类重力／浮力的对应项。无水时就是速度保留 0.9、位置和速度都加 0.1D，并补偿重力。

在远离路径点、正常干燥度为 0、`runSpeed=1` 时，参考点速度上限为 `1.75s` 单位/tick。按 40 Hz、s=0.6 估算为 42 单位/秒；这是参考点推进速度，不是承诺实际身体质心恒速。来源：[Act 身体追随](D:/CODES/CS/rw_src/Watcher/Tardigrade.cs:378)、[MoveTowards](D:/CODES/CS/rw_src/Watcher/Tardigrade.cs:447)。

### flip 与路径转向

`flip∈[−1,1]` 是持续累积的侧向姿态变量，构造时随机初始化。地板、杆或天花板附近，按 `v.x × 0.03 × runSpeed × surfaceSign` 累积并限幅；只有上方实体、没有下方实体时 surfaceSign 反转；既没有这些实体条件也没有杆时不累积。

它同时影响身体相对轨迹的偏移、腿根分离、腿弯曲、眼睛位置和装饰绕体投影。主体朝向则由前端路径和后续轨迹点跟随自然形成，没有独立的固定角速度转身动画。

当移动目标比头部低超过 5 单位时启用 `GoThroughFloors`，允许穿过单向平台向下走。没有下一段有效路径时可以继续朝上一次路径终点移动；到达目的地且威胁低于 0.5 时提前结束该次寻路推进。捷径和 NPC 运输另走游戏房间系统。

## AI 行为与环境偏好

AI 有 Idle、Flee、EscapeRain 三种行为。威胁与雨量模块比较效用，最大效用低于 0.4 时进入 Idle。

| 行为 | 目的地 | `runSpeed` 变化 |
| --- | --- | --- |
| Idle | 搜索房间内较合适的位置，也会尝试相邻房间出口 | 以 lerp=0.01、tick=1/60 趋近 1 |
| Flee | 威胁模块计算的逃离点 | 以 lerp=0.01、tick=0.1 趋近 1 |
| EscapeRain | 可用巢穴位置 | 同 Flee |

三者目标速度都是 1。Flee 和 EscapeRain 的差别是提速更快、目的地不同，并没有更高的常规最高速度。`LerpAndTick` 是先线性插值、再按固定步长逼近目标。

Idle 评分越小越好：排除不可达／不可返回及墙面级别以上的位置；下方仍可通行加 10，狭窄加 50，水中加 100；候选点及路径中点威胁分别按 1000 权重计入；附近噪声也增加成本。因此它倾向有支撑、宽敞、干燥且远离威胁和噪声的位置。

选择本房间新目的地后的计数范围是 200～799 tick，跨房间目标为 200～499 tick。计数参与换目标决策，不表示固定站立等待这么久；不能直接用作桌宠的休息时长。

地形模板允许地板、走廊、攀爬和墙面，但墙面成本为 50，攀爬为 2.5。水中关系是 Amphibious，同时 `canSwim=false`、水路成本 40：支持水中生存和有表面可循的移动，不应据此增加自由游泳行为。该模板仅复用 White Lizard 的预烘焙寻路祖先，并未复用蜥蜴身体或步态实现。

本类没有独立的眨眼、主动看向鼠标、群体跟随、社交或主动捕食动作。桌宠若增加这些行为，应作为额外设计。来源：[AI Update](D:/CODES/CS/rw_src/Watcher/TardigradeAI.cs:86)、[IdleScore](D:/CODES/CS/rw_src/Watcher/TardigradeAI.cs:173)、[地形模板](D:/CODES/CS/rw_src/StaticWorld.cs:1643)。

## 暂缓和排除部分的关联

### dry 状态

dry 不是切换一张干燥贴图。连续变量 `dryness` 同时影响身体压缩、质量、连接启停、行动、颜色和附肢：沙暴且未浸水时逐渐干燥，干燥个体浸水后逐渐恢复；高干燥度持续眩晕，超过 0.95 时停用身体连接；质量按 `1−0.7×dryness` 缩减；身体块被拉近；腿收回；装饰尖端收缩并加强阻尼；颜色向雾色靠拢。完全 Dried 还改变可食用、伤害及死亡等游戏规则。

基础桌宠按 `dryness=0`、`Dried=false` 分析即可保留正常形态。这些机制可在后续独立加入，无需为基础外观先复刻沙暴和水体。来源：[dryness 更新](D:/CODES/CS/rw_src/Watcher/Tardigrade.cs:237)。

### slayer 外观

slayer 标签无需进入桌宠状态模型，但其外观不止覆盖九个 `iVars` 字段：

| 外观项目 | slayer 原版值或规则 |
| --- | --- |
| 体型 | 0.87 |
| 主色 / 副色 | RGB `(0,0.549,0.929)` / `(0.91,0.95,0.64)` |
| 每排背刺数 | 5 |
| 背刺宽 / 长 / 后倾 / 发散参数 | 0.3 / 0.7 / 0.7 / 0.9 |
| 耳宽 / 耳长参数 | 0.5 / 0.3 |
| 背刺起点 | 0.3，普通为 0.35 |
| 背刺长度分布 | `0.5 + 3.375t(1−t)²`，两端 0.5、t=1/3 处为 1 |
| 耳朵数量 | 4 排 × 1 根，普通为 2 排 × 1 根 |
| 身体颜色 | 跳过普通个体 15% 雾色混合 |
| 耳朵末端颜色 | 按排号以主副色混合 0.5 或 0.7，不直接使用完整副色 |

因此若要用自定义参数完整覆盖这种外观，除九项 `iVars` 和体型外，还要可表达耳朵数量、背刺起始位置、沿排长度分布、身体颜色混合及耳朵配色。普通生成范围也不能直接充当硬上限，例如 slayer 的 `spikePuffOut=0.9` 超出普通随机上限 0.8。

仅开放既有字段足以做丰富普通个体，但不能声称已覆盖全部 slayer 造型。来源：[参数覆盖](D:/CODES/CS/rw_src/Watcher/Tardigrade.cs:178)、[装饰构造](D:/CODES/CS/rw_src/Watcher/TardigradeGraphics.cs:98)、[装饰配色](D:/CODES/CS/rw_src/Watcher.TardigradeCosmetics/Spikes.cs:201)。

### 其余游戏专用机制

完整未受伤的图形以 `BitesLeft=3` 为基准。被食用时身体网格截短，眼睛、前腿及装饰按位置隐藏；这些逻辑不属于正常身体动画。毒液、矛、食物、泥浆覆盖、房间捷径、雨周期及生物关系也可以从本次桌宠范围排除。

原代码有重复设置同一身体 sprite 可见性的语句；这属于食用分支细节，不应误解为正常身体需要少画一节。

## 对槽位桌宠方案的含义

现有 [OverseerGroup](D:/CODES/PY/rw_creature_pet/rw_creature_pet/overseer/group.py:17) 已使用“稳定槽位 ID → 独立模型与事件状态”的结构，并通过共享时钟逐个推进。这种生命周期组织适合水熊虫；各槽位应分别持有身体块、轨迹、脚端、触发计数、装饰尖端、flip、walkBob 及行为随机状态。

Overseer 当前还传递其他槽位的占用范围，并限制最多四槽；这些是 Overseer 的现有规则，不自动成为水熊虫需求。水熊虫按本轮要求不加入个体互动，槽位数量上限也尚未指定。

从原版结构看，后续最关键的外观保真点是身体与轨迹分离、四对腿的交错传播、flip 对多个部件的共同影响，以及装饰尖端的惯性。可调参数首先覆盖体型、两种颜色和七项形状参数；是否把装饰布局、长度曲线及耳朵配色也开放为高级参数，可在外观设计时决定。

若开放原版硬编码之外的布局值，还需处理退化情况。例如 `rows=1` 会使原版根部偏移公式中的 `rows−1` 为 0，不能直接把排数控件设为任意正整数；零装饰数量也应作为明确关闭逻辑处理。此处只是源码约束记录，不预先确定设置界面的范围。

后续桌面运动仍需明确抓附表面：仅屏幕底边、工作区边界，或允许背景平面爬行。原版抓点依赖实体地形和杆，不能把任意桌面背景抓附说成原版已有规则。本轮仅保留这一设计入口，没有编写桌面运动或移植代码。
