"""AI 会话历史：SQLite 持久化（纯标准库，Flask 父进程 import）。

单库多项目：`cache/ai_history.sqlite3`，按 project（figures 目录）列过滤，
对外呈现即「项目级历史」。每次操作独立连接（短事务），无跨线程共享连接。

后端重启后：启动时把所有 running 行改为 interrupted——历史里绝不出现
空记录或 unknown 状态。
"""

from __future__ import annotations

import contextlib
import functools
import json
import logging
import os
import re
import sqlite3
import time
import uuid
from pathlib import Path

from . import config, msixmigrate
from .procalive import pid_alive

LOG = logging.getLogger("tavotto.ai")

DB_PATH = config.data_dir() / "cache" / "ai_history.sqlite3"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
  id TEXT PRIMARY KEY,
  project TEXT NOT NULL,
  canvas TEXT, panel TEXT, element TEXT,
  provider TEXT NOT NULL, model TEXT, effort TEXT,
  scope TEXT, target TEXT, script TEXT,
  prompt TEXT NOT NULL,
  transcript TEXT NOT NULL DEFAULT '[]',
  diff TEXT NOT NULL DEFAULT '',
  changed INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL,
  error TEXT,
  started_ms INTEGER NOT NULL,
  ended_ms INTEGER,
  snapshot_path TEXT,
  pinned INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_sessions_project ON sessions(project, started_ms DESC);

-- 版本计数器（#1115）：单行、**不随会话行删除而回落**。若版本号取 `MAX(sessions.rev)+1`，删掉最新一行（用户删历史 / 启动清理）后
-- 新会话会复用 <= 客户端水位的 rev，错过的终态被 `changes?since=` 永久忽略。只在 `_immediate` 事务里自增。
CREATE TABLE IF NOT EXISTS ai_rev_counter (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  rev INTEGER NOT NULL
);

-- 幂等账本：**独立于用户可删的历史**。用户在任务历史里删掉一行，不能让「这条请求已经执行过」
-- 这个事实跟着消失——否则请求跨后端重启仍未确认时，查询得 404、前端放开同 id 重发、同一修改再执行一次。
-- 只存 id / 会话 id / 时间：**不存提示词**，不存脚本名。
CREATE TABLE IF NOT EXISTS ai_requests (
  project TEXT NOT NULL,
  client_request_id TEXT NOT NULL,
  session TEXT NOT NULL,
  created_ms INTEGER NOT NULL,
  PRIMARY KEY (project, client_request_id)
);

-- 助手输入框的**未发送草稿**与**待确认提交**（ADR 0132）：存后端，不存浏览器——桌面端口一变 origin 就换、
-- localStorage 整个清空，用户写了一半的指令不该因此消失。主语是 (项目, fileId[, rid])，按项目隔离。
-- 与 ai_history 同库同边界：用户本机 data_dir 下，不进项目目录、不进诊断包 / 遥测 / 日志。
CREATE TABLE IF NOT EXISTS ai_drafts (
  project TEXT NOT NULL,
  file_id TEXT NOT NULL,
  text TEXT NOT NULL,
  revision INTEGER NOT NULL,
  updated_ms INTEGER NOT NULL,
  stamp INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (project, file_id)
);
CREATE TABLE IF NOT EXISTS ai_pending (
  project TEXT NOT NULL,
  file_id TEXT NOT NULL,
  rid TEXT NOT NULL,
  text TEXT NOT NULL,
  sent TEXT NOT NULL,
  script TEXT,
  draft_stamp INTEGER,
  created_ms INTEGER NOT NULL,
  PRIMARY KEY (project, file_id, rid)
);
"""

#: 草稿 / 待确认账本：单稿上限（UTF-8 字节）、每项目份数上限、保留期
#: **指令（草稿 / 待确认提交的原文）的最大长度（UTF-8 字节），草稿与账本用同一个上限**——两个上限不一致是
#: 「快照写草稿 413、发送却照样继续」的根：账本能收的比草稿多，发出去的指令草稿却存不下、清不掉。
#: ↔ `web/src/lib/aiDraft.ts` 的同名常量严格同源（`tests/test_ai_drafts.py::test_instruction_limit_is_one_number_on_both_sides`）。
INSTRUCTION_MAX_BYTES = 20 * 1024
DRAFT_MAX_BYTES = INSTRUCTION_MAX_BYTES
PENDING_MAX_BYTES = INSTRUCTION_MAX_BYTES
DRAFT_MAX_PER_PROJECT = 30
PENDING_MAX_PER_FILE = 8
DRAFT_KEEP_DAYS = 30


class PendingLimit(ValueError):
    """这个面板未解决的待确认提交已满：**拒绝新的、不删旧的**（旧的可能正是后端已接受、等着被查询的那条，
    删了它就查不到、可能被同一条指令换新 id 再执行一遍）。调用方回 409 `ai_pending_limit`。"""

    def __init__(self, count: int):
        super().__init__(count)
        self.count = count


class DraftTooLarge(ValueError):
    """文本超过上限：调用方回 413 `ai_draft_too_large`，**不截断**（截断会让恢复出来的是一句被砍掉的指令）。"""

    def __init__(self, limit: int, stamp: int | None = None):
        super().__init__(limit)
        self.limit = limit
        #: 超限写入在服务端留了墓碑（带戳）时，那一行现在的戳；调用方原样带回，客户端据此退出「基线未知」
        self.stamp = stamp


#: 「会话还没真正结束」的 SQL 条件——**单一定义**：忙碌判定（同脚本不能再 spawn）、恢复占位的 `status=open` 查询、
#: 历史行的 final 判断都用它的同一个概念。`cancel` 只改 status、不写 ended_ms：此刻 CLI 进程组可能还在写文件、
#: changed / diff / refresh 还没算出来，所以 `cancelled` 且 `ended_ms` 为空仍算「没结束」。`interrupted` 同理：`interrupt_all()`
#: （关机 / 桌面收尾）发出终止就写 status，不等进程组退出——`ended_ms` 由 `_pump` 观察到退出后的 `record_end` 写，进程没来得及
#: 收尾就由下次启动的 `mark_interrupted_running` 按属主存活补上。之前共用数据目录的另一个服务进程不能当这份脚本空闲
OPEN_SESSION_SQL = (
    "(status = 'running' OR (status IN ('cancelled', 'interrupted') AND ended_ms IS NULL))"
)

#: running 行超过这么久还没结束就当属主已死（pid 会被复用，不能只信 pid 存活）：绝不让一条僵尸行永久锁住脚本
RUNNING_OWNER_MAX_AGE_MS = 24 * 3600 * 1000


#: `ai_requests.session` 的哨兵值：这个 (项目, rid) 被**新指令取代**（`supersedes`）——它是一个「墓碑预留」，不是真实会话。
#: 之后带这个 rid 的 run 走原子预留必然撞上唯一约束、拿到它，被明确拒绝，不 spawn。真实会话 id 是 12 位十六进制，不会与它相撞
SUPERSEDED = "~superseded"


class PendingUnresolved(Exception):
    """同一 (项目, 面板) 或同一份脚本上还有**未落定**的待确认提交（不在这次的 `supersedes` 里）：拒绝写新的一条。

    「这份脚本有没有还没落定的指令」由后端在写账本的同一个事务里判，不信客户端：任何标签页、任何时机（对账还在读、
    读失败、别的标签页刚留下一条、旧请求迟到登记）拿着过期的本地视图发新指令，都过不了这里。客户端收到后还原这些 rid、
    逐条查询（已执行的接回会话 / 没收到的由用户「重发」或「改写后再发」显式取代），之后才能发新的。
    `pendings` 是这些行本身（file / rid / text / sent / script）：客户端**照着它还原**，不再靠之后另读一次列表——那次读之前别的标签页
    可能已经确认并删掉了这一行，客户端就既看不到它、也查不了它。"""

    def __init__(self, pendings: list[dict]):
        super().__init__(len(pendings))
        self.pendings = pendings
        self.rids = [p["rid"] for p in pendings]


def _script_identity(p: str) -> str:
    """脚本路径的比较身份：统一分隔符、合并重复斜杠、去掉 `./` 前缀（不改大小写）。
    ↔ `web/src/store/aiStore.ts` 的 `scriptIdentity` 严格同源（共用用例表 `web/src/store/sameScriptCases.json`）。"""
    p = re.sub(r"/{2,}", "/", p.replace("\\", "/"))
    while p.startswith("./"):
        p = p[2:]
    return p


def _is_absolute_script(p: str) -> bool:
    return p.startswith("/") or re.match(r"^[A-Za-z]:/", p) is not None


def _sent_or_empty(raw) -> dict:
    """账本行的 `sent`（JSON）读不出来时给空对象：这一行照样挡住新提交（它没落定），只是还原时少了目标说明。"""
    try:
        v = json.loads(raw)
    except (ValueError, TypeError):
        return {}
    return v if isinstance(v, dict) else {}


def same_script(a: str, b: str) -> bool:
    """两个脚本路径是不是同一份脚本：比完整的项目相对路径；一边是绝对路径（旧数据）时，另一边必须是它的路径后缀。
    ↔ `web/src/store/aiStore.ts` 的 `sameScript` 严格同源。"""
    x, y = _script_identity(a), _script_identity(b)
    if x == y:
        return True
    xa, ya = _is_absolute_script(x), _is_absolute_script(y)
    if xa and not ya:
        return x.endswith("/" + y)
    if ya and not xa:
        return y.endswith("/" + x)
    return False


class SupersedeConflict(Exception):
    """要取代的旧 rid 已经被真实预留（旧请求其实已经到达后端并登记了）：不能再当成「没收到」取代它。"""

    def __init__(self, rid: str):
        super().__init__(rid)
        self.rid = rid


class ScriptBusy(Exception):
    """同一 (项目, 脚本) 上已有一个**属主进程还活着**的 running 会话（可能在另一个 Tavotto 服务进程里）。"""

    def __init__(self, script: str):
        super().__init__(script)
        self.script = script


def owner_alive(
    owner_pid: int | None,
    started_ms: int | None,
    now_ms: int | None = None,
    *,
    owner_token: str | None = None,
    beat_ms: int | None = None,
) -> bool:
    """这条 running 行的属主还活着吗。属主未知（NULL）/ 就是本进程（它在内存里另有判据，磁盘上的是上一实例留下的）/
    pid 已死 / 行太老 / 心跳过期（`OWNER_BEAT_DEAD_MS`，兜 pid 复用）→ False；量不了 → 保守当活着（宁可多挡一次，不让两个进程同时改同一个脚本）。
    心跳判据只对带 `owner_token` 且写过 `owner_beat_ms` 的行生效（#1113）；老行没有这两个值，按原语义。"""
    if owner_pid is None or owner_pid == os.getpid():
        return False
    now_ms = int(time.time() * 1000) if now_ms is None else now_ms
    if owner_token is not None and beat_ms is not None and now_ms - beat_ms > OWNER_BEAT_DEAD_MS:
        return False
    if started_ms is not None and now_ms - started_ms > RUNNING_OWNER_MAX_AGE_MS:
        return False
    return pid_alive(owner_pid) is not False


