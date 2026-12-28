#!/usr/bin/env python3
"""本地开发 / 预览服务器管理：start-dev.bat / stop-dev.bat / start-site.bat / stop-site.bat 的实现。

为什么逻辑搬进 Python（2026-12-03 用户报「运行显示的内容怎么这样」）：
  .bat 里写中文再 `chcp 65001`，cmd.exe 的批处理解析器会**按字节数错位**：切到 65001 后
  多字节字符所在行的行首被吃掉，注释与 echo 行被当成命令执行，于是输出里出现
      '�新站点内容（sync-site），' is not recognized as an internal or external command
  同类内容实测三种写法：
    · UTF-8 + chcp 65001  → 断行错位（上面那种报错）
    · UTF-8 不切代码页     → 解析正常，但控制台按 936 显示 UTF-8 字节 = 乱码
    · GBK(ANSI)           → 控制台正常，IDE/管道按 UTF-8 解码又乱码
  只有「程序自己输出」能同时适配两种环境：Python 在真终端走 WriteConsoleW（与代码页无关），
  在管道里显式写 UTF-8（IDE 按 UTF-8 解码）。所以 .bat 只保留纯 ASCII 的启动壳，
  中文提示全部由本脚本输出。

用法（四个 .bat 就是这四个子命令的壳）：
  python tools/serve.py dev-start        # start-dev.bat
  python tools/serve.py dev-stop         # stop-dev.bat
  python tools/serve.py preview-start    # start-site.bat
  python tools/serve.py preview-stop     # stop-site.bat

附带开关：--no-open 不自动开浏览器（仅调试用，.bat 不传）。
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "site"
DEV_PORT = 5173
PREVIEW_PORT = 4173
DEV_URL = f"http://localhost:{DEV_PORT}/escah/"
PREVIEW_URL = f"http://localhost:{PREVIEW_PORT}/escah/"
CREATE_NEW_CONSOLE = 0x00000010
TAG = "[escah]"


def _setup_io() -> None:
    """管道/IDE 里强制 UTF-8（真终端保持控制台 API，按代码页正确显示）。"""
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name, None)
        if stream is None:
            continue
        try:
            if not stream.isatty():
                stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001 - 老终端/重定向对象不支持就算了
            pass


def _child_env() -> dict[str, str]:
    """子 Python 进程同样按环境决定编码：管道里补 PYTHONIOENCODING。"""
    env = os.environ.copy()
    try:
        piped = not sys.stdout.isatty()
    except Exception:  # noqa: BLE001
        piped = True
    if piped:
        env.setdefault("PYTHONIOENCODING", "utf-8")
    return env


def say(text: str) -> None:
    print(f"{TAG} {text}", flush=True)


def hint(text: str) -> None:
    print(f"        {text}", flush=True)


def pause_if_tty() -> None:
    """只在真正的交互窗口里等回车（IDE/管道里不阻塞）。"""
    try:
        if sys.stdin and sys.stdin.isatty() and sys.stdout.isatty():
            input("\n按 Enter 关闭此窗口…")
    except Exception:  # noqa: BLE001
        pass


def run(args: list[str], cwd: Path = ROOT) -> int:
    return subprocess.call(args, cwd=str(cwd), env=_child_env())


def spawn_console(title: str, command: str, cwd: Path) -> None:
    """在新控制台窗口里跑命令（等价于 start "TITLE" /D dir ...，窗口随进程结束关闭）。

    为什么走 WMI 创建（2026-12-28）：原先用 Popen(shell=True, CREATE_NEW_CONSOLE) 拉起的
    窗口会留在调用方的 job/进程树里，IDE 的任务面板要等这些子进程全部结束才判定命令完成
    （实测 start-dev.bat 内容 10 秒跑完，面板却卡到 600 秒超时，且超时清理把 dev 服务器
    一起杀掉、随后 stop-dev 报 5173 无人监听）。Win32_Process.Create 由 WMI 服务创建进程，
    不在调用方 job 内，主命令立刻返回 0，子窗口继续存活。失败时回退旧的 Popen 方式。
    """
    cmdline = f'cmd /c start "{title}" /D "{cwd}" {command}'
    env = _child_env()
    env["ESCAH_SPAWN_CMDLINE"] = cmdline
    ps_script = (
        "$ErrorActionPreference='Stop';"
        "$r=Invoke-CimMethod -ClassName Win32_Process -MethodName Create "
        "-Arguments @{CommandLine=$env:ESCAH_SPAWN_CMDLINE};"
        "if($r.ReturnValue -ne 0){exit 1}"
    )
    try:
        probe = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_script],
            cwd=str(cwd),
            env=env,
            capture_output=True,
            timeout=20,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if probe.returncode == 0:
            return
    except (FileNotFoundError, OSError, subprocess.TimeoutExpired):
        pass
    subprocess.Popen(
        f"title {title} & {command}",
        cwd=str(cwd),
        env=_child_env(),
        shell=True,
        creationflags=CREATE_NEW_CONSOLE,
    )


def require_site_deps() -> bool:
    if (SITE / "node_modules" / "vitepress").exists():
        return True
    say("未检测到 site\\node_modules\\vitepress，请先安装前端依赖：")
    hint("cd site && npm ci")
    return False


def _ps_listen_pids(port: int) -> list[int] | None:
    """PowerShell 查监听该端口的 PID；PowerShell 不可用返回 None。"""
    script = (
        f"$p=(Get-NetTCPConnection -LocalPort {port} -State Listen -ErrorAction SilentlyContinue)"
        ".OwningProcess|Sort-Object -Unique; $p"
    )
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True,
            cwd=str(ROOT),
        )
    except (FileNotFoundError, OSError):
        return None
    if out.returncode != 0:
        return None
    text = out.stdout.decode("utf-8", "replace")
    return [int(tok) for tok in text.split() if tok.isdigit()]


def _netstat_listen_pids(port: int) -> list[int]:
    """回退：netstat 里锚定 LISTENING 行取 PID（避免匹配到远端端口相同的连接）。"""
    try:
        out = subprocess.run(["netstat", "-aon"], capture_output=True, cwd=str(ROOT))
    except (FileNotFoundError, OSError):
        return []
    pids: list[int] = []
    for line in out.stdout.decode("ascii", "replace").splitlines():
        parts = line.split()
        if len(parts) >= 5 and parts[0].upper() == "TCP" and parts[3].upper() == "LISTENING":
            if parts[1].endswith(f":{port}") and parts[4].isdigit():
                pids.append(int(parts[4]))
    return sorted(set(pids))


def _kill_pids(pids: list[int]) -> None:
    for pid in pids:
        subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True, cwd=str(ROOT))


def _kill_windows(titles: list[str]) -> None:
    for title in titles:
        subprocess.run(
            ["taskkill", "/FI", f"WINDOWTITLE eq {title}*", "/T", "/F"],
            capture_output=True,
            cwd=str(ROOT),
        )


def _stop_port(port: int, label: str, titles: list[str]) -> int:
    say(f"正在停止{label}（端口 {port}）…")
    pids = _ps_listen_pids(port)
    if pids is None:
        say("PowerShell 不可用，改用 netstat 查找端口占用…")
        pids = _netstat_listen_pids(port)
    if pids:
        _kill_pids(pids)
        say(f"已停止{label}：PID {', '.join(str(p) for p in pids)}")
    else:
        say(f"端口 {port} 上没有正在监听的{label}，无需停止")
    _kill_windows(titles)
    return 0


def dev_start(open_browser: bool = True) -> int:
    if not require_site_deps():
        pause_if_tty()
        return 1
    say("同步站点内容（sync-site）…")
    code = run([sys.executable, "-m", "escah_pipeline.cli", "sync-site"])
    if code != 0:
        say(f"sync-site 失败（退出码 {code}），已中止启动。")
        pause_if_tty()
        return code or 1

    say(f"启动 Dev 服务器 → {DEV_URL}")
    spawn_console("ESCAH-DEV-SERVER", "node build.mjs dev", SITE)
    say("启动内容监听（改译文 / 角色数据会自动 sync-site 并热刷新）…")
    spawn_console("ESCAH-DEV-WATCH", f'"{sys.executable}" tools\\dev-watch.py', ROOT)
    if open_browser:
        spawn_console(
            "ESCAH-DEV-OPEN",
            f'"{sys.executable}" tools\\open-when-ready.py {DEV_PORT} "{DEV_URL}"',
            ROOT,
        )

    print()
    say(f"正在启动：{DEV_URL}")
    hint("服务器窗口 ESCAH-DEV-SERVER：关闭该窗口即停止服务")
    hint("监听窗口 ESCAH-DEV-WATCH：可关闭，只影响自动同步")
    hint("浏览器将在端口就绪后自动打开")
    say("停止请运行 stop-dev.bat")
    return 0


def dev_stop() -> int:
    say("正在停止开发模式（Dev 服务器 + 内容监听）…")
    pids = _ps_listen_pids(DEV_PORT)
    if pids is None:
        say("PowerShell 不可用，改用 netstat 查找端口占用…")
        pids = _netstat_listen_pids(DEV_PORT)
    if pids:
        _kill_pids(pids)
        say(f"已停止 Dev 服务器（端口 {DEV_PORT}）：PID {', '.join(str(p) for p in pids)}")
    else:
        say(f"端口 {DEV_PORT} 上没有正在监听的 Dev 服务器，无需停止")
    _kill_windows(["ESCAH-DEV-WATCH", "ESCAH-DEV-OPEN", "ESCAH-DEV-SERVER"])
    say("完成。若浏览器仍显示旧内容，刷新一次即可。")
    return 0


def preview_start(open_browser: bool = True) -> int:
    if not require_site_deps():
        pause_if_tty()
        return 1
    say("检查是否需要构建（产物缺失或内容源更新时才重建）…")
    code = run([sys.executable, str(ROOT / "tools" / "site-needs-build.py")])
    if code == 0:
        say("产物缺失或已过期，开始构建（首次约 30~60 秒）…")
        build_code = run(["node", "build.mjs", "build"], SITE)
        if build_code != 0:
            say("构建失败：请确认已安装 Node.js 且在 PATH 中（依赖需先 npm ci）。")
            pause_if_tty()
            return build_code or 1
    else:
        say("产物是最新的，跳过构建。")

    say(f"启动本地预览服务器 → {PREVIEW_URL}")
    say("浏览器将在端口就绪后自动打开；按 Ctrl+C 停止服务。")
    if open_browser:
        spawn_console(
            "ESCAH-PREVIEW-OPEN",
            f'"{sys.executable}" tools\\open-when-ready.py {PREVIEW_PORT} "{PREVIEW_URL}"',
            ROOT,
        )
    return run(["node", "build.mjs", "preview"], SITE)


def preview_stop() -> int:
    return _stop_port(PREVIEW_PORT, "预览服务器", ["ESCAH-PREVIEW-OPEN"])


COMMANDS = {
    "dev-start": lambda opts: dev_start(open_browser="--no-open" not in opts),
    "dev-stop": lambda opts: dev_stop(),
    "preview-start": lambda opts: preview_start(open_browser="--no-open" not in opts),
    "preview-stop": lambda opts: preview_stop(),
}


def main(argv: list[str]) -> int:
    _setup_io()
    if len(argv) < 2 or argv[1] not in COMMANDS:
        say("用法：python tools/serve.py {dev-start|dev-stop|preview-start|preview-stop} [--no-open]")
        return 2
    try:
        return COMMANDS[argv[1]](argv[2:])
    except KeyboardInterrupt:
        print()
        say("已中断。")
        return 130


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
