# 设计：输出 FASTBuild Monitor 兼容日志（`--fastbuild-monitor`）

## 1. 目标

frida-hook-print 在监视 cmake/cl/link 等进程时，额外把每个进程的生命周期**翻译成 FASTBuild Monitor 认识的日志**，
写入 `%TEMP%\FastBuild\FastBuildLog.log`。用户直接打开 **FASTBuild Monitor**（VSIX 或 Standalone）就能看到
我们 hook 到的构建活动（每个 cl/link 是 Gantt 图上的一条 job，并发进程显示在 local host 的不同 core 上）。

不需要改 Monitor 任何代码 —— 我们只是**模仿 FBuild.exe `-monitor` 的输出格式**。

## 2. 协议事实（已从源码核实，非猜测）

来源：
- 产生端：`fastbuild/fastbuild` `FBuildCore/FLog.cpp`（`FLog::Monitor`）、`FBuildCore/WorkerPool/JobQueue.cpp`（`DoBuild`）
- 消费端：`yass007/FASTBuildMonitor` `FASTBuildMonitorVSIX/Code/FASTBuildMonitorControl.xaml.cs`
  （`ProcessInputFileStream` / `TranslateBuildEventCommand` / `ExecuteCommand*`）

### 2.1 文件与读写方式
- 路径：`<TEMP>\FastBuild\FastBuildLog.log`（Monitor 用 `FileStream(..., FileShare.ReadWrite)` 轮询增量读取；
  以 `FileMode.Open` 打开——文件不存在时该帧直接返回、**下一帧重试**，所以生产者必须先建目录再截断写文件）。
- 每行格式：`<FILETIME> <COMMAND> ...\n`，`FILETIME` = Windows 100ns 自 1601-01-01 UTC 的整数
  （`Time::GetCurrentFileTime()` 在 Windows 上 = `GetSystemTime()`(UTC) + `SystemTimeToFileTime`）。
- 行内分词：`Regex.Matches(line, @"[""].+?[""]|[^ ]+")` —— **按空格分 token，`"..."` 引号内视为一个 token；
  引号内不能再有 `"`（无转义）**。
- 新构建检测：Monitor 每帧比较文件头部 256 字节（或文件被截断），若被**截断重写**则 `ResetState()` 从头解析。
  因此我们每次会话必须**截断重写**整个文件。

### 2.2 命令表（token 索引从 0 开始，已按 fastbuild 源码逐条核实）
| 命令 | 参数 | 说明 |
|---|---|---|
| `START_BUILD` | `[2]=version` `[3]=pid` | `FLog.cpp`: `"START_BUILD %u %u\n"`，version 必须 `==1`；`pid` 用于**实时会话检测**（Monitor 每帧轮询该 pid 是否存活，死了视为取消） |
| `STOP_BUILD` | — | `FLog.cpp`: `"STOP_BUILD\n"`；Monitor 把仍 active 的 job 标 TIMEOUT，进度置 100% |
| `START_JOB` | `[2]=host` `[3]="eventName"` | `JobQueue.cpp`: `"START_JOB local \"%s\" \n"`；host=`local` 为本地机；在 local host 上按"空闲 core"分配（core 用完自动加 core）→ **并发即多条并行 bar** |
| `FINISH_JOB` | `[2]=result` `[3]=host` `[4]="eventName"` `[5]="outputMsgs"` | `JobQueue.cpp`: `"FINISH_JOB %s local \"%s\" \"%s\"\n"`——**第 3 个引号参数总是写**（可为空 `""`）；host+eventName 必须与 START_JOB 一致；`[5]` 进 Output 页 |
| `PROGRESS_STATUS` | `[2]=pct` | `FBuild.cpp`: `"PROGRESS_STATUS %f \n"`，float 0~99.9，填状态栏进度条 |
| `GRAPH` | `[2]=group` `[3]="counter"` `[4]=unit` `[5]=value` | `ObjectNode.cpp`: `"GRAPH FASTBuild \"Distributable Jobs MemUsage\" MB %f\n"`，系统性能曲线 |

分布式（本设计只发 local）补充：`Client.cpp`/`JobQueueRemote.cpp` 会发
`START_JOB <worker> "<node>"` 和 `FINISH_JOB <result> <worker> "<node>"`（result=`SUCCESS`/`ERROR`/`TIMEOUT`），
host 非 `local` 时 Monitor 会把它画到独立的远端 agent 行。

