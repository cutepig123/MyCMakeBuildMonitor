# frida-hook-print

用 Frida 监视 `cmake`（及其所有子进程）的三类行为并打印到终端：

1. **文件读取** — 路径、偏移、长度、内容预览（文本/二进制自动判定）
2. **进程创建** — fork / exec / CreateProcess 事件（父子 pid、命令行参数）
3. **printf 输出** — 进程写到 stdout/stderr 的实际内容

## 进程覆盖策略（三轨道并存）

| 轨道 | 机制 | 覆盖 |
|---|---|---|
| A. attach 扫描器 | 周期 `enumerate_processes()`，按进程名指纹匹配 | 启动时已在运行的 cmake |
| B. 系统级进程创建监视 | `/proc` 轮询(Linux) / `EnumProcesses` 轮询(Windows)，独立于 Frida | 之后新建、不属于任何已 hook 树的 cmake |
| C. agent 内 fork/exec/CreateProcess hook | 子进程 pid 上报 → host 自动 attach 并注入同一 agent | 已 hook cmake 派生的整棵子树（递归） |

三条轨道通过 Host 侧**进程注册表**统一去重（`ensure_attached` 幂等 + 退避重试），且会自动排除 Host 自身进程，避免自反馈。

## 安装

```bash
pip install -r requirements.txt   # frida
```

Linux 上需要以 root 运行 `frida-server`；Windows 直接可用。

## 用法

```bash
# 监视现有的 + 之后出现的所有 cmake 及其子进程
python -m host.main

# 监视同时 spawn 一个新的 cmake 构建
python -m host.main --spawn -- cmake --build .

# 指定已运行进程
python -m host.main --pid 12345

# 仅监视文件读取，限制预览 256B，排除 build/ 目录
python -m host.main --no-proc --no-print --preview 256 --exclude build

# 自定义进程匹配（默认 ^(cmake|cmake3|ctest|cpack|ccmake)$）
python -m host.main --match 'ninja|make'
```

常用选项：`--read/--no-read` `--proc/--no-proc` `--print/--no-print` `--print-mode write|printf`
（`write` 模式捕获实际输出字节，推荐；`printf` 模式捕获格式字符串，供调试）、
`--rate N`（限流）、`--exclude PATH`、`--scan-interval` `--sys-interval`。

## 结构

```
agent/          注入脚本（JS，构建时拼为 agent_bundle.js）
  rpc.js        ctx 核心：配置 / send 封装 / 导出查询（兼容 Frida 17 新 Module API）
  codec.js      文本/二进制判定、预览
  hooks/file_read.js    文件读取（Linux: open/read/pread64; Windows: CreateFile/ReadFile）
  hooks/proc_create.js  进程创建（Linux: fork/execve/posix_spawn; Windows: CreateProcess）
  hooks/printf.js       输出（Linux: write/__write_nocancel; Windows: WriteFile/WriteConsole）
  agent.js      入口：按配置安装 hooks + 接收 Host 配置
host/           Host（Python）
  main.py       CLI 入口
  registry.py   进程注册表 ensure_attached（去重/重试/自排除）
  tracks/       attach_scan.py(轨道A), sys_monitor+sys_linux+sys_win(轨道B)
  formatter.py  消息 -> 终端渲染（含二进制判定、截断、去重）
  throttle.py   限流
  build_agent.py 拼接 agent 源文件为 agent_bundle.js
tests/smoke_test.py  冒烟测试
```

## 测试

```bash
python tests/smoke_test.py   # 需要本机可 attach；验证 file_read/print/stdout/stderr/proc_create
```

## 已知边界

- attach 模式下，子进程在 fork 后、exec 完成前的极早期行为可能无法覆盖（竞态窗口）；轨道 C 尽量提前 attach。
- `--spawn` 需要可执行文件的完整路径（Windows）。
- Linux 下 glibc 的 `printf` 内部走隐藏符号 `__write_nocancel`，已通过符号表扫描覆盖；musl 等 libc 走导出 `write`。
- Windows 下 `WriteFile` 对管道/控制台也有效，仅当句柄为 stdout/stderr 时上报；文件读取按 `GetFileType` 过滤为磁盘文件。
