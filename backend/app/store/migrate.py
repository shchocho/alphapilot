"""스키마 버전 관리.

적용한 스키마 버전은 SQLite의 PRAGMA user_version에 적는다.

표를 바꾸는 순서:
  1) `app/store/db.py`의 모델을 고친다.
  2) 아래 MIGRATIONS에 (새 버전, 설명, 적용 함수)를 더하고 LATEST를 그 버전으로 올린다.
     적용 함수는 이전 버전의 표를 새 모양으로 바꾸는 SQL을 실행한다(예: ALTER TABLE ... ADD COLUMN).
  3) 기존 DB로 시작해 보는 테스트를 더한다.

시작할 때:
  - 새 DB: 모델대로 표를 만들고 바로 LATEST로 적는다.
  - 버전 관리를 넣기 전에 만든 DB(user_version 0, 표 있음): v1로 본다.
  - 올릴 버전이 있으면 먼저 backups/에 사본을 남기고 하나씩 올린다. 중간에 실패하면 그 사본 경로를 알리고 멈춘다.
  - DB가 코드보다 새 버전이면(옛 코드로 되돌린 경우) 시작하지 않는다. 데이터를 망가뜨리지 않기 위해서다.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import MetaData, inspect
from sqlalchemy.engine import Connection, Engine

from app.store.maintenance import backup_file, is_file_db

log = logging.getLogger("alphapilot.migrate")

Migration = tuple[int, str, Callable[[Connection], None]]

def _v2_sleeves(conn: Connection) -> None:
    """내 종목 운용(바구니) 표 여섯 개를 만든다. 기존 표는 건드리지 않는다."""
    from app.store.db import SLEEVE_TABLES, Base

    Base.metadata.create_all(conn, tables=[Base.metadata.tables[name] for name in SLEEVE_TABLES])


def _v3_login_id(conn: Connection) -> None:
    # 기존 관리자는 아이디 'admin'으로 들어온다. broker_keys 표는 migrate() 끝의 create_all이 만든다.
    have = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(users)")}
    for column in ("username VARCHAR(32) NOT NULL DEFAULT 'admin'", "totp_pending_enc TEXT", "recovery_codes TEXT NOT NULL DEFAULT '[]'"):
        if column.split()[0] not in have:  # 버전 표시 없이 새 모양으로 만든 DB도 받아 준다
            conn.exec_driver_sql(f"ALTER TABLE users ADD COLUMN {column}")


def _v4_members(conn: Connection) -> None:
    # 여러 명: 기존 관리자는 role 'admin'·사용 중으로 올라오고, 기존 세션은 모두 그 관리자(id 1)의 것이 된다.
    users = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(users)")}
    for column in ("role VARCHAR(16) NOT NULL DEFAULT 'viewer'", "active BOOLEAN NOT NULL DEFAULT 1", "note VARCHAR(60) NOT NULL DEFAULT ''",
                   "invite_hash VARCHAR(64)", "invite_expires VARCHAR(32)", "last_login_at VARCHAR(32)"):
        if column.split()[0] not in users:
            conn.exec_driver_sql(f"ALTER TABLE users ADD COLUMN {column}")
    if "role" not in users:  # v3까지는 관리자 한 명뿐이었다. 열 기본값은 권한이 적은 쪽(viewer)으로 둔다
        conn.exec_driver_sql("UPDATE users SET role = 'admin'")
    sessions = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(sessions)")}
    if sessions and "user_id" not in sessions:
        conn.exec_driver_sql("ALTER TABLE sessions ADD COLUMN user_id INTEGER NOT NULL DEFAULT 1")
    conn.exec_driver_sql("CREATE UNIQUE INDEX IF NOT EXISTS ux_users_username ON users (username)")


def _v5_deposit_equity(conn: Connection) -> None:
    have = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(deposits)")}
    if have and "equity" not in have:  # 표가 없으면 migrate() 끝의 create_all이 새 모양으로 만든다
        conn.exec_driver_sql("ALTER TABLE deposits ADD COLUMN equity FLOAT")


# v1: 2026-11-17 기준의 표 전체(버전 관리를 넣기 전에 만든 DB는 모두 이 모양이다).
# v2: 2026-11-21 내 종목 운용(바구니) 표.
# v3: 2026-11-22 로그인 아이디·복구 코드(브랜치에서는 v2였다. 두 작업을 합치며 번호를 뒤로 옮겼고, 적용 함수는
#     이미 있는 열을 건너뛰므로 그 브랜치로 만든 DB도 그대로 올라온다).
# v4: 2026-12-12 여러 명(권한·사용 여부·메모·초대 코드, 세션의 사용자).
# v5: 2026-12-24 입출금을 적을 때의 자산. 빈칸을 허용하는 열 하나라, 옛 코드로 되돌릴 때는 user_version만 4로 적으면 된다.
MIGRATIONS: tuple[Migration, ...] = (
    (2, "내 종목 운용(바구니) 표", _v2_sleeves),
    (3, "로그인 아이디·복구 코드·인증 앱 재연결", _v3_login_id),
    (4, "여러 명: 권한·초대·세션 사용자", _v4_members),
    (5, "입출금을 적을 때의 자산", _v5_deposit_equity),
)
LATEST = 5


class SchemaError(RuntimeError):
    pass


@dataclass(slots=True)
class MigrationReport:
    before: int
    after: int
    created: bool = False
    applied: list[str] = field(default_factory=list)
    backup: Path | None = None


def schema_version(conn: Connection) -> int:
    return int(conn.exec_driver_sql("PRAGMA user_version").scalar() or 0)


def _set_version(conn: Connection, version: int) -> None:
    conn.exec_driver_sql(f"PRAGMA user_version = {int(version)}")


def migrate(engine: Engine, metadata: MetaData, *, migrations: Sequence[Migration] = MIGRATIONS, latest: int = LATEST,
            backup_dir: Path | None = None) -> MigrationReport:
    numbers = [number for number, _, _ in migrations]
    if numbers != sorted(set(numbers)) or any(n <= 1 or n > latest for n in numbers) or (numbers and numbers[-1] != latest):
        raise SchemaError(f"마이그레이션 번호가 잘못됐습니다: {numbers} (LATEST={latest})")

    with engine.connect() as conn:
        version = schema_version(conn)
        has_tables = bool(inspect(conn).get_table_names())
    if version > latest:
        raise SchemaError(f"DB 스키마(v{version})가 이 코드(v{latest})보다 새것입니다. 코드를 최신으로 올리거나 맞는 백업으로 되돌리세요")

    if version == 0 and not has_tables:
        metadata.create_all(engine)
        with engine.begin() as conn:
            _set_version(conn, latest)
        return MigrationReport(before=0, after=latest, created=True)

    base = max(version, 1)
    pending = [m for m in migrations if m[0] > base]
    report = MigrationReport(before=version, after=latest)
    if pending and backup_dir is not None and is_file_db(engine):
        report.backup = backup_file(engine, backup_dir, f"pre-migrate-v{base}")
    for number, description, apply in pending:
        try:
            with engine.begin() as conn:
                apply(conn)
                _set_version(conn, number)
        except Exception as exc:
            where = f" 올리기 전 사본: {report.backup}" if report.backup else ""
            raise SchemaError(f"스키마 v{number}({description}) 적용 실패: {exc}.{where}") from exc
        report.applied.append(f"v{number}: {description}")
        log.info("스키마 v%d 적용: %s", number, description)
    # 마이그레이션 없이 더한 새 표가 있으면 만든다(기존 표는 바꾸지 않는다).
    metadata.create_all(engine)
    if version != latest:
        with engine.begin() as conn:
            _set_version(conn, latest)
    return report