#: 本服务进程的**属主代际**：进程启动时随机生成一次的常量，`record_start` 把它写进会话行的 `owner_token`。
#: 「属主是谁」= (pid, token)——pid 会被复用，新进程拿不到旧进程的 token（#1113）。跨进程取消的意图、属主执行都认它，
#: **绝不按 pid 对别的进程发信号**。只在内存里，不落盘、不进日志 / 遥测 / 诊断包
OWNER_TOKEN = uuid.uuid4().hex

#: **两个阈值，各管各的**（#1113）。
#: `OWNER_BEAT_STALE_MS`：心跳超过这么久没更新 = 属主"无响应"——**只**用于 `request_cancel`：不写会悬挂的取消意图，回
#: `owner_unresponsive`；不收尾、不改行（pid 还活着，它的 CLI 可能仍在写脚本，高负载下心跳线程被饿住很常见）。值取心跳 tick 的 15 倍
OWNER_BEAT_STALE_MS = 30_000
#: `OWNER_BEAT_DEAD_MS`：pid 活着但心跳超过这么久 = 属主已死（兜 pid 复用：复用 pid 的新进程不会替我们续心跳）——忙碌判定 /
#: 启动清理 / 读路径收尾 / `final` 用的 `owner_alive` 判死阈值。只对带 token + beat 的行生效；老行沿用 pid + 24 h
OWNER_BEAT_DEAD_MS = 10 * 60 * 1000


def row_owner_alive(row, now_ms: int | None = None) -> bool:
    """一行（`sqlite3.Row` / dict）的属主还活着吗：`owner_alive` 加上心跳判据。**所有"属主死活"的调用点都走这一个**
    （忙碌判定 / 启动清理 / 读路径收尾 / `final` 判断）——两处语义不同就是第二份定义。"""
    keys = row.keys()
    return owner_alive(
        row["owner_pid"],
        row["started_ms"],
        now_ms,
        owner_token=row["owner_token"] if "owner_token" in keys else None,
        beat_ms=row["owner_beat_ms"] if "owner_beat_ms" in keys else None,
    )


#: 幂等账本的保留期；超龄才清（会话那时早已终态：启动时 running 一律转 interrupted）
REQUEST_KEEP_DAYS = 30


def _schema_statements() -> list[str]:
    """`_SCHEMA` 逐条拆开：`executescript` 会先 COMMIT 掉当前事务，放不进 `BEGIN IMMEDIATE` 里。"""
    out: list[str] = []
    buf = ""
    for line in _SCHEMA.splitlines(keepends=True):
        buf += line
        if sqlite3.complete_statement(buf):
            out.append(buf)
            buf = ""
    return out


def _apply_schema(con: sqlite3.Connection) -> None:
    for stmt in _schema_statements():
        con.execute(stmt)
    _migrate(con)


def _shape(con: sqlite3.Connection) -> tuple[set[tuple[str, str]], dict[str, set[str]]]:
    """库的形状：(对象类型, 名字) 集合 + 每张表的列名。只读，不拿写锁。"""
    objects = {
        (row[0], row[1])
        for row in con.execute(
            "SELECT type, name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'"
        )
    }
    cols = {
        name: {row[1] for row in con.execute(f"PRAGMA table_info({name})")}
        for kind, name in objects
        if kind == "table"
    }
    return objects, cols


@functools.cache
def _target_shape() -> tuple[set[tuple[str, str]], dict[str, set[str]]]:
    """全新库建好、迁移完之后应有的形状——探测「已迁移」的基准，由 `_apply_schema` 自己产生，
    以后加列 / 加索引不用另改一份清单。"""
    ref = sqlite3.connect(":memory:")
    ref.row_factory = sqlite3.Row
    try:
        _apply_schema(ref)
        return _shape(ref)
    finally:
        ref.close()


_BACKFILL_PENDING = (
    "SELECT 1 FROM sessions s WHERE s.client_request_id IS NOT NULL AND NOT EXISTS ("
    "SELECT 1 FROM ai_requests r WHERE r.project = s.project AND r.client_request_id = s.client_request_id) LIMIT 1"
)


def _needs_setup(con: sqlite3.Connection) -> bool:
    """只读探测：建表 / 补列 / 索引 / 回填有任何一项缺，就要进写事务补齐。平时（库已迁移好）返回 False，
    连接不碰写锁。"""
    want_objects, want_cols = _target_shape()
    objects, cols = _shape(con)
    if not want_objects <= objects:
        return True
    if any(not want <= cols.get(table, set()) for table, want in want_cols.items()):
        return True
    if con.execute("SELECT 1 FROM ai_rev_counter WHERE id = 1").fetchone() is None:
        return True  # 版本计数器缺那一行（升级前的库）：行不属于"形状"，单独探测
    return con.execute(_BACKFILL_PENDING).fetchone() is not None


#: 等写锁的上限（秒）。线上一次写只占锁几毫秒，10 秒远够；它是**常量不是调参口**，只给测试留缝：
#: 两个进程背靠背硬写几十次的压力用例，在 fsync 慢的 Windows runner 上整段要 5–35 秒，而 SQLite 的 busy 轮询
#: 不公平（等待者每 ≤100 ms 才醒一次，对方一个事务提交完立刻又拿走锁），被饿的一方在 10 秒到点报
#: `database is locked`——量的是 runner 磁盘快慢，不是版本号有没有撞。
BUSY_TIMEOUT_S = 10.0


def _connect(db_path: Path | None = None) -> sqlite3.Connection:
    path = db_path or DB_PATH
    if db_path is None and not path.exists():
        # 新建之前先把 MSIX 私有区里的旧历史补回来：库一旦被新建，迁移的「只补缺」就永远跳过它（#1574 善后）
        msixmigrate.adopt_sqlite("cache", "ai_history.sqlite3")
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, timeout=BUSY_TIMEOUT_S)
    con.row_factory = sqlite3.Row
    if _needs_setup(con):
        # 建表 + 迁移整个放进一个 `BEGIN IMMEDIATE`：开头就拿写锁，busy handler 才会等 timeout。
        # 延迟事务里「先读后写」的升级遇到别的连接持锁时，SQLite 为避免死锁**立即**返回 SQLITE_BUSY、不调 busy handler，
        # timeout=10 形同虚设（Windows CI 上多线程首次打开新库的 `database is locked`）。
        # 迁移也不会把写锁留给调用方：事务提交后这条连接不占锁，需要原子性的写入者自己用 `_immediate`
        con.isolation_level = None
        try:
            con.execute("BEGIN IMMEDIATE")
            try:
                _apply_schema(con)
            except BaseException:
                con.execute("ROLLBACK")
                raise
            con.execute("COMMIT")
        except BaseException:
            con.close()
            raise
        con.isolation_level = ""
    return con


#: 建表之后追加的列（列名 → 类型）。老库没有这些列，`ALTER TABLE` 补上；
#: 新库 `_SCHEMA` 里没写它们也没关系——判据是「表里有没有」，不是版本号。
_ADDED_COLUMNS = {
    # Session 22：AI 改完代码之后统一刷新的结局（JSON），与 `changed` 分开记：
    # 代码改成了、刷新没成，是两件事，不能合成一个「成功」。
    "refresh": "TEXT",
    # 前端点「发送」时生成的请求 id（UUID）：同一条 AI 修改被无意重发时据此去重。
    # 老库、老前端（不带 id）为 NULL，不参与唯一约束。
    "client_request_id": "TEXT",
    # 登记这个会话的**服务进程**的 pid：两个 Tavotto 进程共用同一数据目录时，靠它判「同一脚本上的 running 会话属主是否还活着」
    # （进程内的 SESSIONS / 脚本锁管不到对方）。老行为 NULL = 属主未知，不算忙。
    "owner_pid": "INTEGER",
    # TAF 任务（ADR 0138，`engine/ai_tasks.py`）：一个任务就是一条会话，任务事实是这几列——不另建表、不另建库。
    # 老行 / 旧 AI 路径登记的会话全为 NULL（= 不是 TAF 任务）。`phase` 只在任务进行中有值（非终态阶段），
    # 结束时清空；`outcome` 与 `status` 分开记：Agent 正常退出 ≠ 任务完成 ≠ 验证通过。
    "task_type": "TEXT",
    "phase": "TEXT",
    "outcome": "TEXT",
    # 任务结果的验证段（JSON：`{figure: {...}, persistence: {...}}`，四态取 `rendercore.inspector.VERDICTS`）
    "verification": "TEXT",
    # 冻结的 TaskEnvelope（JSON，**不含** `user_intent`——原话已经在 `prompt` 列，不存第二份）
    "envelope": "TEXT",
    # NeedsInput 之后用户的回答是一个新任务：指回上一个任务
    "parent_task_id": "TEXT",
    "budget_used": "TEXT",
    # 跨进程取消（#1113）：`owner_token` 是登记它的服务进程的属主代际（`OWNER_TOKEN`），`owner_beat_ms` 是属主最近一次心跳。
    # `cancel_requested_ms` / `cancel_token` 是别的进程写的**取消意图**（`cancel_token` = 写意图时观察到的 owner_token，
    # 属主只执行 token 与自己相同的意图）；`cancel_result` 是属主执行后的结果（ok / refused_committing / gone）。
    # 老行全 NULL = 没有 token 的旧属主，沿用 pid 存活判据；不另建表、不动 user_version。
    "owner_token": "TEXT",
    "owner_beat_ms": "INTEGER",
    "cancel_requested_ms": "INTEGER",
    "cancel_token": "TEXT",
    "cancel_result": "TEXT",
    # 版本（#1115）：每条对外可见的写（登记 / 状态 / 阶段 / 终态 / 取消意图 / 收尾）在**同一个写事务里**取 `ai_rev_counter` 自增后的值（不取 `MAX(rev)`：删掉最新行不能让版本号回落），
    # 跨进程严格递增、无撞号。客户端凭水位 `GET /api/ai/sessions/changes?since=` 对账错过的终态。老行 NULL = 纪元之前（不出现在增量里）。
    "rev": "INTEGER",
    # 用户附了几张参考图（ADR 0175）：只存张数，图片本身不进库。老行 / 没附图的行为 NULL
    "attachment_count": "INTEGER",
    # 修改方案卡的脚本修改（ADR 0206 PR 6）：Agent 只在候选里改、没写用户脚本的会话。库里照记（审计），
    # 但历史列表与对账接口（`list_sessions` / `changes_since`）不列它——它不是用户对话里的一轮。老行 NULL = 否
    "plan_only": "INTEGER",
    # 内置改图助手这一轮写过排版文件（脚本可以一行没动）：任务历史据此不说「没有改动」。老行 NULL = 否
    "layout_written": "INTEGER",
    # 同上：这一轮改了脚本的运行参数且没撤掉。老行 NULL = 否
    "run_settings_written": "INTEGER",
    # 内置改图助手这一轮导出过的文件（文件夹、文件名、检查问题数）：重开对话仍说得出导出了什么、在哪里。老行 / 没导出 = NULL
    "exports": "TEXT",
    # 经确认卡做成了的对外动作与写环境变量（`review_shared` 等的 JSON 列表）。老行 / 没有 = NULL
    "outward": "TEXT",
}


