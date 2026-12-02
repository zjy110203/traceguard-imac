"""RUN-021 WP1.3：SQLite 并发迁移稳定性（真实多线程 + 真实多进程）。

回归目标：RUN-020 全量回归中 `test_v8_migration_is_idempotent_when_reapplied_concurrently`
出现过偶发失败（单独重跑 12 次均通过）。根因是 `Database.create_schema()` 的重试循环
只覆盖 `Base.metadata.create_all()`，而 `_apply_migrations()` 在其外调用——迁移 DDL /
版本 INSERT 遇到 SQLite 瞬时排他锁（`database is locked`）时直接冒泡，没有重试。

本文件验证修复后的五项能力：
1. 多线程冷启动幂等（并发初始化）
2. 重复迁移幂等（重复初始化）
3. 真实多进程冷启动（多 Worker 竞争）
4. 迁移瞬时锁失败后自动恢复（失败恢复，非靠 sleep 掩盖）
5. 连续冷启动压力（连续压力，无偶发失败）
"""

from __future__ import annotations

import multiprocessing as mp
import threading

import pytest
from sqlalchemy import text
from traceguard_persistence import Database
from traceguard_persistence.db import MIGRATIONS

EXPECTED = {v for v, _n, _m in MIGRATIONS}


@pytest.fixture()
def db_url(tmp_path):  # type: ignore[no-untyped-def]
    return f"sqlite:///{tmp_path / 'migrate.db'}"


def _versions(db: Database) -> list[int]:
    with db.session() as s:
        return [int(r[0]) for r in s.execute(text("SELECT version FROM tg_schema_migration")).all()]


def _init_worker(url: str, q) -> None:  # type: ignore[no-untyped-def]
    """多进程 worker：真实独立进程冷启动同一 SQLite 库。"""
    db = Database(url)
    try:
        db.create_schema()
        q.put(("ok", sorted(_versions(db))))
    except BaseException as exc:  # noqa: BLE001
        q.put(("error", f"{type(exc).__name__}: {exc}"))
    finally:
        db.dispose()


def test_concurrent_thread_cold_start_is_idempotent(db_url: str) -> None:
    """8 线程同时冷启动同一库：无异常，迁移记录恰好一份。"""
    count = 8
    barrier = threading.Barrier(count)
    errors: list[BaseException] = []
    dbs = [Database(db_url) for _ in range(count)]

    def run(database: Database) -> None:
        try:
            barrier.wait(timeout=20)
            database.create_schema()
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=run, args=(d,)) for d in dbs]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    try:
        assert not any(t.is_alive() for t in threads), "线程超时未退出"
        assert not errors, f"并发初始化失败：{errors!r}"
        db = Database(db_url)
        try:
            versions = _versions(db)
            assert sorted(versions) == sorted(EXPECTED)
            assert len(versions) == len(set(versions)), "迁移记录重复"
        finally:
            db.dispose()
    finally:
        for d in dbs:
            d.dispose()


def test_repeated_create_schema_is_idempotent(db_url: str) -> None:
    """同一实例与跨实例重复调用 create_schema：迁移记录不重复。"""
    db = Database(db_url)
    try:
        for _ in range(5):
            db.create_schema()
        assert sorted(_versions(db)) == sorted(EXPECTED)
    finally:
        db.dispose()
    for _ in range(3):
        d = Database(db_url)
        try:
            d.create_schema()
            versions = _versions(d)
            assert len(versions) == len(EXPECTED), "重复启动后迁移被重复应用"
        finally:
            d.dispose()


def test_multiprocess_cold_start_is_idempotent(db_url: str) -> None:
    """4 个真实进程同时冷启动：全部成功且迁移记录一致（多 Worker 启动竞争）。"""
    ctx = mp.get_context("spawn")
    q: mp.Queue = ctx.Queue()  # type: ignore[assignment]
    procs = [ctx.Process(target=_init_worker, args=(db_url, q)) for _ in range(4)]
    for p in procs:
        p.start()
    results = [q.get(timeout=60) for _ in procs]
    for p in procs:
        p.join(timeout=30)
    try:
        assert all(p.exitcode == 0 for p in procs), [p.exitcode for p in procs]
        errors = [r for r in results if r[0] == "error"]
        assert not errors, f"多进程初始化失败：{errors!r}"
        versions_seen = {tuple(sorted(r[1])) for r in results if r[0] == "ok"}
        assert versions_seen == {tuple(sorted(EXPECTED))}, versions_seen
    finally:
        q.close()


def test_transient_lock_during_migration_is_retried(
    db_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """迁移阶段首次抛瞬时锁错误：create_schema 必须自动重试成功，不冒泡。"""
    import traceguard_persistence.db as db_module

    real_apply = db_module._apply_migrations
    calls: list[int] = []

    def flaky(database: Database) -> None:
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("database is locked")
        real_apply(database)

    monkeypatch.setattr(db_module, "_apply_migrations", flaky)
    db = Database(db_url)
    try:
        db.create_schema()  # 不应抛异常
        assert len(calls) == 2, f"应重试一次后成功，实际调用 {len(calls)} 次"
        assert sorted(_versions(db)) == sorted(EXPECTED)
    finally:
        db.dispose()


def test_non_retryable_error_is_not_swallowed(db_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """非锁类迁移错误必须真实冒泡（不能靠重试掩盖确定性缺陷）。"""
    import traceguard_persistence.db as db_module

    def broken(database: Database) -> None:
        raise RuntimeError("deterministic schema bug")

    monkeypatch.setattr(db_module, "_apply_migrations", broken)
    db = Database(db_url)
    try:
        with pytest.raises(RuntimeError, match="deterministic schema bug"):
            db.create_schema()
    finally:
        db.dispose()


def _stress_round(url: str) -> None:
    """一轮并发冷启动压力：4 线程同时初始化同一库。"""
    barrier = threading.Barrier(4)
    errors: list[BaseException] = []
    dbs = [Database(url) for _ in range(4)]

    def run(database: Database) -> None:
        try:
            barrier.wait(timeout=20)
            database.create_schema()
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=run, args=(d,)) for d in dbs]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    try:
        assert not any(t.is_alive() for t in threads), "线程超时未退出"
        assert not errors, f"并发初始化失败：{errors!r}"
        db = Database(url)
        try:
            assert len(_versions(db)) == len(EXPECTED)
        finally:
            db.dispose()
    finally:
        for d in dbs:
            d.dispose()


def test_continuous_cold_start_stress(tmp_path) -> None:  # type: ignore[no-untyped-def]
    """连续 10 轮独立冷启动（每轮 4 线程竞争）：无偶发失败。"""
    for i in range(10):
        _stress_round(f"sqlite:///{tmp_path / f'stress-{i}.db'}")
