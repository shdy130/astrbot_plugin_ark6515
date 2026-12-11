"""ASE / ASA 命令差异封装 + 返回文本解析。

同一件事在两边命令名或参数格式不完全一样，全在这里收口，
上层 handler 只认逻辑动作名。
"""
from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass
class Player:
    player_id: str
    steam_id: str
    name: str

    def label(self) -> str:
        return f"{self.name}（ID {self.player_id}）"


# ListPlayers 一行样例：
#   0. 76561198000000000, 玩家名, 12345
_LINE = re.compile(r"^\s*(\d+)\.\s*([0-9]{17})?\s*,?\s*(.+?)\s*,\s*(\d+)\s*$")


def parse_list_players(text: str) -> list[Player]:
    out: list[Player] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.lower().startswith("no players"):
            continue
        m = _LINE.match(line)
        if m:
            out.append(Player(player_id=m.group(4), steam_id=m.group(2) or "", name=m.group(3).strip()))
            continue
        # 兜底：没有 steamid 的格式
        parts = [p.strip() for p in line.split(",")]
        if len(parts) >= 3 and parts[0].rstrip(".").isdigit():
            out.append(Player(player_id=parts[-1], steam_id="", name=",".join(parts[1:-1]) or parts[1]))
    return out


def parse_kv(text: str) -> dict[str, str]:
    """把 GetServerSettings 那种 key=value 多行文本拆成字典。"""
    kv: dict[str, str] = {}
    for raw in text.splitlines():
        if "=" not in raw:
            continue
        k, _, v = raw.partition("=")
        kv[k.strip()] = v.strip()
    return kv


def q(value: str) -> str:
    """带空格的参数用引号包住。"""
    value = str(value).strip()
    if " " in value or '"' in value:
        return '"' + value.replace('"', "") + '"'
    return value


class CommandAdapter:
    """把逻辑动作翻译成实际 RCON 命令。"""

    def __init__(self, game: str = "ase"):
        self.game = (game or "ase").lower()

    # ---- 只读 ----
    def list_players(self) -> str:
        return "ListPlayers"

    def server_settings(self) -> str | None:
        # ASA 才有 GetServerSettings，ASE 没有，返回 None 让上层走手填倍率
        return "GetServerSettings" if self.game == "asa" else None

    def save_world(self) -> str:
        return "SaveWorld"

    # ---- 群聊 / 播报 ----
    def broadcast(self, msg: str) -> str:
        if self.game == "asa":
            return f"ServerChat {q(msg)}"
        return f"Broadcast {q(msg)}"

    # ---- 玩家处置 ----
    def kick(self, player_id: str, reason: str = "") -> str:
        reason = reason.strip()
        if reason:
            return f"KickPlayer {player_id} {q(reason)}"
        return f"KickPlayer {player_id}"

    def ban(self, player_id: str) -> str:
        return f"BanPlayer {player_id}"

    def unban(self, steam_id: str) -> str:
        return f"UnbanPlayer {steam_id}"

    # ---- 物品 ----
    def give(self, player_id: str, blueprint: str, qty: int, quality: int = 0) -> str:
        bp = blueprint.strip()
        if not bp.startswith("Blueprint'"):
            bp = f'Blueprint\'/Game/PrimalEarth/CoreBlueprints/Items/{bp}.{bp.split("/")[-1]}\''
        if self.game == "asa":
            return f"GiveItemToPlayer {player_id} {q(bp)} {qty} 0 {quality}"
        return f"GiveItemToPlayer {player_id} {q(bp)} {qty} {quality} 0"

    # ---- 部落 ----
    def transfer_tribe(self, player_id: str, tribe_id: str) -> str:
        # 把玩家强制并入指定部落（原部落的恐龙/建筑按官方规则处理）
        return f"ForcePlayerToJoinTribe {player_id} {tribe_id}"

    def tribe_id_of(self, player_id: str) -> str:
        return f"GetTribeIdFromPlayer {player_id}"

    def rename_tribe(self, tribe_id: str, name: str) -> str:
        return f"SetTribeName {tribe_id} {q(name)}"

    # ---- 环境 ----
    def destroy_wild(self) -> str:
        return "DestroyWildDinos"

    def set_time(self, hour: int, minute: int = 0) -> str:
        return f"SetTimeOfDay {hour:02d}:{minute:02d}"

    def raw(self, cmd: str) -> str:
        return cmd.strip()