def _next_rev(con: sqlite3.Connection) -> int:
    """下一个版本号：自增 `ai_rev_counter`（只能在 `_immediate` 事务里调——写锁已持有，跨进程严格递增）。"""
    con.execute("UPDATE ai_rev_counter SET rev = rev + 1 WHERE id = 1")
    return con.execute("SELECT rev FROM ai_rev_counter WHERE id = 1").fetchone()[0]


def _stamp(con: sqlite3.Connection, sid: str) -> None:
    """给 `sid` 这一行盖上新的版本号（与改动它的那条 UPDATE 在同一个写事务里）。"""
    con.execute("UPDATE sessions SET rev=? WHERE id=?", (_next_rev(con), sid))


#: TAF 任务那几列里存 JSON 的：读出时解码，读不出来给 None（同 `refresh`）
_TASK_JSON_COLUMNS = ("verification", "envelope", "budget_used", "exports", "outward")

#: (project, client_request_id) 唯一：部分索引，NULL 不算。建在 `_migrate` 里（列补上之后），
#: 老库同样走这条路——判据是「索引有没有」，不是版本号。
_REQUEST_INDEX = (
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_sessions_request ON sessions(project, client_request_id) "
    "WHERE client_request_id IS NOT NULL"
)


def _add_column(con: sqlite3.Connection, ddl: str) -> None:
    """补列。两个连接（两个服务进程，或同一进程的两个线程）同时迁移同一个库时，「先查有没有再 ALTER」不是原子的：
    后到的那个会撞上 `duplicate column name`——列已经被对方补上了，这正是我们要的结果，吞掉；别的错照抛。"""
    try:
        con.execute(ddl)
    except sqlite3.OperationalError as exc:
        if "duplicate column name" not in str(exc):
            raise


def _migrate(con: sqlite3.Connection) -> None:
    have = {row["name"] for row in con.execute("PRAGMA table_info(sessions)")}
    for name, kind in _ADDED_COLUMNS.items():
        if name not in have:
            _add_column(con, f"ALTER TABLE sessions ADD COLUMN {name} {kind}")
    con.execute(_REQUEST_INDEX)
    con.execute("CREATE INDEX IF NOT EXISTS idx_sessions_rev ON sessions(rev)")
    # 版本计数器从现有最大版本起算（升级前没有计数器行；`OR IGNORE` 对并发迁移幂等）。在 `_connect` 的外层写事务里执行
    con.execute(
        "INSERT OR IGNORE INTO ai_rev_counter (id, rev) SELECT 1, COALESCE(MAX(rev), 0) FROM sessions"
    )
    # 草稿写入戳：旧表没有，补列（见 `put_draft` 的「旧戳不覆盖新戳」）
    if "stamp" not in {row["name"] for row in con.execute("PRAGMA table_info(ai_drafts)")}:
        _add_column(con, "ALTER TABLE ai_drafts ADD COLUMN stamp INTEGER NOT NULL DEFAULT 0")
    # 待确认账本按**脚本**也要查得到（发起它的面板可能已被删 / 换图）：`script` 是后补的列
    pend_cols = {row["name"] for row in con.execute("PRAGMA table_info(ai_pending)")}
    if "script" not in pend_cols:
        _add_column(con, "ALTER TABLE ai_pending ADD COLUMN script TEXT")
    # 提交时草稿的写入戳：确认之后「草稿在提交之后没被改过」按它判，不按文本比（trim / 规范化的差异无关）
    if "draft_stamp" not in pend_cols:
        _add_column(con, "ALTER TABLE ai_pending ADD COLUMN draft_stamp INTEGER")
    # 老库 / 本改动之前登记的会话：账本补齐（幂等）
    con.execute(
        "INSERT OR IGNORE INTO ai_requests (project, client_request_id, session, created_ms) "
        "SELECT project, client_request_id, id, started_ms FROM sessions "
        "WHERE client_request_id IS NOT NULL"
    )


#: 收尾类写库遇到别的连接占着锁时的重试间隔（秒）。每次尝试本身已经等过 `BUSY_TIMEOUT_S`
BUSY_RETRY_DELAYS_S = (0.2, 0.8)


def is_busy(exc: BaseException) -> bool:
    """这次写失败是不是「别的连接占着锁」（SQLITE_BUSY / SQLITE_LOCKED）：只有它值得重试。
    按消息判：`sqlite_errorcode` 要 Python 3.11。"""
    return isinstance(exc, sqlite3.OperationalError) and any(
        w in str(exc) for w in ("locked", "busy")
    )


def retry_busy(write):
    """执行 `write()`，锁忙时按 `BUSY_RETRY_DELAYS_S` 有界重试；重试用完或别的错误照原样抛给调用方。"""
    for delay in BUSY_RETRY_DELAYS_S:
        try:
            return write()
        except sqlite3.OperationalError as exc:
            if not is_busy(exc):
                raise
            time.sleep(delay)
    return write()


#: 终态因为锁忙没记进历史库的会话：sid → 补记动作。属主心跳线程补（`flush_unrecorded_ends`）。
#: 不补的话那一行一直开着：任务历史停在「进行中」、别的进程认为脚本忙、增量对账（#1115）看不到结束
UNRECORDED_ENDS: dict = {}
#: sid → `record_end` 因锁忙没写成的那些列。锁着的库仍可读，读到的还是旧行，所以各读出口叠上它（`_with_pending`）；
#: **只在 sid 还挂在 `UNRECORDED_ENDS` 时生效**（补记成功或放弃之后以库为准）。
_END_COLUMNS: dict = {}
#: 有终态留待补记时调用（`ai_bridge` 挂上起心跳线程）；没人挂 = 没有补记的驱动
on_end_deferred = None


def record_end_or_defer(sid: str, write) -> BaseException | None:
    """写终态（`write` = 一次 `record_end`，结束时刻已定死在里面）：锁忙有界重试；仍不成**不抛**——结局已经发生，
    记账失败不能把它改掉。因锁忙没记上的留给心跳线程补记。回失败原因（记上了回 None）。"""
    try:
        retry_busy(write)
    except (sqlite3.Error, OSError) as exc:
        LOG.error("AI 会话终态没能写进历史库（session %s）: %s", sid, exc)
        if is_busy(exc):
            UNRECORDED_ENDS[sid] = write
            if on_end_deferred is not None:
                on_end_deferred()
        return exc
    return None


def flush_unrecorded_ends() -> None:
    """补记没落库的终态，每个试一次；还锁着就整轮作罢，下个 tick 再来（不拖住心跳）。"""
    for sid, write in list(UNRECORDED_ENDS.items()):
        try:
            write()
        except (sqlite3.Error, OSError) as exc:
            if is_busy(exc):
                LOG.warning("AI 会话终态仍未能补记（session %s）: %s", sid, exc)
                return
            LOG.error("AI 会话终态补记失败，放弃（session %s）: %s", sid, exc)
        else:
            LOG.info("AI 会话终态已补记（session %s）", sid)
        UNRECORDED_ENDS.pop(sid, None)
        _END_COLUMNS.pop(sid, None)


def _pending_ids() -> list[str]:
    return [sid for sid in list(UNRECORDED_ENDS) if sid in _END_COLUMNS]


def _with_pending(row: dict) -> dict:
    """库里的原始行叠上还没补记的终态列（只覆盖这次查询选出来的列）。"""
    sid = row.get("id")
    if sid in UNRECORDED_ENDS:
        row.update({k: v for k, v in _END_COLUMNS.get(sid, {}).items() if k in row})
    return row


@contextlib.contextmanager
def _immediate(db_path: Path | None = None):
    """`BEGIN IMMEDIATE` 事务：开始就拿库的写锁，**跨进程**互斥（两个 Tavotto 服务进程共用同一个数据目录时，
    进程内的锁管不到对方）。正常退出提交，异常回滚。"""
    con = _connect(db_path)
    con.isolation_level = None  # 手动事务
    try:
        con.execute("BEGIN IMMEDIATE")
        try:
            yield con
        except BaseException:
            con.execute("ROLLBACK")
            raise
        else:
            con.execute("COMMIT")
    finally:
        con.close()


def _reserve(con: sqlite3.Connection, project: str, rid: str, sid: str) -> tuple[bool, str]:
    """在已开的事务里预留 (项目, 请求 id)：**普通 INSERT**（不加 OR IGNORE / OR REPLACE），唯一约束冲突 = 别人已预留，
    读出既有会话 id。回 `(是否是本次预留的, 会话 id)`。"""
    try:
        con.execute(
            "INSERT INTO ai_requests (project, client_request_id, session, created_ms) VALUES (?,?,?,?)",
            (project, rid, sid, int(time.time() * 1000)),
        )
    except sqlite3.IntegrityError:
        row = con.execute(
            "SELECT session FROM ai_requests WHERE project=? AND client_request_id=?",
            (project, rid),
        ).fetchone()
        return False, row["session"]
    return True, sid


def reserve_request(
    project: str, client_request_id: str, sid: str, db_path: Path | None = None
) -> tuple[bool, str]:
    """**跨进程原子**地预留请求：恰好一个调用者拿到 `(True, sid)`，其余拿到 `(False, 既有会话 id)`。
    必须在启动 CLI **之前**完成（`record_start` 在同一个事务里先预留再写会话行，就是这一步）。"""
    with _immediate(db_path) as con:
        return _reserve(con, project, client_request_id, sid)


