"""Persistent, reconnectable FireTuner connection to Civilization VI.

Wraps tuner_client.py into a stateful connection manager with:
- Lua state index discovery (GameCore_Tuner, InGame)
- asyncio lock for serializing commands
- Sentinel-based multi-line response collection
- Output prefix parsing (O\x00<context>: <value>)
- Reconnection before a new request, never retransmission of ambiguous commands
"""

from __future__ import annotations

import asyncio
import contextvars
from contextlib import asynccontextmanager
import logging
import os
import subprocess
import sys
import time

from civ_mcp import tuner_client
from civ_mcp.lua._helpers import SENTINEL
from civ_mcp.native_session import native_session_active

log = logging.getLogger(__name__)


class LuaError(Exception):
    """Raised when Lua code execution returns an error."""


class GameConnection:
    """Persistent FireTuner TCP connection to Civ 6."""

    def __init__(self, host: str = "127.0.0.1", port: int = 4318, *, replay_on_disconnect: bool = False,
                 native_acceptance_owner: bool = False):
        self.host = host
        self.port = port
        # Keep the constructor argument for compatibility. Neither Lua context
        # implies read-only semantics (even GameCore can mutate the game).
        if replay_on_disconnect:
            log.warning("replay_on_disconnect is deprecated; automatic replay disabled")
        self.replay_on_disconnect = False
        self.native_acceptance_owner = native_acceptance_owner
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._lock = asyncio.Lock()
        # A save reload uses several commands and must not be interleaved with
        # spectator/watchdog polling on the same FireTuner socket.  The event
        # is set in the normal mode; the context variable lets the owner issue
        # nested commands while other tasks wait.
        self._exclusive_released = asyncio.Event()
        self._exclusive_released.set()
        self._exclusive_lock = asyncio.Lock()
        self._exclusive_owner: contextvars.ContextVar[bool] = contextvars.ContextVar(
            "civ6_mcp_exclusive_owner", default=False
        )
        self.lua_states: dict[int, str] = {}  # index -> name
        self.gamecore_index: int | None = None
        self.ingame_index: int | None = None
        self._states_refreshed_at: float = 0.0
        self._state_cache_ttl: float = 2.5

    @property
    def is_connected(self) -> bool:
        return self._writer is not None and not self._writer.is_closing()

    async def connect(self) -> None:
        """Connect to Civ 6 and discover Lua state indexes."""
        self._check_native_reservation()
        log.info("Connecting to Civ 6 at %s:%d", self.host, self.port)
        try:
            self._reader, self._writer = await tuner_client.connect(
                self.host, self.port
            )
        except (asyncio.TimeoutError, OSError) as e:
            extra = self._diagnose_port_conflict()
            raise ConnectionError(
                f"Cannot connect to Civ 6 at {self.host}:{self.port}. "
                f"Is the game running with EnableTuner=1?{extra}"
            ) from e
        try:
            app_identity, raw_states = await tuner_client.handshake(
                self._reader, self._writer
            )
            log.info("Connected: %s", app_identity)
            self._set_lua_states(raw_states)
        except (OSError, asyncio.IncompleteReadError) as exc:
            await self.disconnect()
            extra = self._diagnose_port_conflict()
            raise ConnectionError(f"FireTuner handshake failed: {exc}{extra}") from exc

    def _diagnose_port_conflict(self) -> str:
        """Detect if another local client process is already holding Civ6 FireTuner port."""
        if sys.platform != "win32":
            return ""
        try:
            proc = subprocess.run(
                ["netstat", "-ano", "-p", "TCP"],
                capture_output=True,
                text=True,
                errors="replace",
                timeout=3,
            )
            my_pid = str(os.getpid())
            holders: list[str] = []
            for line in (proc.stdout or "").splitlines():
                parts = line.split()
                if len(parts) >= 5 and parts[0].upper() == "TCP" and parts[3].upper() == "ESTABLISHED":
                    local_addr, remote_addr, pid = parts[1], parts[2], parts[4]
                    if remote_addr.endswith(f":{self.port}") and pid != my_pid and pid != "0":
                        holders.append(f"PID {pid} ({local_addr}->{remote_addr})")
            if holders:
                return (
                    f" [Port {self.port} occupied by another client: {', '.join(holders[:3])}. "
                    "Civ6 FireTuner allows only ONE client at a time; disconnect the other MCP host.]"
                )
        except Exception:
            pass
        return ""

    def _set_lua_states(self, raw_states: list[str]) -> None:
        """Replace indexes atomically after each menu/game discovery."""
        # Parse state list: alternating [index_number, state_name] pairs
        self.lua_states = {}
        self.gamecore_index = None
        self.ingame_index = None
        i = 0
        while i + 1 < len(raw_states):
            try:
                idx = int(raw_states[i])
                name = raw_states[i + 1]
                self.lua_states[idx] = name
                if name == "GameCore_Tuner" and self.gamecore_index is None:
                    self.gamecore_index = idx
                if name == "InGame" and self.ingame_index is None:
                    self.ingame_index = idx
                i += 2
            except ValueError:
                i += 1

        log.info(
            "Discovered %d Lua states (GameCore=%s, InGame=%s)",
            len(self.lua_states),
            self.gamecore_index,
            self.ingame_index,
        )
        if not self.lua_states:
            raise ConnectionError("FireTuner handshake returned no Lua states; native connection unavailable")
        self._states_refreshed_at = time.monotonic()

    async def refresh_lua_states(self, *, max_age: float = 0.0) -> None:
        """Rediscover contexts on the sole socket before selecting a probe.

        When ``max_age > 0`` (used by high-frequency order paths), reuses the
        discovered GameCore_Tuner/InGame indices within ``max_age`` seconds on
        the same live socket; invalidated immediately on disconnect or error.
        Default ``max_age=0.0`` always performs a fresh discovery.
        """
        await self._wait_for_exclusive()
        await self.ensure_connected()
        async with self._lock:
            now = time.monotonic()
            if (
                max_age > 0
                and self.gamecore_index is not None
                and self.ingame_index is not None
                and self.lua_states
                and (now - self._states_refreshed_at) < max_age
            ):
                return
            # Clear stale indexes even if the read-only discovery fails.
            self.lua_states = {}
            self.gamecore_index = None
            self.ingame_index = None
            self._states_refreshed_at = 0.0
            _, raw_states = await tuner_client.handshake(self._reader, self._writer)
            self._set_lua_states(raw_states)

    async def disconnect(self) -> None:
        writer = self._writer
        self._writer = None
        self._reader = None
        self.lua_states = {}
        self.gamecore_index = self.ingame_index = None
        self._states_refreshed_at = 0.0
        if writer and not writer.is_closing():
            writer.close()
            try:
                await writer.wait_closed()
            except OSError:
                log.debug("Socket already disconnected", exc_info=True)

    async def ensure_connected(self) -> None:
        """Connect (or reconnect) if not connected. Raises ConnectionError on failure."""
        self._check_native_reservation()
        if self.is_connected:
            return
        log.info("Connecting to Civ 6...")
        await self.connect()

    def _check_native_reservation(self) -> None:
        if not self.native_acceptance_owner and native_session_active():
            raise ConnectionError("FireTuner is reserved by the resident native acceptance service")

    async def reconnect(self) -> None:
        """Force a fresh connection and re-discover Lua states."""
        await self.disconnect()
        await self.connect()

    @asynccontextmanager
    async def exclusive(self):
        """Reserve the FireTuner command stream for a multi-command operation.

        Background readers (camera, popup, and watchdog tasks) wait until the
        operation completes, while commands issued by the owner continue to
        use the normal reconnect and serialization path.
        """
        async with self._exclusive_lock:
            token = self._exclusive_owner.set(True)
            self._exclusive_released.clear()
            try:
                yield
            finally:
                self._exclusive_owner.reset(token)
                self._exclusive_released.set()

    async def _wait_for_exclusive(self) -> None:
        if not self._exclusive_owner.get():
            await self._exclusive_released.wait()

    async def _ensure_game_states(self) -> None:
        """Ensure we have GameCore and InGame state indexes.

        If connected but missing game states (e.g. connected at main menu),
        reconnect to re-discover states now that a game may be loaded.
        """
        await self.ensure_connected()
        if self.gamecore_index is None or self.ingame_index is None:
            log.info("Game states not found, reconnecting to re-discover...")
            await self.reconnect()
        if self.gamecore_index is None or self.ingame_index is None:
            raise ConnectionError(
                "GameCore_Tuner/InGame states not found. "
                "Make sure a game is in progress (not at the main menu)."
            )

    async def execute_read(self, lua_code: str, timeout: float = 5.0) -> list[str]:
        """Execute Lua in GameCore context (read state). Returns parsed output lines."""
        return await self._execute_named_once("GameCore_Tuner", lua_code, timeout)

    async def execute_write(self, lua_code: str, timeout: float = 5.0) -> list[str]:
        """Execute Lua in InGame context (issue commands). Returns parsed output lines."""
        return await self._execute_named_once("InGame", lua_code, timeout)

    async def _execute_named_once(self, name: str, lua_code: str, timeout: float) -> list[str]:
        # Another command can invalidate a socket while we wait. Resolve the
        # index after acquiring the lock, not from the previous connection.
        await self._wait_for_exclusive()
        async with self._lock:
            await self._ensure_game_states()
            index = self.gamecore_index if name == "GameCore_Tuner" else self.ingame_index
            return await self._dispatch_once(index, lua_code, timeout)

    async def execute_in_state(
        self, state_index: int, lua_code: str, timeout: float = 5.0
    ) -> list[str]:
        """Execute Lua in an arbitrary state index. Returns parsed output lines."""
        return await self._execute_and_collect(state_index, lua_code, timeout)

    async def execute_in_state_once(
        self, state_index: int, lua_code: str, timeout: float = 10.0
    ) -> list[str]:
        """Send a native acceptance command once and require its sentinel.

        Reconnecting before the send is safe; retransmitting after a lost
        response can repeat an engine mutation. The caller must inspect the
        actual game state after an uncertain result instead of retrying.
        """
        await self._wait_for_exclusive()
        async with self._lock:
            await self.ensure_connected()
            return await self._dispatch_once(state_index, lua_code, timeout)

    async def _dispatch_once(self, state_index: int, lua_code: str, timeout: float) -> list[str]:
        """Caller holds _lock. Never leave a late sentinel on a shared stream."""
        try:
            return await self._locked_execute(
                state_index, lua_code, timeout, require_complete=True
            )
        except (OSError, asyncio.IncompleteReadError, asyncio.CancelledError) as exc:
            # The next independent request can reconnect, but this message
            # may already have taken effect.
            try:
                await self.disconnect()
            except Exception:
                log.debug("Could not close failed socket", exc_info=True)
            if isinstance(exc, asyncio.CancelledError) or str(exc).startswith("OUTCOME_UNKNOWN:"):
                raise
            raise ConnectionError(
                f"OUTCOME_UNKNOWN: {exc}; command not replayed; inspect game state first"
            ) from exc

    async def _execute_and_collect(
        self, state_index: int, lua_code: str, timeout: float
    ) -> list[str]:
        """A failed command must not be sent again, even in GameCore."""
        return await self.execute_in_state_once(state_index, lua_code, timeout)

    async def _locked_execute(
        self, state_index: int, lua_code: str, timeout: float,
        require_complete: bool = False,
    ) -> list[str]:
        """Inner execute — must be called while holding self._lock."""
        assert self._reader is not None
        assert self._writer is not None

        # Drain any stale messages
        await tuner_client.drain_messages(self._reader, timeout=0.1)

        await tuner_client.send_message(
            self._writer, tuner_client.TAG_COMMAND, f"CMD:{state_index}:{lua_code}"
        )

        lines: list[str] = []
        complete = False
        deadline = asyncio.get_running_loop().time() + timeout

        while True:
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                break

            msg = await tuner_client.recv_message_timeout(
                self._reader, timeout=remaining
            )
            if msg is None:
                break

            if msg.payload.startswith("ERR:"):
                raise LuaError(msg.payload)

            text = _parse_output(msg.payload)
            if text is not None:
                if text.strip() == SENTINEL:
                    complete = True
                    break
                lines.append(text)
            # Ignore non-output messages (e.g. tag=3 empty ack)

        # Drain any trailing unsolicited output
        await tuner_client.drain_messages(self._reader, timeout=0.2)
        if require_complete and not complete:
            raise ConnectionError("OUTCOME_UNKNOWN: sentinel missing; command was not replayed")
        return lines


def _parse_output(payload: str) -> str | None:
    """Extract value from a print() output message.

    Format: O\\x00<context_name>: <value>
    Returns the value part, or None if not an output message.
    """
    if not payload.startswith("O"):
        return None

    # Find the ': ' separator after the context name
    sep = payload.find(": ", 2)
    if sep >= 0:
        return payload[sep + 2 :]

    # Fallback: strip the O and null byte prefix
    return payload.lstrip("O").lstrip("\x00").strip()
