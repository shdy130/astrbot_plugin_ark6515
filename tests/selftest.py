"""离线自测：不依赖 AstrBot，直接测 ark_core。运行方式：

    python tests/selftest.py
"""
from __future__ import annotations

import asyncio
import os
import struct
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from ark_core.adapter import CommandAdapter, parse_kv, parse_list_players  # noqa: E402
from ark_core.ark_text import clip, table, w  # noqa: E402
from ark_core.config import load_config  # noqa: E402
from ark_core.dino import DinoDB, DinoNotFound  # noqa: E402
from ark_core.handlers import ArkHandlers, CmdError  # noqa: E402
from ark_core.presence import PresenceStore, fmt_duration, join_text, leave_text  # noqa: E402
from ark_core.rcon import RconClient, RconError  # noqa: E402
from ark_core.store import BindStore  # noqa: E402
from ark_core import a2s  # noqa: E402
from ark_core import rmaps  # noqa: E402
import ark_core.handlers as hmod  # noqa: E402

PASS = 0
FAIL = 0


def check(name: str, cond: bool, extra: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
    else:
        FAIL += 1
        print(f"  ✗ {name} {extra}")


# ---------------------------------------------------------------- 假 RCON 服务端
class FakeRconServer:
    """最小实现：认证 + 命令 + 多包返回。"""

    def __init__(self, password="pw", payload=None):
        self.password = password
        self.payload = payload or "ok"
        self.server = None
        self.port = 0
        self.commands: list[str] = []

    async def start(self):
        self.server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]
        return self

    async def _handle(self, reader, writer):
        try:
            while True:
                head = await reader.readexactly(4)
                (size,) = struct.unpack("<i", head)
                data = await reader.readexactly(size)
                req_id, ptype = struct.unpack("<ii", data[:8])
                body = data[8:-2].decode()
                if ptype == 3:
                    if body == self.password:
                        writer.write(self._pack(req_id, 2, ""))
                    else:
                        writer.write(self._pack(-1, 2, ""))
                    await writer.drain()
                elif ptype == 2:
                    self.commands.append(body)
                    text = self.payload
                    half = len(text) // 2 or 1
                    writer.write(self._pack(req_id, 0, text[:half]))
                    writer.write(self._pack(req_id, 0, text[half:]))
                    await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionResetError):
            pass
        finally:
            writer.close()

    @staticmethod
    def _pack(req_id, ptype, body):
        payload = struct.pack("<ii", req_id, ptype) + body.encode() + b"\x00\x00"
        return struct.pack("<i", len(payload)) + payload

    async def stop(self):
        self.server.close()
        await self.server.wait_closed()


# ---------------------------------------------------------------- 假 event
class FakeMsgObj:
    def __init__(self, message=None):
        self.message = message or []
        self.sender = {"role": "member"}


class FakeAt:
    def __init__(self, qq):
        self.qq = qq


class FakeEvent:
    def __init__(self, qq="10001", role="member", message=None):
        self._qq = qq
        self.role = role
        self.message_obj = FakeMsgObj(message)
        self.message_str = ""

    def get_sender_id(self):
        return self._qq

    def get_sender_name(self):
        return "tester"


LIST_PLAYERS = """0. 76561198000000001, 张三, 111
1. 76561198000000002, 李四, 222
2. 76561198000000003, Bob, 333"""


def test_a2s():
    print("· a2s")

    def cstr(s: str) -> bytes:
        return s.encode() + b"\x00"

    info_pkt = (
        b"\xFF\xFF\xFF\xFF\x49"
        + b"\x11"
        + cstr("6515 泰尼亚 PVE无印痕")
        + cstr("TaeniaStella")
        + cstr("ShooterGame")
        + cstr("ARK: Survival Evolved")
        + (346110 & 0xFFFF).to_bytes(2, "little")
        + bytes([7, 50, 0])
    )
    info = a2s.parse_info(info_pkt)
    check("服务器名", "6515" in info.name, info.name)
    check("地图", info.map == "TaeniaStella", info.map)
    check("人数", info.players == 7 and info.max_players == 50, f"{info.players}/{info.max_players}")

    players_pkt = b"\xFF\xFF\xFF\xFF\x44" + bytes([2])
    for i, name in enumerate(["吃莽莽", "雨落下"]):
        players_pkt += bytes([i]) + cstr(name) + (0).to_bytes(4, "little") + struct.pack("<f", 3600.0)
    names = a2s.parse_players(players_pkt)
    check("名单", names == ["吃莽莽", "雨落下"], str(names))

    try:
        a2s.parse_info(b"\xFF\xFF\xFF\xFF\x45xx")
        check("格式错误抛错", False)
    except a2s.A2SError:
        check("格式错误抛错", True)


