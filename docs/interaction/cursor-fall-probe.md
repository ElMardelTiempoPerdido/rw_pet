# 光标下落独立验证

此功能尚未接入桌宠、人偶动作或设置，仅由独立脚本显式启动

## 使用

在工程根目录、`rw_pet` 环境中执行：

```powershell
# 默认只模拟，不读取或移动系统光标
python tools/interaction/cursor_fall_probe.py

# 倒计时 5 秒后测试真实光标
python tools/interaction/cursor_fall_probe.py --live

# 同时验证外来移动拦截，以及解除后移动恢复
python tools/interaction/cursor_fall_probe.py --live --verify-input

# 下落开始 0.2 秒后主动取消
python tools/interaction/cursor_fall_probe.py --live --cancel-after 0.2

# 向右抛出，水平速度为每秒 0.2 个屏幕高度
python tools/interaction/cursor_fall_probe.py --live --horizontal-direction right --horizontal-speed 0.2

# 向左抛出
python tools/interaction/cursor_fall_probe.py --live --horizontal-direction left --horizontal-speed 0.2

# 本次测试随机选择左或右，过程中不改变方向
python tools/interaction/cursor_fall_probe.py --live --horizontal-direction random --horizontal-speed 0.2

# 将一次反弹的最高高度调整到屏幕高度的 4%
python tools/interaction/cursor_fall_probe.py --live --horizontal-direction right --horizontal-speed 0.2 --bounce-height 0.04
```

倒计时期间将光标放到工作区内，松开鼠标按键；接管期间可以移动鼠标检查拦截效果
按 Esc、任意鼠标键或滚轮会立即中止，恢复时留在当前位置，不回跳起点
未松开鼠标或已按住 Esc 时不安装钩子；从任务栏内部开始也不执行
该探针只验证未按键时的接管，尚未实现拖动中左键配对与人偶松手恢复

## 运动单位

以事件开始时、光标所在屏幕的物理高度 `H` 为单位，整个事件保持不变
初速度为 `H/s`，重力为 `H/s²`，最终才换算为 Windows 物理像素
水平速度也采用屏幕高度单位，避免宽高比分别缩放造成抛射方向变化
不使用桌宠倍率，不以剩余下落距离作为归一化长度，不按帧数计时

```text
x(t) = x0 + horizontal_speed × H × t
y(t) = y0 + downward_speed × H × t + 0.5 × gravity × H × t²
```

| 参数 | 默认值 | 含义 |
| --- | --- | --- |
| `--horizontal-direction` | 不指定 | `left` 向左、`right` 向右、`random` 每次测试等概率选择左右 |
| `--horizontal-speed` | 0 | 水平速度大小，0～1 屏幕高度 / 秒；不指定方向时仍允许 −1～0 表示向左 |
| `--downward-speed` | 0.12 | 屏幕高度 / 秒，负值向上 |
| `--gravity` | 1.5 | 屏幕高度 / 秒² |
| `--bounce-height` | 0.025 | 一次反弹的最高高度 / 屏幕高度，范围 0～0.2，0 关闭 |
| `--rest-seconds` | 1.25 | 反弹结束、第二次触地后的停留时间；关闭反弹时从首次落地计时 |
| `--maximum-seconds` | 3 | 包含下落、反弹和落地停留的最长接管时间，上限 5 秒 |
| `--countdown` | 5 | 接管前倒计时，允许 3～10 秒 |

指定方向时速度须使用非负数，速度为 0 时仍为垂直下落
脚本会显示本次实际方向和速度，记录中的 `config.horizontal_speed` 保留最终带符号速度
以后接入人偶时，左边缘使用 `right`，右边缘使用 `left`，上、下边缘使用 `random`；当前脚本不读取人偶或其所在边缘

默认反弹高度是屏幕高度的 2.5%，在 1080p 下约为 27 物理像素，4K 下约为 54 物理像素
首次落地后，按 `sqrt(2 × gravity × bounce_height)` 设置向上的初速度，沿用同一重力，第二次触地后固定停止，不连续反弹
反弹期间保留水平速度，第二次触地后水平位移也停止；工作区过矮时限制反弹高度，避免越过工作区上缘
最高接管时限和主动取消仍优先，时限过短时可以在反弹完成前结束；不会为了补完反弹延长接管

落点使用该屏幕工作区最后一行像素；普通底部任务栏对应任务栏上缘，侧置任务栏或自动隐藏时跟随系统报告的工作区底边
目前按光标热点计算落点，尚未根据不同系统光标图案的外形调整触地高度
窗口坐标使用 PMv2 物理像素上下文，支持虚拟桌面负坐标和多屏；屏幕/工作区变化或切换输入桌面时取消

## 控制与恢复

- `interaction/cursor_fall.py`：纯轨迹、坐标换算、轻量输入过滤
- `interaction/windows_cursor_fall.py`：Win32 鼠标钩子和带独立标记的 `SendInput` 移动
- `tools/interaction/cursor_fall_probe.py`：倒计时、独立子进程、父进程硬超时、结果记录

只过滤光标移动，不使用 `BlockInput`、`ClipCursor`、键盘钩子或点击注入
按键/滚轮事件停止过滤并正常放行，避免吞掉按下或松开的一半
钩子内有单调时钟截止检查，`finally` 卸载钩子并恢复 DPI 上下文；父进程在工作进程超出时限后结束它
工作进程与 Qt 绘制、人偶物理无关，动画不补算卡顿期间错过的帧
`SendInput` 成功只代表输入已提交，读取位置时允许最多约 50 ms 的系统更新延迟

`--verify-input` 在接管期间发送一个无自身标记的移动，确认被拦截；正常结束后再移动 2 px 并返回落点，确认已恢复
它不模拟实体设备，实体鼠标、触控板以及 Esc 仍需人工体验验证
结果写入 `artifacts/cursor-fall/` 的独立 JSON，包含目标位置、实际位置、首次落地/反弹结束时间、反弹幅度、耗时、拦截次数和卸载状态

## 已验证范围

- 自动测试覆盖分辨率比例一致性、负坐标、落地停止、参数验证、输入筛选、异步坐标更新、取消/超时/输入桌面变化及进程看门狗
- 本机一次正常 Win32 实测完成下落、外来移动拦截、钩子卸载和解除后的移动探针
- 高 DPI、竖屏和其他分辨率完成坐标/轨迹测试，尚未逐一完成对应设备实测
- 未接入拖动触发、单侧抬手、原作特效、角色参数或发行包入口

参考：[低级鼠标钩子](https://learn.microsoft.com/en-us/windows/win32/winmsg/lowlevelmouseproc)、[SendInput](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-sendinput)、[MOUSEINPUT](https://learn.microsoft.com/en-us/windows/win32/api/winuser/ns-winuser-mouseinput)
