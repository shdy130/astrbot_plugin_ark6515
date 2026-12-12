"""插件入口：前缀解析 → 路由 → 文本 / 图片回复。"""
from __future__ import annotations

import re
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
from .ark_core.handlers import ArkHandlers, CmdError
from .ark_core.monitor import ServerMonitor
from .ark_core.presence import PresenceStore
from .ark_core.rcon import RconPool
from .ark_core.store import BindStore

PLUGIN_DIR = Path(__file__).parent
PREFIXES = ("/", "!", "！", "。", "#")
CMD_RE = re.compile(r"^([/!！。#]?)\s*(\S+)\s*(.*)$", re.S)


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


@register("astrbot_plugin_ark6515", "7lin", "方舟服务器助手 · 全功能菜单", "0.6.1")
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
            monitor=self.monitor, presence=self.presence,
        )
        logger.info(
            f"[ark_rcon] 已加载，服务器 {len(self.cfg.servers)} 台，"
            f"管理员 {len(self.cfg.admins)} 人，恐龙 {len(self.dino.dinos)} 只，"
            f"图文卡片 {image_backend()}"
        )

    # ---------------- 生命周期 ----------------
    async def initialize(self):
        self.monitor.start()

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

        try:
            reply = await self.h.dispatch(action, arg, event)
        except CmdError as e:
            yield event.plain_result(str(e))
            return
        except Exception as e:  # noqa: BLE001
            logger.error(f"[ark_rcon] {word} 执行出错：{e}")
            yield event.plain_result(f"出错了：{e}")
            return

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
            path = render_menu(reply.title or "命令菜单", reply.menu, reply.subtitle or "", style="ark")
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
        try:
            await self.pool.close_all()
        finally:
            self.store.close()
            self.presence.close()