result 合法值（`TranslateBuildEventState`）：`FAILED` / `ERROR` / `SUCCESS` / `SUCCESS_COMPLETE` /
`SUCCESS_CACHED` / `SUCCESS_PREPROCESSED` / `TIMEOUT`（未知 → 无颜色）。
本地构建路径（JobQueue.cpp）实际产出：`SUCCESS_CACHED` / `SUCCESS_COMPLETE` / `ABORTED` /
`SUCCESS_PREPROCESSED` / `FAILED`。

### 2.3 时间
- 所有 job 的绘制位置 = `eventFileTime - buildStartFileTime`（毫秒），因此各事件时间戳必须是**同一 FILETIME 时钟**、单调不减。

## 3. 事件映射设计

我们已有的数据（registry 的 `on_attach` / `on_detach`、proc_create 事件的 argv、cmdparse 的文件参数解析）→ 协议行：

| frida-hook-print 事件 | 输出 |
|---|---|
| 会话开始（`--fastbuild-monitor` 启动） | 截断重写文件；`START_BUILD 1 <host_pid>`（host_pid = 我们自己的 python pid，保证 Monitor 判定为实时会话且存活） |
| 收到子进程的 proc_create 事件（argv 已知，来自已注入的父进程） | **立即** `START_JOB local "<displayName>"`（不等 attach 成功——短命编译器经常在 attach 完成前就退出） |
| 进程退出 | `FINISH_JOB SUCCESS local "<displayName>"`（两个来源：attach 成功后的 `detached` 回调；或 host 侧**存活轮询**发现 pid 已死，见 3.5） |
| 周期性（约 1s） | `PROGRESS_STATUS <pct>` |
| 会话结束（Ctrl+C / 退出） | `STOP_BUILD` + flush/close |

### 3.1 job 范围（显示哪些进程）
默认 `--fastbuild-jobs auto`：**只把“干活”的进程当作 job** ——
`cmdparse` 归类为 `_COMPILERS`（cl/clang-cl/gcc/...）或 `_LINKERS`（link/ld/...）的进程，
外加**根 cmake**（configure 阶段显示 `cmake configure`，build 阶段显示 `cmake build` / `--target X`）。
ninja/make/msbuild/ctest 等“驱动”进程默认不显示（可 `--fastbuild-jobs all` 全部显示）。
`cmake -E ...`（copy/echo 等 helper 脚本）不算 job。

### 3.1b 不 spawn、另开终端跑构建（用户常见用法）
`python -m host.main --match 'ninja | cmake | cl' --fastbuild-monitor` 与 `.\build.ps1` 分两个终端同时跑时：
- `--match` 会被**清洗**（去掉 `|` 两边的空白，否则 `cmake ` 这种带尾随空格的写法
  `re.match` 永远匹配不上真实的 `cmake.exe`）。
- 启用 `--fastbuild-monitor` 时会**强制追加**长命构建驱动：`cmake|cmake3|ctest|cpack|ccmake|
  msbuild|ninja|make|nmake|mingw32-make`（且**忽略大小写**，`MSBuild.exe` 才能匹配上）。
  原因：cl/link 的 argv 只能从**已注入的父进程**的 proc_create 事件拿到；MSBuild/ninja 这类驱动
  存活整个构建、并持续派生编译器，扫描必须能直接抓到它们，否则一旦错过 cmake→MSBuild 那一瞬就什么都看不到。
- 扫描每 0.3s 枚举进程并 attach；`ensure_attached` 去重，同一 pid 只 attach 一次。

### 3.1a MSBuild / Tracker 封装（实测 `Visual Studio 17 2022` 生成器）
MSBuild 不会直接 spawn `cl.exe`，而是 spawn `Tracker.exe @"cfg.tmp" /c "...\CL.exe" @"...rsp"`
（link 是 `/a` 变体）。因此：
- `cmdparse.find_tool()` **扫描整条命令行**找已知工具，而不是只看 argv[0] ——
  `Tracker.exe ... /c "CL.exe" ...` 仍被识别为 cl 编译（job 的生命周期 = Tracker 进程）。
