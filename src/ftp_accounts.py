"""Personal FTP accounts. Only a successful login and root listing can create a saved record."""
from __future__ import annotations

from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass, field
import hmac
import ipaddress
import json
import os
import secrets
import sqlite3
import time

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from src import auth_db, ftp_import as ftp, plugin

TRIAL_KEY = "ftp_trial"
TRIAL_SECONDS = 30 * 60
_SESSION_KEY = AESGCM.generate_key(bit_length=256)
_CONFLICT = "站点已变更，请重新加载后再操作。"
_KEY_ERROR = "个人 FTP 凭据无法解密，请联系运维检查 FTP 密钥和备份。"


@dataclass(frozen=True)
class Navigation:
    favorites: tuple[str, ...] = ()
    recent: tuple[str, ...] = ()
    visited: int = 0

    def update(self, action, path):
        ftp.parts(path)
        if action == "open":
            recent = (path, *(p for p in self.recent if p != path))
            return Navigation(self.favorites, recent[:10], time.time_ns())
        favorites = tuple(p for p in self.favorites if p != path)
        if action == "pin":
            if len(favorites) >= 50:
                raise ftp.ImportProblem("每个站点最多收藏 50 个目录。")
            favorites = (path, *favorites)
        elif action != "unpin":
            raise ftp.ImportProblem(_CONFLICT)
        return Navigation(favorites, self.recent, self.visited)


@dataclass(frozen=True)
class Profile:
    owner: int
    site: ftp.Site
    login: str
    revision: str
    navigation: Navigation | None = field(default=None, compare=False, repr=False)
    site_id: str = field(default="", compare=False, repr=False)


@dataclass(frozen=True)
class Trial:
    profile: Profile
    base_revision: str | None
    expires: float
    sealed: bytes = field(repr=False)


def owner_id(username):
    account = auth_db.get_user(username) if username else None
    if (not account or account["status"] != "active" or "upload" not in account["permissions"]
            or not plugin.is_installed("ftp_import")):
        raise ftp.ImportProblem("请确认当前账号具有上传权限，且 FTP 文件导入插件已安装。")
    return account["id"]


