"""命令层：一条命令一行路由，普通命令和管理员命令分开放。"""
from __future__ import annotations

import asyncio
import shutil
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from .adapter import CommandAdapter, Player, parse_kv, parse_list_players
from .ark_text import clip, human_count, table
from .config import ArkConfig, ConfigError
from .dino import DinoNotFound
from .presence import fmt_duration
from .rcon import RconAuthError, RconError
from . import a2s
from . import rmaps

HELP_USER = [
    ("人数", "在线多少人，不用密码"),
    ("在线", "谁在线上（有 RCON 走 RCON，没有就走 Steam 查询）"),
    ("榜单 [总]", "本周在线时长排行；/榜单 总 看全部历史"),
    ("查倍率", "看当前采集/经验/驯服/成长/孵化倍率"),
    ("驯服 <恐龙> [等级]", "要多少麻醉药、多少肉、多久"),
    ("资源 [地图]", "各大地图的资源分布图，/资源 看地图列表"),
    ("恐龙 <名字>", "基础血攻负重眩晕，/恐龙 列表 看全部"),
    ("订阅提醒", "本群自动播报掉线/恢复、谁进服谁离服（管理员）"),
    ("存档", "立刻存一次档"),
    ("状态", "服务器通不通、延迟多少"),
    ("绑定 <游戏名或SteamID>", "把自己的 QQ 和游戏角色绑起来"),
    ("我的信息", "看自己绑的是谁"),
]

HELP_ADMIN = [
    ("广播 <文字>", "发到游戏内全服公告"),
    ("踢 <玩家> [理由]", "踢下线，支持 @ 人"),
    ("封禁 <玩家> / 解封 <SteamID>", "封号、解封"),
    ("给 <玩家> <物品> [数量]", "塞物品，如 /给 张三 raw_meat 50"),
    ("转移部落 <玩家> <部落ID>", "把这个人并到指定部落"),
    ("清野 / 时间 <小时>", "重刷野生龙 / 改游戏时间"),
    ("rcon <原生命令>", "直接发一条 RCON 命令"),
]

# 分组菜单：功能 / 娱乐 / 服务器 / 管理员。名字后面的词是分区别名。
# 行的写法：以 "^" 开头的是纯功能说明（不加 /）；其余按命令加 "/"。
MENU_SECTIONS = [
    (
        "功能菜单",
        ("功能", "日常", "查询", "func", "ai"),
        [
            ("^AI 对话", "@机器人 或私聊，多轮记忆"),
            ("^AI 识图", "发图片给它，能看懂再回答"),
            ("^联网搜索", "聊天里自动查网，不用命令"),
            ("^表情包", "聊天中按情绪自动配图"),
            ("^主动消息", "机器人偶尔主动来找你"),
            ("点歌 歌名", "多音源点歌，可带歌手名"),
            ("查歌词 歌名", "查歌词，可指定歌手"),
            ("菜单", "这份总菜单，可带分区名"),
        ],
    ),
    (
        "娱乐菜单",
        ("娱乐", "玩", "水群", "fun", "game"),
        [
            ("发言榜", "总榜，可带日期或日期段"),
            ("今日发言榜", "日榜；也可 本周/本月/本年发言榜"),
            ("发言榜里程碑", "看自己的水群成就卡"),
            ("立即打卡", "马上打卡，可带群号"),
            ("打卡统计", "打卡次数统计"),
            ("发说说 内容", "发 QQ 空间说说，可带图"),
            ("看说说 @人", "看别人发的说说"),
            ("评说说 序号", "评论说说；/赞说说 点赞"),
            ("查看访客", "看空间访客记录"),
            ("^搬史", "把别处好玩的消息转到群里"),
        ],
    ),
    (
        "服务器菜单",
        ("服务器", "服", "方舟", "ark", "srv", "server"),
        [
            ("人数", "在线多少人，带在线名单"),
            ("在线", "谁在线上（Steam / RCON）"),
            ("状态", "服务器通不通、往返延迟"),
            ("绑定 游戏名", "把自己的 QQ 绑到方舟角色"),
            ("我的信息", "看自己绑的是谁、在不在线"),
            ("恐龙 名字", "血攻负重眩晕；/恐龙 列表 看全部"),
            ("驯服 恐龙 等级", "多少麻醉药、多少肉、要多久"),
            ("资源 地图", "11 张中文资源分布图"),
            ("榜单", "本服在线时长排行"),
            ("查倍率", "采集 / 经验 / 驯服 / 成长 / 孵化"),
            ("订阅提醒", "掉线、进离服自动播报；/取消提醒 关掉"),
            ("存档", "立刻存一次档（要配 RCON）"),
        ],
    ),
    (
        "管理员菜单",
        ("管理员", "管理", "admin", "op"),
        [
            ("群管配置", "改群管参数；/群管重置 回默认"),
            ("禁言 秒数 @人", "单人禁言；/解禁 解人"),
            ("全禁 开/关", "开或关全员禁言"),
            ("改名 昵称 @人", "改群名片；/改头衔 改头衔"),
            ("添加打卡 时间 群号", "定时打卡；/查看打卡 /删除打卡 管理"),
            ("一键打卡", "把所有群立刻打卡一遍"),
            ("写说说 主题", "AI 写稿，通过后再发布"),
            ("登录Q音", "扫码登录音源；/登录酷狗 同理"),
            ("审计 条数", "看最近的操作记录，默认 10 条"),
            ("备份", "把库备份一份，留最近 7 份"),
            ("^入群验证", "新成员数学题验证（可开关）"),
        ],
    ),
]


