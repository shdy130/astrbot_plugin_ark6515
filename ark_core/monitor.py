"""后台探活：定时用 Steam A2S 查服务器，掉线 / 恢复时往群里推一条消息。

只做只读探测，不需要 RCON。状态和订阅目标都落盘在插件目录 data/monitor.json，
重启插件不会丢订阅。
"""
from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from . import a2s
from .presence import join_text, leave_text

ONLINE, OFFLINE, NOCHANGE = "online", "offline", "none"


def next_state(was_offline: bool, fails: int, ok: bool, threshold: int = 2) -> tuple[bool, str]:
    """根据这次探测结果算出新的掉线状态和该不该发通知。

    连续 threshold 次失败才算掉线（防止一次丢包就误报）；
    恢复要一次成功就报，因为这时候群里正等着能进服。
    """
    if ok:
        if was_offline:
            return False, ONLINE
        return False, NOCHANGE
    fails = fails + 1
    if not was_offline and fails >= max(1, threshold):
        return True, OFFLINE
    return was_offline, NOCHANGE


def _hhmm(ts: float | None = None) -> str:
    return datetime.fromtimestamp(ts or time.time()).strftime("%H:%M")


def offline_text(name: str, map_name: str, players_last: int = 0, restart_window: bool = False) -> str:
    head = f"⚠️ {name} 掉线了"
    if restart_window:
        tail = "现在是每天 6:00 的定点重启时段，属正常，等几分钟就好。"
    else:
        tail = "连不上游戏端口，可能是重启、崩溃或被关机。"
    if players_last > 0:
        tail += f"（掉线前有 {players_last} 人在线）"
    return f"{head}（{map_name}）\n{tail}"


def online_text(name: str, map_name: str, players: int, max_players: int, down_since: float | None = None) -> str:
    body = f"✅ {name} 恢复了（{map_name}）\n现在 {players}/{max_players} 人"
    if not players:
        body += "，还没人进服"
    if down_since:
        body += f"\n掉线时长约 {max(1, int((time.time() - down_since) / 60))} 分钟"
    return body


@dataclass
class MonitorState:
    offline: bool = False
    fails: int = 0
    down_since: float = 0.0
    last_check: float = 0.0
    last_players: int = 0
    umo: str = ""

    @classmethod
    def load(cls, path: Path) -> "MonitorState":
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            return cls(
                offline=bool(raw.get("offline")),
                fails=int(raw.get("fails") or 0),
                down_since=float(raw.get("down_since") or 0),
                last_check=float(raw.get("last_check") or 0),
                last_players=int(raw.get("last_players") or 0),
                umo=str(raw.get("umo") or ""),
            )
        except Exception:
            return cls()

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(self.__dict__, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )


def in_restart_window(ts: float | None = None, hour: int = 6, span_min: int = 20) -> bool:
    """服务器每天 6:00 重启，前后 20 分钟内的掉线不当作异常。"""
    dt = datetime.fromtimestamp(ts or time.time())
    start = dt.replace(hour=hour, minute=0, second=0, microsecond=0)
    return -60 <= (dt - start).total_seconds() <= span_min * 60