async def test_count_fallback():
    print("· 人数（无 RCON 走 Steam 查询）")
    cfg = load_config(
        {"server_host": "1.2.3.4", "rcon_port": 27020, "game_port": 14308, "map_name": "TaeniaStella"},
        ROOT,
    )
    check("无密码时 ready=False", not cfg.servers[0].ready)
    check("游戏端口解析", cfg.servers[0].game_port == 14308)
    check("can_query", cfg.servers[0].can_query)

    db = DinoDB(ROOT / "data" / "dinos.json")
    store = BindStore(Path(tempfile.mkdtemp()) / "b.db")
    h = ArkHandlers(cfg, db, store, FakePool(), None)

    fake = a2s.ServerInfo(name="6515 泰尼亚", map="TaeniaStella", players=7, max_players=50,
                          players_list=["吃莽莽", "雨落下"])

    async def fake_query(host, port, timeout=3.0):
        return fake

    orig = hmod.a2s.query
    hmod.a2s.query = fake_query
    try:
        r = await h.count("")
        check("人数命令", "7 / 50" in r.text, r.text)
        check("人数含名单", "吃莽莽" in r.text)
        check("人数走图片", r.force_image)

        r = await h.online("")
        check("在线回退", "7/50" in r.text and "吃莽莽" in r.text, r.text)
        check("在线回退有说明", "RCON" in r.text or "Steam" in r.text, r.text)
        check("在线也出图", r.force_image)

        r = await h.status("")
        check("状态走 Steam", "7 / 50 人" in r.text and "未配置" in r.text, r.text)
        check("状态走图片", r.force_image)

        r = await h.menu("", FakeEvent(qq="99999"))
        check("普通成员看不到管理员菜单", all("管理员" not in n for n, _ in r.menu), str([n for n, _ in r.menu]))
        check("菜单带分区", [n for n, _ in r.menu] == ["功能菜单", "娱乐菜单", "服务器菜单"], str(r.menu))
        check("菜单文本兜底有命令", "/人数" in r.text and "/资源" in r.text, r.text[:120])

        try:
            await h.save("")
            check("无 RCON 存档提示", False)
        except CmdError as e:
            check("无 RCON 存档提示", "没配 RCON" in str(e), str(e))

        cfg2 = load_config(
            {"server_host": "1.2.3.4", "rcon_password": "x", "game_port": 14308}, ROOT
        )

        class DeadPool:
            async def exec(self, srv, cmd):
                raise CmdError("连不上")

            async def close_all(self):
                pass

        h2 = ArkHandlers(cfg2, db, store, DeadPool(), None)
        r = await h2.online("")
        check("RCON 挂了回退", "吃莽莽" in r.text, r.text)
    finally:
        hmod.a2s.query = orig
        store.close()


def test_config():
    print("· config")
    cfg = load_config(
        {
            "server_host": "1.2.3.4",
            "rcon_port": 27020,
            "rcon_password": "secret",
            "server_game": "asa",
            "map_name": "Ragnarok",
            "admins": "10001，10002",
        },
        ROOT,
    )
    check("单服解析", len(cfg.servers) == 1 and cfg.servers[0].host == "1.2.3.4")
    check("端口", cfg.servers[0].port == 27020)
    check("版本", cfg.servers[0].game == "asa")
    check("地图", cfg.servers[0].map_name == "Ragnarok")
    check("管理员中文逗号", cfg.admins == {"10001", "10002"}, str(cfg.admins))
    check("ready", cfg.servers[0].ready)

    cfg2 = load_config({}, ROOT)
    check("空配置不崩", len(cfg2.servers) == 1 and not cfg2.servers[0].ready)