def record_start(sess: dict, db_path: Path | None = None) -> tuple[bool, str]:
    """登记一个新会话。带请求 id 时先**原子预留**（见 `reserve_request`）：已被别的调用者（含另一个进程）预留 →
    **不写会话行**，回 `(False, 既有会话 id)`，调用方不得 spawn。预留与会话行在同一个事务里，崩溃不会留下
    「账本有、会话无」的半条记录。会话行用普通 INSERT（sid 唯一），不再顶替同请求 id 的行。"""
    rid = sess.get("client_request_id")
    owner_pid = sess.get("owner_pid", os.getpid())
    # 登记者就是本进程才带本进程的属主代际；调用方替别的进程登记（`owner_pid` 不是自己）时不冒充它的 token
    owner_token = sess.get("owner_token", OWNER_TOKEN if owner_pid == os.getpid() else None)
    now_ms = int(time.time() * 1000)
    with _immediate(db_path) as con:
        if rid:
            reserved, existing = _reserve(con, sess.get("project", ""), rid, sess["id"])
            if not reserved:
                return False, existing
        # **同一事务里**认领脚本：别的进程里属主还活着的 running 会话在同一 (项目, 脚本) 上 → 拒绝（回滚，连同上面的预留）。
        # 不能只靠进程内的脚本锁：两个服务进程用不同 rid 改同一个用户脚本时它管不到对方
        if sess.get("script"):
            for other in con.execute(
                f"SELECT owner_pid, started_ms, owner_token, owner_beat_ms FROM sessions "
                f"WHERE project=? AND script=? AND {OPEN_SESSION_SQL}",
                (sess.get("project", ""), sess["script"]),
            ):
                if row_owner_alive(other):
                    raise ScriptBusy(sess["script"])
        con.execute(
            """INSERT INTO sessions
               (id, project, canvas, panel, element, provider, model, effort,
                scope, target, script, prompt, status, started_ms, snapshot_path,
                client_request_id, owner_pid, task_type, phase, envelope, parent_task_id,
                owner_token, owner_beat_ms, rev)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,NULL)""",
            (
                sess["id"],
                sess.get("project", ""),
                sess.get("canvas"),
                sess.get("panel"),
                sess.get("element"),
                sess["provider"],
                sess.get("model"),
                sess.get("effort"),
                sess.get("scope"),
                sess.get("target"),
                sess.get("script"),
                sess.get("prompt", ""),
                "running",
                now_ms,
                sess.get("snapshot_path"),
                sess.get("client_request_id"),
                owner_pid,
                sess.get("task_type"),
                sess.get("phase"),
                None
                if sess.get("envelope") is None
                else json.dumps(sess["envelope"], ensure_ascii=False),
                sess.get("parent_task_id"),
                owner_token,
                now_ms if owner_token is not None else None,
            ),
        )
        if sess.get("plan_only"):
            con.execute("UPDATE sessions SET plan_only=1 WHERE id=?", (sess["id"],))
        if sess.get("attachment_count"):
            con.execute(
                "UPDATE sessions SET attachment_count=? WHERE id=?",
                (int(sess["attachment_count"]), sess["id"]),
            )
        _stamp(con, sess["id"])
    return True, sess["id"]


def record_end(
    sid: str,
    status: str,
    diff: str = "",
    changed: bool = False,
    error: str | None = None,
    transcript: list | None = None,
    db_path: Path | None = None,
    refresh: dict | None = None,
    task_result: dict | None = None,
    layout_written: bool = False,
    run_settings_written: bool = False,
    exports: list | None = None,
    outward: list | None = None,
    ended_ms: int | None = None,
) -> int | None:
    """会话终态落库，回这一行的新版本号 `rev`（行不存在 = None）。`task_result`（TAF 任务）：`{outcome, verification, budget_used}` 与终态字段**同一条 UPDATE**
    写入、`phase` 同时清空——崩溃不会留下「status 已终态、outcome 还空着」的半条记录。"""
    task = task_result or {}

    def dumps(value) -> str | None:
        return None if value is None else json.dumps(value, ensure_ascii=False)

    columns = {
        "status": status,
        "diff": diff,
        "changed": int(bool(changed)),
        "error": error,
        "transcript": json.dumps(transcript or [], ensure_ascii=False),
        "ended_ms": ended_ms or int(time.time() * 1000),  # 补记时传真实结束时刻
        "refresh": dumps(refresh),
        "layout_written": int(layout_written),
        "run_settings_written": int(run_settings_written),
        "exports": dumps(exports or None),
        "outward": json.dumps(outward) if outward else None,
    }
    # 任务结局：没给的列保持原值；给了 `task_result` 才清 `phase`
    for key in ("outcome", "verification", "budget_used"):
        if task.get(key) is not None:
            columns[key] = task[key] if key == "outcome" else dumps(task[key])
    if task_result is not None:
        columns["phase"] = None
    try:
        rev = _write_end(sid, columns, db_path)
    except sqlite3.Error as exc:
        if is_busy(exc):
            _END_COLUMNS[sid] = columns
        raise
    _END_COLUMNS.pop(sid, None)
    return rev


def _write_end(sid: str, columns: dict, db_path: Path | None) -> int | None:
    with _immediate(db_path) as con:
        con.execute(
            f"UPDATE sessions SET {', '.join(f'{k}=?' for k in columns)} WHERE id=?",
            (*columns.values(), sid),
        )
        row = con.execute("SELECT 1 FROM sessions WHERE id=?", (sid,)).fetchone()
        if row is None:
            return None
        _stamp(con, sid)
        return con.execute("SELECT rev FROM sessions WHERE id=?", (sid,)).fetchone()["rev"]


def record_task_phase(sid: str, phase: str, db_path: Path | None = None) -> bool:
    """TAF 任务推进到一个非终态阶段。**只改还在跑的行**（`status='running'`）：已取消 / 已中断的任务不会被一次迟到的
    阶段推进改回「进行中」的样子。回值：这一行确实被推进了。"""
    with _immediate(db_path) as con:
        moved = (
            con.execute(
                "UPDATE sessions SET phase=? WHERE id=? AND status='running'", (phase, sid)
            ).rowcount
            > 0
        )
        if moved:
            _stamp(con, sid)
        return moved


def set_outward(sid: str, outward: list, db_path: Path | None = None) -> None:
    """对外动作一做成（或撤掉）就落库，不等终态：进程中途没了，这一行收尾成 interrupted 后仍带着它。"""
    with _immediate(db_path) as con:
        value = json.dumps(outward) if outward else None
        if con.execute("UPDATE sessions SET outward=? WHERE id=?", (value, sid)).rowcount:
            _stamp(con, sid)


def update_status(sid: str, status: str, db_path: Path | None = None) -> None:
    if (
        sid in _END_COLUMNS
    ):  # 终态还没补记时又改了状态（撤销）：叠加给读者的那份跟着走，写不写得成都一样
        _END_COLUMNS[sid]["status"] = status
    with _immediate(db_path) as con:
        if con.execute("UPDATE sessions SET status=? WHERE id=?", (status, sid)).rowcount:
            _stamp(con, sid)


#: 补回旧历史（`merge_legacy`）只合并这两张表：会话是用户的历史；`ai_requests` 是「这条请求执行过」的幂等账本，
#: 漏了它，旧请求在新库里查不到、可能被再执行一次。草稿 / 待确认是短命状态（30 天就清），补回来反而会把用户
#: 在新库里清掉的草稿救活，所以不碰；`ai_rev_counter` 用新库自己的。
LEGACY_MERGE_TABLES = ("sessions", "ai_requests")


def merge_legacy(snapshot: Path, db_path: Path, deadline: float, project: str | None = None) -> int:
    """把旧库快照 `snapshot`（调用方用备份接口取的一致副本，**不是**旧库本身）里新库没有的行按主键补进 `db_path`。

    - 只补缺（`INSERT OR IGNORE`），按两边列的交集插：旧库可能是老 schema，少的列走新库默认值；
    - 补进来的会话**重新取版本号**（`ai_rev_counter` 自增），否则 `changes?since=` 的客户端水位已经越过旧 rev、永远看不到它们；
    - 补进来的未结束行（`OPEN_SESSION_SQL`）当场收尾成 interrupted / 补 `ended_ms`：属主是旧安装的进程，早就不在了；
    - 整个合并一个 `BEGIN IMMEDIATE` 事务，中途到点（进度回调）或出错就整体回滚，下次再来——不会留下半合并的库。
    到点抛 `TimeoutError`；回补进来的会话数。
    """
    con = _connect(db_path)
    con.isolation_level = None
    try:
        con.execute("ATTACH DATABASE ? AS legacy", (str(snapshot),))  # ATTACH 不能在事务里
        con.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 1000)
        try:
            con.execute("BEGIN IMMEDIATE")
            try:
                imported = _merge_legacy_tables(con, project)
            except BaseException:
                con.execute("ROLLBACK")
                raise
            con.execute("COMMIT")
        except sqlite3.OperationalError as e:
            if time.monotonic() > deadline:
                raise TimeoutError("legacy history merge ran out of time") from e
            raise
        finally:
            con.set_progress_handler(None, 0)
        return imported
    finally:
        with contextlib.suppress(sqlite3.Error):
            con.execute("DETACH DATABASE legacy")
        con.close()


