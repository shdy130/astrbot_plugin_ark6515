"""Steam A2S 查询：不依赖 RCON，只要能连到游戏端口，就能读服务器名/地图/人数/玩家名单。

用游戏端口（默认 14308 那种），不是 RCON 端口。
"""
from __future__ import annotations

import asyncio
import socket
from dataclasses import dataclass, field

INFO_REQ = b"\xFF\xFF\xFF\xFFTSource Engine Query\x00"
PLAYER_REQ = b"\xFF\xFF\xFF\xFF\x55\xFF\xFF\xFF\xFF"
INFO_HEAD = 0x49
PLAYER_HEAD = 0x44
CHALLENGE_HEAD = 0x41


class A2SError(Exception):
    pass


@dataclass
class ServerInfo:
    name: str = ""
    map: str = ""
    game: str = ""
    players: int = 0
    max_players: int = 0
    players_list: list[str] = field(default_factory=list)


def _recv(sock: socket.socket, payload: bytes, host: str, port: int) -> bytes:
    sock.sendto(payload, (host, port))
    data = sock.recvfrom(16384)[0]
    if len(data) > 5 and data[4] == CHALLENGE_HEAD:
        challenge = data[5:9]
        if payload[4] == 0x54:  # A2S_INFO 挑战码是追加在请求尾部
            sock.sendto(payload + challenge, (host, port))
        else:  # A2S_PLAYER 挑战码替换原来的 0xFFFFFFFF
            sock.sendto(payload[:5] + challenge, (host, port))
        data = sock.recvfrom(16384)[0]
    return data


def parse_info(data: bytes) -> ServerInfo:
    if len(data) < 6 or data[4] != INFO_HEAD:
        raise A2SError(f"返回格式不认识（0x{data[4]:02x}）")
    i = 6  # 跳过 4 字节头 + 0x49 + 协议号

    def cstr() -> str:
        nonlocal i
        j = data.index(b"\x00", i)
        v = data[i:j].decode("utf-8", "replace")
        i = j + 1
        return v

    info = ServerInfo()
    info.name = cstr()
    info.map = cstr()
    cstr()  # folder
    info.game = cstr()
    i += 2  # appid
    if i + 1 < len(data):
        info.players = data[i]
        info.max_players = data[i + 1]
    return info


def parse_players(data: bytes) -> list[str]:
    if len(data) < 6 or data[4] != PLAYER_HEAD:
        return []
    i = 5
    count = data[i]
    i += 1
    names: list[str] = []
    for _ in range(count):
        # 每项：序号(1) + 名字(0 结尾) + 分数(4) + 时长(4)
        if i >= len(data):
            break
        i += 1
        try:
            j = data.index(b"\x00", i)
        except ValueError:
            break
        names.append(data[i:j].decode("utf-8", "replace").strip())
        i = j + 1 + 8
    return [n for n in names if n]


def _query_sync(host: str, port: int, timeout: float) -> tuple[ServerInfo, list[str]]:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(timeout)
    try:
        info = parse_info(_recv(sock, INFO_REQ, host, port))
        try:
            info.players_list = parse_players(_recv(sock, PLAYER_REQ, host, port))
        except (socket.timeout, OSError):
            info.players_list = []
        return info, info.players_list
    except socket.timeout:
        raise A2SError(f"{host}:{port} 没回应（端口没开、没放行 UDP，或服务器在重启）")
    except OSError as e:
        raise A2SError(f"查询失败：{e}")
    finally:
        sock.close()


async def query(host: str, port: int, timeout: float = 3.0) -> ServerInfo:
    info, _ = await asyncio.to_thread(_query_sync, host, port, timeout)
    return info