def test_adapter():
    print("· adapter")
    ase = CommandAdapter("ase")
    asa = CommandAdapter("asa")
    check("ase 无 GetServerSettings", ase.server_settings() is None)
    check("asa 有 GetServerSettings", asa.server_settings() == "GetServerSettings")
    check("ase 广播 Broadcast", ase.broadcast("hi all") == 'Broadcast "hi all"')
    check("asa 广播 ServerChat", asa.broadcast("hi all") == 'ServerChat "hi all"')
    check("kick", ase.kick("111", "别刷屏").startswith("KickPlayer 111"), ase.kick("111", "别刷屏"))
    check("kick 无理由", ase.kick("111") == "KickPlayer 111")
    check("ban", asa.ban("76561198000000001") == "BanPlayer 76561198000000001")
    check("unban", asa.unban("76561198000000001") == "UnbanPlayer 76561198000000001")
    check("transfer", ase.transfer_tribe("111", "888") == "ForcePlayerToJoinTribe 111 888")
    check("give ase", "GiveItemToPlayer 111" in ase.give("111", "raw_meat", 5, 0))
    check("time", ase.set_time(8) == "SetTimeOfDay 08:00")


def test_parse():
    print("· parse")
    players = parse_list_players(LIST_PLAYERS)
    check("人数", len(players) == 3, str(len(players)))
    check("名字", players[0].name == "张三", players[0].name)
    check("steam", players[0].steam_id == "76561198000000001")
    check("player_id", players[0].player_id == "111")
    check("空返回", parse_list_players("No Players Connected") == [])
    kv = parse_kv("XPMultiplier=1.5\nTamingSpeedMultiplier=5\nbadline")
    check("kv 解析", kv.get("XPMultiplier") == "1.5" and "badline" not in kv)


def test_text():
    print("· text")
    check("宽度中文", w("中文") == 4)
    rows = table(["#", "玩家"], [["1", "张三"], ["2", "Bob"]])
    check("表格行数", len(rows) == 4, str(len(rows)))
    check("首列等宽", len({w(r.split(" ")[0]) for r in rows[2:]}) == 1, str(rows))
    long = "\n".join(f"line{i}" for i in range(40))
    out = clip(long, 10)
    check("截断", len(out.splitlines()) == 10, str(len(out.splitlines())))
    check("截断提示", "还有" in out)


def test_dino():
    print("· dino")
    db = DinoDB(ROOT / "data" / "dinos.json")
    check("数量", len(db.dinos) >= 20, str(len(db.dinos)))
    check("中文名", db.find("霸王龙")["key"] == "rex")
    check("英文名", db.find("rex")["key"] == "rex")
    check("别名", db.find("雷克斯")["key"] == "rex")
    est = db.estimate(db.find("霸王龙"), 150)
    check("麻醉药>0", est.narcotics > 0)
    check("食物>0", est.food_count > 0)
    check("时长", "分" in est.duration or "小时" in est.duration, est.duration)
    high = db.estimate(db.find("霸王龙"), 150)
    low = db.estimate(db.find("霸王龙"), 1)
    check("等级越高越久", high.seconds > low.seconds)
    try:
        db.find("不存在的龙")
        check("未收录抛错", False)
    except DinoNotFound:
        check("未收录抛错", True)
    try:
        db.estimate(db.find("南方巨兽龙"), 1)
        check("不能晕驯抛错", False)
    except DinoNotFound:
        check("不能晕驯抛错", True)


async def test_rcon():
    print("· rcon")
    srv = await FakeRconServer("pw", LIST_PLAYERS).start()
    cli = RconClient("127.0.0.1", srv.port, "pw", timeout=3)
    out = await cli.command("ListPlayers")
    check("多包聚合", "李四" in out and "Bob" in out, out[:40])
    check("命令记录", srv.commands == ["ListPlayers"], str(srv.commands))
    out2 = await cli.command("ListPlayers")
    check("复用连接", "张三" in out2)
    await cli.close()

    bad = RconClient("127.0.0.1", srv.port, "wrong", timeout=3)
    try:
        await bad.command("ListPlayers")
        check("错误密码报错", False)
    except RconError as e:
        check("错误密码报错", "密码" in str(e), str(e))
    await bad.close()
    await srv.stop()

    dead = RconClient("127.0.0.1", 1, "x", timeout=1)
    try:
        await dead.command("x")
        check("连不上报错", False)
    except RconError as e:
        check("连不上报错", "连不上" in str(e), str(e))