def _merge_legacy_tables(con: sqlite3.Connection, project: str | None = None) -> int:
    legacy = {r[0] for r in con.execute("SELECT name FROM legacy.sqlite_master WHERE type='table'")}

    def shared_cols(table: str, skip: tuple[str, ...] = ()) -> str:
        mine = [r[1] for r in con.execute(f"PRAGMA main.table_info({table})")]
        theirs = {r[1] for r in con.execute(f"PRAGMA legacy.table_info({table})")}
        return ", ".join(f'"{c}"' for c in mine if c in theirs and c not in skip)

    imported = 0
    if "sessions" in legacy:
        # 本机仅记已处理的旧会话 ID；和插入同事务，重试时不能把用户删掉的会话从任一旧包补回来。
        con.execute(
            "CREATE TABLE IF NOT EXISTS main.msix_history_seen (id TEXT PRIMARY KEY NOT NULL)"
        )
        missing = "id NOT IN (SELECT id FROM main.sessions)"
        if project is None:  # 只有后台重试跳过已处理的会话；手动确认允许找回本项目里删过的会话
            missing += " AND id NOT IN (SELECT id FROM main.msix_history_seen)"
        cols = shared_cols("sessions", skip=("rev",))
        # `project` 给了就只补这个项目（手动找回）；None = 整库（后台待补合并）
        only = " AND project = ?" if project is not None else ""
        args = (project,) if project is not None else ()
        new_ids = [
            r[0]
            for r in con.execute(
                f"SELECT id FROM legacy.sessions WHERE {missing}{only} ORDER BY started_ms",
                args,
            )
        ]
        con.execute(
            f"INSERT OR IGNORE INTO main.sessions ({cols}) SELECT {cols} FROM legacy.sessions "
            f"WHERE {missing}{only}",
            args,
        )
        con.execute(
            "INSERT OR IGNORE INTO main.msix_history_seen (id) SELECT id FROM legacy.sessions"
            + (" WHERE project = ?" if project is not None else ""),
            args,
        )
        for sid in new_ids:
            con.execute(
                f"UPDATE main.sessions SET status = CASE WHEN status = 'running' THEN 'interrupted' ELSE status END, "
                f"ended_ms = COALESCE(ended_ms, started_ms) WHERE id = ? AND {OPEN_SESSION_SQL}",
                (sid,),
            )
            _stamp(con, sid)
        imported = len(new_ids)
    if "ai_requests" in legacy:
        cols = shared_cols("ai_requests")
        con.execute(
            f"INSERT OR IGNORE INTO main.ai_requests ({cols}) SELECT {cols} FROM legacy.ai_requests"
            + (" WHERE project = ?" if project is not None else ""),
            (project,) if project is not None else (),
        )
    return imported


def _ro_uri(path: Path) -> str:
    return f"{path.resolve().as_uri()}?mode=ro"


def count_legacy_gap(legacy: Path, db_path: Path | None, deadline: float) -> dict[str, int]:
    """旧库 `legacy` 有多少会话 / 请求账本，其中多少在 `db_path`（None = 新库还没建）里没有。两边都只读打开，不写、不建文件。

    「没有」按主键数（会话 id；账本 project + client_request_id）。到点抛 `TimeoutError`。
    """
    con = sqlite3.connect(_ro_uri(legacy), uri=True, timeout=1.0)
    try:
        con.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 1000)
        try:
            if db_path is not None:
                con.execute("ATTACH DATABASE ? AS cur", (_ro_uri(db_path),))
            theirs = {
                r[0] for r in con.execute("SELECT name FROM main.sqlite_master WHERE type='table'")
            }
            mine = (
                {r[0] for r in con.execute("SELECT name FROM cur.sqlite_master WHERE type='table'")}
                if db_path is not None
                else set()
            )
            out = {
                "legacy_sessions": 0,
                "missing_sessions": 0,
                "legacy_requests": 0,
                "missing_requests": 0,
            }
            if "sessions" in theirs:
                out["legacy_sessions"] = con.execute(
                    "SELECT COUNT(*) FROM main.sessions"
                ).fetchone()[0]
                out["missing_sessions"] = (
                    con.execute(
                        "SELECT COUNT(*) FROM main.sessions WHERE id NOT IN (SELECT id FROM cur.sessions)"
                    ).fetchone()[0]
                    if "sessions" in mine
                    else out["legacy_sessions"]
                )
            if "ai_requests" in theirs:
                out["legacy_requests"] = con.execute(
                    "SELECT COUNT(*) FROM main.ai_requests"
                ).fetchone()[0]
                out["missing_requests"] = (
                    con.execute(
                        "SELECT COUNT(*) FROM main.ai_requests AS o WHERE NOT EXISTS (SELECT 1 FROM cur.ai_requests AS n "
                        "WHERE n.project = o.project AND n.client_request_id = o.client_request_id)"
                    ).fetchone()[0]
                    if "ai_requests" in mine
                    else out["legacy_requests"]
                )
            return out
        except sqlite3.OperationalError as e:
            if time.monotonic() > deadline:
                raise TimeoutError("legacy history count ran out of time") from e
            raise
    finally:
        con.close()


LEGACY_REL = "cache/ai_history.sqlite3"


def legacy_missing_count(project: str, db_path: Path | None = None, budget_s: float = 2.0) -> int:
    """这个项目在旧安装位置（MSIX 包私有区）有、真实库里没有的会话条数——所有旧包取并集，和「找回」能补回的一致。

    给任务历史底部那一行（#2282 补救 B）。只读两边；到点、坏库、没有旧库都回 0：数不出来就不出那一行，不报错。
    """
    paths = msixmigrate.legacy_sqlite_paths(LEGACY_REL)
    if not paths:
        return 0
    target = db_path or DB_PATH
    deadline = time.monotonic() + budget_s
    have: set[str] = set()
    if target.is_file():
        try:
            con = sqlite3.connect(_ro_uri(target), uri=True, timeout=1.0)
            try:
                have = {
                    r[0]
                    for r in con.execute("SELECT id FROM sessions WHERE project = ?", (project,))
                }
            finally:
                con.close()
        except sqlite3.Error:
            return 0
    missing: set[str] = set()
    for legacy in paths:
        if time.monotonic() > deadline:
            break
        try:
            con = sqlite3.connect(_ro_uri(legacy), uri=True, timeout=1.0)
            try:
                con.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 1000)
                missing |= {
                    r[0]
                    for r in con.execute("SELECT id FROM sessions WHERE project = ?", (project,))
                } - have
            finally:
                con.close()
        except (sqlite3.Error, OSError):
            continue
    return len(missing)


def restore_legacy(project: str) -> str:
    """把旧安装位置里**这个项目**的历史补回真实库（用户在任务历史里点「找回」）。见 `msixmigrate.restore_legacy`。"""
    return msixmigrate.restore_legacy(LEGACY_REL, project)


# 登记给 MSIX 迁移的「待补旧历史」合并（它不能反过来 import 本模块：会成环）。经 lambda 在调用时取全局名，测试 monkeypatch 才生效。
msixmigrate.register_sqlite_merger(
    "cache/ai_history.sqlite3",
    lambda snapshot, target, deadline, project=None: merge_legacy(
        snapshot, target, deadline, project
    ),
)
msixmigrate.register_sqlite_gap_counter(
    "cache/ai_history.sqlite3",
    lambda legacy, target, deadline: count_legacy_gap(legacy, target, deadline),
)


def mark_interrupted_running(db_path: Path | None = None) -> int:
    """启动时调用：上个进程留下的「还没结束」的会话收尾。**只动属主已死的**（`owner_alive`）：共用同一数据目录的
    另一个服务进程里仍在跑的会话不能被这次启动动掉（否则它的脚本被当成空闲、再被另一个进程改写）。
    属主未知（老行）/ 就是本进程的旧实例 / pid 已死 / 行太老 → 动。
    谓词与 `OPEN_SESSION_SQL` 一致：`running` 转为 `interrupted` 并写 `ended_ms`；已取消 / 已中断但 `_pump` 还没收尾的
    （`cancelled` / `interrupted` 且 `ended_ms` 为空，进程随即死掉）**保持原状态**，只补上 `ended_ms`——否则这些行永远开着、
    永远占着脚本的忙碌判定。回值是被转为 interrupted 的行数。"""
    with (
        _immediate(db_path) as con
    ):  # 读出死的 → 逐个标：同一个事务，期间别的进程把某行 record_end 了也不会被我们改回 interrupted
        return _close_dead_owner_rows(con, int(time.time() * 1000))


def _is_own_row(r) -> bool:
    """这一行是**本进程这一代**登记的吗（读路径不收：已 `record_start`、尚未进 `SESSIONS` 的窗口里它还活着）。
    带 token 的行认 token——同 pid 但 token 不同是 pid 被复用的新进程，旧行属于已死的上一代；没 token 的老行认 pid。"""
    token = r["owner_token"] if "owner_token" in r.keys() else None
    if token is not None:
        return token == OWNER_TOKEN
    return r["owner_pid"] == os.getpid()


def _close_dead_owner_rows(
    con: sqlite3.Connection, now: int, *, project: str | None = None, skip_own_pid: bool = False
) -> int:
    """把 `OPEN_SESSION_SQL` 里属主已死的行收尾（须在 `_immediate` 事务里调）。启动清理与读路径收尾共用这一个判据。
    `skip_own_pid`：`owner_alive` 对本进程 pid 回 False（那是给启动清理用的：磁盘上本进程 pid 的行是上一实例留下的），
    读路径上本进程的行可能正处在「已 `record_start`、尚未进 `SESSIONS`」的窗口，不能收——读路径一律置 True。"""
    sql = (
        "SELECT id, status, owner_pid, started_ms, owner_token, owner_beat_ms, cancel_requested_ms "
        f"FROM sessions WHERE {OPEN_SESSION_SQL}"
    )
    args: tuple = ()
    if project is not None:
        sql += " AND project=?"
        args = (project,)
    interrupted = 0
    # `OPEN_SESSION_SQL` 已含 `interrupt_all`（/api/shutdown）写了 interrupted 却没来得及写 `ended_ms` 进程就退出的行——补上结束时刻
    for r in con.execute(sql, args).fetchall():
        if skip_own_pid and _is_own_row(r):
            continue
        if row_owner_alive(r, now):
            continue
        if r["status"] == "running" and r["cancel_requested_ms"] is not None:
            # 别的进程已经为它写了取消意图、属主还没来得及执行就死了：用户要的结局是「取消」，不是「中断」
            con.execute(
                "UPDATE sessions SET status='cancelled', ended_ms=?, phase=NULL, cancel_result='owner_gone' WHERE id=?",
                (now, r["id"]),
            )
        elif r["status"] == "running":
            con.execute(
                "UPDATE sessions SET status='interrupted', ended_ms=?, phase=NULL WHERE id=?",
                (now, r["id"]),
            )
            interrupted += 1
        else:
            con.execute(
                "UPDATE sessions SET ended_ms=?, phase=NULL WHERE id=?",
                (now, r["id"]),
            )
        _stamp(con, r["id"])
    return interrupted


def reap_dead_owners(project: str | None = None, db_path: Path | None = None) -> int:
    """读路径上的收尾（#1113 的一半）：open 行的属主进程已死，任何进程在列 open / 取详情时就把它收掉，不必等重启。
    先**无写锁探测**，没有死属主就不拿写锁（列表轮询不该每次抢写锁）；有才 `_immediate` 持锁重读再收（幂等：两个进程同时收
    不会互相改回）。**不收本进程的行**（见 `_close_dead_owner_rows`）。回值是被转为 interrupted 的行数。"""
    now = int(time.time() * 1000)
    sql = f"SELECT owner_pid, started_ms, owner_token, owner_beat_ms FROM sessions WHERE {OPEN_SESSION_SQL}"
    args: tuple = ()
    if project is not None:
        sql += " AND project=?"
        args = (project,)
    with contextlib.closing(_connect(db_path)) as con:
        rows = con.execute(sql, args).fetchall()
    if not any(not _is_own_row(r) and not row_owner_alive(r, now) for r in rows):
        return 0
    with _immediate(db_path) as con:
        return _close_dead_owner_rows(con, now, project=project, skip_own_pid=True)


