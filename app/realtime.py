"""WebSocket connections and the "refresh" push, shared by main.py and lista.py."""
from fastapi import WebSocket

connections: dict[int, set[WebSocket]] = {}
lista_connections: set[WebSocket] = set()


async def _push(sockets: set[WebSocket]) -> None:
    dead = []
    for ws in list(sockets):  # snapshot: a page may connect/disconnect while we await a send
        try:
            await ws.send_json({"type": "refresh"})
        except Exception:
            dead.append(ws)
    for ws in dead:
        sockets.discard(ws)


async def broadcast(session_id: int):
    await _push(connections.get(session_id, set()))


async def broadcast_lista():
    await _push(lista_connections)