# 配了 RCON 才会出现在管理员菜单里的方舟操作
ARK_ADMIN_EXTRA = [
    ("广播 文字", "发到游戏内全服公告"),
    ("踢 玩家 理由", "踢下线，支持 @ 人"),
    ("给 玩家 物品 数量", "塞物品，如 /给 张三 raw_meat 50"),
    ("rcon 原生命令", "直接发一条 RCON 命令"),
]


class CmdError(Exception):
    """可以甩给用户的错误。"""


# 备份要带走的东西：谁绑的谁、累计时长、掉线订阅、操作日志
BACKUP_FILES = ("ark_bind.db", "ark_presence.db", "monitor.json", "ark_audit.log")


def backup_data(data_dir, keep: int = 7) -> tuple[str, list[tuple[str, int]], int]:
    """拷一份到 data/backup/<时间>/，只留最近 keep 份。返回 (目录名, 文件清单, 清掉的份数)。"""
    src = Path(data_dir)
    root = src / "backup"
    root.mkdir(parents=True, exist_ok=True)
    name = datetime.now().strftime("%Y%m%d-%H%M%S")
    dst = root / name
    dst.mkdir(parents=True, exist_ok=True)
    files: list[tuple[str, int]] = []
    try:
        for fn in BACKUP_FILES:
            p = src / fn
            if p.is_file():
                shutil.copy2(p, dst / fn)
                files.append((fn, (dst / fn).stat().st_size))
        if not files:
            shutil.rmtree(dst, ignore_errors=True)
            raise CmdError("data 里没有可备份的库（新装的还没数据）。")
    except Exception:
        if not files:
            shutil.rmtree(dst, ignore_errors=True)
        raise
    olds = sorted([d for d in root.iterdir() if d.is_dir()], key=lambda d: d.name)
    pruned = 0
    if len(olds) > keep:
        for d in olds[:-keep]:
            shutil.rmtree(d, ignore_errors=True)
            pruned += 1
    return name, files, pruned


@dataclass
class Reply:
    text: str
    title: str = ""
    image: str = ""  # images/ 目录下的文件名，非空就额外发一张图
    force_image: bool = False  # True：不管多短都画成图（画不出来再退回文字）
    menu: list | None = None  # 分组菜单：[(分区名, [(命令, 说明), ...]), ...]，非空就画菜单图
    subtitle: str = ""  # 菜单图上的小字说明

    def as_image_text(self) -> tuple[str, list[str]]:
        lines = self.text.splitlines()
        title = self.title or (lines[0] if lines else "ARK")
        body = lines[1:] if len(lines) > 1 else lines
        return title, body