def owner_tick(token: str | None = None, db_path: Path | None = None) -> list[str]:
    """属主进程的一次心跳 + 取消意图收取（#1113）：对 `token`（默认本进程的 `OWNER_TOKEN`）名下**还没结束**的行写
    `owner_beat_ms`，并回其中带**有效取消意图**的 sid——意图有效 = 行仍 `running`、`cancel_token` 等于这个 token、
    `cancel_result` 还没写。名下没有 open 行就不拿写锁（空闲进程每 tick 只读一次）。"""
    token = OWNER_TOKEN if token is None else token
    with contextlib.closing(_connect(db_path)) as con:
        rows = con.execute(
            f"SELECT id, status, cancel_requested_ms, cancel_token, cancel_result FROM sessions "
            f"WHERE owner_token=? AND {OPEN_SESSION_SQL}",
            (token,),
        ).fetchall()
        if not rows:
            return []
        con.execute(
            f"UPDATE sessions SET owner_beat_ms=? WHERE owner_token=? AND {OPEN_SESSION_SQL}",
            (int(time.time() * 1000), token),
        )
        con.commit()
    return [
        r["id"]
        for r in rows
        if r["status"] == "running"
        and r["cancel_requested_ms"] is not None
        and r["cancel_token"] == token
        and r["cancel_result"] is None
    ]


def pending_cancel(sid: str, token: str | None = None, db_path: Path | None = None) -> bool:
    """这个 sid 上有没有**待执行**的取消意图：行仍 `running`、属本代属主、`cancel_token` 等于它、`cancel_result` 还没写。
    `run()` 把会话放进 `SESSIONS` 之后立刻问一次（意图可能写在「登记」与「进内存」之间）。"""
    token = OWNER_TOKEN if token is None else token
    with contextlib.closing(_connect(db_path)) as con:
        return (
            con.execute(
                "SELECT 1 FROM sessions WHERE id=? AND status='running' AND owner_token=? AND cancel_token=? "
                "AND cancel_requested_ms IS NOT NULL AND cancel_result IS NULL",
                (sid, token, token),
            ).fetchone()
            is not None
        )


def record_cancel_result(
    sid: str, result: str, token: str | None = None, db_path: Path | None = None
) -> bool:
    """记取消意图的结果（`ok` / `refused_committing` / `finished` / `failed` / `owner_gone`）。只写本代属主名下、**确有意图**且还没有结果的行
    （没人请求过取消的行不留结果）。"""
    token = OWNER_TOKEN if token is None else token
    with _connect(db_path) as con:
        return (
            con.execute(
                "UPDATE sessions SET cancel_result=? WHERE id=? AND owner_token=? AND cancel_result IS NULL "
                "AND cancel_requested_ms IS NOT NULL",
                (result, sid, token),
            ).rowcount
            > 0
        )


def request_cancel(
    sid: str, project: str, *, expect_token: str | None = None, db_path: Path | None = None
) -> str:
    """别的进程里的会话：为它写**持久取消意图**，由属主进程在下一个 tick 执行（从不对属主的子进程发信号）。
    整个读-判-写在一个 `_immediate` 事务里。回值（闭集）：

    - `not_found`：没有这一行，或它不属于 `project`（不泄露别的项目的会话存在与否）
    - `not_running`：已经是终态 / 已被取消并收尾，没有什么可取消的
    - `own`：属主就是本进程这一代（该走进程内的取消，不写意图）
    - `owner_gone`：属主已死（pid 不在 / 心跳过期）——不写意图，就地走收尾（`_close_dead_owner_rows`），行随即关闭
    - `owner_unresponsive`：属主还算活着（pid 在、心跳未到判死线），但心跳已超 `OWNER_BEAT_STALE_MS`——不写意图、不收尾、不改行
    - `owner_unsupported`：属主还活着但是老行（没有 token）——对方不会轮询意图，写了也是悬挂
    - `committing`：TAF 任务已进入提交，取消不被接受（与 `ai_tasks.cancel` 同口径）
    - `stale`：对 `expect_token` 的 CAS 没命中——读到之后属主换了代（pid 复用的新进程 / 行被别人改了）
    - `requested`：意图已写（或此前已写过，幂等：重复取消不重复写）
    """
    now = _now_ms()
    with _immediate(db_path) as con:
        row = con.execute("SELECT * FROM sessions WHERE id=?", (sid,)).fetchone()
        if row is None or row["project"] != project:
            return "not_found"
        token = row["owner_token"]
        if (
            row["status"] == "cancelled"
            and row["ended_ms"] is None
            and row["cancel_requested_ms"] is not None
        ):
            return "requested"  # 意图已被属主执行（状态已翻 cancelled）、收尾中：重复点击仍是「已请求」
        if row["status"] != "running":
            return "not_running"
        if (token is not None and token == OWNER_TOKEN) or (
            token is None and row["owner_pid"] == os.getpid()
        ):
            return "own"
        if not row_owner_alive(row, now):
            _close_dead_owner_rows(con, now, project=project, skip_own_pid=True)
            return "owner_gone"
        if token is None:
            return "owner_unsupported"
        beat = row["owner_beat_ms"]
        if beat is None or now - beat > OWNER_BEAT_STALE_MS:
            return "owner_unresponsive"
        if row["phase"] == "committing":
            return "committing"
        if row["cancel_requested_ms"] is not None and row["cancel_token"] == token:
            return "requested"
        # CAS：只有行上的 owner_token 仍等于调用方先前观察到的那个才写；意图连同它针对的 token 一起落（属主只认自己的）
        observed = token if expect_token is None else expect_token
        cur = con.execute(
            "UPDATE sessions SET cancel_requested_ms=?, cancel_token=?, cancel_result=NULL "
            "WHERE id=? AND status='running' AND owner_token=?",
            (now, observed, sid, observed),
        )
        if cur.rowcount > 0:
            _stamp(con, sid)
        return "requested" if cur.rowcount > 0 else "stale"


def set_pinned(sid: str, pinned: bool, db_path: Path | None = None) -> bool:
    with _connect(db_path) as con:
        cur = con.execute("UPDATE sessions SET pinned=? WHERE id=?", (int(pinned), sid))
        return cur.rowcount > 0


def delete(sid: str, db_path: Path | None = None) -> bool:
    with _connect(db_path) as con:
        cur = con.execute("DELETE FROM sessions WHERE id=?", (sid,))
        return cur.rowcount > 0


def purge(keep_days: int, db_path: Path | None = None) -> int:
    """保留期限：删除超龄且未固定的记录（pinned 永久保留）。"""
    # <= 而非 <：keep_days=0 表示「一个不留」，同毫秒内建的记录也必须删掉，
    # 否则边界结果取决于插入与 purge 是否落在同一毫秒（曾是间歇性失败的用例）。
    cutoff = int((time.time() - keep_days * 86400) * 1000)
    with _connect(db_path) as con:
        cur = con.execute("DELETE FROM sessions WHERE pinned=0 AND started_ms <= ?", (cutoff,))
        return cur.rowcount


def _row_to_dict(row: sqlite3.Row, *, pending: bool = True) -> dict:
    d = _with_pending(dict(row)) if pending else dict(row)
    d["changed"] = bool(d["changed"])
    for flag in ("layout_written", "run_settings_written"):
        if flag in d:
            d[flag] = bool(d[flag])
    d["pinned"] = bool(d["pinned"])
    try:
        d["transcript"] = json.loads(d["transcript"])
    except (ValueError, TypeError):
        d["transcript"] = []
    try:
        refresh = json.loads(d.get("refresh") or "null")
    except (ValueError, TypeError):
        refresh = None
    d["refresh"] = refresh if isinstance(refresh, dict) else None
    for col in _TASK_JSON_COLUMNS:
        if col in d:
            try:
                d[col] = json.loads(d[col]) if d[col] is not None else None
            except (ValueError, TypeError):
                d[col] = None
    snap = d.get("snapshot_path")
    d["revert_available"] = bool(snap) and Path(snap).is_file()
    return d


#: 不在「AI 历史」列表与变更流里显示的任务类型（维护者定：1.0 不显示「让 AI 整理数据」的记录；它有自己的会话轮询）。
#: ↔ `ai_data_prepare.TASK_TYPE`（本模块在它之下、不 import 它；`tests/test_ai_data_prepare_figure.py` 看护两者相等）。
#: 行照常写进库（任务账、诊断），只是列表与变更流里不返回。
HIDDEN_TASK_TYPES = ("data_prepare",)
_HIDDEN_SQL = "COALESCE(task_type, '') NOT IN (" + ",".join("?" for _ in HIDDEN_TASK_TYPES) + ")"


def list_sessions(
    project: str,
    query: str = "",
    status: str = "",
    pinned_only: bool = False,
    limit: int = 20,
    offset: int = 0,
    db_path: Path | None = None,
) -> dict:
    """分页 + 搜索（prompt/target 子串）+ 状态筛选。返回 {total, sessions}。"""
    where = ["project = ?", "COALESCE(plan_only, 0) = 0"]  # 修改方案的候选会话不是对话里的一轮
    where.append(_HIDDEN_SQL)
    args: list = [project, *HIDDEN_TASK_TYPES]
    if query:
        where.append("(prompt LIKE ? OR target LIKE ?)")
        args += [f"%{query}%", f"%{query}%"]
    if status == "open":
        # 「还没结束」：running，或已取消但 `_pump` 还没收尾（`cancel` 只改 status、不写 ended_ms，此时 changed / diff / refresh
        # 还没算出来）。恢复占位要的是这一集合，只查 running 会漏掉后者——它没有占位、没有轮询，之后到的 `ai.done` 被丢掉
        where.append(OPEN_SESSION_SQL)  # 与跨进程忙碌判定同一个定义
    elif status:
        unrecorded = _pending_ids()  # 这几行库里的 status 是旧的：按待补记的那份筛
        matching = [s for s in unrecorded if _END_COLUMNS.get(s, {}).get("status") == status]
        where.append(
            f"((status = ? AND id NOT IN ({','.join('?' for _ in unrecorded)})) "
            f"OR id IN ({','.join('?' for _ in matching)}))"
        )
        args += [status, *unrecorded, *matching]
    if pinned_only:
        where.append("pinned = 1")
    clause = " AND ".join(where)
    with _connect(db_path) as con:
        total = con.execute(f"SELECT COUNT(*) FROM sessions WHERE {clause}", args).fetchone()[0]
        rows = con.execute(
            f"SELECT * FROM sessions WHERE {clause} "
            f"ORDER BY pinned DESC, started_ms DESC LIMIT ? OFFSET ?",
            [*args, limit, offset],
        ).fetchall()
    # `open` 是断线恢复用的索引，有意照库里回：没补记的行要留在清单里，页面据此建占位、再读详情（内存）收尾
    pending = status != "open"
    return {"total": total, "sessions": [_row_to_dict(r, pending=pending) for r in rows]}


