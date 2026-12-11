"""绑定表：QQ 号 ↔ SteamID / 游戏名。sqlite，单文件，随插件目录走。"""
from __future__ import annotations

import sqlite3
import time
from pathlib import Path


class BindStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS binding (
                qq         TEXT NOT NULL,
                server     TEXT NOT NULL DEFAULT '',
                steam_id   TEXT NOT NULL DEFAULT '',
                player     TEXT NOT NULL DEFAULT '',
                updated_at INTEGER NOT NULL,
                PRIMARY KEY (qq, server)
            )
            """
        )
        self._conn.commit()

    def bind(self, qq: str, server: str, steam_id: str = "", player: str = "") -> None:
        self._conn.execute(
            "INSERT INTO binding (qq, server, steam_id, player, updated_at) VALUES (?,?,?,?,?) "
            "ON CONFLICT(qq, server) DO UPDATE SET steam_id=excluded.steam_id, player=excluded.player, "
            "updated_at=excluded.updated_at",
            (str(qq), server, steam_id or "", player or "", int(time.time())),
        )
        self._conn.commit()

    def unbind(self, qq: str, server: str) -> bool:
        cur = self._conn.execute("DELETE FROM binding WHERE qq=? AND server=?", (str(qq), server))
        self._conn.commit()
        return cur.rowcount > 0

    def of_qq(self, qq: str, server: str = "") -> dict | None:
        row = self._conn.execute(
            "SELECT qq, server, steam_id, player FROM binding WHERE qq=? AND server=?", (str(qq), server)
        ).fetchone()
        if not row:
            return None
        return {"qq": row[0], "server": row[1], "steam_id": row[2], "player": row[3]}

    def by_player(self, player: str, server: str = "") -> dict | None:
        row = self._conn.execute(
            "SELECT qq, server, steam_id, player FROM binding WHERE player=? AND server=?", (player, server)
        ).fetchone()
        if not row:
            return None
        return {"qq": row[0], "server": row[1], "steam_id": row[2], "player": row[3]}

    def all(self, server: str = "") -> list[dict]:
        rows = self._conn.execute(
            "SELECT qq, server, steam_id, player FROM binding WHERE server=? ORDER BY updated_at DESC", (server,)
        ).fetchall()
        return [{"qq": r[0], "server": r[1], "steam_id": r[2], "player": r[3]} for r in rows]

    def close(self) -> None:
        try:
            self._conn.close()
        except Exception:
            pass