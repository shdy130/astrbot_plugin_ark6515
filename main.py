"""插件入口：前缀解析 → 路由 → 文本 / 图片回复。"""
from __future__ import annotations

import asyncio
import re
import time
from datetime import datetime
from pathlib import Path

try:
    from astrbot.api import AstrBotConfig, logger
except Exception:  # 兼容旧版本
    from astrbot.api import logger  # type: ignore

    AstrBotConfig = dict  # type: ignore

from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.star import Context, Star, register

try:
    from astrbot.api.message_components import Image, Plain
except Exception:  # 老版本路径
    from astrbot.api.message_components import Image, Plain  # type: ignore

from .ark_core.ark_text import clip, image_backend, render_menu, render_png
from .ark_core.config import load_config
from .ark_core.dino import DinoDB
from .ark_core.handlers import ArkHandlers, CmdError, backup_data
from .ark_core.monitor import ServerMonitor
from .ark_core.presence import PresenceStore
from .ark_core.rcon import RconPool
from .ark_core.store import BindStore

PLUGIN_DIR = Path(__file__).parent
PREFIXES = ("/", "!", "！", "。", "#")
CMD_RE = re.compile(r"^([/!！。#]?)\s*(\S+)\s*(.*)$", re.S)

MENU_CACHE_TTL = 600  # 菜单图缓存 10 分钟，同一份内容不用重画
BACKUP_EVERY = 12 * 3600  # 每 12 小时自动备份一次，只留最近 7 份
# 这些命令动服务器或群，执行结果记一行日志（data/ark_audit.log）
AUDIT_ACTIONS = {
    "broadcast", "kick", "ban", "unban", "give", "transfer",
    "wipe", "settime", "raw", "notify_on", "notify_off",
}


def _chain(text: str):
    """AstrBot 各版本 MessageChain 的位置不太一样，这里兼容一下。"""
    for path in (
        ("astrbot.core.message.message_event_result", "MessageChain"),
        ("astrbot.api.message_components", "MessageChain"),
        ("astrbot.api.event", "MessageChain"),
    ):
        try:
            mod = __import__(path[0], fromlist=[path[1]])
            cls = getattr(mod, path[1])
            return cls([Plain(text)])
        except Exception:  # noqa: BLE001
            continue
    return None