class FakePool:
    def __init__(self, payload=LIST_PLAYERS):
        self.payload = payload
        self.sent: list[str] = []

    async def exec(self, srv, cmd):
        self.sent.append(cmd)
        if cmd.startswith("ListPlayers"):
            return self.payload
        if cmd == "SaveWorld":
            return "World Saved"
        return ""

    async def close_all(self):
        pass


async def test_handlers():
    print("· handlers")
    cfg = load_config(
        {
            "server_host": "1.2.3.4",
            "rcon_password": "pw",
            "server_game": "ase",
            "map_name": "TheIsland",
            "admins": "10001",
            "rates": "采集3 经验3 驯服3",
        },
        ROOT,
    )
    db = DinoDB(ROOT / "data" / "dinos.json")
    tmp = Path(tempfile.mkdtemp()) / "b.db"
    store = BindStore(tmp)
    pool = FakePool()
    h = ArkHandlers(cfg, db, store, pool, None)
    admin = FakeEvent(qq="10001")
    user = FakeEvent(qq="99999")
    member_admin = FakeEvent(qq="55555", role="admin")

    r = await h.online("")
    check("在线标题", "在线 3 人" in r.text, r.text[:30])
    check("在线名单", "张三" in r.text and "333" in r.text)
    check("在线 RCON 版出图", r.force_image)

    r = await h.rates("")
    check("倍率走手填", "采集3" in r.text, r.text[:40])

    r = await h.tame("霸王龙 100")
    check("驯服含麻醉药", "麻醉药" in r.text)
    r = await h.tame("霸王龙")
    check("驯服无等级默认", "等级 1" in r.text, r.text[:20])

    r = await h.dino_info("列表")
    check("图鉴列表", "已收录" in r.text)
    r = await h.dino_info("甲龙")
    check("图鉴单体", "甲龙" in r.text)

    try:
        await h.broadcast("hello", user)
        check("普通人被拦", False)
    except CmdError:
        check("普通人被拦", True)
    r = await h.broadcast("hello", member_admin)
    check("群管可用", pool.sent[-1].startswith("Broadcast "), pool.sent[-1])
    r = await h.broadcast("hello", admin)
    check("白名单管理员可用", pool.sent[-1].startswith("Broadcast "), pool.sent[-1])
    check("广播回执", "已广播" in r.text)

    r = await h.kick("李四 刷屏", admin)
    check("按名字踢", "KickPlayer 222" in " ".join(pool.sent), " ".join(pool.sent[-3:]))
    check("踢人理由", "刷屏" in r.text, r.text)

    store.bind("77777", cfg.servers[0].name, "76561198000000003", "Bob")
    at_ev = FakeEvent(qq="10001", message=[FakeAt("77777")])
    r = await h.kick("", at_ev)
    check("按@踢", "KickPlayer 333" in " ".join(pool.sent), " ".join(pool.sent[-3:]))

    at_unbound = FakeEvent(qq="10001", message=[FakeAt("123456")])
    try:
        await h.kick("", at_unbound)
        check("未绑定@提示", False)
    except CmdError as e:
        check("未绑定@提示", "没绑定" in str(e), str(e))

    r = await h.transfer("张三 888", admin)
    check("转部落命令", "ForcePlayerToJoinTribe 111 888" in " ".join(pool.sent), " ".join(pool.sent[-2:]))
    at2 = FakeEvent(qq="10001", message=[FakeAt("77777")])
    r = await h.transfer("999", at2)
    check("转部落@", "ForcePlayerToJoinTribe 333 999" in " ".join(pool.sent))
    try:
        await h.transfer("张三", admin)
        check("转部落缺ID报错", False)
    except CmdError as e:
        check("转部落缺ID报错", "部落 ID" in str(e), str(e))

    await h.ban("76561198000000001", admin)
    check("封禁", "BanPlayer 76561198000000001" in " ".join(pool.sent))
    await h.unban("76561198000000001", admin)
    check("解封", "UnbanPlayer 76561198000000001" in " ".join(pool.sent))
    try:
        await h.unban("123", admin)
        check("解封要17位", False)
    except CmdError:
        check("解封要17位", True)

    await h.give("张三 raw_meat 50", admin)
    check("给物品", "GiveItemToPlayer 111" in " ".join(pool.sent), " ".join(pool.sent[-2:]))

    r = await h.bind("张三", FakeEvent(qq="88888"))
    check("绑定成功", "已绑定" in r.text, r.text)
    r = await h.me("", FakeEvent(qq="88888"))
    check("我的信息", "张三" in r.text and "在线" in r.text, r.text)

    try:
        await h.kick("王五", admin)
        check("不存在玩家报错", False)
    except CmdError as e:
        check("不存在玩家报错", "没有" in str(e), str(e))

    empty = load_config({}, ROOT)
    h2 = ArkHandlers(empty, db, store, pool, None)
    try:
        await h2.online("")
        check("未配置提示", False)
    except CmdError as e:
        check("未配置提示", "还没配置" in str(e), str(e))

    r = await h.raw("ListPlayers", admin)
    check("原生 rcon", "ListPlayers" in r.text)
    store.close()