def latest_change_to(project: str, script: str, db_path: Path | None = None) -> dict | None:
    """本项目里**最近一次改过这份脚本**的会话（`changed=1`，按开始时间取最新），只取轻量列；没有 = None。

    不按状态筛：最近那次若已撤销（`reverted`）或没正常结束，调用方据此判「没有可撤销的 AI 修改」，
    而不是退回去找更早的一次——更早那次之后脚本又被改过，撤它会丢掉后来的修改。只读，不改库。"""
    unrecorded = _pending_ids()  # 这几行库里的 changed 还是 0
    with _connect(db_path) as con:
        rows = con.execute(
            "SELECT id, script, status, started_ms, ended_ms, changed FROM sessions "
            f"WHERE project=? AND (changed=1 OR id IN ({','.join('?' for _ in unrecorded)})) "
            "AND script IS NOT NULL ORDER BY started_ms DESC LIMIT 200",
            (project, *unrecorded),
        ).fetchall()
    for r in rows:
        row = _with_pending(dict(r))
        if row.pop("changed") and same_script(str(row["script"]), script):
            return row
    return None


def recent_task_rows(
    project: str,
    task_type: str,
    since_ms: int,
    limit: int = 24,
    db_path: Path | None = None,
) -> list[dict]:
    """本项目、某一类任务、`since_ms` 之后开始的会话，新的在前，只取轻量列（不带提示词 / 转录 / diff）。
    诊断包挑「最近涉及哪些脚本」用：只读，不改库。"""
    with _connect(db_path) as con:
        rows = con.execute(
            "SELECT id, script, status, outcome, started_ms FROM sessions "
            "WHERE project=? AND task_type=? AND started_ms>=? ORDER BY started_ms DESC LIMIT ?",
            (project, task_type, since_ms, limit),
        ).fetchall()
    return [_with_pending(dict(r)) for r in rows]


def find_by_request(
    project: str, client_request_id: str, db_path: Path | None = None
) -> dict | None:
    """按 (项目, 请求 id) 找已登记的会话。只在**本项目**内找：别的项目用了同一个 id 也看不到。"""
    with _connect(db_path) as con:
        row = con.execute(
            "SELECT * FROM sessions WHERE project=? AND client_request_id=?",
            (project, client_request_id),
        ).fetchone()
    return _row_to_dict(row) if row else None


def find_request_record(
    project: str, client_request_id: str, db_path: Path | None = None
) -> dict | None:
    """幂等账本里 (项目, 请求 id) 对应的 `{session, created_ms}`；历史行被用户删了也在。"""
    with _connect(db_path) as con:
        row = con.execute(
            "SELECT session, created_ms FROM ai_requests WHERE project=? AND client_request_id=?",
            (project, client_request_id),
        ).fetchone()
    return dict(row) if row else None


def purge_requests(keep_days: int = REQUEST_KEEP_DAYS, db_path: Path | None = None) -> int:
    """账本的有界清理：只清超龄的。与 `purge`（历史，pinned 豁免）互不相干。"""
    cutoff = int((time.time() - keep_days * 86400) * 1000)
    with _connect(db_path) as con:
        return con.execute("DELETE FROM ai_requests WHERE created_ms <= ?", (cutoff,)).rowcount


def get(sid: str, db_path: Path | None = None) -> dict | None:
    with _connect(db_path) as con:
        row = con.execute("SELECT * FROM sessions WHERE id=?", (sid,)).fetchone()
    return _row_to_dict(row) if row else None


#: 一次增量最多回多少行（超过则 `more: true`，客户端用返回的 `head` 接着取）
CHANGES_PAGE = 200

#: 增量里给的列：判终态（`status` / `ended_ms` / 属主三件套）+ 建只读占位所需的摘要列；**不含**转录 / diff / refresh（终态详情走 `get`）
_CHANGE_COLUMNS = (
    "id, rev, status, phase, outcome, changed, error, started_ms, ended_ms, client_request_id, "
    "provider, scope, target, script, prompt, cancel_requested_ms, owner_pid, owner_token, owner_beat_ms, "
    "layout_written, run_settings_written, exports"
)


def head_rev(db_path: Path | None = None) -> int:
    """此刻的版本计数器（没有写过 = 0）。"""
    with contextlib.closing(_connect(db_path)) as con:
        return con.execute("SELECT rev FROM ai_rev_counter WHERE id = 1").fetchone()[0]


def changes_since(
    project: str, since: int, limit: int | None = None, db_path: Path | None = None
) -> dict:
    """`project` 里版本号 > `since` 的会话行（按 rev 升序）。回 `{head, more, rows}`：`head` 是客户端下一次 `since` 该用的水位——
    先读全局计数器再读行（`rev <= head`），所以返回之后才提交的写不会被水位跳过；超过 `limit` 时 `head` 只推进到最后一行，
    `more` 为真。别的项目的行不返回（项目隔离），但水位是全局的：别的项目的写只让 `head` 变大、不泄露内容。"""
    limit = CHANGES_PAGE if limit is None else limit
    with contextlib.closing(_connect(db_path)) as con:
        top = con.execute("SELECT rev FROM ai_rev_counter WHERE id = 1").fetchone()[0]
        rows = con.execute(
            f"SELECT {_CHANGE_COLUMNS} FROM sessions WHERE project=? AND rev > ? AND rev <= ? "
            f"AND COALESCE(plan_only, 0) = 0 AND {_HIDDEN_SQL} ORDER BY rev LIMIT ?",
            (project, since, top, *HIDDEN_TASK_TYPES, limit + 1),
        ).fetchall()
    more = len(rows) > limit
    rows = rows[:limit]
    head = rows[-1]["rev"] if more else top
    return {"head": head, "more": more, "rows": [_with_pending(dict(r)) for r in rows]}


# ---------------------------------------------------------------------------
# 草稿与待确认账本（ADR 0132）
# ---------------------------------------------------------------------------
def _now_ms() -> int:
    return int(time.time() * 1000)


def _prune_drafts(con: sqlite3.Connection, project: str, now: int) -> None:
    """写入时的有界清理：过期的（30 天）与超出每项目份数的最老的。"""
    cutoff = now - DRAFT_KEEP_DAYS * 86400 * 1000
    con.execute("DELETE FROM ai_drafts WHERE updated_ms < ?", (cutoff,))
    con.execute("DELETE FROM ai_pending WHERE created_ms < ?", (cutoff,))
    con.execute(
        "DELETE FROM ai_drafts WHERE project=? AND file_id NOT IN "
        "(SELECT file_id FROM ai_drafts WHERE project=? ORDER BY updated_ms DESC LIMIT ?)",
        (project, project, DRAFT_MAX_PER_PROJECT),
    )


def purge_drafts(db_path: Path | None = None) -> int:
    """启动时：清掉过期的草稿与账本。"""
    cutoff = _now_ms() - DRAFT_KEEP_DAYS * 86400 * 1000
    with _connect(db_path) as con:
        n = con.execute("DELETE FROM ai_drafts WHERE updated_ms < ?", (cutoff,)).rowcount
        n += con.execute("DELETE FROM ai_pending WHERE created_ms < ?", (cutoff,)).rowcount
        return n


def get_draft(project: str, file_id: str, db_path: Path | None = None) -> dict:
    """`{draft: {text, revision, updated_ms} | None, pendings: [{rid, text, sent, created_ms}]}`（老 → 新）。"""
    with _connect(db_path) as con:
        row = con.execute(
            "SELECT text, revision, updated_ms, stamp FROM ai_drafts WHERE project=? AND file_id=?",
            (project, file_id),
        ).fetchone()
        pend = con.execute(
            "SELECT rid, text, sent, created_ms FROM ai_pending WHERE project=? AND file_id=? "
            "ORDER BY created_ms ASC",
            (project, file_id),
        ).fetchall()
    pendings = []
    for r in pend:
        try:
            sent = json.loads(r["sent"])
        except (ValueError, TypeError):
            continue
        pendings.append(
            {"rid": r["rid"], "text": r["text"], "sent": sent, "created_ms": r["created_ms"]}
        )
    # `stamp`：这一行（含墓碑）的写入戳——客户端读到就抬高自己的戳下限，之后发出的写入一定比它新
    # （墙钟回拨、新开页面时本页戳从 0 起步也不会被判 stale）
    draft = dict(row) if row and row["text"] != "" else None
    return {"draft": draft, "pendings": pendings, "stamp": row["stamp"] if row else 0}


def _now_stamp() -> int:
    """服务端自己产生的写入戳（微秒量级的墙钟）：删除类写入用它，保证「删除之前发出的旧写入」排在它后面被拒。"""
    return _now_ms() * 1000


