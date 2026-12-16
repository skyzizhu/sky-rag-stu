"""只读 FTP 输入源。服务器管理员限定站点，上传人用自己的凭据读取选定的文件。"""
from __future__ import annotations

from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import ftplib
import hashlib
import hmac
import ipaddress
import io
import json
from pathlib import PurePosixPath, PureWindowsPath
import re
import ssl
import time

from src.config import PROJECT_ROOT
from src.parser import SUPPORTED_EXTENSIONS
from src.project_directories import INFO_NAME, is_generated_info_content

SITES_FILE = PROJECT_ROOT / "storage" / "ftp_sites.json"
MAX_FILES = 20
MAX_BYTES = 200 * 1024**2
MAX_ROWS = 10000
TIMEOUT = 25


class ImportProblem(ValueError):
    """Only static, non-sensitive messages can be shown to the employee."""


@dataclass(frozen=True)
class Site:
    alias: str
    host: str
    protocol: str = "ftps"
    port: int = 21
    root: str = "/"
    encoding: str = "utf-8"
    tls_sha256: str = ""


def _safe_name(name: str) -> bool:
    return (isinstance(name, str) and 0 < len(name) <= 255 and name not in (".", "..")
            and name.strip() == name and not name.endswith(".") and not PureWindowsPath(name).is_reserved()
            and not re.search(r'[<>:"/\\|?*\x00-\x1f\x7f]', name))


def parts(path: str) -> list[str]:
    if not isinstance(path, str) or not path.startswith("/") or len(path) > 4096:
        raise ImportProblem("请输入以 / 开头的站点内目录。")
    names = [] if path == "/" else path.removesuffix("/")[1:].split("/")
    if len(names) > 64 or not all(map(_safe_name, names)):
        raise ImportProblem("目录包含无效名称或层级过深，请从站点根目录逐级选择。")
    return names


def parse_site(alias: str, item: dict) -> Site:
    """Use the same whitelist for the settings UI and for administrator-provided JSON."""
    if not re.fullmatch(r"[\w.-]{1,64}", alias) or alias in (".", ".."):
        raise ImportProblem("站点别名请使用 1 至 64 个汉字、字母、数字、点、下划线或短横线。")
    if not isinstance(item, dict) or set(item) - {"host", "protocol", "port", "root", "encoding", "tls_sha256"}:
        raise ImportProblem("站点配置含未知字段，请勿填写账号或密码。")
    proto = item.get("protocol", "ftps")
    port = item.get("port", 990 if proto == "ftps-implicit" else 21)
    host = item.get("host", "")
    enc = item.get("encoding", "utf-8").lower()
    pin = re.sub(r"[:\s]", "", item.get("tls_sha256", "")).upper()
    if proto not in ("ftp", "ftps", "ftps-implicit") or enc not in ("utf-8", "gbk", "gb18030"):
        raise ImportProblem("站点协议或文件名编码不受支持。")
    if not re.fullmatch(r"[a-zA-Z0-9._:-]{1,253}", host):
        raise ImportProblem("请填写主机名或 IP 地址，不含协议、端口和路径。")
    if ":" in host or re.fullmatch(r"[\d.]+", host):
        try:
            ipaddress.ip_address(host)
        except ValueError:
            raise ImportProblem("IP 地址格式无效，请将端口单独填写。") from None
    if type(port) is not int or not 1 <= port <= 65535:
        raise ImportProblem("端口应为 1 至 65535 之间的整数。")
    if pin and (proto == "ftp" or not re.fullmatch("[A-F0-9]{64}", pin)):
        raise ImportProblem("FTPS 证书指纹应为 64 位十六进制 SHA-256 值，可包含冒号和空格。")
    root = "/" + "/".join(parts(item.get("root", "/")))
    return Site(alias, host, proto, port, root, enc, pin)


def load_sites() -> dict[str, Site]:
    try:
        records = json.loads(SITES_FILE.read_text(encoding="utf-8-sig"))
        if not isinstance(records, dict):
            raise ValueError
        return {alias: parse_site(alias, item) for alias, item in records.items()}
    except FileNotFoundError:
        return {}
    except (ValueError, KeyError, AttributeError, OSError, TypeError):
        raise ImportProblem("FTP 站点配置无效，请管理员检查 storage/ftp_sites.json。") from None


# 与 CC Team FTP 一致，指定指纹时在控制连接和数据连接上分别校验服务器证书。
def certificate_info(der):
    from cryptography import x509
    cert = x509.load_der_x509_certificate(der)
    if not cert.not_valid_before_utc <= datetime.now(timezone.utc) <= cert.not_valid_after_utc:
        raise ValueError("FTPS 证书已过期或尚未生效，请核对系统时间并联系管理员更新证书")
    return hashlib.sha256(der).hexdigest().upper(), cert.not_valid_after_utc.date().isoformat()


