"""配置加载：AstrBot 面板配置优先，插件目录 config/ark_rcon.json 兜底。"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


def _as_dict(raw: Any) -> dict:
    if raw is None:
        return {}
    if isinstance(raw, dict):
        return dict(raw)
    try:  # AstrBotConfig 支持 items()
        return {k: v for k, v in raw.items()}
    except Exception:
        return {}


def _blank(v: Any) -> bool:
    return v is None or (isinstance(v, str) and not v.strip()) or v == [] or v == {}


@dataclass
class ServerConf:
    name: str = "主服"
    host: str = ""
    port: int = 27020
    password: str = ""
    game: str = "ase"
    map_name: str = "TheIsland"
    rates: str = ""
    weekend_rates: str = ""
    game_port: int = 0

    @property
    def ready(self) -> bool:
        return bool(self.host and self.port and self.password)

    @property
    def can_query(self) -> bool:
        return bool(self.host and self.game_port)

    def label(self) -> str:
        return f"{self.name}（{self.map_name} · {self.game.upper()}）"


@dataclass
class ArkConfig:
    servers: list[ServerConf] = field(default_factory=list)
    admins: set[str] = field(default_factory=set)
    allow_group_admin: bool = True
    command_prefix: str = ""
    max_lines: int = 25
    enable_image: bool = True
    rcon_timeout: float = 6.0
    notify_enabled: bool = True
    notify_interval: int = 60
    presence_enabled: bool = True
    extra: dict = field(default_factory=dict)

    def server(self, name: str | None = None) -> ServerConf:
        if not self.servers:
            raise ConfigError("还没配置服务器：面板里填 IP / RCON 端口 / 密码，或写 config/ark_rcon.json")
        if not name:
            return self.servers[0]
        for s in self.servers:
            if s.name == name or s.map_name == name:
                return s
        raise ConfigError(f"没找到叫「{name}」的服务器，可用：{'、'.join(s.name for s in self.servers)}")


class ConfigError(Exception):
    pass


def _server_from_dict(d: dict, fallback: ServerConf | None = None) -> ServerConf:
    base = fallback or ServerConf()
    return ServerConf(
        name=str(d.get("name") or base.name or "主服"),
        host=str(d.get("host") or base.host or "").strip(),
        port=int(d.get("port") or base.port or 27020),
        password=str(d.get("password") or base.password or ""),
        game=str(d.get("game") or base.game or "ase").lower(),
        map_name=str(d.get("map_name") or base.map_name or "TheIsland"),
        rates=str(d.get("rates") or base.rates or ""),
        weekend_rates=str(d.get("weekend_rates") or base.weekend_rates or ""),
        game_port=int(d.get("game_port") or base.game_port or 0),
    )


def load_config(raw: Any, plugin_dir: Path) -> ArkConfig:
    panel = _as_dict(raw)
    file_cfg: dict = {}
    cfg_path = plugin_dir / "config" / "ark_rcon.json"
    if cfg_path.exists():
        try:
            file_cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        except Exception:
            file_cfg = {}

    def pick(key: str, default: Any = None) -> Any:
        v = panel.get(key)
        if _blank(v):
            v = file_cfg.get(key)
        return default if _blank(v) else v

    # 单服：面板字段
    single = _server_from_dict(
        {
            "name": pick("server_name", "主服"),
            "host": pick("server_host", ""),
            "port": pick("rcon_port", 27020),
            "password": pick("rcon_password", ""),
            "game": pick("server_game", "ase"),
            "map_name": pick("map_name", "TheIsland"),
            "rates": pick("rates", ""),
            "weekend_rates": pick("weekend_rates", ""),
            "game_port": pick("game_port", 0),
        }
    )

    servers: list[ServerConf] = []
    extra_servers = file_cfg.get("servers") or []
    if isinstance(extra_servers, list) and extra_servers:
        for item in extra_servers:
            if isinstance(item, dict):
                servers.append(_server_from_dict(item, single))
    if single.ready or not servers:
        if any(s.name == single.name and s.host == single.host for s in servers):
            pass
        else:
            servers.insert(0, single)
    # 去重（同 host:port 只留第一台）
    seen, uniq = set(), []
    for s in servers:
        key = f"{s.host}:{s.port}"
        if key in seen:
            continue
        seen.add(key)
        uniq.append(s)

    admins_raw = pick("admins", "")
    if isinstance(admins_raw, (list, tuple, set)):
        admins = {str(x).strip() for x in admins_raw if str(x).strip()}
    else:
        admins = {x.strip() for x in str(admins_raw).replace("，", ",").split(",") if x.strip()}

    return ArkConfig(
        servers=uniq,
        admins=admins,
        allow_group_admin=bool(pick("allow_group_admin", True)),
        command_prefix=str(pick("command_prefix", "") or ""),
        max_lines=int(pick("max_lines", 25) or 25),
        enable_image=bool(pick("enable_image", True)),
        rcon_timeout=float(pick("rcon_timeout", 6.0) or 6.0),
        notify_enabled=bool(pick("notify_enabled", True)),
        notify_interval=int(pick("notify_interval", 60) or 60),
        presence_enabled=bool(pick("presence_enabled", True)),
        extra=file_cfg,
    )