def text_hash(text: str) -> str:
    """文本的 64 位 FNV-1a 哈希（UTF-8 字节，16 位十六进制）。只用来在「戳相等」时确认两段文本是不是同一份——与文本一一对应即可，
    不是安全用途。**前后端各实现一份**（`web/src/lib/aiDraft.ts` 的 `textHash`），`tests/test_ai_drafts.py` 与 `aiDraft.test.ts`
    用同一组固定文本钉住两边算出来相等。"""
    h = 0xCBF29CE484222325
    for b in text.encode("utf-8"):
        h = ((h ^ b) * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
    return f"{h:016x}"


def put_draft(
    project: str,
    file_id: str,
    text: str,
    db_path: Path | None = None,
    stamp: int | None = None,
) -> dict:
    """全文覆盖。**每次写入带一个单调的写入戳（客户端墙钟微秒 + 本标签页内单调自增），服务端只接受比已存最新戳更新的写入**——
    旧写入（PUT A 在途时用户又写了 B，keepalive 的 B 先落地、A 后落地）一定被拒（`stale: True`，不覆盖），
    「旧请求赢」在服务器端就不可能发生；前端的排队救不了 pagehide 的 keepalive（拿不到响应）。
    跨标签页同理：写入戳最新者为准。不带戳（老前端）= 视为最新（戳取「现在」与已存戳+1 的较大者）。

    空文本 = 删，但**留一条墓碑**（空文本 + 戳）：否则删除之后迟到的旧写入会因为「没有已存戳」而复活。
    超限抛 `DraftTooLarge`，旧稿也删（同样留墓碑）。返回 `{revision, stamp}` 或 `{stale: True, revision, stamp}`。"""
    now = _now_ms()
    too_large = len(text.encode("utf-8")) > DRAFT_MAX_BYTES
    rev = 0
    # 读旧戳 → 判断 → 写 **整个在一个 `BEGIN IMMEDIATE` 事务里**：否则两个连接（两个服务进程）都先读到旧戳，
    # 新的先提交，旧的随后用过期的 prev_stamp 判断并覆盖回去
    with _immediate(db_path) as con:
        prev = con.execute(
            "SELECT revision, stamp, text FROM ai_drafts WHERE project=? AND file_id=?",
            (project, file_id),
        ).fetchone()
        prev_stamp = prev["stamp"] if prev else -1
        if stamp is None:
            stamp = max(_now_stamp(), prev_stamp + 1)
        elif stamp <= prev_stamp:
            # `text_hash`：那一行**当前文本**的哈希。客户端在「戳相等」时拿它和自己这一版文本的哈希比——相等才说明是自己的
            # 重复尝试先落地了（不同页面碰巧同戳、内容不同的情形不会被误判成已保存）
            return {
                "stale": True,
                "revision": prev["revision"],
                "stamp": prev_stamp,
                "text_hash": text_hash(prev["text"]),
            }
        rev = (prev["revision"] if prev else 0) + 1
        body = "" if (text == "" or too_large) else text
        con.execute(
            "INSERT OR REPLACE INTO ai_drafts (project, file_id, text, revision, updated_ms, stamp) VALUES (?,?,?,?,?,?)",
            (project, file_id, body, rev, now, stamp),
        )
        _prune_drafts(con, project, now)
    if too_large:
        raise DraftTooLarge(DRAFT_MAX_BYTES, stamp=stamp)
    return {"revision": rev, "stamp": stamp}


def delete_draft_if(project: str, file_id: str, if_text: str, db_path: Path | None = None) -> bool:
    """**条件删除**：只有库里的文本仍等于 `if_text` 才删——另一个标签页后写的新稿不能被这次删除抹掉。
    删 = 清空文本、戳只推进 +1（墓碑）：它取代的恰好是被删的那一版——此前发出的旧写入落地会被拒，而用户**之后**的新编辑
    （戳一定更大）不会被这个服务端清理当成「更新的写入」挡掉、白白丢掉。"""
    with _connect(db_path) as con:
        return (
            con.execute(
                "UPDATE ai_drafts SET text='', revision=revision+1, updated_ms=?, stamp=stamp+1 "
                "WHERE project=? AND file_id=? AND text=? AND text != ''",
                (_now_ms(), project, file_id, if_text),
            ).rowcount
            > 0
        )


def list_pendings(project: str, db_path: Path | None = None) -> list[dict]:
    """本项目全部未落定的提交（跨面板，老 → 新），带 `file` 与 `script`：发起它的面板已不在时也找得回来。"""
    with _connect(db_path) as con:
        rows = con.execute(
            "SELECT file_id, rid, text, sent, script, created_ms FROM ai_pending WHERE project=? "
            "ORDER BY created_ms ASC",
            (project,),
        ).fetchall()
    out = []
    for r in rows:
        try:
            sent = json.loads(r["sent"])
        except (ValueError, TypeError):
            continue
        out.append(
            {
                "file": r["file_id"],
                "rid": r["rid"],
                "text": r["text"],
                "sent": sent,
                "script": r["script"],
                "created_ms": r["created_ms"],
            }
        )
    return out


def put_pending(
    project: str,
    file_id: str,
    rid: str,
    text: str,
    sent: dict,
    db_path: Path | None = None,
    script: str | None = None,
    draft_stamp: int | None = None,
    supersedes: list[str] | None = None,
) -> None:
    """记一条待确认提交（按 rid 一条）。每 (项目, 面板) 最多 8 条未解决的；满了**拒绝新的**（`PendingLimit`），绝不淘汰旧的。

    `draft_stamp`：提交那一刻草稿的写入戳（前端发送前先把草稿写成功、拿到它）。`accept_pending` 据此判
    「草稿在提交之后有没有被改过」；没有（None）= 不知道，确认时不动草稿。"""
    if len(text.encode("utf-8")) > PENDING_MAX_BYTES:
        raise DraftTooLarge(PENDING_MAX_BYTES)
    now = _now_ms()
    with _immediate(db_path) as con:  # 数名额与写入同一个事务：并发提交不会同时挤过上限
        # `supersedes`：用户放弃了旧的等待（「改写后再发」）、这条用新 rid 发。旧行**在写新行的同一个事务里**删——
        # 客户端不单方面删（它对「这一行不存在 / 已不需要」的判断可能是错的：原请求可能正在路上）；新写入失败 = 整个事务回滚 = 旧行还在
        for old in supersedes or []:
            if old == rid:
                continue
            # 删行还不够：原 POST 可能只是慢，在删除之后才到达、照样登记并执行——于是旧指令和改写后的指令都执行了。
            # 同一个事务里给旧 rid 写一条**墓碑预留**（session=SUPERSEDED）：之后它的 run 走原子预留必撞唯一约束，被拒绝。
            # 旧 rid 已被真实预留（旧请求其实已经登记）则整个事务回滚——不能再当成「没收到」取代它
            try:
                con.execute(
                    "INSERT INTO ai_requests (project, client_request_id, session, created_ms) VALUES (?,?,?,?)",
                    (project, old, SUPERSEDED, now),
                )
            except sqlite3.IntegrityError:
                existing = con.execute(
                    "SELECT session FROM ai_requests WHERE project=? AND client_request_id=?",
                    (project, old),
                ).fetchone()
                if existing is None or existing["session"] != SUPERSEDED:
                    raise SupersedeConflict(old) from None
            # 项目内按 rid 删（同 `drop_rejected_pending`），不按本行的 file_id：同一份脚本的另一个面板放弃的旧等待挂在它自己的
            # file_id 下，按新面板的 file_id 删就删不到，它之后又被还原成「未确认」
            con.execute(
                "DELETE FROM ai_pending WHERE project=? AND rid=?",
                (project, old),
            )
        # 同 rid 的重写（重试写账本）不占新名额；其它 rid 满了就拒绝
        exists = con.execute(
            "SELECT 1 FROM ai_pending WHERE project=? AND file_id=? AND rid=?",
            (project, file_id, rid),
        ).fetchone()
        if not exists:
            n = con.execute(
                "SELECT COUNT(*) FROM ai_pending WHERE project=? AND file_id=?", (project, file_id)
            ).fetchone()[0]
            if n >= PENDING_MAX_PER_FILE:
                raise PendingLimit(n)
            # 同面板 / 同脚本上还有没落定的提交、这次又没显式取代它：拒绝（与上面的取代同一个事务，看到的是此刻的事实）。
            # 名额先判：守住它之后同面板最多一条，名额只对守住之前留下的旧数据还起作用
            blockers = [
                {
                    "file": r["file_id"],
                    "rid": r["rid"],
                    "text": r["text"],
                    "sent": _sent_or_empty(r["sent"]),
                    "script": r["script"],
                }
                for r in con.execute(
                    "SELECT rid, file_id, text, sent, script FROM ai_pending WHERE project=? AND rid != ? "
                    "ORDER BY created_ms, rid",
                    (project, rid),
                ).fetchall()
                if r["file_id"] == file_id
                or (script and r["script"] and same_script(r["script"], script))
            ]
            if blockers:
                raise PendingUnresolved(blockers)
        con.execute(
            "INSERT OR REPLACE INTO ai_pending (project, file_id, rid, text, sent, script, draft_stamp, created_ms) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (
                project,
                file_id,
                rid,
                text,
                json.dumps(sent, ensure_ascii=False),
                script,
                draft_stamp,
                now,
            ),
        )
        _prune_drafts(con, project, now)


def clear_pending(project: str, file_id: str, rid: str, db_path: Path | None = None) -> bool:
    """明确被拒绝：只清自己那条（别的 rid 不动）。"""
    with _connect(db_path) as con:
        return (
            con.execute(
                "DELETE FROM ai_pending WHERE project=? AND file_id=? AND rid=?",
                (project, file_id, rid),
            ).rowcount
            > 0
        )


def drop_rejected_pending(project: str, rid: str, db_path: Path | None = None) -> bool:
    """`/api/ai/run` **明确拒绝**了这个 rid（一定没执行）：后端自己把它的待确认行删掉（项目内按 rid，一个事务）。
    账本行的删除只发生在后端事务里，客户端不再自己 DELETE——它的删除可能失败，旧行随后被还原成「未确认」，
    而新 rid 已经执行过，同一条指令就执行了两次。"""
    with _immediate(db_path) as con:
        return (
            con.execute("DELETE FROM ai_pending WHERE project=? AND rid=?", (project, rid)).rowcount
            > 0
        )


def accept_pending(project: str, file_id: str, rid: str, db_path: Path | None = None) -> dict:
    """请求已被后端接受：清这条账本；**草稿自提交之后没被改过**（草稿当前的写入戳等于提交时记下的 `draft_stamp`）
    才一并删（一个事务里判与删）。**不比文本**：提交文本是 trim 过的、草稿是原样，文本比较会让已被接受的指令
    留在输入框里再被发一次。账本没记戳 = 不知道，不动草稿。返回 `{cleared, draft_deleted}`。"""
    with _immediate(db_path) as con:  # 读账本 → 删 → 按戳删草稿，同一个事务
        pend = con.execute(
            "SELECT draft_stamp FROM ai_pending WHERE project=? AND file_id=? AND rid=?",
            (project, file_id, rid),
        ).fetchone()
        if pend is None:
            return {"cleared": False, "draft_deleted": False}
        con.execute(
            "DELETE FROM ai_pending WHERE project=? AND file_id=? AND rid=?",
            (project, file_id, rid),
        )
        n = 0
        if pend["draft_stamp"] is not None:
            n = con.execute(
                "UPDATE ai_drafts SET text='', revision=revision+1, updated_ms=?, stamp=stamp+1 "
                "WHERE project=? AND file_id=? AND stamp=? AND text != ''",
                (_now_ms(), project, file_id, pend["draft_stamp"]),
            ).rowcount
    return {"cleared": True, "draft_deleted": n > 0}