class PinnedTLS(ssl.SSLContext):
    """Verify the exact out-of-band leaf certificate on every FTP socket."""
    def wrap_socket(self, *args, **kwargs):
        channel = super().wrap_socket(*args, **kwargs)
        try:
            actual, _ = certificate_info(channel.getpeercert(binary_form=True))
            if not hmac.compare_digest(actual, self.expected):
                raise ValueError("FTPS 服务器证书与保存的指纹不符，已阻止连接。请联系管理员核实证书变更。")
            return channel
        except Exception:
            channel.close()
            raise


def tls_context(site):
    if not site.tls_sha256:
        return ssl.create_default_context()
    ctx = PinnedTLS(ssl.PROTOCOL_TLS_CLIENT)
    ctx.expected = site.tls_sha256
    # Exact certificate and validity are enforced inside wrap_socket before
    # returning either a control or data channel to ftplib.
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


class SecureFTP(ftplib.FTP_TLS):
    # Some servers require a resumed TLS session on the data socket.
    def ntransfercmd(self, cmd, rest=None):
        conn, size = ftplib.FTP.ntransfercmd(self, cmd, rest)
        if self._prot_p:
            conn = self.context.wrap_socket(conn, server_hostname=self.host, session=self.sock.session)
        return conn, size


class ImplicitFTP(SecureFTP):
    @property
    def sock(self):
        return getattr(self, "_socket", None)

    @sock.setter
    def sock(self, sock):
        if sock is not None and not isinstance(sock, ssl.SSLSocket):
            sock = self.context.wrap_socket(sock, server_hostname=self.host)
        self._socket = sock


def entry(name, kind, size=None, modified=None):
    return dict(name=name, type=kind, size=int(size) if kind == "file" and size is not None else None,
                modified=modified)


def parse_listing(line):
    match = re.match(r"^([dl-])\S+\s+\d+\s+\S+\s+\S+\s+(\d+)\s+\S+\s+\d+\s+\S+ (.+)$", line)
    if match:
        mode, size, name = match.groups()
        return entry(name.split(" -> ")[0] if mode == "l" else name,
                     {"-":"file", "d":"dir", "l":"other"}[mode], size)
    match = re.match(r"^\d\d-\d\d-\d{2,4}\s+\d+:\d+(?:AM|PM)\s+(<DIR>|\d+)\s+(.+)$", line, re.I)
    if match:
        size, name = match.groups()
        return entry(name, "file" if size.isdigit() else "dir", size)
    raise ValueError("无法识别 FTP LIST 格式，请启用 MLSD")



@contextmanager
def connection(site: Site, user: str, password: str):
    if (not user.strip() or not password or any(re.search(r"[\x00\r\n]", v) for v in (user, password))):
        raise ImportProblem("请填写有效的 FTP 用户名和密码。")
    client = None
    try:
        cls = {"ftps": SecureFTP, "ftps-implicit": ImplicitFTP, "ftp": ftplib.FTP}[site.protocol]
        opts = {} if site.protocol == "ftp" else {"context": tls_context(site)}
        client = cls(timeout=TIMEOUT, encoding=site.encoding, **opts)
        client.connect(site.host, site.port)
        client.login(user, password)
        if site.protocol != "ftp":
            client.prot_p()
        yield client
    except ImportProblem:
        raise
    except ImportError:
        raise ImportProblem("请管理员按 requirements.txt 安装证书校验依赖。") from None
    except (ssl.SSLError, ValueError) as exc:
        if isinstance(exc, ssl.SSLError) or "证书" in str(exc):
            raise ImportProblem("FTPS 证书或加密连接验证失败，请管理员核对证书、指纹和协议。") from None
        raise ImportProblem("无法解析目录或文件信息，请核对站点编码和 MLSD 支持。") from None
    except ftplib.error_perm as exc:
        if str(exc).startswith("530"):
            raise ImportProblem("FTP 登录失败，请检查账号和密码。") from None
        raise ImportProblem("FTP 拒绝访问，请检查路径和账号的列举、下载权限。") from None
    except (ftplib.Error, EOFError, OSError):
        raise ImportProblem("FTP 连接或传输中断，请核对站点、网络和被动端口后重试。") from None
    finally:
        if client is not None:
            client.close()


def _rows(client, path: str) -> dict[str, dict]:
    # ftplib.mlsd first buffers the entire response. Bound the control data here instead.
    rows = []
    started = time.monotonic()

    def collect(line):
        if len(rows) >= MAX_ROWS or time.monotonic() - started > 60:
            raise ImportProblem("单层目录超过一万项或响应超时，请联系管理员缩小范围。")
        rows.append(line)

    try:
        client.retrlines("MLSD " + path, collect)
    except ftplib.error_perm as exc:
        if str(exc)[:3] not in {"500", "501", "502", "504"}:
            raise
        rows.clear()
        client.retrlines("LIST " + path, collect)
        entries = [parse_listing(line) for line in rows if not re.fullmatch(r"total \d+", line)]
    else:
        entries = []
        for line in rows:
            facts, sep, name = line.partition(" ")
            if not sep:
                raise ValueError
            meta = dict(pair.split("=", 1) for pair in facts.lower().split(";") if pair)
            if meta.get("type") in ("file", "dir"):
                entries.append(entry(name, meta["type"], meta.get("size"), meta.get("modify")))
    counts = Counter(row["name"] for row in entries)
    return {row["name"]: row for row in entries if row["type"] in ("file", "dir")
            and _safe_name(row["name"]) and counts[row["name"]] == 1}