class ArkHandlers:
    def __init__(self, cfg: ArkConfig, dino, store, pool, logger=None, monitor=None,
                 presence=None, data_dir=None):
        self.cfg = cfg
        self.dino = dino
        self.store = store
        self.pool = pool
        self.log = logger
        self.monitor = monitor
        self.presence = presence
        self.data_dir = Path(data_dir) if data_dir else None

    def _data_dir(self) -> Path:
        if self.data_dir is None:
            raise CmdError("数据目录没挂上，重装插件试试。")
        return self.data_dir

    # ---------------- 权限 / 工具 ----------------
    @staticmethod
    def sender_id(event) -> str:
        try:
            return str(event.get_sender_id())
        except Exception:
            return ""

    @staticmethod
    def sender_name(event) -> str:
        try:
            return str(event.get_sender_name())
        except Exception:
            return ""

    @staticmethod
    def sender_role(event) -> str:
        for attr in ("role",):
            v = getattr(event, attr, None)
            if isinstance(v, str) and v:
                return v
        sender = getattr(getattr(event, "message_obj", None), "sender", None)
        if isinstance(sender, dict):
            return str(sender.get("role") or "")
        return str(getattr(sender, "role", "") or "")

    @staticmethod
    def at_targets(event) -> list[str]:
        out: list[str] = []
        try:
            for comp in event.message_obj.message:
                qq = getattr(comp, "qq", None)
                if qq and type(comp).__name__.lower().endswith("at"):
                    out.append(str(qq))
        except Exception:
            pass
        return out

    def is_admin(self, event) -> bool:
        qq = self.sender_id(event)
        if qq and qq in self.cfg.admins:
            return True
        if self.cfg.allow_group_admin and self.sender_role(event) in ("admin", "owner"):
            return True
        return False

    def need_admin(self, event) -> None:
        if not self.is_admin(event):
            raise CmdError("这条只有管理员能用。")

    async def _srv(self, name: str | None = None):
        try:
            srv = self.cfg.server(name)
        except ConfigError as e:
            raise CmdError(str(e))
        if not srv.ready:
            raise CmdError(
                "这台服没配 RCON（服主没给密码），存档/踢人/广播这类操作不了。\n"
                "不用 RCON 也能用的：/人数 /在线 /恐龙 /驯服 /状态"
            )
        return srv

    async def _srv_any(self, name: str | None = None):
        """不要求 RCON 配好，只为了查人数这类只读操作。"""
        try:
            return self.cfg.server(name)
        except ConfigError as e:
            raise CmdError(str(e))

    async def _a2s(self, srv) -> "a2s.ServerInfo":
        if not srv.host:
            raise CmdError("还没配置服务器：面板里填 IP 和游戏端口。")
        if not srv.can_query:
            raise CmdError("面板里填一下「游戏端口」（玩家连服时用的那个端口，比如 14308），才能查人数。")
        try:
            return await a2s.query(srv.host, srv.game_port, timeout=min(4.0, self.cfg.rcon_timeout))
        except a2s.A2SError as e:
            raise CmdError(f"查不到：{e}")

    async def _exec(self, srv, cmd: str) -> str:
        try:
            return await self.pool.exec(srv, cmd)
        except RconAuthError as e:
            raise CmdError(f"{e}\n去 GameUserSettings.ini 对一下 ServerAdminPassword。")
        except RconError as e:
            raise CmdError(f"RCON 出错：{e}")
        except Exception as e:  # noqa: BLE001
            raise CmdError(f"RCON 出错：{e}")

    async def _players(self, srv) -> list[Player]:
        raw = await self._exec(srv, CommandAdapter(srv.game).list_players())
        return parse_list_players(raw)

    async def _resolve_player(self, srv, ref: str) -> Player:
        ref = (ref or "").strip().strip('"')
        if not ref:
            raise CmdError("要指定玩家：@他，或者写游戏名 / SteamID。")
        players = await self._players(srv)
        if not players:
            raise CmdError("现在没人在线。")
        for p in players:
            if ref in (p.player_id, p.steam_id):
                return p
        bind = self.store.by_player(ref, srv.name)
        if bind and bind.get("steam_id"):
            for p in players:
                if p.steam_id == bind["steam_id"]:
                    return p
        low = ref.lower()
        exact = [p for p in players if p.name.lower() == low]
        if exact:
            return exact[0]
        fuzzy = [p for p in players if low in p.name.lower()]
        if len(fuzzy) == 1:
            return fuzzy[0]
        if len(fuzzy) > 1:
            raise CmdError("匹配到多个玩家：" + "、".join(p.name for p in fuzzy[:5]) + "，写全一点。")
        raise CmdError(f"在线名单里没有「{ref}」，/在线 看一下。")

    # ---------------- 普通命令 ----------------
    async def menu(self, arg: str, event) -> Reply:
        """分组菜单出图：/菜单、/菜单 娱乐、/菜单 管理员 ……"""
        want = (arg or "").strip()
        admin = self.is_admin(event)
        has_rcon = any(s.ready for s in self.cfg.servers)
        blocks: list[tuple[str, list[list[str]]]] = []
        for name, keys, rows in MENU_SECTIONS:
            if name.startswith("管理员") and not admin:
                continue
            r = [list(x) for x in rows]
            if name.startswith("管理员") and has_rcon:
                r += [list(x) for x in ARK_ADMIN_EXTRA]
            blocks.append((name, r))
        if want:
            matched = [
                name for name, keys, _ in MENU_SECTIONS
                if want in name or any(want.lower() == k.lower() for k in keys)
            ]
            if not matched:
                raise CmdError("没有这个分区。可选：功能 / 娱乐 / 服务器 / 管理员")
            blocks = [b for b in blocks if b[0] in matched]
            if not blocks:
                raise CmdError("这块只有管理员能看（管理员菜单要有 RCON 才列出来）。")

        lines: list[str] = []
        for name, rows in blocks:
            lines.append(f"【{name}】")
            for cmd, desc in rows:
                label = cmd[1:] if str(cmd).startswith("^") else "/" + cmd
                lines.append(f"{label}  {desc}")
            lines.append("")
        if not has_rcon:
            lines.append("这台服没开 RCON，踢人 / 广播 / 给物品 / 存档 这类操作命令用不了。")
        lines.append("命令带服务器名也行，如 /在线 仙境")
        title = "命令菜单" if not want else blocks[0][0]
        return Reply(
            "\n".join(lines),
            title,
            menu=blocks,
            subtitle="发 /菜单 功能|娱乐|服务器|管理员 只看一块",
        )

    async def board(self, arg: str) -> Reply:
        """在线时长排行：默认本周，/榜单 总 看全部历史。"""
        if self.presence is None:
            return Reply("在线统计模块没加载起来，重装插件试试。", "在线统计")
        arg = (arg or "").strip()
        if arg in ("总", "全部", "all", "历史"):
            srv = await self._srv_any(None)
            since = 0.0
            scope = "全部历史"
        else:
            srv = await self._srv_any(arg or None)
            since = self._week_start()
            scope = "本周"
        rows = self.presence.board(srv.name, since, limit=10)
        if not rows:
            return Reply(
                f"{srv.label()} {scope}在线榜\n还没有记录。榜单靠后台每轮探测攒数据，"
                "有人进出服后就会开始统计。",
                "在线榜单",
            )
        head = f"{srv.label()} {scope}在线榜"
        body = table(
            ["#", "玩家", "在线时长", "进服"],
            [
                [str(i + 1), r["player"], fmt_duration(r["seconds"]), str(r["joins"])]
                for i, r in enumerate(rows)
            ],
            ["right", "left", "right", "right"],
        )
        online = len(self.presence.active(srv.name))
        start_txt = (
            datetime.fromtimestamp(since).strftime("%m-%d %H:%M") if since else "最早的记录"
        )
        tail = f"统计自 {start_txt} · 此刻在线 {online} 人"
        return Reply(head + "\n" + "\n".join(body) + "\n" + tail, head)

    @staticmethod
    def _week_start(now: float | None = None) -> float:
        dt = datetime.fromtimestamp(now or time.time())
        monday = dt.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=dt.weekday())
        return monday.timestamp()

    async def rates(self, arg: str) -> Reply:
        srv = await self._srv(arg or None)
        ad = CommandAdapter(srv.game)
        lines: list[str] = []
        cmd = ad.server_settings()
        got = False
        if cmd:
            raw = await self._exec(srv, cmd)
            kv = parse_kv(raw)
            mapping = [
                ("采集", "HarvestAmountMultiplier"),
                ("经验", "XPMultiplier"),
                ("驯服", "TamingSpeedMultiplier"),
                ("成长", "BabyMatureSpeedMultiplier"),
                ("孵化", "EggHatchSpeedMultiplier"),
                ("驯服食物", "DinoCharacterFoodDrainMultiplier"),
                ("驯服眩晕", "DinoCharacterTorporDrainMultiplier"),
            ]
            rows = [[label, kv.get(key, "—")] for label, key in mapping if kv.get(key)]
            if rows:
                lines.extend(table(["项目", "倍率"], rows, ["left", "right"]))
                got = True
        if not got:
            if srv.rates:
                lines.append(srv.rates)
                if srv.weekend_rates:
                    lines.append(f"周末：{srv.weekend_rates}")
            else:
                lines.append(
                    "这台服（ASE）不支持从 RCON 读倍率。\n"
                    "面板「倍率」一栏填一段文字，这里就会原样显示，例：采集3 经验3 驯服3 成长5 孵化15"
                )
        head = f"{srv.label()} 倍率"
        return Reply(head + "\n" + "\n".join(lines), head)

    @staticmethod
    def _name_grid(names) -> list[str]:
        """玩家名单排成两列（人多时），少人就一列。"""
        rows = [[str(i + 1), n] for i, n in enumerate(names)]
        if len(rows) <= 12:
            return table(["#", "玩家"], rows, ["right", "left"])
        half = (len(rows) + 1) // 2
        left, right = rows[:half], rows[half:]
        for i in range(len(left)):
            left[i] = left[i] + (right[i] if i < len(right) else ["", ""])
        return table(["#", "玩家", "#", "玩家"], left, ["right", "left", "right", "left"])

    async def online(self, arg: str) -> Reply:
        srv = await self._srv_any(arg or None)
        err: CmdError | None = None
        if srv.ready:
            try:
                players = await self._players(srv)
                head = srv.label()
                if not players:
                    return Reply(f"{head}\n在线 0 人\n现在没人，服务器还醒着。", head, force_image=True)
                rows = [[str(i + 1), p.name, p.player_id] for i, p in enumerate(players)]
                body = table(["#", "玩家", "ID"], rows, ["right", "left", "right"])
                return Reply(
                    f"{head}\n在线 {len(players)} 人\n\n" + "\n".join(body),
                    head,
                    force_image=True,
                )
            except CmdError as e:
                err = e

        # RCON 不可用 → 退回 Steam 公开查询（名字可以拿到，ID 拿不到）
        info = await self._a2s(srv)
        head = info.name or srv.label()
        if not info.players_list:
            note = "名单读不到，只有人数。" + (f"\n（RCON：{err}）" if err else "")
            return Reply(
                f"{head}\n在线 {info.players}/{info.max_players} 人\n{note}", head, force_image=True
            )
        tail = "（RCON 没通，名单来自 Steam 查询，看不到玩家 ID）" if err else (
            "（名单来自 Steam 查询；配了 RCON 才能看到玩家 ID）"
        )
        lines = [f"在线 {info.players}/{info.max_players} 人", f"地图 {info.map}", ""]
        lines.extend(self._name_grid(info.players_list))
        lines += ["", tail]
        return Reply(head + "\n" + "\n".join(lines), head, force_image=True)

    async def count(self, arg: str) -> Reply:
        srv = await self._srv_any(arg or None)
        info = await self._a2s(srv)
        head = f"{info.name or srv.label()}"
        lines = [f"在线 {info.players} / {info.max_players} 人", f"地图 {info.map}"]
        if info.players_list:
            lines.append("")
            lines.extend(self._name_grid(info.players_list))
        elif info.players:
            lines.append("名单读不到，只有人数。")
        return Reply(head + "\n" + "\n".join(lines), head, force_image=True)

    async def save(self, arg: str) -> Reply:
        srv = await self._srv(arg or None)
        start = time.time()
        await self._exec(srv, CommandAdapter(srv.game).save_world())
        await asyncio.sleep(0.6)
        return Reply(f"{srv.label()}\n存档指令已发出，用时 {time.time() - start:.1f} 秒。", "存档")

    async def tame(self, arg: str) -> Reply:
        parts = (arg or "").split()
        if not parts:
            raise CmdError("这样用：/驯服 霸王龙 或者 /驯服 霸王龙 150")
        level = 1
        name_parts = parts
        if parts[-1].isdigit():
            level = int(parts[-1])
            name_parts = parts[:-1]
        name = " ".join(name_parts)
        try:
            d = self.dino.find(name)
            est = self.dino.estimate(d, level)
        except DinoNotFound as e:
            raise CmdError(str(e))
        head = f"{d['name']}（等级 {level}）驯服估算"
        lines = [
            f"基础：血 {d.get('hp')} · 攻 {d.get('damage')} · 负重 {d.get('weight')} · 眩晕 {d.get('torpor')}",
            f"最爱：{est.preferred}",
            f"麻醉药：约 {est.narcotics} 支（防止中途醒）",
            f"{est.food_name}：约 {est.food_count} 个",
            f"眩晕能撑：约 {est.duration}",
        ]
        if d.get("note"):
            lines.append(f"备注：{d['note']}")
        lines.append("估算值，等级加点和模组会让实际有偏差。")
        return Reply(head + "\n" + "\n".join(lines), head)

    async def dino_info(self, arg: str) -> Reply:
        q = (arg or "").strip()
        if q in ("列表", "list", "全部"):
            names = self.dino.names()
            rows = [[str(i + 1), n] for i, n in enumerate(names)]
            half = (len(rows) + 1) // 2
            left, right = rows[:half], rows[half:]
            for i in range(len(left)):
                left[i] = left[i] + (right[i] if i < len(right) else ["", ""])
            body = table(["#", "恐龙", "#", "恐龙"], left, ["right", "left", "right", "left"])
            return Reply(f"已收录 {len(names)} 只\n" + "\n".join(body), "恐龙图鉴")
        try:
            d = self.dino.find(q)
        except DinoNotFound as e:
            raise CmdError(str(e))
        head = d["name"]
        lines = [
            f"血 {d.get('hp')} · 攻 {d.get('damage')} · 负重 {d.get('weight')} · 眩晕 {d.get('torpor') or '不能晕驯'}",
            f"最爱 {self.dino.food_name(d.get('preferred', ''))} · 常用 {self.dino.food_name(d.get('food', ''))}",
        ]
        if d.get("aliases"):
            lines.append("别名：" + "、".join(map(str, d["aliases"][:6])))
        if d.get("note"):
            lines.append(f"备注：{d['note']}")
        return Reply(head + "\n" + "\n".join(lines), head)

    async def status(self, arg: str) -> Reply:
        srv = await self._srv_any(arg or None)
        if srv.ready:
            start = time.time()
            try:
                players = await self._players(srv)
                ms = (time.time() - start) * 1000
                rows = [
                    ["服务器", srv.label()],
                    ["在线", f"{len(players)} 人"],
                    ["RCON", "正常"],
                    ["往返", f"{ms:.0f} ms"],
                ]
                body = table(["项目", "数值"], rows, ["left", "left"])
                text = "服务器状态\n" + "\n".join(body)
                return Reply(text, "服务器状态", force_image=True)
            except CmdError:
                pass
        # 没有 RCON（或 RCON 挂了）就退回 Steam 查询
        start = time.time()
        info = await self._a2s(srv)
        ms = (time.time() - start) * 1000
        rows = [
            ["服务器", info.name or srv.label()],
            ["在线", f"{info.players} / {info.max_players} 人"],
            ["地图", info.map],
            ["Steam 往返", f"{ms:.0f} ms"],
            ["RCON", "正常" if srv.ready else "未配置"],
        ]
        body = table(["项目", "数值"], rows, ["left", "left"])
        text = "服务器状态\n" + "\n".join(body)
        return Reply(text, "服务器状态", force_image=True)

    async def bind(self, arg: str, event) -> Reply:
        srv = await self._srv(None)
        q = (arg or "").strip()
        if not q:
            raise CmdError("这样用：/绑定 你的游戏名  或者  /绑定 7656119xxxxxxxxxx")
        qq = self.sender_id(event)
        steam_id, player = "", q
        if q.isdigit() and len(q) >= 15:
            steam_id = q
            try:
                for p in await self._players(srv):
                    if p.steam_id == q:
                        player = p.name
                        break
            except CmdError:
                pass
        self.store.bind(qq, srv.name, steam_id, player)
        return Reply(f"已绑定：QQ {qq} → {player}" + (f"（{steam_id}）" if steam_id else "") + "\n绑定后 @ 你 就能直接执行管理命令。", "绑定")

    async def me(self, arg: str, event) -> Reply:
        srv = await self._srv(None)
        info = self.store.of_qq(self.sender_id(event), srv.name)
        if not info:
            return Reply("你还没绑定，发 /绑定 游戏名 就行。", "我的信息")
        lines = [f"QQ：{info['qq']}", f"游戏名：{info['player'] or '—'}", f"SteamID：{info['steam_id'] or '—'}"]
        try:
            players = await self._players(srv)
            hit = [p for p in players if (info["steam_id"] and p.steam_id == info["steam_id"]) or p.name == info["player"]]
            lines.append("状态：" + (f"在线（ID {hit[0].player_id}）" if hit else "离线"))
        except CmdError:
            pass
        return Reply("\n".join(lines), "我的信息")

    # ---------------- 管理员命令 ----------------
    async def broadcast(self, arg: str, event) -> Reply:
        self.need_admin(event)
        srv = await self._srv(None)
        msg = (arg or "").strip()
        if not msg:
            raise CmdError("要说什么？/广播 今晚八点集合")
        await self._exec(srv, CommandAdapter(srv.game).broadcast(msg))
        return Reply(f"已广播到 {srv.label()}：{msg}", "广播")

    async def kick(self, arg: str, event) -> Reply:
        self.need_admin(event)
        srv = await self._srv(None)
        ats = self.at_targets(event)
        ref, reason = arg.strip(), ""
        if ats:
            info = self.store.of_qq(ats[0], srv.name)
            if not info or not (info.get("steam_id") or info.get("player")):
                raise CmdError("这个人没绑定，先让他发 /绑定 游戏名，或者直接写游戏名。")
            ref = info.get("steam_id") or info.get("player")
            reason = arg.strip()
        else:
            parts = arg.split(maxsplit=1)
            ref = parts[0] if parts else ""
            reason = parts[1] if len(parts) > 1 else ""
        p = await self._resolve_player(srv, ref)
        await self._exec(srv, CommandAdapter(srv.game).kick(p.player_id, reason))
        return Reply(f"踢了 {p.label()}" + (f"：{reason}" if reason else ""), "踢人")

    async def ban(self, arg: str, event) -> Reply:
        self.need_admin(event)
        srv = await self._srv(None)
        ats = self.at_targets(event)
        ref = arg.strip()
        if ats:
            info = self.store.of_qq(ats[0], srv.name)
            if not info or not info.get("steam_id"):
                raise CmdError("这个人没绑定 SteamID，没法封，直接写 SteamID。")
            ref = info["steam_id"]
        if not ref:
            raise CmdError("这样用：/封禁 @某人 或者 /封禁 7656119xxxxxxxxxx")
        if ref.isdigit() and len(ref) >= 15:
            steam_id = ref
        else:
            p = await self._resolve_player(srv, ref)
            steam_id = p.steam_id
            if not steam_id:
                raise CmdError("拿不到他的 SteamID，用 /封禁 SteamID 直接封。")
        await self._exec(srv, CommandAdapter(srv.game).ban(steam_id))
        await self._exec(srv, CommandAdapter(srv.game).kick(steam_id, "banned"))
        return Reply(f"已封禁 {steam_id}", "封禁")

    async def unban(self, arg: str, event) -> Reply:
        self.need_admin(event)
        srv = await self._srv(None)
        steam_id = arg.strip()
        if not (steam_id.isdigit() and len(steam_id) >= 15):
            raise CmdError("解封要写完整 SteamID（17 位）。")
        await self._exec(srv, CommandAdapter(srv.game).unban(steam_id))
        return Reply(f"已解封 {steam_id}", "解封")

    async def give(self, arg: str, event) -> Reply:
        self.need_admin(event)
        srv = await self._srv(None)
        parts = arg.split()
        if len(parts) < 2:
            raise CmdError("这样用：/给 玩家名 raw_meat 50   （蓝图路径也行）")
        qty = 1
        if parts[-1].isdigit():
            qty = int(parts.pop())
        if len(parts) < 2:
            raise CmdError("少了物品：/给 玩家名 raw_meat 50")
        item = parts.pop()
        ref = " ".join(parts)
        p = await self._resolve_player(srv, ref)
        await self._exec(srv, CommandAdapter(srv.game).give(p.player_id, item, qty))
        return Reply(f"给 {p.name} 发了 {item} × {qty}", "给物品")

    async def transfer(self, arg: str, event) -> Reply:
        self.need_admin(event)
        srv = await self._srv(None)
        ats = self.at_targets(event)
        tribe_id = ""
        ref = ""
        if ats:
            info = self.store.of_qq(ats[0], srv.name)
            if not info or not (info.get("steam_id") or info.get("player")):
                raise CmdError("这个人没绑定，先让他发 /绑定 游戏名。")
            ref = info.get("steam_id") or info.get("player")
            tribe_id = arg.strip()
        else:
            parts = arg.split()
            if len(parts) >= 2:
                tribe_id = parts[-1]
                ref = " ".join(parts[:-1])
            elif len(parts) == 1:
                ref = parts[0]
        if not ref:
            raise CmdError("这样用：/转移部落 @某人 部落ID   或者   /转移部落 玩家名 部落ID")
        if not tribe_id:
            raise CmdError("少了部落 ID。先 /rcon GetTribeIdFromPlayer <玩家ID> 查到目标部落的 ID。")
        p = await self._resolve_player(srv, ref)
        await self._exec(srv, CommandAdapter(srv.game).transfer_tribe(p.player_id, tribe_id))
        return Reply(
            f"{p.label()} 已发出并入部落 {tribe_id} 的指令。\n"
            "如果没生效：确认部落 ID 对不对，玩家得在线；指令只对在线玩家有效。",
            "转移部落",
        )

    async def wipe(self, arg: str, event) -> Reply:
        self.need_admin(event)
        srv = await self._srv(None)
        await self._exec(srv, CommandAdapter(srv.game).destroy_wild())
        return Reply("野生龙清理指令已发出，刷新要等一会儿。", "清野")

    async def settime(self, arg: str, event) -> Reply:
        self.need_admin(event)
        srv = await self._srv(None)
        hour = arg.strip()
        if not hour.isdigit() or not 0 <= int(hour) <= 23:
            raise CmdError("这样用：/时间 18   （0-23 点）")
        await self._exec(srv, CommandAdapter(srv.game).set_time(int(hour)))
        return Reply(f"游戏时间已设到 {int(hour):02d}:00", "时间")

    async def resources(self, arg: str) -> Reply:
        name = arg.strip()
        if not name:
            return Reply(rmaps.list_text(), "资源分布")
        m = rmaps.find(name)
        if m is None:
            raise CmdError(f"没有「{name}」这张图。发 /资源 看地图列表。")
        if not rmaps.has_image(m):
            return Reply(f"{m.title()}\n{m.note}", "资源分布")
        body = f"{m.title()} 资源分布"
        if m.note:
            body += f"\n{m.note}"
        return Reply(body, "资源分布", image=m.image)

    # ---------------- 掉线提醒 ----------------
    async def notify_on(self, arg: str, event) -> Reply:
        self.need_admin(event)
        if self.monitor is None:
            raise CmdError("掉线提醒模块没加载起来，重装插件试试。")
        umo = ""
        try:
            umo = str(event.unified_msg_origin or "")
        except Exception:  # noqa: BLE001
            umo = ""
        if not umo:
            raise CmdError("这条消息拿不到会话标识，在群里再发一次。")
        self.monitor.set_umo(umo)
        if self.monitor._task is None or self.monitor._task.done():
            self.monitor.start()
        srv = self.monitor._srv()
        where = f"{srv.name}（{srv.map_name}）" if srv else "（没配可探测的服务器）"
        return Reply(
            f"已订阅掉线提醒：{where}\n"
            "服务器掉线会在本群播报，恢复后再报一次在线人数。\n"
            "不用了发 /取消提醒。",
            "掉线提醒",
        )

    async def notify_off(self, arg: str, event) -> Reply:
        self.need_admin(event)
        if self.monitor is None:
            raise CmdError("掉线提醒模块没加载起来，重装插件试试。")
        self.monitor.set_umo("")
        return Reply("已取消本群掉线提醒。", "掉线提醒")

    async def monitor_state(self, arg: str) -> Reply:
        if self.monitor is None:
            return Reply("掉线提醒模块没加载。", "掉线提醒")
        return Reply(self.monitor.status_line(), "掉线提醒")

    async def raw(self, arg: str, event) -> Reply:
        self.need_admin(event)
        srv = await self._srv(None)
        cmd = arg.strip()
        if not cmd:
            raise CmdError("要发什么？/rcon ListPlayers")
        out = await self._exec(srv, CommandAdapter(srv.game).raw(cmd))
        if not out:
            out = "（这条命令没有返回内容，通常是正常执行了）"
        lines = out.splitlines()
        text = clip("\n".join(lines), max(8, self.cfg.max_lines))
        return Reply(f"$ {cmd}\n{text}", "RCON")

    # ---------------- 运维小工具 ----------------
    async def audit_log(self, arg: str, event) -> Reply:
        """最近的管理操作：/审计 20"""
        self.need_admin(event)
        path = self._data_dir() / "ark_audit.log"
        if not path.is_file():
            return Reply("还没有操作记录。广播、踢人、封禁、改倍率这类才会记一行。", "审计日志")
        n = 10
        first = (arg or "").strip().split(" ")[0]
        if first:
            try:
                n = int(first)
            except ValueError:
                raise CmdError("条数写数字，比如 /审计 20。")
        n = max(1, min(n, 50))
        raw = path.read_text(encoding="utf-8", errors="replace").splitlines()
        if not raw:
            return Reply("日志是空的。", "审计日志")
        rows = []
        for ln in raw[-n:]:
            parts = (ln.split("\t") + [""] * 5)[:5]
            stamp, qq, action, detail, stat = parts
            what = (action + (" " + detail if detail else "")).strip()
            rows.append([stamp[5:16] if len(stamp) >= 16 else stamp, qq, what, stat])
        body = "\n".join(table(["时间", "QQ", "操作", "结果"], rows))
        return Reply(f"最近 {len(rows)} 条（共 {len(raw)} 条）：\n{body}", "审计日志")

    async def backup(self, arg: str, event) -> Reply:
        """手动备份：/备份"""
        self.need_admin(event)
        try:
            name, files, pruned = backup_data(self._data_dir())
        except CmdError:
            raise
        except Exception as e:  # noqa: BLE001
            raise CmdError(f"备份失败：{e}")
        lines = [f"已备份到 data/backup/{name}："]
        for fn, size in files:
            lines.append(f"{fn}  {max(1, size // 1024)} KB")
        if pruned:
            lines.append(f"顺手清掉 {pruned} 份最旧的")
        return Reply("\n".join(lines), "数据备份")

    # ---------------- 路由 ----------------
    ROUTES = {
        "帮助": "menu", "help": "menu", "命令": "menu", "菜单": "menu", "menu": "menu",
        "功能": "menu:功能", "功能菜单": "menu:功能", "娱乐": "menu:娱乐", "娱乐菜单": "menu:娱乐",
        "服务器菜单": "menu:服务器", "管理员菜单": "menu:管理员",
        "人数": "count", "在线人数": "count", "多少人在线": "count", "count": "count", "pop": "count",
        "查倍率": "rates", "倍率": "rates", "rates": "rates",
        "在线": "online", "online": "online", "谁在线": "online",
        "榜单": "board", "排行": "board", "排行榜": "board", "在线榜": "board", "board": "board",
        "存档": "save", "save": "save",
        "驯服": "tame", "tame": "tame",
        "资源": "resources", "资源分布": "resources", "资源图": "resources",
        "矿点": "resources", "地图资源": "resources", "rmap": "resources", "resources": "resources",
        "订阅提醒": "notify_on", "提醒订阅": "notify_on", "订阅": "notify_on", "通知订阅": "notify_on",
        "取消提醒": "notify_off", "关闭提醒": "notify_off", "退订": "notify_off",
        "提醒状态": "monitor_state", "提醒": "monitor_state",
        "恐龙": "dino", "dino": "dino",
        "状态": "status", "status": "status",
        "绑定": "bind", "bind": "bind",
        "我的信息": "me", "me": "me",
        "广播": "broadcast", "broadcast": "broadcast",
        "踢": "kick", "kick": "kick",
        "封禁": "ban", "ban": "ban",
        "解封": "unban", "unban": "unban",
        "给": "give", "give": "give",
        "转移部落": "transfer", "转移": "transfer", "transfer": "transfer",
        "清野": "wipe", "wipe": "wipe",
        "时间": "settime", "settime": "settime",
        "rcon": "raw",
        "审计": "audit_log", "审计日志": "audit_log", "操作记录": "audit_log", "audit": "audit_log",
        "备份": "backup", "数据备份": "backup", "backup": "backup",
    }

    ACTIONS_WITH_EVENT = {
        "menu", "bind", "me", "broadcast", "kick", "ban", "unban", "give", "transfer",
        "wipe", "settime", "raw", "notify_on", "notify_off", "audit_log", "backup",
    }

    def known(self, word: str) -> str | None:
        return self.ROUTES.get(word.strip().lower()) or self.ROUTES.get(word.strip())

    async def dispatch(self, action: str, arg: str, event) -> Reply:
        if ":" in action:  # 形如 menu:娱乐 —— 把分区名当参数带进去
            action, extra = action.split(":", 1)
            arg = (extra + " " + arg).strip()
        handler = getattr(self, action)
        if action in self.ACTIONS_WITH_EVENT:
            return await handler(arg, event)
        return await handler(arg)