class ServerMonitor:
    def __init__(self, cfg, plugin_dir: Path, notifier=None, logger=None, presence=None):
        self.cfg = cfg
        self.log = logger
        self.notifier = notifier
        self.presence = presence
        self.path = plugin_dir / "data" / "monitor.json"
        self.state = MonitorState.load(self.path)
        self._task: asyncio.Task | None = None
        self._stopping = False
        self._baseline = True  # 第一次探测只当基线，不播报进离服

    # ---------------- 订阅 ----------------
    @property
    def umo(self) -> str:
        return self.state.umo

    def set_umo(self, umo: str) -> None:
        self.state.umo = umo or ""
        self.state.save(self.path)

    def status_line(self) -> str:
        presence = "进离服播报：开" if getattr(self.cfg, "presence_enabled", True) else "进离服播报：关"
        if not self.state.umo:
            return f"掉线提醒：没订阅（管理员在群里发 /订阅提醒）\n{presence}"
        mark = "掉线中" if self.state.offline else "在线"
        last = _hhmm(self.state.last_check) if self.state.last_check else "还没查过"
        return f"掉线提醒：已订阅 · 当前{mark} · 上次探测 {last}\n{presence}"

    # ---------------- 探测 ----------------
    def _srv(self):
        for s in self.cfg.servers:
            if s.can_query:
                return s
        return None

    async def check_once(self) -> str:
        srv = self._srv()
        if srv is None:
            return NOCHANGE
        ok, info = False, None
        try:
            info = await a2s.query(srv.host, srv.game_port, timeout=5.0)
            ok = True
        except Exception as e:  # noqa: BLE001
            if self.log:
                self.log.warning(f"[ark_monitor] 探测失败：{e}")
        new_offline, kind = next_state(self.state.offline, self.state.fails, ok, threshold=2)
        now = time.time()
        self.state.last_check = now
        self.state.fails = 0 if ok else self.state.fails + 1
        if ok and info is not None:
            self.state.last_players = info.players
        if kind == OFFLINE:
            self.state.offline = True
            self.state.down_since = now
        elif kind == ONLINE:
            self.state.offline = False
        self.state.save(self.path)

        # 进离服：掉线时把在线记录全部结掉，在线时比对名单
        joined: list[str] = []
        left: list[tuple[str, int]] = []
        if self.presence is not None:
            try:
                if not ok:
                    self.presence.close_all(srv.name, now)
                elif info is not None and info.players_list:
                    joined, left = self.presence.sync(srv.name, info.players_list, now)
            except Exception as e:  # noqa: BLE001
                if self.log:
                    self.log.warning(f"[ark_monitor] 进离服记录失败：{e}")

        name = srv.name or "方舟服"
        if kind != NOCHANGE:
            if kind == OFFLINE:
                text = offline_text(
                    name,
                    srv.map_name,
                    self.state.last_players,
                    restart_window=in_restart_window(now),
                )
            else:
                text = online_text(
                    name,
                    srv.map_name,
                    info.players if info else 0,
                    info.max_players if info else 0,
                    down_since=self.state.down_since or None,
                )
            await self._notify(text)
        elif not self._baseline and getattr(self.cfg, "presence_enabled", True):
            # 名单一次变太多，多半是 A2S 返回不完整，不播报（但记录已经写进去了）
            if len(joined) + len(left) <= 15:
                cap = info.max_players if info else 0
                now_players = len(info.players_list) if info else 0
                if joined:
                    await self._notify(join_text(joined, now_players, cap))
                if left:
                    await self._notify(leave_text(left, now_players, cap))
            elif self.log:
                self.log.info(
                    f"[ark_monitor] 进离服变化过多（进 {len(joined)} 离 {len(left)}），只记录不播报"
                )
        self._baseline = False
        return kind

    async def _notify(self, text: str) -> None:
        if not self.notifier:
            return
        try:
            await self.notifier(text)
        except Exception as e:  # noqa: BLE001
            if self.log:
                self.log.error(f"[ark_monitor] 推送失败：{e}")

    async def loop(self) -> None:
        interval = max(30, int(getattr(self.cfg, "notify_interval", 60) or 60))
        # 启动后先探一次当基线，避免插件一重载就误报
        try:
            await self.check_once()
        except Exception as e:
            if self.log:
                self.log.error(f"[ark_monitor] 首轮探测出错：{e}")
        while not self._stopping:
            await asyncio.sleep(interval)
            if self._stopping:
                break
            try:
                await self.check_once()
            except Exception as e:
                if self.log:
                    self.log.error(f"[ark_monitor] 探测出错：{e}")

    def start(self) -> None:
        if self._task and not self._task.done():
            return
        if not getattr(self.cfg, "notify_enabled", True):
            if self.log:
                self.log.info("[ark_monitor] 掉线提醒已在面板关闭，不启动")
            return
        self._stopping = False
        self._task = asyncio.create_task(self.loop())
        if self.log:
            self.log.info("[ark_monitor] 掉线提醒已启动")

    async def stop(self) -> None:
        self._stopping = True
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
            self._task = None