@register("astrbot_plugin_ark6515", "7lin", "方舟服务器助手 · 全功能菜单", "1.1.0")
class Ark6515Plugin(Star):
    def __init__(self, context: Context, config: AstrBotConfig | None = None):
        super().__init__(context)
        self.config = config or {}
        self.cfg = load_config(self.config, PLUGIN_DIR)
        self.dino = DinoDB(PLUGIN_DIR / "data" / "dinos.json")
        self.store = BindStore(PLUGIN_DIR / "data" / "ark_bind.db")
        self.presence = PresenceStore(PLUGIN_DIR / "data" / "ark_presence.db")
        self.pool = RconPool(self.cfg, logger)
        self.monitor = ServerMonitor(
            self.cfg, PLUGIN_DIR, notifier=self._push, logger=logger, presence=self.presence
        )
        self.h = ArkHandlers(
            self.cfg, self.dino, self.store, self.pool, logger,
            monitor=self.monitor, presence=self.presence, data_dir=PLUGIN_DIR / "data",
        )
        self._backup_task: asyncio.Task | None = None
        self._menu_cache: dict[str, tuple[str, float]] = {}
        try:  # 顺手裁一下旧记录，别让库一直长
            dropped = self.presence.prune(90)
            if dropped:
                logger.info(f"[ark_presence] 清掉 {dropped} 条 90 天前的在线记录")
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[ark_presence] 裁旧记录失败：{e}")
        logger.info(
            f"[ark_rcon] 已加载，服务器 {len(self.cfg.servers)} 台，"
            f"管理员 {len(self.cfg.admins)} 人，恐龙 {len(self.dino.dinos)} 只，"
            f"图文卡片 {image_backend()}"
        )

    # ---------------- 菜单图缓存 / 审计日志 ----------------
    def _menu_path(self, title: str, blocks, subtitle: str) -> str:
        """同一份菜单内容十分钟内直接复用上次画的图。"""
        key = repr((title, blocks, subtitle))
        hit = self._menu_cache.get(key)
        if hit and time.time() - hit[1] < MENU_CACHE_TTL and Path(hit[0]).is_file():
            return hit[0]
        path = render_menu(title or "命令菜单", blocks, subtitle or "", style="ark")
        if path:
            if len(self._menu_cache) > 32:
                self._menu_cache.clear()
            self._menu_cache[key] = (path, time.time())
        return path

    def _audit(self, action: str, arg: str, qq: str, ok: bool, note: str = "") -> None:
        """管理员动服务器的操作留一行记录，出事能查。"""
        try:
            path = PLUGIN_DIR / "data" / "ark_audit.log"
            stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            stat = "成功" if ok else f"失败 {note}"
            arg = (arg or "").replace("\n", " ")[:80]
            with path.open("a", encoding="utf-8") as f:
                f.write(f"{stamp}\t{qq}\t{action}\t{arg}\t{stat}\n")
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[ark_audit] 写日志失败：{e}")

    # ---------------- 生命周期 ----------------
    async def initialize(self):
        self.monitor.start()
        self._backup_task = asyncio.create_task(self._backup_loop())

    async def _backup_loop(self) -> None:
        """每 12 小时把库和日志拷一份，出事了能回到前一天。"""
        while True:
            try:
                name, files, pruned = backup_data(PLUGIN_DIR / "data")
                logger.info(f"[ark_backup] 已备份到 data/backup/{name}（{len(files)} 个文件）")
                if pruned:
                    logger.info(f"[ark_backup] 清掉 {pruned} 份旧备份")
            except Exception as e:  # noqa: BLE001
                logger.warning(f"[ark_backup] 自动备份失败：{e}")
            await asyncio.sleep(BACKUP_EVERY)

    async def _push(self, text: str) -> None:
        """把掉线/恢复消息发到已订阅的会话。"""
        umo = self.monitor.umo
        if not umo:
            return
        chain = _chain(text)
        send = getattr(self.context, "send_message", None)
        if send is None:
            logger.warning("[ark_monitor] 这个 AstrBot 版本没有 context.send_message，推送跳过")
            return
        try:
            if chain is not None:
                await send(umo, chain)
            else:
                await send(umo, [Plain(text)])
        except Exception as e:  # noqa: BLE001
            logger.error(f"[ark_monitor] 推送失败：{e}")

    # ---------------- 消息入口 ----------------
    @filter.event_message_type(filter.EventMessageType.ALL)
    async def on_ark_message(self, event: AstrMessageEvent):
        text = (event.message_str or "").strip()
        if not text:
            try:
                text = (event.message_obj.message_str or "").strip()
            except Exception:  # noqa: BLE001
                text = ""
        logger.debug(f"[ark_rcon] 收到 {text!r}")
        if not text:
            return
        m = CMD_RE.match(text)
        if not m:
            return
        prefix, word, arg = m.group(1), m.group(2), m.group(3).strip()

        action = self.h.known(word)
        if action is None:
            return
        logger.debug(f"[ark_rcon] 命中 {word!r} → {action}")

        want = (self.cfg.command_prefix or "").strip()
        if want and prefix and prefix != want:
            logger.info(f"[ark_rcon] 前缀不匹配，丢弃（期望 {want!r}）")
            return

        audit = action in AUDIT_ACTIONS
        qq = self.h.sender_id(event)
        try:
            reply = await self.h.dispatch(action, arg, event)
        except CmdError as e:
            if audit:
                self._audit(action, arg, qq, False, str(e))
            yield event.plain_result(str(e))
            return
        except Exception as e:  # noqa: BLE001
            logger.exception(f"[ark_rcon] {word} 执行出错：{e}")
            if audit:
                self._audit(action, arg, qq, False, type(e).__name__)
            yield event.plain_result("出错了，原因记在服务器日志里了，让管理员看一眼。")
            return
        if audit:
            self._audit(action, arg, qq, True)

        if getattr(reply, "image", ""):
            img = PLUGIN_DIR / "images" / reply.image
            if img.is_file():
                try:
                    yield event.chain_result([
                        Plain(reply.text),
                        Image.fromFileSystem(str(img)),
                    ])
                    return
                except Exception as e:  # noqa: BLE001
                    logger.error(f"[ark_rcon] 发图失败：{e}")
                    try:
                        yield event.chain_result([
                            Plain(reply.text),
                            Image(file=str(img)),
                        ])
                        return
                    except Exception:  # noqa: BLE001
                        pass

        if self.cfg.enable_image and getattr(reply, "menu", None):
            path = self._menu_path(reply.title, reply.menu, reply.subtitle)
            if path:
                try:
                    yield event.chain_result([Image.fromFileSystem(path)])
                    return
                except Exception:
                    try:
                        yield event.chain_result([Image(file=path)])
                        return
                    except Exception:
                        pass

        if self.cfg.enable_image and (getattr(reply, "force_image", False) or len(reply.text) > 700):
            title, body = reply.as_image_text()
            path = render_png(title, body)
            if path:
                try:
                    yield event.chain_result([Image.fromFileSystem(path)])
                    return
                except Exception:
                    try:
                        yield event.chain_result([Image(file=path)])
                        return
                    except Exception:
                        pass
        yield event.plain_result(clip(reply.text, self.cfg.max_lines))

    async def terminate(self):
        try:
            await self.monitor.stop()
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[ark_monitor] 停止探测出错：{e}")
        if self._backup_task and not self._backup_task.done():
            self._backup_task.cancel()
        try:
            await self.pool.close_all()
        finally:
            self.store.close()
            self.presence.close()
