# 设计文档：Frida 监视 cmake 及子进程的读写/进程创建/printf

## 1. 目标

使用 Frida 监视 `cmake`（以及它派生的所有子进程），截获并打印到终端：

1. **文件读取** — 进程实际从磁盘读取的文件内容（路径、偏移、长度、内容预览）
2. **进程创建** — fork / exec / CreateProcess 事件（父子关系、命令行参数）
3. **printf 操作** — `printf`/`fprintf`/`puts`/`vprintf` 等格式化输出内容

## 2. 总体架构

```
+--------------------------------------------------------------+
|  Host 层 (Python, 运行在控制台)                                |
|  - attach 扫描器: 枚举现有进程, 匹配 cmake 并逐个注入          |
|  - 系统级进程创建监视: 持续监听新进程, 发现新 cmake 即注入      |
|  - 会话/注册表管理: hooked 集合, 子进程树, attach 去重/重试     |
|  - 接收 agent 消息 -> 格式化 -> 打印到 terminal                |
|  - 过滤/限流/去重 配置                                        |
+--------------------------------------------------------------+
            |  Frida RPC / message channel (send/on('message'))
+--------------------------------------------------------------+
|  Agent 层 (JS, 注入到 cmake 及其每个子进程)                     |
|  - 拦截 read/pread/open/fopen/fread          -> 文件读取      |
|  - 拦截 fork/vfork/execve/clone/CreateProcess -> 进程创建     |
|  - 拦截 printf/fprintf/puts/vfprintf         -> 输出          |
|  - 统一通过 send() 上报给 Host                                 |
+--------------------------------------------------------------+
```

- **Host**：Python + `frida` 库，作为唯一入口与终端交互。
- **Agent**：一段 JS 脚本，编译后（可选 TS）注入每个被监视进程。
- 通信：Agent 内 `send(msg)` → Host `session.on('message', cb)`，单向上报；Host 通过 `script.post()` 下发配置。

## 3. 进程覆盖方案（attach + 系统级创建监视，双轨并存）

要求：**所有当前正在运行**和**所有之后新建**的 cmake 及其子进程，都必须被 hook 到。
因此采用两条独立且并行的覆盖轨道，中间用 Host 侧“进程注册表”统一去重。

### 3.1 覆盖矩阵

| 场景 | 发现机制 | 说明 |
|---|---|---|
| 启动时已在运行的 cmake | **轨道 A：attach 扫描器** | 周期性 `device.enumerate_processes()`，按进程名 / 可执行路径指纹匹配 cmake，命中即 `ensure_attached(pid)` |
| 之后新出现的 cmake（来自未 hook 的父进程、其他终端等） | **轨道 B：系统级进程创建监视** | 监听 OS 级进程创建事件，发现新 pid 匹配 cmake 即 `ensure_attached(pid)` |
| 已 hook cmake 的子进程（cc/g++/ninja/make/测试程序） | **轨道 C：agent 内 fork/exec 检测** | agent hook 到子进程创建后 `send(child_pid)` → Host `ensure_attached(child_pid)`，注入同一 agent，递归覆盖孙进程 |
| 子进程再派生的孙进程 | 轨道 C 递归 | 子进程被注入后同样 hook fork/exec，整棵树全覆盖 |

三条轨道并行运行，互不依赖：即使轨道 B 因权限失效，轨道 C 仍能保证“已 hook 的 cmake”所派生的一切都被覆盖。

### 3.2 进程注册表（Host 侧，去重核心）

```
registry = {
  "hooked":  set[pid],                     # 已成功注入
  "pending": dict[pid -> attempt_count],   # 正在 attach / 等待重试
  "tree":    dict[ppid -> set[pid]],       # 父子关系（用于绘制/统计）
  "source":  dict[pid -> "scan"|"sysmon"|"child"],  # 由哪条轨道发现（排障）
}
```

统一入口 `ensure_attached(pid)`：

1. 若 pid 在 `hooked`/`pending` 中 → 幂等返回。
2. `device.attach(pid)`，加载 agent，注册 message handler。
3. 成功 → 加入 `hooked`；失败（进程已退出/权限不足）→ 记录 `pending`，退避重试 N 次后放弃。
4. `device.on('process-detached', pid)` → 从 `hooked`/`tree` 移除。