def test_rmaps():
    print("· 资源分布图")
    txt = rmaps.list_text()
    check("列表有孤岛", "孤岛" in txt)
    check("列表有泰尼亚", "泰尼亚" in txt)

    m3 = rmaps.find("3")
    check("按序号取图", m3 is not None and m3.key == "ragnarok", str(m3))
    check("序号越界", rmaps.find("99") is None)

    check("中文名取图", rmaps.find("仙境").key == "ragnarok")
    check("英文名取图", rmaps.find("Ragnarok").key == "ragnarok")
    check("别名取图", rmaps.find("焦土地图").key == "scorched")
    check("带尾巴取图", rmaps.find("孤岛资源").key == "island")
    check("不存在的图", rmaps.find("瓦格罗的资源").key == "valguero")

    free_maps = ("center", "ragnarok", "valguero", "crystal", "lostisland", "fjordur")
    for k in free_maps:
        m = rmaps.MAPS_BY_KEY.get(k)
        check(f"免费图 {k} 在列表里", m is not None and rmaps.has_image(m))

    for m in rmaps.MAPS:
        if rmaps.has_image(m):
            p = ROOT / "images" / m.image
            check(f"{m.cn} 图片在包里", p.is_file(), str(p))

    cfg = load_config({}, ROOT)
    h = ArkHandlers(cfg, None, None, None, None)
    r = asyncio.run(h.resources(""))
    check("资源列表无需图片", r.image == "" and "地图资源分布" in r.text, r.text[:30])
    r = asyncio.run(h.resources("1"))
    check("选图带图片名", r.image.endswith(".png"), r.image)
    r = asyncio.run(h.resources("泰尼亚"))
    check("自定义图走文字", r.image == "" and "泰尼亚" in r.text)
    try:
        asyncio.run(h.resources("阿斯加德图"))
        check("未知名报错", False)
    except CmdError as e:
        check("未知名报错", "没有" in str(e))


