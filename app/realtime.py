"""WebSocket connections and the "refresh" push, shared by main.py and lista.py."""
from fastapi import WebSocket

connections: dict[int, set[WebSocket]] = {}
lista_connections: set[WebSocket] = set()


REFRESH = {"type": "refresh"}


async def _push(sockets: set[WebSocket], message: dict = REFRESH) -> None:
    dead = []
    for ws in list(sockets):  # snapshot: a page may connect/disconnect while we await a send
        try:
            await ws.send_json(message)
        except Exception:
            dead.append(ws)
    for ws in dead:
        sockets.discard(ws)


async def broadcast(session_id: int):
    await _push(connections.get(session_id, set()))


async def broadcast_lista(payload: dict | None = None):
    """Without a payload the list pages refetch. With one (a day's list, computed once for everybody)
    they just show it: at 10:00, 50 open pages refetching after every signup kept the CPU at 100%."""
    await _push(lista_connections, {"type": "list", "data": payload} if payload is not None else REFRESH)