### 3.3 轨道 A：attach 扫描器（覆盖“当前已运行”）

- 定时（默认每 300ms）`device.enumerate_processes()`。
- 指纹匹配：`name == "cmake"` 或（配置可选）`parameters.exe_path` 的 basename 匹配正则 `cmake|ctest|cpack`。
- 匹配且未 hooked → `ensure_attached(pid)`。
- 只匹配“目标进程名”，绝不匹配全系统进程，避免噪音与注入风险。

### 3.4 轨道 B：系统级进程创建监视（覆盖“未来新建”）

目标：捕获一切新出现的 cmake，即使它不属于任何已 hook 的进程树。

Linux 后端（按优先级实现）：
1. `/proc` 轮询（无特权、跨发行版）—— 每 200~500ms 扫 `/proc/*/comm` + `/proc/*/cmdline`，新 pid 且匹配 → `ensure_attached`。缺点：两轮扫描之间的短暂窗口可能错过，对 cmake 场景可接受。
2. `NETLINK_CONNECTOR`（forkstat 原理，需 root）—— 实时事件，无轮询延迟。
3. `device.on('spawn-added')` —— 若 Frida 该平台支持，作为快速通道。
4. eBPF `execve` kprobe（需 root）—— 最精确，最后实现。

Windows 后端（按优先级实现）：
1. WMI `Win32_ProcessStartTrace`（需管理员）—— 实时事件订阅。
2. `EnumProcesses`/`Process32Next` 轮询（无需管理员）—— 与 Linux `/proc` 轮询对等。
3. 已注入 agent 的 `NtCreateUserProcess` hook（只覆盖本工具已注入进程的子进程，作为轨道 C 的强化）。

所有后端收敛到同一个回调：`on_new_process(pid, name)` → 匹配 cmake 则 `ensure_attached`。

### 3.5 spawn 模式 / child gating 的取舍

- 本设计**以 attach 为唯一进程接入方式**（因为必须监视“已经运行”的 cmake，spawn 需要重启进程，与之矛盾）。
- `child gating`（仅 spawn 模式可用）因此默认**不启用**；可作可选增强：若用户用 `--spawn cmake ...` 从零启动监视，则开启 child gating 以捕获 exec 前的早期行为。
- 明确的权衡：attach 模式下，子进程在 `fork` 后、`exec` 完成前的极早期行为可能无法 100% 覆盖（竞态窗口），见 §3.6 与风险表。

### 3.6 竞态与幂等

- 双检锁：`ensure_attached` 先查 `hooked`/`pending` 再 attach，三条轨道同时命中同一 pid 只注入一次。
- attach 失败重试：默认 5 次、指数退避（200ms 起），进程已退出则放弃。
- 子进程 pid 上报与系统级监视发现同一 pid → 注册表去重。
- 系统级监视只在“进程已真正创建”后看到 pid，attach 时进程必然已 exec 完成或接近完成；轨道 C 从 `fork` 返回值拿到 pid 后可以更早 attach，两者互补。

## 4. 拦截点设计

### 4.1 文件读取

Hook 目标（Linux/glibc，按优先级）：

| 函数 | 时机 | 说明 |
|---|---|---|
| `read`, `pread64` | 打开 fd 后 | 底层读取，能拿到任意 fd 内容 |
| `fopen`/`openat`/`open` | 打开时 | 记录 fd→路径 映射 |
| `fread` | 流式读取 | 拿 buffer 与 size |
| `readlink` | 符号链接解析 | 可选 |

设计要点：

- **fd → path 映射表**：hook `open/openat/open64` 记录 `fd -> (path, flags)`；hook `close` 清理，避免 map 无限膨胀。
- **只读 fd 才上报**：跳过写模式（`O_WRONLY`/`O_RDWR`），避免把输出内容混入读取。
- **内容截断**：单条内容默认最多上报前 512 字节；大文件采样（如 >1MB 只报头部 + 尾部）。
- **二进制判定**：扫描字节，含大量 `\0`/非打印字符判定为二进制，仅打印 `[BINARY n bytes]`。
- **去重**：相同 (pid, path, offset) 的连续读取可合并为一次计数上报（可选开关）。