def check_endpoint(username, site):
    """Apply server policy to certificate probes, logins and imports alike."""
    owner = owner_id(username)
    configured = os.getenv("RAG_FTP_ALLOWED_ENDPOINTS", "").strip()
    if configured:
        allowed = {s.strip().casefold() for s in configured.split(",")}
        ok = f"{site.protocol}://{site.host}:{site.port}".casefold() in allowed
    else:
        # Legacy JSON is only an egress policy. No shared profiles, passwords or roots.
        endpoints = {(s.protocol, s.host.casefold(), s.port) for s in ftp.load_sites().values()}
        ok = (site.protocol, site.host.casefold(), site.port) in endpoints
        if not ok and site.port in (21, 990):
            try:
                ip = ipaddress.ip_address(site.host)
                ok = any(ip in ipaddress.ip_network(cidr) for cidr in
                         ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
            except ValueError:
                pass
    if not ok:
        raise ftp.ImportProblem("此协议、主机和端口不在 RAG 服务器允许的 FTP 范围内，请核对地址或联系运维。")
    return owner


@contextmanager
def _db():
    try:
        with closing(auth_db._connect()) as conn, conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS personal_ftp_sites (
                owner INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                alias TEXT NOT NULL, revision TEXT NOT NULL, encrypted BLOB NOT NULL,
                PRIMARY KEY(owner, alias))""")
            conn.execute("""CREATE TABLE IF NOT EXISTS personal_ftp_navigation (
                owner INTEGER NOT NULL, alias TEXT NOT NULL, encrypted BLOB NOT NULL,
                PRIMARY KEY(owner, alias),
                FOREIGN KEY(owner, alias) REFERENCES personal_ftp_sites(owner, alias) ON DELETE CASCADE)""")
            yield conn
    except (sqlite3.Error, OSError):
        raise ftp.ImportProblem("无法读写个人 FTP 站点，请检查认证库和密钥目录权限。") from None


def _key(conn, create=False):
    # Creation is serialized by BEGIN IMMEDIATE. Never silently replace a missing key.
    path = auth_db.AUTH_DIR / "ftp_credentials.key"
    if not path.exists():
        if not create or conn.execute("SELECT 1 FROM personal_ftp_sites LIMIT 1").fetchone():
            raise ftp.ImportProblem(_KEY_ERROR)
        with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as f:
            f.write(AESGCM.generate_key(bit_length=256))
            f.flush()
            os.fsync(f.fileno())
    key = path.read_bytes()
    if len(key) != 32:
        raise ftp.ImportProblem(_KEY_ERROR)
    return key


def _aad(owner, alias, revision):
    return json.dumps([owner, alias, revision], ensure_ascii=False).encode()


def _encrypt(key, profile, password):
    nonce = secrets.token_bytes(12)
    raw = json.dumps([asdict(profile.site), profile.login, password], ensure_ascii=False).encode()
    return nonce + AESGCM(key).encrypt(nonce, raw, _aad(profile.owner, profile.site.alias, profile.revision))


def _decrypt(key, owner, alias, revision, blob):
    try:
        raw = AESGCM(key).decrypt(blob[:12], blob[12:], _aad(owner, alias, revision))
        site, login, password = json.loads(raw)
        return Profile(owner, ftp.Site(**site), login, revision), password
    except (InvalidTag, ValueError, TypeError):
        raise ftp.ImportProblem(_KEY_ERROR) from None


def _navigation(key, owner, alias, blob):
    if not blob:
        return Navigation()
    try:
        raw = AESGCM(key).decrypt(blob[:12], blob[12:], _aad(owner, alias, "navigation"))
        favorites, recent, visited = json.loads(raw)
        return Navigation(tuple(favorites), tuple(recent), visited)
    except (InvalidTag, ValueError, TypeError):
        # Corrupted shortcuts must never prevent login or fall back to another site.
        return Navigation()


def remember(username, profile, action, path):
    """Read/modify/write under one lock so different tabs cannot lose each other's pins."""
    owner = owner_id(username)
    alias = profile.site.alias
    if owner != profile.owner:
        raise ftp.ImportProblem(_CONFLICT)
    with _db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("""SELECT s.revision, n.encrypted FROM personal_ftp_sites s
                              LEFT JOIN personal_ftp_navigation n USING(owner, alias)
                              WHERE s.owner=? AND s.alias=?""", (owner, alias)).fetchone()
        if not row or row[0] != profile.revision:
            raise ftp.ImportProblem(_CONFLICT)
        key = _key(conn)
        updated = _navigation(key, owner, alias, row[1]).update(action, path)
        nonce = secrets.token_bytes(12)
        raw = json.dumps([updated.favorites, updated.recent, updated.visited], ensure_ascii=False).encode()
        encrypted = nonce + AESGCM(key).encrypt(nonce, raw, _aad(owner, alias, "navigation"))
        conn.execute("""INSERT INTO personal_ftp_navigation(owner,alias,encrypted) VALUES(?,?,?)
                        ON CONFLICT(owner,alias) DO UPDATE SET encrypted=excluded.encrypted""",
                     (owner, alias, encrypted))
        return updated


def _site_id(key, site):
    endpoint = json.dumps([site.protocol, site.host.casefold(), site.port, site.root]).encode()
    return hmac.digest(key, b"ftp-site-v1:" + endpoint, "sha256").hex()


def origin_site_id(profile):
    """Temporary logins have no saved row. Derive the same opaque ID on first download."""
    if profile.site_id:
        return profile.site_id
    with _db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        return _site_id(_key(conn, create=True), profile.site)


def saved(username):
    owner = owner_id(username)
    with _db() as conn:
        rows = conn.execute("""SELECT s.alias, s.revision, s.encrypted, n.encrypted
                               FROM personal_ftp_sites s LEFT JOIN personal_ftp_navigation n
                               USING(owner, alias) WHERE s.owner=? ORDER BY s.alias""", (owner,)).fetchall()
        if not rows:
            return {}
        key = _key(conn)
        result = {}
        for alias, rev, blob, nav in rows:
            profile, _ = _decrypt(key, owner, alias, rev, blob)
            site = profile.site
            # Equal aliases on different servers or roots must not share ingestion badges.
            site_id = _site_id(key, site)
            result[alias] = Profile(owner, site, profile.login, rev, _navigation(key, owner, alias, nav), site_id)
        return result


def current_trial(state, owner, profiles):
    trial = state.get(TRIAL_KEY)
    if not trial:
        return None
    prior = profiles.get(trial.profile.site.alias)
    if (trial.profile.owner != owner or time.monotonic() >= trial.expires
            or trial.base_revision != (prior.revision if prior else None)):
        state.pop(TRIAL_KEY, None)
        return None
    return trial


def _read(owner, profile, trial=None):
    if owner != profile.owner:
        raise ftp.ImportProblem(_CONFLICT)
    alias = profile.site.alias
    with _db() as conn:
        row = conn.execute("SELECT revision, encrypted FROM personal_ftp_sites WHERE owner=? AND alias=?",
                           (owner, alias)).fetchone()
        revision = row["revision"] if row else None
        if trial and profile == trial.profile:
            if time.monotonic() >= trial.expires or revision != trial.base_revision:
                raise ftp.ImportProblem("临时连接已过期或站点已变更，请在插件管理中重新测试。")
            key, blob = _SESSION_KEY, trial.sealed
        else:
            if not row or revision != profile.revision:
                raise ftp.ImportProblem(_CONFLICT)
            key, blob = _key(conn), row["encrypted"]
        actual, password = _decrypt(key, owner, alias, profile.revision, blob)
        if actual != profile:
            raise ftp.ImportProblem(_CONFLICT)
        return password


def _identity(site, login):
    return site.protocol, site.host, site.port, site.tls_sha256, site.encoding, login


def verify(username, previous, site, login, password, *, persist, trial=None):
    """Test and save both dial the exact draft. No writes or locks during a remote call."""
    record = asdict(site)
    alias = record.pop("alias")
    site = ftp.parse_site(alias, record)
    owner = check_endpoint(username, site)
    login = login.strip()
    if not login:
        raise ftp.ImportProblem("请填写个人 FTP 用户名。")
    if previous and (previous.owner != owner or previous.site.alias != alias):
        raise ftp.ImportProblem(_CONFLICT)
    expected = previous.revision if previous else None
    if not password:
        source = previous
        if (trial and trial.profile.site.alias == alias and trial.base_revision == expected
                and trial.profile.site == site and trial.profile.login == login):
            source = trial.profile
        if not source or _identity(source.site, source.login) != _identity(site, login):
            raise ftp.ImportProblem("请填写 FTP 密码。更换服务器、协议、指纹、编码或账号后需重新输入。")
        password = _read(owner, source, trial)
    try:
        with ftp.connection(site, login, password) as client:
            ftp.browse(client, site, "/")
    except ftp.ImportProblem as exc:
        raise ftp.ImportProblem(f"连接失败，{exc}") from None
    if check_endpoint(username, site) != owner:
        raise ftp.ImportProblem(_CONFLICT)
    fresh = Profile(owner, site, login, secrets.token_hex(16))
    with _db() as conn:
        if persist:
            conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT revision FROM personal_ftp_sites WHERE owner=? AND alias=?",
                           (owner, alias)).fetchone()
        if (row[0] if row else None) != expected:
            raise ftp.ImportProblem(_CONFLICT if previous else "本人的站点中已有此别名，请选择已有站点进行修改。")
        if not persist:
            return Trial(fresh, expected, time.monotonic() + TRIAL_SECONDS,
                         _encrypt(_SESSION_KEY, fresh, password))
        if previous and (previous.site != site or previous.login != login):
            conn.execute("DELETE FROM personal_ftp_navigation WHERE owner=? AND alias=?", (owner, alias))
        encrypted = _encrypt(_key(conn, create=True), fresh, password)
        conn.execute("""INSERT INTO personal_ftp_sites(owner,alias,revision,encrypted) VALUES(?,?,?,?)
                        ON CONFLICT(owner,alias) DO UPDATE SET revision=excluded.revision,
                        encrypted=excluded.encrypted""", (owner, alias, fresh.revision, encrypted))
    return fresh


def remove(username, previous):
    owner = owner_id(username)
    if not previous or previous.owner != owner:
        raise ftp.ImportProblem(_CONFLICT)
    with _db() as conn:
        changed = conn.execute("DELETE FROM personal_ftp_sites WHERE owner=? AND alias=? AND revision=?",
                               (owner, previous.site.alias, previous.revision))
        if not changed.rowcount:
            raise ftp.ImportProblem(_CONFLICT)


@contextmanager
def connect(username, profile, trial=None):
    owner = check_endpoint(username, profile.site)
    password = _read(owner, profile, trial)
    try:
        with ftp.connection(profile.site, profile.login, password) as client:
            yield client
    except ftp.ImportProblem as exc:
        raise ftp.ImportProblem(f"{exc} 如账号或密码已变更，请在「插件管理 → 我的 FTP 站点」重新测试并保存。") from None