def test_monitor():
    print("· 掉线提醒")
    import datetime as _dt
    from ark_core import monitor as mmod

    check("一次失败不报", mmod.next_state(False, 0, False) == (False, mmod.NOCHANGE))
    check("连续两次失败报掉线", mmod.next_state(False, 1, False) == (True, mmod.OFFLINE))
    check("已掉线不重复报", mmod.next_state(True, 9, False) == (True, mmod.NOCHANGE))
    check("恢复立刻报在线", mmod.next_state(True, 0, True) == (False, mmod.ONLINE))
    check("正常时不打扰", mmod.next_state(False, 0, True) == (False, mmod.NOCHANGE))
    check("阈值可调", mmod.next_state(False, 0, False, threshold=1) == (True, mmod.OFFLINE))

    check("掉线文案带地图", "TaeniaStella" in mmod.offline_text("6515", "TaeniaStella"))
    check("掉线文案带人数", "3 人" in mmod.offline_text("6515", "TaeniaStella", 3))
    check("重启时段文案", "6:00" in mmod.offline_text("6515", "TaeniaStella", restart_window=True))
    check("在线文案带人数", "1/50" in mmod.online_text("6515", "TaeniaStella", 1, 50))
    check("空服文案", "还没人进服" in mmod.online_text("6515", "TaeniaStella", 0, 50))
    check("恢复文案带时长", "掉线时长" in mmod.online_text("6515", "TaeniaStella", 2, 50, down_since=1))

    check("6:05 算重启窗口", mmod.in_restart_window(_dt.datetime(2026, 12, 11, 6, 5).timestamp()))
    check("6:40 不算重启窗口", not mmod.in_restart_window(_dt.datetime(2026, 12, 11, 6, 40).timestamp()))
    check("12:00 不算重启窗口", not mmod.in_restart_window(_dt.datetime(2026, 12, 11, 12, 0).timestamp()))

    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "monitor.json"
        st = mmod.MonitorState(offline=True, umo="aiocqhttp:GroupMessage:1")
        st.save(p)
        st2 = mmod.MonitorState.load(p)
        check("状态落盘", st2.offline and st2.umo.endswith(":1"))
        st2.umo = ""
        st2.save(p)
        check("取消订阅清空", mmod.MonitorState.load(p).umo == "")

    cfg = load_config({"server_host": "127.0.0.1", "game_port": 9}, ROOT)
    sent: list[str] = []

    async def push(text: str) -> None:
        sent.append(text)

    class _Info:
        players = 2
        max_players = 50

    async def down(host, port, timeout=3.0):
        raise mmod.a2s.A2SError("没回应")

    async def up(host, port, timeout=3.0):
        return _Info()

    async def flow():
        orig = mmod.a2s.query
        try:
            mon = mmod.ServerMonitor(cfg, Path(tempfile.mkdtemp()), notifier=push)
            mon.state.umo = "aiocqhttp:GroupMessage:1103196269"
            mmod.a2s.query = down
            check("首轮失败不推送", await mon.check_once() == mmod.NOCHANGE)
            check("二轮判掉线", await mon.check_once() == mmod.OFFLINE)
            check("掉线只推一条", len(sent) == 1 and "掉线" in sent[0], str(sent))
            check("三轮不再刷屏", await mon.check_once() == mmod.NOCHANGE and len(sent) == 1)
            mmod.a2s.query = up
            check("恢复推送", await mon.check_once() == mmod.ONLINE and len(sent) == 2)
            check("恢复文案带人数", "2/50" in sent[-1], sent[-1])
            check("状态标记已恢复", mon.state.offline is False)
        finally:
            mmod.a2s.query = orig

    asyncio.run(flow())

    cfg2 = load_config({}, ROOT)
    h = ArkHandlers(cfg2, None, None, None, None, monitor=None)
    check("订阅提醒路由", h.known("订阅提醒") == "notify_on")
    check("退订路由", h.known("退订") == "notify_off")
    check("提醒状态路由", h.known("提醒状态") == "monitor_state")
    check("订阅命令需要事件", "notify_on" in h.ACTIONS_WITH_EVENT and "notify_off" in h.ACTIONS_WITH_EVENT)
    r = asyncio.run(h.monitor_state(""))
    check("没挂监控时提示", "没加载" in r.text)
    check("菜单里有订阅提醒", any(c == "订阅提醒" for _, _, rows in hmod.MENU_SECTIONS for c, _ in rows))


