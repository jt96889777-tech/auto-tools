"""VS Code 任务入口。辅助脚本仅用标准库，兼容 macOS 自带的 Python 3.9。"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import platform
import re
import shlex
import shutil
import socket
import ssl
import struct
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
import urllib.parse
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from contextlib import contextmanager


ROOT = Path(__file__).resolve().parents[1]
SOURCE_ENTRIES = (
    ".github", ".vscode", ".gitignore", "app", "assets", "presets", "packaging", "scripts", "tests", "docs",
    "pyproject.toml", "MANIFEST.in", "README.md", "ozon-automation-pipeline.md",
    "setup.command", "start.command", "demo.command", "start.bat",
)
EXCLUDED = {".git", ".venv", ".tools", ".local-data", "build", "dist", "outputs", "__pycache__", ".pytest_cache"}


class BuildError(RuntimeError):
    pass


class RunNotFound(BuildError):
    pass


def say(message):
    print(message, flush=True)


def execute(args, cwd=None, capture=True, check=True):
    result = subprocess.run([str(a) for a in args], cwd=cwd or ROOT, text=True, encoding="utf-8", errors="replace",
                            stdout=subprocess.PIPE if capture else None, stderr=subprocess.PIPE if capture else None)
    if check and result.returncode:
        raise BuildError((result.stderr or result.stdout or f"命令执行失败：{args[0]}").strip())
    return result


def atomic_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(path)


@contextmanager
def build_lock():
    """跨任务互斥；进程退出时由操作系统释放，无需手动清理残留锁。"""
    path = ROOT / ".local-data/windows-build.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    stream = path.open("a+b")
    acquired = False
    try:
        if os.name == "nt":
            import msvcrt
            if path.stat().st_size == 0: stream.write(b"0"); stream.flush()
            stream.seek(0)
            try: msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError: raise BuildError("已有打包或下载任务运行，请等待当前任务结束。") from None
        else:
            import fcntl
            try: fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError: raise BuildError("已有打包或下载任务运行，请等待当前任务结束。") from None
        acquired = True
        yield
    finally:
        if acquired:
            if os.name == "nt":
                stream.seek(0); msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else: fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
        stream.close()


def config():
    value = json.loads((ROOT / ".vscode/windows-build.json").read_text(encoding="utf-8"))
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_.-]+", value["repository"]):
        raise BuildError("仓库地址格式应为 owner/repository")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", value.get("remote", "origin")):
        raise BuildError("Git 远程名称无效")
    return value


def find_gh():
    name = "gh.exe" if os.name == "nt" else "gh"
    local = ROOT / ".tools/gh/bin" / name
    return str(local) if local.is_file() else shutil.which("gh")


def proxy_url(value):
    value = str(value).strip()
    if value.isdecimal(): value = "127.0.0.1:" + value
    if "://" not in value: value = "http://" + value
    try:
        parsed = urllib.parse.urlsplit(value)
        port = parsed.port
    except ValueError:
        raise BuildError("代理端口无效，例如 127.0.0.1:17891") from None
    if parsed.scheme not in ("http", "https") or not parsed.hostname or not port or parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.path not in ("", "/"):
        raise BuildError("请填写 HTTP/混合代理地址，例如 http://127.0.0.1:17891；不要填写订阅链接或账号密码。")
    return value.rstrip("/")


def configure_proxy(override=None):
    path = ROOT / ".local-data/build-network.json"
    value = override
    if value is None and path.exists(): value = json.loads(path.read_text(encoding="utf-8")).get("proxy")
    if not value: return None
    value = proxy_url(value)
    # 只修改当前打包进程及其 gh/git 子进程，不写 shell 配置或系统代理。
    for key in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY"):
        os.environ[key] = value
    urllib.request.install_opener(urllib.request.build_opener())
    return value


def network_error(error):
    if isinstance(error, urllib.error.HTTPError):
        if error.code == 429 or (error.headers or {}).get("X-RateLimit-Remaining") == "0":
            return "GitHub API 限流（HTTP %s），请稍后重试；不代表代理未连接。" % error.code
        if error.code == 407: return "代理要求身份验证（HTTP 407），请检查代理客户端的本地访问设置。"
        return "GitHub 返回 HTTP %s，请检查访问限制或代理出口，尚不能断定具体原因。" % error.code
    reason = getattr(error, "reason", error)
    if isinstance(reason, ssl.SSLCertVerificationError):
        return "TLS 证书验证失败，请检查当前 Python 的 CA 证书和代理证书配置。"
    if isinstance(reason, socket.gaierror):
        return "DNS 解析失败，请检查域名解析及当前打包进程是否使用了代理。"
    if isinstance(reason, ConnectionRefusedError):
        return "连接被拒绝，请确认代理软件已运行，并且填写的是 HTTP/混合代理端口。"
    if isinstance(reason, TimeoutError): return "连接超时，请检查代理端口、代理出口及 GitHub 是否可访问。"
    text = re.sub(r"(https?://)[^/@\s]+@", r"\1***@", str(reason))
    return "网络连接失败：" + text[:300]


def fetch_bytes(url, timeout=60):
    request = urllib.request.Request(url, headers={"User-Agent": "OzonHelper-VSCode-Build", "Accept": "application/vnd.github+json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response: return response.read()
    except (urllib.error.URLError, TimeoutError, ssl.SSLError) as exc:
        raise BuildError(network_error(exc)) from None


def network_probe():
    say("Python：" + sys.executable)
    proxies = urllib.request.getproxies()
    visible = False
    for key in ("http", "https", "all"):
        value = proxies.get(key)
        if not value: continue
        parsed = urllib.parse.urlsplit(value if "://" in value else "http://" + value)
        say(f"{key.upper()} 代理：{parsed.scheme}://{parsed.hostname}:{parsed.port}")
        visible = True
    if not visible: say("当前 Python 进程未检测到 HTTP(S) 代理配置。")
    say("检查 GitHub API 连接（保留 TLS 证书校验，最长 15 秒）…")
    result = json.loads(fetch_bytes("https://api.github.com/repos/cli/cli/releases/latest", timeout=15))
    if not result.get("tag_name"): raise BuildError("GitHub 返回内容异常，请检查代理是否返回了拦截页面。")
    say("GitHub API 连接成功，GitHub CLI 最新版本：" + result["tag_name"])
    return True


def install_gh():
    found = find_gh()
    if found: return found
    machine = platform.machine().lower()
    arch = {"arm64": "arm64", "aarch64": "arm64", "x86_64": "amd64", "amd64": "amd64"}.get(machine)
    system = {"Darwin": "macOS", "Windows": "windows", "Linux": "linux"}.get(platform.system())
    if not arch or not system: raise BuildError("请为当前系统自行安装 GitHub CLI：https://cli.github.com/")
    release = json.loads(fetch_bytes("https://api.github.com/repos/cli/cli/releases/latest"))
    version = release["tag_name"].removeprefix("v")
    extension = "tar.gz" if system == "linux" else "zip"
    filename = f"gh_{version}_{system}_{arch}.{extension}"
    assets = {asset["name"]: asset["browser_download_url"] for asset in release["assets"]}
    if filename not in assets: raise BuildError("该平台暂未提供 GitHub CLI 下载，请自行安装。")
    checksums_name = f"gh_{version}_checksums.txt"
    checksums = fetch_bytes(assets[checksums_name]).decode("utf-8")
    entries = [line.split() for line in checksums.splitlines() if line.strip()]
    expected = next((parts[0] for parts in entries if len(parts) >= 2 and parts[-1].lstrip("*") == filename), None)
    say("首次使用：正在从 GitHub 官方发行页安装项目内 GitHub CLI，无需管理员权限…")
    archive = fetch_bytes(assets[filename])
    if not expected or hashlib.sha256(archive).hexdigest() != expected:
        raise BuildError("GitHub CLI 下载校验失败，未安装，请重试。")
    executable = "gh.exe" if system == "windows" else "gh"
    if extension == "zip":
        with zipfile.ZipFile(io.BytesIO(archive)) as package:
            files = [n for n in package.namelist() if n.endswith("bin/" + executable)]
            if len(files) != 1: raise BuildError("GitHub CLI 压缩包内容异常")
            binary = package.read(files[0])
    else:
        with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as package:
            files = [m for m in package.getmembers() if m.isfile() and m.name.endswith("bin/gh")]
            if len(files) != 1: raise BuildError("GitHub CLI 压缩包内容异常")
            binary = package.extractfile(files[0]).read()
    target = ROOT / ".tools/gh/bin" / executable
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_suffix(".download")
    temp.write_bytes(binary); temp.chmod(0o755); temp.replace(target)
    return str(target)


def auth_gh():
    gh = install_gh()
    status = execute([gh, "auth", "status", "--hostname", "github.com", "--active"], check=False)
    if status.returncode:
        say("请根据终端提示完成 GitHub 首次登录。登录凭据由 GitHub CLI 管理。")
        execute([gh, "auth", "login", "--hostname", "github.com", "--git-protocol", "https", "--web", "--scopes", "workflow"], capture=False)
    elif "Token scopes:" in ((status.stdout or "") + (status.stderr or "")) and not re.search(r"['\"]workflow['\"]", (status.stdout or "") + (status.stderr or "")):
        say("需要 workflow 权限来上传项目的 Windows 构建配置，请按终端提示补充授权。")
        execute([gh, "auth", "refresh", "--hostname", "github.com", "--scopes", "workflow"], capture=False)
    return gh


def activate_account(gh, expected):
    if not expected or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}", expected):
        raise BuildError("请提供新 GitHub 用户名，例如 --account jt96889777-tech")
    if os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN"):
        raise BuildError("当前终端设置了固定 GitHub Token，会覆盖账户切换。请在此终端取消该变量后再切换，不要把 Token 发给别人。")
    command = [gh, "auth", "switch", "--hostname", "github.com", "--user", expected]
    if execute(command, check=False).returncode:
        say(f"请在浏览器中登录 {expected}，再完成 GitHub CLI 授权；不要再次授权到旧账号。")
        execute([gh, "auth", "login", "--hostname", "github.com", "--git-protocol", "https", "--web", "--scopes", "workflow"], capture=False)
        if execute(command, check=False).returncode:
            raise BuildError(f"尚未找到 {expected} 的登录授权，请在浏览器切换到该账号后重试。")
    profile = json.loads(execute([gh, "api", "user"]).stdout)
    if profile.get("login", "").casefold() != expected.casefold():
        raise BuildError("实际登录账号与指定的新账号不一致，未修改仓库配置。")
    return profile


def switch_build_repository(gh, profile, repository=None):
    previous = config()
    owner = profile["login"]
    target = repository or owner + "/auto-tools"
    if target.startswith("https://github.com/"):
        parsed = urllib.parse.urlsplit(target)
        if parsed.query or parsed.fragment: raise BuildError("请填写仓库主页地址")
        target = parsed.path.strip("/").removesuffix(".git")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_.-]+", target) or target.split("/")[0].casefold() != owner.casefold():
        raise BuildError("新打包仓库必须属于已登录的新账号，格式为 新账号/仓库名。")
    if target.casefold() == previous["repository"].casefold() and not previous.get("account"):
        raise BuildError("这仍是旧仓库，请选择新账号名下的仓库。")
    # 先核对本地 Git 状态，保持 origin 和现有分支历史。
    root = Path(execute(["git", "rev-parse", "--show-toplevel"]).stdout.strip()).resolve()
    if root != ROOT.resolve(): raise BuildError("请在当前项目根目录执行切换")
    branch = execute(["git", "branch", "--show-current"]).stdout.strip()
    if not branch: raise BuildError("当前处于游离 HEAD，请先切换到正常分支")
    endpoint = "repos/" + target
    response = execute([gh, "api", endpoint], check=False)
    if response.returncode:
        message = (response.stderr or "") + (response.stdout or "")
        if not re.search(r"\b404\b", message): raise BuildError("无法核对新仓库：" + message[:400])
        say("正在新账号下创建公开打包仓库：" + target)
        execute([gh, "repo", "create", target, "--public"], capture=False)
    else:
        branches = json.loads(execute([gh, "api", endpoint + "/branches?per_page=1"]).stdout)
        if branches and target.casefold() != previous["repository"].casefold():
            raise BuildError("目标仓库已有提交。请指定一个空仓库，避免覆盖现有内容；例如 --repository 新账号/ozon-helper-build")
    remote = "ozon-build-" + owner.lower()
    expected = "https://github.com/" + target + ".git"
    existing = execute(["git", "remote", "get-url", remote], check=False)
    if existing.returncode:
        execute(["git", "remote", "add", remote, expected])
    elif existing.stdout.strip().casefold() != expected.casefold():
        raise BuildError("此新账号的打包远程名称已有不同地址，已保留原值；请先核实 Git 远程配置。")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
    backup = ROOT / ".local-data/account-switches" / stamp
    atomic_json(backup / "previous-config.json", previous)
    old_state = ROOT / ".local-data/windows-build.json"
    if old_state.exists(): atomic_json(backup / "previous-build.json", json.loads(old_state.read_text(encoding="utf-8")))
    updated = dict(previous, repository=target, account=owner, remote=remote, branch=branch)
    atomic_json(ROOT / ".vscode/windows-build.json", updated)
    execute(["git", "config", "--local", "user.name", owner])
    execute(["git", "config", "--local", "user.email", f"{profile['id']}+{owner}@users.noreply.github.com"])
    say(f"已切换打包仓库：{target}；旧 origin、代码历史和原构建记录均已保留。")
    return updated


def git_args(gh):
    helper = "!" + shlex.quote(str(gh).replace("\\", "/")) + " auth git-credential"
    return ["git", "-c", "credential.https://github.com.helper=", "-c", "credential.https://github.com.helper=" + helper]


def connect_repo(gh, cfg):
    if not shutil.which("git"): raise BuildError("缺少 Git，请先安装 Git，再重新运行此任务。")
    expected = "https://github.com/" + cfg["repository"] + ".git"
    remote_name = cfg.get("remote", "origin")
    metadata = json.loads(execute([gh, "repo", "view", cfg["repository"], "--json", "nameWithOwner,defaultBranchRef,visibility"]).stdout)
    say(f"目标仓库：{metadata['nameWithOwner']} · {metadata['visibility']}")
    if not (ROOT / ".git").exists():
        # 仅移入克隆得到的 Git 元数据，不覆盖当前工作区的任何源码。
        state_dir = ROOT / ".local-data"; state_dir.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=state_dir) as tmp:
            cloned = Path(tmp) / "repository"
            execute(git_args(gh) + ["clone", "--no-checkout", "--origin", remote_name, "--branch", cfg["branch"], expected, cloned])
            shutil.move(str(cloned / ".git"), str(ROOT / ".git"))
        execute(["git", "reset", "--mixed", "HEAD"])
    top = Path(execute(["git", "rev-parse", "--show-toplevel"]).stdout.strip()).resolve()
    if top != ROOT.resolve(): raise BuildError("当前目录不是此 Git 仓库的根目录，已停止以避免误操作其他项目。")
    remote_result = execute(["git", "remote", "get-url", remote_name], check=False)
    if remote_result.returncode:
        execute(["git", "remote", "add", remote_name, expected])
        remote = expected
    else: remote = remote_result.stdout.strip()
    aliases = {expected.lower(), expected.removesuffix(".git").lower(), ("git@github.com:" + cfg["repository"] + ".git").lower()}
    if remote.lower() not in aliases: raise BuildError(f"远程 {remote_name} 与打包配置不一致，请先在源代码管理中核实远程仓库。")
    branch = execute(["git", "branch", "--show-current"]).stdout.strip()
    if branch != cfg["branch"]: raise BuildError(f"请先在 VS Code 左下角切换到 {cfg['branch']} 分支。")
    return metadata


def publishable(path):
    parts = Path(path).parts
    return (bool(parts) and parts[0] in SOURCE_ENTRIES and not any(part in EXCLUDED for part in parts)
            and not path.endswith((".pyc", ".log", ".pem", ".key", ".p12", ".pfx"))
            and not any(part == "credentials.json" or part == ".env" or part.startswith(".env.") for part in parts))


def source_files():
    files = []
    for entry in SOURCE_ENTRIES:
        path = ROOT / entry
        if path.is_file(): files.append(path)
        elif path.is_dir(): files.extend(p for p in path.rglob("*") if p.is_file() and publishable(p.relative_to(ROOT).as_posix()))
    return sorted(files)


def publish(gh, cfg):
    connect_repo(gh, cfg)
    # 保留用户已有暂存区；若含运行数据，直接停止，不重置或悄悄提交。
    staged = execute(["git", "diff", "--cached", "--name-only", "-z"]).stdout.split("\0")
    tracked = execute(["git", "ls-files", "-z"]).stdout.split("\0")
    unsafe = [p for p in staged + tracked if p and not publishable(p)]
    if unsafe: raise BuildError("Git 中存在源码范围之外的文件，请先处理：" + ", ".join(sorted(set(unsafe))[:8]))
    execute(["git", "add", "--"] + [entry for entry in SOURCE_ENTRIES if (ROOT / entry).exists()])
    changed = execute(["git", "diff", "--cached", "--quiet"], check=False)
    if changed.returncode not in (0, 1): raise BuildError("无法检查待提交代码")
    if changed.returncode == 1:
        if not execute(["git", "config", "user.email"], check=False).stdout.strip():
            user = json.loads(execute([gh, "api", "user"]).stdout)
            execute(["git", "config", "--local", "user.email", f"{user['id']}+{user['login']}@users.noreply.github.com"])
        if not execute(["git", "config", "user.name"], check=False).stdout.strip():
            user = json.loads(execute([gh, "api", "user"]).stdout)
            execute(["git", "config", "--local", "user.name", user["login"]])
        execute(["git", "commit", "-m", "Build OzonHelper Windows installer from VS Code"], capture=False)
    commit = execute(["git", "rev-parse", "HEAD"]).stdout.strip()
    say("正在上传源码提交 " + commit[:12] + " …")
    try: execute(git_args(gh) + ["push", "--set-upstream", cfg.get("remote", "origin"), cfg["branch"]], capture=False)
    except BuildError:
        raise BuildError("上传失败。请检查网络、仓库权限；如远端有新提交，请在源代码管理中拉取并解决冲突。未执行强制推送。") from None
    return commit


def find_run(gh, cfg, state, attempts=30):
    for attempt in range(attempts):
        runs = json.loads(execute([gh, "run", "list", "--repo", cfg["repository"], "--workflow", cfg["workflow"],
            "--commit", state["commit"], "--event", "workflow_dispatch", "--limit", "100",
            "--json", "databaseId,displayTitle,headSha,url"]).stdout)
        matches = [r for r in runs if r["headSha"] == state["commit"] and r["displayTitle"] == "Windows installer · " + state["request_id"]]
        if len(matches) == 1: return matches[0]
        if len(matches) > 1: raise BuildError("构建请求匹配到多个任务，已停止以避免取错安装包。")
        if attempt < attempts - 1: time.sleep(3)
    raise RunNotFound("GitHub 尚未返回本次构建编号。稍后运行“取回上次 Windows 安装包”继续，不会取用其他构建。")


def wait_for_workflow(gh, cfg, attempts=20):
    endpoint = "repos/" + cfg["repository"] + "/actions/workflows/" + urllib.parse.quote(cfg["workflow"], safe="")
    for attempt in range(attempts):
        result = execute([gh, "api", endpoint], check=False)
        if result.returncode == 0:
            data = json.loads(result.stdout)
            if data.get("state") != "active":
                raise BuildError("Windows 工作流未启用，请在 GitHub 仓库的 Actions 中核实启用状态。")
            return data
        message = (result.stderr or "") + (result.stdout or "")
        if not re.search(r"\b404\b", message):
            raise BuildError("读取 GitHub 工作流失败：" + message.strip()[:500])
        if attempt < attempts - 1:
            say(f"GitHub 正在注册刚上传的工作流，等待后重试（{attempt + 1}/{attempts}）…")
            time.sleep(3)
    raise BuildError("GitHub 暂未识别工作流。源码已上传，可稍后重新运行 build 继续；不会把它当作已启动的构建。")


def dispatch_workflow(gh, cfg, state, attempts=3):
    state_path = ROOT / ".local-data/windows-build.json"
    for attempt in range(attempts):
        state["status"] = "waiting_workflow"
        atomic_json(state_path, state)
        wait_for_workflow(gh, cfg)
        state["status"] = "dispatching"
        atomic_json(state_path, state)
        result = execute([gh, "workflow", "run", cfg["workflow"], "--repo", cfg["repository"],
            "--ref", cfg["branch"], "-f", "request_id=" + state["request_id"]], check=False)
        if result.returncode == 0:
            state["status"] = "dispatched"
            state.pop("last_error", None)
            atomic_json(state_path, state)
            say("Windows 构建已触发，正在获取本次构建编号…")
            return
        message = ((result.stderr or "") + (result.stdout or "")).strip()
        state["last_error"] = message[:500]
        if re.search(r"\b404\b", message):
            state["status"] = "waiting_workflow"
            atomic_json(state_path, state)
            if attempt < attempts - 1:
                say("GitHub 触发接口暂未就绪，等待后重试…")
                time.sleep(3)
                continue
            raise BuildError("工作流触发仍返回 HTTP 404。源码已上传，请稍后重新运行 build 继续。")
        if re.search(r"\b4\d\d\b", message):
            state["status"] = "dispatch_failed"
            atomic_json(state_path, state)
            raise BuildError("GitHub 未接受构建请求：" + message[:500])
        # 网络中断可能发生在服务端已接受请求之后；不能盲目重发。
        state["status"] = "dispatch_unknown"
        atomic_json(state_path, state)
        raise BuildError("构建请求结果待确认：" + message[:350] + "。重新运行 build 会先查找原请求，避免重复触发。")


def resume_build(gh, cfg, state):
    status = state.get("status")
    if status in ("waiting_workflow", "workflow_not_ready", "dispatch_failed"):
        dispatch_workflow(gh, cfg, state)
    elif status in ("dispatching", "dispatch_unknown") and not state.get("run_id"):
        try:
            run = find_run(gh, cfg, state, attempts=5)
        except RunNotFound:
            raise BuildError("上次构建请求结果仍不确定，未自动重发。请先核实 GitHub Actions；确认没有创建任务后可运行 build --fresh。") from None
        state.update(status="dispatched", run_id=run["databaseId"], url=run["url"])
        atomic_json(ROOT / ".local-data/windows-build.json", state)
    return download(gh, cfg, state)


def validate_exe(path):
    with path.open("rb") as stream:
        header = stream.read(64)
        if len(header) != 64 or header[:2] != b"MZ": raise BuildError("产物不是有效的 Windows 安装程序")
        offset = struct.unpack_from("<I", header, 60)[0]
        stream.seek(offset)
        if stream.read(4) != b"PE\0\0": raise BuildError("安装包格式校验失败")


def failure_annotations(gh, cfg, run_id):
    """Runner 启动前失败时没有日志，从 check-run 注释读取实际阻塞原因。"""
    prefix = "repos/" + cfg["repository"]
    response = execute([gh, "api", prefix + f"/actions/runs/{run_id}/jobs?per_page=100"], check=False)
    if response.returncode: return []
    try: jobs = json.loads(response.stdout).get("jobs", [])
    except (ValueError, AttributeError): return []
    messages = []
    for job in jobs:
        if job.get("conclusion") not in ("failure", "cancelled", "timed_out", "action_required"): continue
        url = job.get("check_run_url", "")
        expected = "https://api.github.com/" + prefix + "/check-runs/"
        if not url.startswith(expected): continue
        check_id = url[len(expected):]
        if not check_id.isdecimal(): continue
        result = execute([gh, "api", prefix + f"/check-runs/{check_id}/annotations?per_page=100"], check=False)
        if result.returncode: continue
        try: annotations = json.loads(result.stdout)
        except ValueError: continue
        if not isinstance(annotations, list): continue
        for annotation in annotations:
            message = annotation.get("message", "") if isinstance(annotation, dict) else ""
            if message and message not in messages: messages.append(message[:2000])
    return messages


def report_build_failure(gh, cfg, state):
    state_path = ROOT / ".local-data/windows-build.json"
    state["status"] = "failed"
    messages = failure_annotations(gh, cfg, state["run_id"])
    if messages:
        state["failure_annotations"] = messages
        for message in messages: say("GitHub 错误提示：" + message)
    billing_lock = any(re.search(r"account.*locked.*billing|billing.*(?:locked|payment.*failed)", message, re.I | re.S) for message in messages)
    if billing_lock:
        state["status"] = "blocked_billing"
        atomic_json(state_path, state)
        raise BuildError("GitHub 账号因计费问题被锁定，构建机器没有启动，因此没有编译日志。请先在 https://github.com/settings/billing 处理账户提示；恢复后运行 build --fresh。")
    atomic_json(state_path, state)
    logs = execute([gh, "run", "view", str(state["run_id"]), "--repo", cfg["repository"], "--log-failed"], check=False)
    if logs.returncode == 0 and logs.stdout:
        say(logs.stdout)
    elif not messages:
        say("该任务暂时没有可读取的日志或注释，请查看运行摘要中的 Annotations：" + state.get("url", ""))
    raise BuildError("本次 Windows 构建未成功。项目目录如有旧安装包，不代表本次成功。请查看上方错误提示或失败日志。")


def download(gh, cfg, state):
    if state.get("repository") != cfg["repository"]: raise BuildError("构建记录与目标仓库不一致")
    if state.get("status") in ("waiting_workflow", "workflow_not_ready", "dispatch_failed") and not state.get("run_id"):
        raise BuildError("上次构建尚未启动，请运行 build 完成触发后再下载。")
    state_path = ROOT / ".local-data/windows-build.json"
    if not state.get("run_id"):
        run = find_run(gh, cfg, state)
        state.update(run_id=run["databaseId"], url=run["url"])
        atomic_json(state_path, state)
    run_id = str(state["run_id"])
    say("正在跟踪 Windows 构建：" + state.get("url", run_id))
    watch = execute([gh, "run", "watch", run_id, "--repo", cfg["repository"], "--interval", "5", "--exit-status"], capture=False, check=False)
    run = json.loads(execute([gh, "run", "view", run_id, "--repo", cfg["repository"], "--json", "headSha,status,conclusion,url,displayTitle"]).stdout)
    if run["headSha"] != state["commit"] or run["displayTitle"] != "Windows installer · " + state["request_id"]:
        raise BuildError("构建对应源码不符，已阻止下载")
    if watch.returncode or run["status"] != "completed" or run["conclusion"] != "success":
        report_build_failure(gh, cfg, state)
    state_dir = ROOT / ".local-data"; state_dir.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=state_dir) as tmp:
        execute([gh, "run", "download", run_id, "--repo", cfg["repository"], "--name", cfg["artifact"], "--dir", tmp], capture=False)
        candidates = list(Path(tmp).rglob("OzonHelper_Setup.exe"))
        if len(candidates) != 1: raise BuildError("构建产物缺少唯一的 OzonHelper_Setup.exe")
        validate_exe(candidates[0])
        target = ROOT / "dist/installer/OzonHelper_Setup.exe"
        target.parent.mkdir(parents=True, exist_ok=True)
        temp = target.with_suffix(".download")
        shutil.copyfile(candidates[0], temp); temp.replace(target)
    state.update(status="downloaded", sha256=hashlib.sha256(target.read_bytes()).hexdigest(), downloaded_at=datetime.now(timezone.utc).isoformat())
    atomic_json(state_path, state)
    atomic_json(target.parent / "build-info.json", state)
    say("安装包已下载：" + str(target))
    say("源码提交：" + state["commit"] + "\nSHA-256：" + state["sha256"])
    say("在 VS Code 左侧 dist → installer 中找到此文件，Windows 试装通过后即可发送。")
    return target


def build(gh, cfg, fresh=False):
    state_path = ROOT / ".local-data/windows-build.json"
    if state_path.exists() and not fresh:
        previous = json.loads(state_path.read_text(encoding="utf-8"))
        if previous.get("repository") == cfg["repository"] and previous.get("status") == "blocked_billing":
            raise BuildError("上次构建被 GitHub 账号计费锁定阻止，尚未重新上传或启动任务。处理 https://github.com/settings/billing 的账户提示后，请运行 build --fresh。")
    commit = publish(gh, cfg)
    if state_path.exists() and not fresh:
        old = json.loads(state_path.read_text(encoding="utf-8"))
        if old.get("commit") == commit and old.get("repository") == cfg["repository"] and old.get("status") != "failed":
            return resume_build(gh, cfg, old)
    state = {"repository": cfg["repository"], "commit": commit, "branch": cfg["branch"], "request_id": uuid.uuid4().hex, "status": "waiting_workflow"}
    atomic_json(state_path, state)
    dispatch_workflow(gh, cfg, state)
    return download(gh, cfg, state)


def project_python():
    path = ROOT / (".venv/Scripts/python.exe" if os.name == "nt" else ".venv/bin/python")
    if not path.is_file(): raise BuildError("尚未安装项目环境。Mac 请在此终端运行 ./setup.command；Windows 运行 start.bat。")
    return str(path)


def doctor():
    cfg = config()
    say("项目：" + str(ROOT))
    say("Windows 构建仓库：" + cfg["repository"])
    say("Git：" + (shutil.which("git") or "未安装"))
    say("GitHub CLI：" + (find_gh() or "首次生成安装包时自动安装至 .tools/gh/"))
    say("本地 Git：" + ("已连接，请用 git remote -v 查看" if (ROOT / ".git").exists() else "首次生成安装包时连接，不覆盖本地源码"))
    say("成品位置：" + str(ROOT / "dist/installer/OzonHelper_Setup.exe"))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["doctor", "network", "login", "switch-account", "build", "download", "test", "demo", "run"])
    parser.add_argument("--fresh", action="store_true", help="为相同源码重新发起构建")
    parser.add_argument("--proxy", help="本次打包使用的 HTTP/混合代理，如 127.0.0.1:17891")
    parser.add_argument("--account", help="切换时的新 GitHub 用户名")
    parser.add_argument("--repository", help="新账号下的空仓库，默认 新账号/auto-tools")
    parser.add_argument("--build", dest="continue_build", action="store_true", help="切换账号后继续生成安装包")
    args = parser.parse_args(argv)
    try:
        if args.action in ("doctor", "network", "login", "switch-account", "build", "download"):
            active_proxy = configure_proxy(args.proxy)
            if active_proxy: say("本次打包代理：" + active_proxy)
        if args.action == "doctor": doctor()
        elif args.action == "network": network_probe()
        elif args.action == "switch-account":
            with build_lock():
                gh = install_gh()
                profile = activate_account(gh, args.account)
                gh = auth_gh()
                cfg = switch_build_repository(gh, profile, args.repository)
                if args.continue_build: build(gh, cfg, args.fresh)
                else: say("下一步运行 python3 scripts/vscode_build.py build。")
        elif args.action in ("login", "build", "download"):
            with build_lock():
                cfg = config()
                if cfg.get("account"): activate_account(install_gh(), cfg["account"])
                gh = auth_gh()
                if args.action == "login": say("GitHub 登录已就绪。返回“运行任务…”选择生成 Windows 安装包。")
                elif args.action == "build": build(gh, cfg, args.fresh)
                else:
                    path = ROOT / ".local-data/windows-build.json"
                    if not path.exists(): raise BuildError("还没有本机构建记录，请先运行“生成 Windows 安装包”。")
                    download(gh, cfg, json.loads(path.read_text(encoding="utf-8")))
        else:
            python = project_python()
            if args.action == "test": execute([python, "-m", "unittest", "discover", "-s", "tests", "-v"], capture=False)
            elif args.action == "run": execute([python, "-m", "app.main"], capture=False)
            else:
                execute([python, "scripts/make_demo.py"], capture=False)
                execute([python, "-m", "app.main", "tests/fixtures/dirty_1688_sample.csv", "--demo", "--data-dir", ".local-data", "--output", "outputs/demo"], capture=False)
    except KeyboardInterrupt:
        say("本地跟踪已停止，远端构建可能仍在运行；可用“取回上次 Windows 安装包”继续。")
        return 130
    except (BuildError, OSError, ValueError, KeyError) as exc:
        say("任务未完成：" + str(exc)); return 1
    return 0


if __name__ == "__main__": raise SystemExit(main())
