"""进离服追踪 + 在线时长统计。

数据只有 Steam A2S 的玩家名单（只读，不需要 RCON）。每轮探测比对一次：
新出现的名字算进服，开一条 session；消失的名字算离服，关掉 session 并记下时长。
全部记录落在 data/ark_presence.db（sqlite），给 /榜单 和后续统计用。
"""
from __future__ import annotations

import sqlite3
import time
from pathlib import Path


def fmt_duration(seconds: float) -> str:
    """把秒数说成人话：2 小时 5 分 / 18 分 / 40 秒。"""
    s = max(0, int(seconds))
    m, sec = divmod(s, 60)
    h, m = divmod(m, 60)
    if h:
        return f"{h} 小时 {m} 分" if m else f"{h} 小时"
    if m:
        return f"{m} 分"
    return f"{sec} 秒"


def join_text(names: list[str], current: int, cap: int = 0) -> str:
    head = f"📥 有人进服（现在 {current}/{cap} 人）" if cap else f"📥 有人进服（现在 {current} 人）"
    return head + "\n" + "\n".join(f"· {n}" for n in names)


def leave_text(items: list[tuple[str, int]], current: int, cap: int = 0) -> str:
    head = f"📤 有人离服（现在 {current}/{cap} 人）" if cap else f"📤 有人离服（现在 {current} 人）"
    lines = [f"· {n}（在线 {fmt_duration(sec)}）" for n, sec in items]
    return head + "\n" + "\n".join(lines)


class PresenceStore:
    """一张 session 表就够了：ts_out 为空表示这个人现在还在线。"""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS session (
                id      INTEGER PRIMARY KEY AUTOINCREMENT,
                server  TEXT NOT NULL,
                player  TEXT NOT NULL,
                ts_in   INTEGER NOT NULL,
                ts_out  INTEGER
            )
            """
        )
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_session_server ON session(server, player)"
        )
        self._conn.commit()

    # ---------------- 写入 ----------------
    def active(self, server: str) -> list[str]:
        rows = self._conn.execute(
            "SELECT player FROM session WHERE server=? AND ts_out IS NULL ORDER BY ts_in",
            (server,),
        ).fetchall()
        return [r[0] for r in rows]

    def sync(self, server: str, names: list[str], now: float | None = None) -> tuple[list[str], list[tuple[str, int]]]:
        """比对名单，返回 (进服的人, [(离服的人, 在线秒数)])。"""
        now = int(now or time.time())
        cur = [n for n in names if n]
        cur_set = set(cur)
        was = set(self.active(server))

        joined = [n for n in cur if n not in was]
        left_names = [n for n in was if n not in cur_set]

        for n in joined:
            self._conn.execute(
                "INSERT INTO session (server, player, ts_in) VALUES (?,?,?)", (server, n, now)
            )

        left: list[tuple[str, int]] = []
        for n in left_names:
            row = self._conn.execute(
                "SELECT id, ts_in FROM session WHERE server=? AND player=? AND ts_out IS NULL "
                "ORDER BY ts_in DESC LIMIT 1",
                (server, n),
            ).fetchone()
            if not row:
                continue
            sid, ts_in = int(row[0]), int(row[1])
            self._conn.execute("UPDATE session SET ts_out=? WHERE id=?", (now, sid))
            left.append((n, max(0, now - ts_in)))

        self._conn.commit()
        return joined, left

    def close_all(self, server: str, now: float | None = None) -> list[tuple[str, int]]:
        """整服掉线时把所有在线记录结掉，返回 [(名字, 秒数)]。"""
        now = int(now or time.time())
        rows = self._conn.execute(
            "SELECT id, player, ts_in FROM session WHERE server=? AND ts_out IS NULL",
            (server,),
        ).fetchall()
        out: list[tuple[str, int]] = []
        for sid, name, ts_in in rows:
            self._conn.execute("UPDATE session SET ts_out=? WHERE id=?", (now, int(sid)))
            out.append((str(name), max(0, now - int(ts_in))))
        self._conn.commit()
        return out

    # ---------------- 查询 ----------------
    def board(self, server: str, since: float, limit: int = 10) -> list[dict]:
        """按 [since, now] 区间内累计在线时长排榜（跨区间的 session 只算交集）。"""
        now = int(time.time())
        rows = self._conn.execute(
            """
            SELECT player,
                   SUM(MAX(0, MIN(COALESCE(ts_out, :now), :now) - MAX(ts_in, :since))) AS secs,
                   COUNT(*) AS joins
            FROM session
            WHERE server = :server
              AND ts_in <= :now
              AND COALESCE(ts_out, :now) > :since
            GROUP BY player
            HAVING secs > 0
            ORDER BY secs DESC, player ASC
            LIMIT :limit
            """,
            {"now": now, "since": int(since), "server": server, "limit": int(limit)},
        ).fetchall()
        return [
            {"player": r[0], "seconds": int(r[1] or 0), "joins": int(r[2] or 0)}
            for r in rows
        ]

    def player(self, server: str, name: str) -> dict | None:
        now = int(time.time())
        rows = self._conn.execute(
            "SELECT ts_in, ts_out, COALESCE(ts_out, :now) FROM session WHERE server=:s AND player=:p",
            {"now": now, "s": server, "p": name},
        ).fetchall()
        if not rows:
            return None
        total = 0
        online = False
        last_out = 0
        for ts_in, ts_out, end in rows:
            total += max(0, int(end) - int(ts_in))
            last_out = max(last_out, int(end))
            if ts_out is None:
                online = True
        return {
            "seconds": total,
            "joins": len(rows),
            "last_seen": last_out,
            "online": online,
        }

    # ---------------- 清理 ----------------
    def prune(self, keep_days: int = 90, now: float | None = None) -> int:
        """删掉 keep_days 天前就已经结束的 session，返回删了几行。

        顺便把悬空的开着记录（机器人关机期间攒下的）按起始时间结掉，
        否则它们永远 ts_out 为空，删不掉也会把 /榜单 总 拖慢。
        """
        now = int(now or time.time())
        cutoff = now - max(1, int(keep_days)) * 86400
        try:
            self._conn.execute(
                "UPDATE session SET ts_out = ts_in WHERE ts_out IS NULL AND ts_in < ?",
                (cutoff,),
            )
            cur = self._conn.execute(
                "DELETE FROM session WHERE ts_out IS NOT NULL AND ts_out < ?", (cutoff,)
            )
            self._conn.commit()
            return max(0, int(cur.rowcount or 0))
        except Exception:
            return 0

    def close(self) -> None:
        try:
            self._conn.close()
        except Exception:
            pass