def _join(parent, name):
    return parent.rstrip("/") + "/" + name


def browse(client, site: Site, directory: str, *, branches=None) -> dict[str, dict]:
    """Only visit exact listed directories below the configured root, ignoring known links."""
    path = site.root
    relative = "/"
    for name in [*parts(directory), None]:
        rows = _rows(client, path)
        if branches is not None:
            branches[relative] = [n for n, row in rows.items() if row["type"] == "dir"]
        if name is None:
            return rows
        if rows.get(name, {}).get("type") != "dir":
            raise ImportProblem("目录不存在或不可访问，请刷新后重试。")
        path = _join(path, name)
        relative = _join(relative, name)


def supported(row):
    name = row["name"]
    return (row["type"] == "file" and _safe_name(name) and not name.startswith("~$")
            and name.casefold() != INFO_NAME.casefold()
            and PurePosixPath(name).suffix.lower() in SUPPORTED_EXTENSIONS)


def checked_origin(origin, size, digest):
    """Allow only a traceable, non-credential snapshot. Support older rows without a site ID."""
    if not isinstance(origin, dict):
        raise ValueError("Invalid FTP origin")
    alias, path = origin.get("server"), origin.get("path")
    names = parts(path)
    if (not names or path.endswith("/") or not isinstance(alias, str)
            or not re.fullmatch(r"[\w.-]{1,64}", alias) or alias in (".", "..")
            or origin.get("filename", names[-1]) != names[-1]
            or type(origin.get("bytes")) is not int or origin["bytes"] != size
            or origin.get("sha256") != digest or not isinstance(origin.get("imported_at"), str)
            or datetime.fromisoformat(origin["imported_at"]).tzinfo is None):
        raise ValueError("Invalid FTP snapshot")
    modified = origin.get("modified")
    if modified is not None and (not isinstance(modified, str) or not re.fullmatch(r"\d{14}(?:\.\d+)?", modified)):
        raise ValueError("Invalid FTP timestamp")
    if "site_id" in origin and (not isinstance(origin["site_id"], str)
                               or not re.fullmatch(r"[\w-]{1,128}", origin["site_id"])):
        raise ValueError("Invalid FTP site identity")
    return {k: origin[k] for k in ("server", "path", "filename", "bytes", "sha256", "imported_at",
                                    "modified", "site_id") if k in origin}


def download(client, site: Site, directory: str, selected: list[dict], progress=None):
    """Fetch an immutable preview batch. No RAG write until the user confirms it."""
    return download_batch(client, site, [(directory, row) for row in selected], progress)


def download_batch(client, site: Site, selected: list[tuple[str, dict]], progress=None):
    """Across folders, check all paths against the server and share one transfer budget."""
    if not 1 <= len(selected) <= MAX_FILES:
        raise ImportProblem("每次请选择 1 至 20 个不同文件。")
    selected = [("/" + "/".join(parts(folder)), row) for folder, row in selected]
    if not all(supported(row) for _, row in selected):
        raise ImportProblem("选区包含不支持的文件名或格式。")
    if len({(folder, row["name"]) for folder, row in selected}) != len(selected):
        raise ImportProblem("请勿重复选择同一路径。")
    if sum(max(0, r["size"] or 0) for _, r in selected) > MAX_BYTES:
        raise ImportProblem("本批文件超过 200 MB，请分批导入。")
    def check(message):
        for folder in dict.fromkeys(folder for folder, _ in selected):
            current = browse(client, site, folder)
            if any(current.get(row["name"]) != row for d, row in selected if d == folder):
                raise ImportProblem(message)

    check("所选文件已变化或已被移动，请刷新目录后重选。")
    files, origins = [], []
    total = 0
    deadline = time.monotonic() + 300
    for directory, row in selected:
        name = row["name"]
        path = _join(directory, name)
        data = io.BytesIO()

        def receive(block):
            nonlocal total
            total += len(block)
            if total > MAX_BYTES or time.monotonic() > deadline:
                raise ImportProblem("传输超过 200 MB 或 5 分钟，请分批导入。")
            data.write(block)

        client.retrbinary("RETR " + _join(site.root, path.lstrip("/")), receive, 65536)
        content = data.getvalue()
        if not content or (row["size"] is not None and len(content) != row["size"]):
            raise ImportProblem("文件为空或传输长度不符，请刷新目录后重试。")
        if is_generated_info_content(name, content):
            raise ImportProblem("所选文件包含知识库自动生成的目录说明，请取消勾选。")
        files.append((name, content))
        origins.append({"server": site.alias, "path": path, "filename": name, "bytes": len(content),
                        "modified": row["modified"] if re.fullmatch(r"\d{14}(?:\.\d+)?", row["modified"] or "") else None,
                        "imported_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                        "sha256": hashlib.sha256(content).hexdigest()})
        if progress:
            progress(len(files), len(selected))
    check("下载期间文件信息发生变化，请刷新后重试。")
    return files, origins