- cl/link 的真实参数在 `@...rsp` **响应文件**里；`parse_argv()` 会读 `.rsp`
  （仅 `.rsp`，跳过 Tracker 自己的 `.tmp` 配置；自动识别 UTF-16 BOM）来得到源文件/`/Fo`/`/OUT:`，
  例如 `Flow.obj`、`WinTComUI.exe`。
- MSBuild 的 `/Fo` 常指向**目录**（`/Fo"x.dir\Debug\\"`），此时 obj 取源文件名。

### 3.2 displayName（Gantt 条标签）
**必须是单一文件名**：Monitor 把 eventName 当**文件路径**用（`Path.GetFileName` 生成条标签、
双击跳转 Output、文件名高亮），所以不能用 `src -> obj` 这类带 `->` 的串。
改用 `cmdparse` 解析出的**输出文件**（与真实 FastBuild 的 node 名一致）：
- `cl` → `main.obj`
- `link` → `app.exe`
- `cmake` → `app` / `cmake build` / `cmake configure`（无输出文件时的回退）
- 参数解析不到时回退为工具名（`cl` / `link`）。
- 清洗规则：**去掉 `"`、`\n`、`\r`，超长保留尾部**到 ~120 字符。

### 3.3 并发 → 并行 core
每个 START_JOB 按 Monitor 规则落在 local host 的空闲 core 上 → 同时编译的多个 cl 自然显示为并行的彩色条，
和 FBuild 的并发可视化效果一致。

### 3.4 eventName 唯一性（重要）
Monitor 用 **eventName** 把 FINISH_JOB 配到 START_JOB（`UnScheduleEvent` 按 `_activeEvent._name == eventName`
在第一个匹配的 core 上完成）。因此**同一时刻并发运行的两个 job 不能有相同 eventName**，否则完成前一个时会
错误地结束另一个仍在运行的 bar。mapper 对重名的 displayName 追加 ` (#2)`/` (#3)`… 后缀保证并发唯一
（同一个 pid 的 START_JOB/FINISH_JOB 使用同一 displayName，配对稳定）。

### 3.5 短命进程的 FINISH_JOB（存活轮询）
cl/link 经 Tracker 或 ninja 派生后常是**秒级**进程，attach 往往赶不上（拿不到 `detached`）。
mapper 的 `progress_tick()`（约 1s 触发）用 `OpenProcess(QUERY_LIMITED_INFORMATION)` 检查每个
已 START 未 FINISH 的 pid，发现进程已退出就补发 `FINISH_JOB`。attach 成功路径的 `on_detach` 仍是快速通道。

### 3.6 argv 未知的竞态
- spawn 根进程：启动时就已知 cmdline → 立即 START_JOB。
- 子进程：等 agent 的 proc_create（CreateProcess/execve）事件到达后**立即** START_JOB（见上表）。
- 扫描（attach）发现的**已在运行**进程：暂无 argv，先不发 job；等其内部派生子进程时经 proc_create 获得信息。
  若进程在拿到 argv 前就退出 → 不发 job（丢弃），可接受。

## 4. 结果与退出码

`FINISH_JOB` 的 result 目前定为 `SUCCESS`（与 JobQueueRemote.cpp 的本地成功写法一致）。
已知限制：
Frida 的 `detached` 回调只给 `reason`（`process-terminated`），**拿不到退出码**，无法区分失败。
设计上预留两个后续方案（v2）：
1. Windows：在 agent 里 hook 进程句柄 / `GetExitCodeProcess`（CreateProcess 的 hProcess）上报退出码；
2. Linux：agent hook `_exit`/`wait4` 或 host 读 `/proc/<pid>` 的 exit 状态。
失败构建当前仍会被 Monitor 展示为绿色条；**取消/崩溃**由 Monitor 自带逻辑（pid 死亡 → 未完成 job 标 TIMEOUT）兜底。

## 5. 进度估算（best-effort）

```
pct = min(99.9, 100 * done / max(1, done + running))
```
即“已完成 / (已完成+进行中)”的占比；构建结束由 Monitor 自动置 100。
提供 `--fastbuild-total N` 覆盖（例如 ninja 已知 job 总数时进度才准）。
v1 接受该近似；后续可解析 `ninja -t` / `compile_commands.json` 求真实总数。

## 6. 日志写入器（host/fastbuild_log.py）

