"""前台入库的后台任务登记（V3.9.2 入库交互修复）。

入库放到后台线程执行（纯 Python，不含任何 st.* 调用），页面只读取本模块的
任务状态做展示：
- Streamlit 脚本被打断、页面刷新、切换页面都不再影响入库本身；
- 全局单飞：同一时刻只允许一个入库任务在跑（与管道内的 _ingest_lock 双保险）；
- 状态存进程内存：服务重启即清空，权威记录仍以 ingest_logs 审计表为准。
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from uuid import uuid4


@dataclass
class IngestJob:
    id: str
    username: str
    label: str = ""
    clear_target: str = ""        # 成功后需要清空的输入区：upload | directory | web
    status: str = "running"       # running | success | failed
    phase: str = ""               # parse | chunk | embed | store | fetch
    done: int = 0
    total: int = 0
    current: str = ""             # 当前处理的文件 / 批次说明
    message: str = ""             # 成功或提示文案
    error: str = ""               # 失败原因（给人看）
    summary: object = None        # IngestSummary（有则页面渲染明细表）
    notes: list = field(default_factory=list)
    started_at: float = field(default_factory=time.time)
    finished_at: float | None = None
    selection_cleared: bool = False


_LOCK = threading.Lock()
_JOBS: dict[str, IngestJob] = {}
_ORDER: list[str] = []
_CURRENT_ID: str | None = None
_KEEP = 30


def current() -> IngestJob | None:
    """当前正在跑（或刚占住单飞名额）的任务；没有则 None。"""
    with _LOCK:
        return _JOBS.get(_CURRENT_ID) if _CURRENT_ID else None


def get(job_id: str | None) -> IngestJob | None:
    if not job_id:
        return None
    with _LOCK:
        return _JOBS.get(job_id)


def update(job: IngestJob, *, phase: str | None = None, done: int | None = None,
           total: int | None = None, current: str | None = None) -> None:
    if phase is not None:
        job.phase = phase
    if done is not None:
        job.done = done
    if total is not None:
        job.total = total
    if current is not None:
        job.current = current


def start(label: str, username: str, clear_target: str, work) -> IngestJob:
    """登记任务并在后台线程执行 work(job)；全局单飞，忙时抛 RuntimeError("busy")。

    work 里不得调用任何 st.*；正常完成由 work 自己设置 status（success/failed），
    未捕获异常统一转成 failed（error 为异常文本，截断到 300 字符）。
    """
    global _CURRENT_ID
    with _LOCK:
        if _CURRENT_ID is not None:
            raise RuntimeError("busy")
        job = IngestJob(id=uuid4().hex, username=username, label=label,
                        clear_target=clear_target)
        _JOBS[job.id] = job
        _ORDER.append(job.id)
        _CURRENT_ID = job.id
        while len(_ORDER) > _KEEP:
            stale = _ORDER.pop(0)
            if stale != _CURRENT_ID:
                _JOBS.pop(stale, None)

    def runner() -> None:
        global _CURRENT_ID
        try:
            work(job)
            if job.status == "running":
                job.status = "failed"
                if not job.error:
                    job.error = "入库未完成，请重试。"
        except Exception as exc:  # 兜底：后台线程的异常必须落到任务状态上
            job.status = "failed"
            if not job.error:
                job.error = f"{type(exc).__name__}: {exc}"[:300]
        finally:
            job.finished_at = time.time()
            with _LOCK:
                if _CURRENT_ID == job.id:
                    _CURRENT_ID = None

    threading.Thread(target=runner, name=f"ingest-{job.id[:8]}", daemon=True).start()
    return job