def test_presence():
    check("时长 小时分", fmt_duration(7500) == "2 小时 5 分", fmt_duration(7500))
    check("时长 整小时", fmt_duration(7200) == "2 小时", fmt_duration(7200))
    check("时长 分", fmt_duration(1080) == "18 分", fmt_duration(1080))
    check("时长 秒", fmt_duration(40) == "40 秒", fmt_duration(40))

    t = join_text(["吃莽莽"], 3, 50)
    check("进服文案带人数和名字", "3/50" in t and "吃莽莽" in t, t)
    t = leave_text([("吃莽莽", 3600)], 2, 50)
    check("离服文案带时长", "1 小时" in t and "吃莽莽" in t, t)

    ps = PresenceStore(Path(tempfile.mkdtemp()) / "presence.db")
    try:
        j1, l1 = ps.sync("主服", ["A", "B"], now=1000)
        check("首轮进服 2 人", sorted(j1) == ["A", "B"], str(j1))
        check("首轮没人离服", l1 == [], str(l1))
        check("在线名单", sorted(ps.active("主服")) == ["A", "B"], str(ps.active("主服")))

        j2, l2 = ps.sync("主服", ["B", "C"], now=1100)
        check("第二轮进服 C", j2 == ["C"], str(j2))
        check("第二轮离服 A", [x[0] for x in l2] == ["A"], str(l2))
        check("离服时长 100 秒", l2[0][1] == 100, str(l2))

        j3, l3 = ps.sync("主服", [], now=1300)
        check("空名单全离服", sorted(x[0] for x in l3) == ["B", "C"], str(l3))
        check("B 在线 300 秒", dict(l3)["B"] == 300, str(l3))

        ps.sync("主服", ["A"], now=2000)
        ps.sync("主服", [], now=3000)
        rows = ps.board("主服", since=0, limit=10)
        check("榜单含全部历史玩家", sorted(r["player"] for r in rows) == ["A", "B", "C"], str(rows))
        check("榜单按时长倒序", rows[0]["seconds"] >= rows[-1]["seconds"], str(rows))
        a = next(r for r in rows if r["player"] == "A")
        check("A 累计 1100 秒", a["seconds"] == 1100, str(a))
        check("A 进服 2 次", a["joins"] == 2, str(a))

        rows2 = ps.board("主服", since=2500, limit=10)
        check("区间裁剪只剩 A", [r["player"] for r in rows2] == ["A"], str(rows2))
        check("区间内 A 只算 500 秒", rows2[0]["seconds"] == 500, str(rows2))

        p = ps.player("主服", "A")
        check("单人查询累计时长", p and p["seconds"] == 1100 and p["joins"] == 2, str(p))
        check("单人查询离线标记", p and p["online"] is False, str(p))
        ps.sync("主服", ["A"], now=4000)
        p = ps.player("主服", "A")
        check("单人查询在线标记", p and p["online"] is True, str(p))
        check("掉线结清", ps.close_all("主服", now=4100) and ps.active("主服") == [], str(ps.active("主服")))
    finally:
        ps.close()


def test_board_handler():
    cfg = load_config({"server_host": "1.2.3.4", "game_port": 14308}, ROOT)
    ps = PresenceStore(Path(tempfile.mkdtemp()) / "presence.db")
    try:
        base = time.time() - 3000
        ps.sync(cfg.servers[0].name, ["吃莽莽"], now=base)
        ps.sync(cfg.servers[0].name, [], now=base + 100)
        h = ArkHandlers(cfg, None, None, None, None, monitor=None, presence=ps)
        r = asyncio.run(h.board(""))
        check("榜单标题带在线榜", "在线榜" in r.title, r.title)
        check("榜单列出玩家", "吃莽莽" in r.text, r.text)
        check("榜单显示时长", "1 分" in r.text, r.text)
        check("榜单记进服次数", "1" in r.text, r.text)
        check("榜单路由", h.known("榜单") == "board")
        check("排行别名", h.known("排行") == "board")
        check("菜单里有榜单", any(c.startswith("榜单") for _, _, rows in hmod.MENU_SECTIONS for c, _ in rows))
        check("菜单订阅描述含进离服", any("进离服" in d for _, _, rows in hmod.MENU_SECTIONS for c, d in rows if c == "订阅提醒"))

        h2 = ArkHandlers(cfg, None, None, None, None, monitor=None, presence=None)
        r2 = asyncio.run(h2.board(""))
        check("没挂统计模块时给提示", "重装" in r2.text or "没加载" in r2.text, r2.text)
    finally:
        ps.close()