Windows 变体：`CreateFileA/W` + `ReadFile`（注意 `ReadFile` 也用于管道/控制台，需按句柄类型过滤，用 `GetFileType` 区分磁盘文件 vs 管道）。

### 4.2 进程创建

| 平台 | Hook | 捕获内容 |
|---|---|---|
| POSIX | `fork`, `vfork`, `clone` | 新 pid，标记 fork 来源 |
| POSIX | `execve`, `execvp`, `execl`, `posix_spawn*` | 可执行文件路径 + argv（跳过 env） |
| Windows | `CreateProcessW/A` | 可执行路径 + 命令行 |

- fork 事件仅打印一行 `[FORK] pid X -> child Y`；
- exec 事件打印 `[EXEC] /usr/bin/cc -O2 ...`（argv 完整）。
- 该通道同时也是“子进程存在”的证据，配合 Host 侧挂载。

### 4.3 printf 操作

Hook `printf`, `fprintf`, `sprintf` 系列及变体：

| 函数 | 说明 |
|---|---|
| `printf`, `vprintf` | stdout |
| `fprintf`, `vfprintf` | 需解析第 1 参数 FILE* → 打印流名 (stdout/stderr/文件) |
| `puts`, `fputs` | 简单字符串 |
| `snprintf`/`sprintf`/`vsnprintf` | 写入内存 buffer，也打印（可选） |

要点：

- **stdout/stderr 区分**：通过 `fprintf` 第一参数与 `stdout`/`stderr` 全局符号比对，或 `fileno(fp)`。
- **不重复打印**：如果同时 hook 了 `write(1,...)`，要避免 `printf` 内部实现走 `write` 导致重复。→ **两者只选其一**：默认 hook `printf` 家族（语义清晰），另提供“syscall 模式”切到 `write`（捕获不经 printf 的裸写，但会重复且二进制噪声大）。
- 继承场景：子进程可能把打印写到 stderr，统一标记。

## 5. 消息协议（Agent → Host）

```jsonc
// 文件读取
{ "t": "file_read",
  "pid": 1234, "proc": "cc1",
  "path": "/src/main.c",
  "offset": 0, "len": 4821,
  "data_preview": "int main() {...}",   // 文本
  "binary": false, "truncated": true }

// 进程创建
{ "t": "proc_create",
  "pid": 1234, "proc": "cmake",
  "event": "exec",
  "child_pid": 2345,
  "argv": ["/usr/bin/cc", "-O2", "main.c"] }

// printf
{ "t": "print",
  "pid": 1234, "proc": "ninja",
  "stream": "stderr",
  "line": "[ 50%] Building C object ..." }
```

Host 收到后按统一格式渲染：

```
[11:02:13.123][cc1 pid=2345][read] /src/main.c @0 +4821
      int main() { printf("hello"); ...
[11:02:13.140][ninja pid=1200][stderr] [ 50%] Building C object ...
[11:02:13.142][cc1 pid=2345][exec] /usr/bin/ld -o app main.o
```

## 6. 性能与限流

- **高频拦截点**（`read`/`write`）在 hot path 上，agent 内开销必须极低：只做 fd 查表 + 条件判断，命中才格式化。
- **发送节流**：Host 端按 `rate` 合并消息（如 >200 msg/s 时降级为计数摘要），防止终端被刷爆。
- **开关控制**：三路拦截（read / proc / print）可独立开关；内容预览长度可配置。
- **递归保护**：hook 内部禁止再调用原函数/printf 打印（用 `Interceptor` 不调用自身；调试打印用独立的 stderr 原生写）。
- 二进制读取（如目标文件、库文件）高频且无意义 → 提供 `exclude_paths` 与 `max_size` 配置。

## 7. 代码结构（拟）