- `start(host_pid, log_path)`：创建目录、**截断**文件、写 `START_BUILD 1 <pid>`、flush。
- `start_job(display_name)` / `finish_job(display_name, result, output_msg="")`：
  每行 = `FILETIME + ' ' + ' '.join(...)` + `\n`；`finish_job` **总是**写第 3 个引号参数
  （`FINISH_JOB %s local "%s" "%s"`，与 JobQueue.cpp 一致，output 为空写 `""`）；**每条立即 flush**
  （Monitor 靠文件长度增量发现新数据）。
- `progress(pct)`：写 `PROGRESS_STATUS`，按 `%f`（6 位小数）输出，限流 ≥1s，封顶 99.9。
- `graph(group, counter, unit, value)`：写 `GRAPH` 行（协议支持，本设计默认不调用）。
- `stop()`：写 `STOP_BUILD`、flush、close。
- `FILETIME`：精确整数运算 `(time.time_ns() // 100) + 116444736000000000`
  （= Windows FILETIME：自 1601-01-01 UTC 起 100ns 步进；与 `GetSystemTimeAsFileTime` 一致），保证单调。
  注意不要用 `datetime` 换算——值约 1.3e17，超过 double 精确整数上限 `2^53`，浮点乘法会丢精度（实测会差几个 100ns 单位）。
- 编码：用系统 **ANSI 代码页**（Python `mbcs`）写文件——FBuild 用 `AString`（ANSI 字节）写，
  Monitor 用 `Encoding.Default`（.NET Framework = ANSI）读，两边对齐中文/路径才不会乱码。
- 线程安全：`threading.Lock`（事件来自多个 attach 线程）。

## 7. CLI

```
python -m host.main --fastbuild-monitor \
    [--fastbuild-log %TEMP%\FastBuild\FastBuildLog.log] \
    [--fastbuild-jobs auto|all] \
    [--fastbuild-total N]
```
可单独用，也可与 `--dashboard` 组合（终端仪表盘 + Monitor 同时看）。

## 8. 模块改动

```
host/fastbuild_log.py   新增：协议写入器（第 6 节）
host/cmdparse.py        增强：find_tool() 扫描整条命令行找工具（识别 MSBuild/Tracker 封装）；
                          读取 @xxx.rsp 响应文件（UTF-16/UTF-8）；/Fo 目录形式；cmake -E 排除
host/fbmapper.py        新增：proc_create 事件即 START_JOB（不等 attach）；
                          存活轮询补 FINISH_JOB（短命 cl/link）；on_detach 快速通道；
                          重名 eventName 加 (#N) 去重
host/config.py          新增选项（第 7 节）
host/main.py            组装：--fastbuild-monitor 时实例化 mapper，接到 registry 回调；退出时 stop()
tests/test_fastbuild_log.py   新增：镜像 C# 分词/命令解析的最小解析器，对生成的日志做一致性校验
```

## 9. 验证

1. **单测**：造一个含若干并发 cl/link 的模拟会话 → 断言日志行格式、FILETIME 单调、token 数符合协议。
2. **一致性测试**：`tests/test_fastbuild_log.py` 内置一个 Python 版“Monitor 解析器”（镜像
   `Regex tokenize` + 命令分发 + local host 的 core 调度逻辑），吃我们生成的日志，
   校验：START_BUILD 后能进 Running、每个 START_JOB 有对应 FINISH_JOB、并发 job 不冲突、无未知命令。
3. **实机（已实测）**：`python -m host.main --fastbuild-monitor --spawn -- powershell -ExecutionPolicy
   Bypass -File D:\core\wintcomui\build.ps1 -Build` 跑通真实 VS2022 工程，日志出现
   `cmake build`、`Flow.obj`、`WinTComUI.exe` 等 job，进度 0→99.9。

## 10. 限制与后续

- 退出码拿不到 → 失败条不标红（v2 补，见第 4 节）。
- 进度是近似值（`--fastbuild-total N` 可更准）。
- displayName 不支持引号/换行（协议限制）。
- 日志路径固定写 `%TEMP%\FastBuild\FastBuildLog.log`（Monitor 硬编码），可通过 `--fastbuild-log` 覆盖用于测试。
- `GRAPH`（系统性能曲线）v1 不做。
