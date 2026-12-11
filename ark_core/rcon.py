"""Source RCON 客户端（ARK 使用标准 Source RCON 协议）。

- 连接 / 认证 / 单条命令 / 多包返回聚合 / 断线重连
- 全程 asyncio，单连接加锁串行，避免命令串包
"""
from __future__ import annotations

import asyncio
import struct
from typing import Any


SERVERDATA_AUTH = 3
SERVERDATA_AUTH_RESPONSE = 2
SERVERDATA_EXECCOMMAND = 2
SERVERDATA_RESPONSE_VALUE = 0

# 一次响应读完后等多久算"读干净了"
IDLE_GAP = 0.35


class RconError(Exception):
    pass


class RconAuthError(RconError):
    pass


class RconClient:
    def __init__(self, host: str, port: int, password: str, timeout: float = 6.0, tag: str = ""):
        self.host = host
        self.port = int(port)
        self.password = password
        self.timeout = timeout
        self.tag = tag or f"{host}:{port}"
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._lock = asyncio.Lock()
        self._req_id = 0

    # ---------- 基础 ----------
    @property
    def connected(self) -> bool:
        return self._writer is not None and not self._writer.is_closing()

    @staticmethod
    def _pack(req_id: int, ptype: int, body: str) -> bytes:
        payload = struct.pack("<ii", req_id, ptype) + body.encode("utf-8") + b"\x00\x00"
        return struct.pack("<i", len(payload)) + payload

    async def _read_packet(self, timeout: float | None = None):
        if self._reader is None:
            raise RconError("连接已断开")
        wait = self.timeout if timeout is None else timeout
        head = await asyncio.wait_for(self._reader.readexactly(4), wait)
        (size,) = struct.unpack("<i", head)
        if size < 10 or size > 4 * 1024 * 1024:
            raise RconError(f"响应包长度异常：{size}")
        data = await asyncio.wait_for(self._reader.readexactly(size), wait)
        req_id, ptype = struct.unpack("<ii", data[:8])
        body = data[8:-2].decode("utf-8", "replace") if size > 10 else ""
        return req_id, ptype, body

    # ---------- 连接 ----------
    async def connect(self) -> None:
        await self.close()
        try:
            self._reader, self._writer = await asyncio.wait_for(
                asyncio.open_connection(self.host, self.port), self.timeout
            )
        except asyncio.TimeoutError:
            raise RconError(f"连不上 {self.tag}：{self.timeout:.0f} 秒超时（端口没开或被防火墙拦了）")
        except OSError as e:
            raise RconError(f"连不上 {self.tag}：{e}")
        await self._auth()

    async def _auth(self) -> None:
        async with self._lock:
            self._req_id += 1
            rid = self._req_id
            assert self._writer is not None
            self._writer.write(self._pack(rid, SERVERDATA_AUTH, self.password))
            await self._writer.drain()
            deadline = asyncio.get_running_loop().time() + self.timeout
            while True:
                left = deadline - asyncio.get_running_loop().time()
                if left <= 0:
                    raise RconAuthError("RCON 认证超时：服务器没回应")
                r_id, r_type, _ = await self._read_packet(left)
                if r_type == SERVERDATA_AUTH_RESPONSE:
                    if r_id == -1:
                        raise RconAuthError("RCON 认证失败：密码不对（ServerAdminPassword / RCONPassword）")
                    return

    # ---------- 命令 ----------
    async def command(self, cmd: str) -> str:
        if not self.connected:
            await self.connect()
        async with self._lock:
            self._req_id += 1
            rid = self._req_id
            assert self._writer is not None
            self._writer.write(self._pack(rid, SERVERDATA_EXECCOMMAND, cmd))
            await self._writer.drain()

            chunks: list[str] = []
            first_deadline = asyncio.get_running_loop().time() + self.timeout
            while True:
                # 第一条包用完整超时，后续包用短间隔判断是否读完
                wait = max(0.05, first_deadline - asyncio.get_running_loop().time())
                if not chunks:
                    try:
                        _, r_type, body = await self._read_packet(wait)
                    except asyncio.TimeoutError:
                        await self._drop()
                        raise RconError("命令没等到回应：服务器无响应或 RCON 被关掉了")
                    if body:
                        chunks.append(body)
                    continue
                try:
                    _, r_type, body = await self._read_packet(IDLE_GAP)
                except (asyncio.TimeoutError, asyncio.IncompleteReadError):
                    break
                if r_type == SERVERDATA_RESPONSE_VALUE and body:
                    chunks.append(body)
            return "".join(chunks).replace("\x00", "").strip()

    async def _drop(self) -> None:
        try:
            if self._writer is not None:
                self._writer.close()
        except Exception:
            pass
        self._reader = None
        self._writer = None

    async def close(self) -> None:
        await self._drop()


class RconPool:
    """按服务器维护长连接，断了自动重连一次。"""

    def __init__(self, cfg: Any, logger: Any = None):
        self.cfg = cfg
        self.log = logger
        self._clients: dict[str, RconClient] = {}

    def _client(self, srv) -> RconClient:
        key = f"{srv.host}:{srv.port}"
        cli = self._clients.get(key)
        if cli is None or cli.password != srv.password:
            cli = RconClient(
                srv.host,
                srv.port,
                srv.password,
                timeout=getattr(self.cfg, "rcon_timeout", 6.0),
                tag=srv.label(),
            )
            self._clients[key] = cli
        return cli

    async def exec(self, srv, cmd: str) -> str:
        cli = self._client(srv)
        try:
            return await cli.command(cmd)
        except RconAuthError:
            raise
        except Exception as first:
            await cli.close()
            try:
                return await cli.command(cmd)
            except Exception:
                if self.log:
                    self.log.warning(f"[ark_rcon] 执行 {cmd!r} 失败：{first}")
                raise first

    async def ping(self, srv) -> str:
        return await self.exec(srv, "ListPlayers")

    async def close_all(self) -> None:
        for cli in self._clients.values():
            await cli.close()
        self._clients.clear()