```
frida-hook-print/
├── DESIGN.md
├── README.md
├── requirements.txt          # frida
├── host/
│   ├── main.py               # CLI 入口，启动轨道 A/B/C 并装配
│   ├── registry.py           # 进程注册表 + ensure_attached（去重/重试）
│   ├── tracks/
│   │   ├── attach_scan.py    # 轨道 A：周期枚举 + cmake 指纹匹配
│   │   ├── sys_monitor.py    # 轨道 B：系统级创建监视（平台分派）
│   │   └── sys_linux.py      # 后端：/proc 轮询、NETLINK、spawn-added
│   │   └── sys_win.py        # 后端：WMI / EnumProcesses 轮询
│   ├── formatter.py          # 消息 -> 终端渲染
│   ├── throttle.py           # 限流/去重
│   └── config.py             # 配置 (默认值、过滤规则、匹配指纹)
├── agent/
│   ├── agent.js              # 注入脚本入口 (init dispatcher)
│   ├── hooks/
│   │   ├── file_read.js      # read/openat/fopen/fread + fd map
│   │   ├── proc_create.js    # fork/exec/clone/CreateProcess
│   │   └── printf.js         # printf/fprintf/puts 家族
│   ├── codec.js              # 文本/二进制判定、截断
│   └── rpc.js                # send() 协议封装
├── scripts/
│   ├── build_agent.sh        # 编译 TS->JS (可选)
│   └── run_cmake.sh          # 封装: python main.py -- cmake ..
└── tests/
    └── smoke_test.py         # 对 echo/busybox 做冒烟验证
```

## 8. CLI 设计

```bash
# 监视 cmake 及其子进程，运行 configure+build
python host/main.py -- cmake --build .

# 仅监视读取，限制内容预览 256B，排除 build/ 目录
python host/main.py --read-only --preview 256 --exclude build/ -- cmake ..

# attach 已运行进程（无 child gating，仅 POSIX 不支持时用）
python host/main.py -p 12345
```

## 9. 验证方案

- 冒烟：用 `busybox sh -c 'cat /etc/hostname; printf hi'` 验证三路拦截都触发。
- 端到端：跑一个最小 cmake 工程，验证：`cmake` 读取 `CMakeLists.txt`、spawn 编译器、编译器打印编译进度行。
- 性能：对比开启/关闭拦截时 cmake 全量构建耗时，确认 overhead 可接受（目标 < 10%）。

## 10. 风险与边界

| 风险 | 应对 |
|---|---|
| attach 模式子进程 exec 前早期行为丢失 | 接受为权衡；可选 `--spawn` 增强走 child gating；轨道 C 尽早 attach |
| 三条轨道重复发现同一 pid | 注册表幂等去重（双检锁 + pending 标记） |
| 系统级监视需 root（NETLINK/WMI） | 默认无特权后端（/proc、EnumProcesses 轮询），root 后端可插拔 |
| 全系统进程枚举的开销/噪音 | 只匹配 cmake 指纹；轮询间隔可配；不注入非目标进程 |
| printf/write 双重上报 | 默认只 hook printf 家族，互斥切换 |
| 高频 read 性能 | fd 表 O(1) 查询、send 节流、内容截断 |
| 二进制/超大内容 | 二进制标记、预览上限、exclude 过滤 |
| cmake 自身输出到 stderr 大量噪音 | stream/模式过滤 |
| Windows 控制台句柄误报为文件 | 用 GetFileType 过滤管道/控制台 |
| agent 注入失败（已退出/权限） | 退避重试 N 次后放弃，不阻塞其他轨道 |

## 11. 里程碑

1. **M1**：Host 骨架 + 进程注册表 + 轨道 A（attach 扫描器）跑通，printf 拦截（最小演示：attach 现有 cmake 并打印其输出）。
2. **M2**：轨道 C（agent 内 fork/exec hook → 子进程自动注入），进程树全覆盖递归验证。
3. **M3**：轨道 B（系统级创建监视，/proc 轮询 + Windows EnumProcesses），覆盖“新出现的、不属于任何已 hook 树的 cmake”。
4. **M4**：文件读取拦截 + fd→path 映射 + 文本/二进制判定。
5. **M5**：限流、过滤、格式化、冒烟测试，README。
6. **M6**（可选）：NETLINK_CONNECTOR / WMI / eBPF / child gating 增强。
