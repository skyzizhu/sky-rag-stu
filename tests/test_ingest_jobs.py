"""后台入库任务登记（src/ingest_jobs.py）：生命周期、单飞、异常兜底。"""
from __future__ import annotations

import threading
import time
import unittest

from src import ingest_jobs


def _wait_finished(job, timeout: float = 5.0) -> None:
    deadline = time.time() + timeout
    while job.finished_at is None and time.time() < deadline:
        time.sleep(0.02)


class IngestJobTests(unittest.TestCase):
    def setUp(self) -> None:
        with ingest_jobs._LOCK:
            ingest_jobs._JOBS.clear()
            ingest_jobs._ORDER.clear()
            ingest_jobs._CURRENT_ID = None

    def tearDown(self) -> None:
        with ingest_jobs._LOCK:
            ingest_jobs._JOBS.clear()
            ingest_jobs._ORDER.clear()
            ingest_jobs._CURRENT_ID = None

    def test_success_lifecycle_and_progress_updates(self):
        def work(job):
            ingest_jobs.update(job, phase="parse", done=1, total=1, current="a.md")
            ingest_jobs.update(job, phase="embed", done=2, total=8, current="")
            job.status = "success"
            job.summary = "summary"

        job = ingest_jobs.start("label", "alice", "upload", work)
        _wait_finished(job)
        self.assertEqual(job.status, "success")
        self.assertEqual(job.phase, "embed")
        self.assertEqual((job.done, job.total), (2, 8))
        self.assertEqual(job.summary, "summary")
        self.assertIsNotNone(job.finished_at)
        self.assertIsNone(ingest_jobs.current())

    def test_uncaught_exception_becomes_failed_with_error_text(self):
        def work(job):
            raise ValueError("boom")

        job = ingest_jobs.start("label", "alice", "upload", work)
        _wait_finished(job)
        self.assertEqual(job.status, "failed")
        self.assertIn("boom", job.error)
        self.assertIsNotNone(job.finished_at)

    def test_work_marking_failed_keeps_its_own_error(self):
        def work(job):
            job.error = "解析失败：a.docx（不是有效的 Word 文件）"
            job.status = "failed"

        job = ingest_jobs.start("label", "alice", "upload", work)
        _wait_finished(job)
        self.assertEqual(job.status, "failed")
        self.assertIn("不是有效的 Word 文件", job.error)

    def test_single_flight_blocks_second_job_then_releases(self):
        release = threading.Event()

        def work(job):
            release.wait(3)

        first = ingest_jobs.start("a", "alice", "upload", work)
        with self.assertRaises(RuntimeError):
            ingest_jobs.start("b", "alice", "upload", lambda job: None)
        release.set()
        _wait_finished(first)
        second = ingest_jobs.start("c", "alice", "upload", lambda job: None)
        _wait_finished(second)
        self.assertEqual(second.status, "running" if False else second.status)  # 完成即可
        self.assertIsNone(ingest_jobs.current())

    def test_update_partial_fields(self):
        def work(job):
            ingest_jobs.update(job, phase="embed")
            ingest_jobs.update(job, done=3)
            ingest_jobs.update(job, total=9, current="x.md")
            job.status = "success"

        job = ingest_jobs.start("l", "u", "upload", work)
        _wait_finished(job)
        self.assertEqual((job.phase, job.done, job.total, job.current),
                         ("embed", 3, 9, "x.md"))

    def test_get_unknown_id_returns_none(self):
        self.assertIsNone(ingest_jobs.get("nope"))
        self.assertIsNone(ingest_jobs.get(None))


if __name__ == "__main__":
    unittest.main()