def test_menu():
    print("· 分组菜单")
    cfg = load_config({"server_host": "1.2.3.4", "game_port": 14308, "admins": ["10001"]}, ROOT)
    h = ArkHandlers(cfg, None, None, None, None, monitor=None)
    ev_admin = FakeEvent(qq="10001", role="owner")
    ev_user = FakeEvent(qq="10002", role="member")

    check("菜单路由", h.known("菜单") == "menu")
    check("帮助也走菜单", h.known("帮助") == "menu")
    check("娱乐别名带分区", h.known("娱乐") == "menu:娱乐")
    check("管理员命令需要事件", "menu" in h.ACTIONS_WITH_EVENT)

    r = asyncio.run(h.menu("", ev_user))
    check("普通成员菜单 3 块", len(r.menu) == 3, str([n for n, _ in r.menu]))
    r = asyncio.run(h.menu("", ev_admin))
    check("管理员能看到管理员块", any("管理员" in n for n, _ in r.menu), str([n for n, _ in r.menu]))
    admin_rows = [c for n, rows in r.menu if "管理员" in n for c, _ in rows]
    check("没 RCON 不列方舟管理员命令", "广播 文字" not in admin_rows, str(admin_rows[:3]))
    check("菜单有副标题", "只看一块" in r.subtitle, r.subtitle)

    r = asyncio.run(h.menu("娱乐", ev_user))
    check("只留娱乐一块", [n for n, _ in r.menu] == ["娱乐菜单"], str(r.menu))
    check("娱乐标题", "娱乐菜单" in r.title, r.title)

    r = asyncio.run(h.menu("服务器", ev_user))
    check("服务器分区命中", [n for n, _ in r.menu] == ["服务器菜单"], str(r.menu))

    try:
        asyncio.run(h.menu("不存在", ev_user))
        check("错分区要报错", False)
    except CmdError as e:
        check("错分区要报错", "可选" in str(e), str(e))

    try:
        asyncio.run(h.menu("管理员", ev_user))
        check("普通成员点名管理员要拒绝", False)
    except CmdError as e:
        check("普通成员点名管理员要拒绝", "管理员" in str(e), str(e))

    r = asyncio.run(h.dispatch("menu:娱乐", "", ev_user))
    check("dispatch 分区透传", [n for n, _ in r.menu] == ["娱乐菜单"], str(r.menu))


def test_render():
    print("· 图文卡片")
    from ark_core import ark_text as tmod

    backend = tmod.image_backend()
    check("自带中文字体已打包", os.path.exists(tmod._BUNDLED_FONT), tmod._BUNDLED_FONT)
    check("能报出画图后端", backend in ("ok", "不可用（缺 Pillow）", "不可用（缺中文字体）"), backend)
    p = tmod.render_png("6515 泰尼亚", ["在线 7 / 50 人", "地图 TaeniaStella", "1  吃莽莽"])
    if backend == "ok":
        check("能画出 PNG", bool(p) and os.path.exists(p) and os.path.getsize(p) > 1000, str(p))
        if p and os.path.exists(p):
            os.remove(p)
    else:
        check("缺依赖时返回 None", p is None, str(p))
    empty = None
    try:
        empty = tmod.render_png("空", [])
        ok = True
    except Exception:  # noqa: BLE001
        ok = False
    check("空内容不崩", ok)
    if backend == "ok" and empty and os.path.exists(empty):
        os.remove(empty)

    secs = [("功能菜单", [["人数", "在线多少人"]]), ("娱乐菜单", [["驯服 <恐龙> [等级]", "多少麻醉药、多少肉、要多久"]])]
    mp = tmod.render_menu("命令菜单", secs, "发 /菜单 只看一块")
    if backend == "ok":
        check("菜单图能画出来", bool(mp) and os.path.getsize(mp) > 1000, str(mp))
        if mp and os.path.exists(mp):
            os.remove(mp)
    else:
        check("菜单图缺依赖返回 None", mp is None, str(mp))

    ap = tmod.render_menu("命令菜单", secs, "发 /菜单 只看一块", style="ark")
    if backend == "ok":
        check("方舟风菜单能画出来", bool(ap) and os.path.getsize(ap) > 3000, str(ap))
        if ap and os.path.exists(ap):
            os.remove(ap)
    else:
        check("方舟风缺依赖返回 None", ap is None, str(ap))


def main():
    test_config()
    test_adapter()
    test_parse()
    test_text()
    test_dino()
    test_a2s()
    test_rmaps()
    test_monitor()
    test_presence()
    test_board_handler()
    test_menu()
    test_render()
    asyncio.run(test_rcon())
    asyncio.run(test_count_fallback())
    asyncio.run(test_handlers())
    print(f"\n通过 {PASS} 项，失败 {FAIL} 项")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
