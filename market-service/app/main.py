"""market-service: API de mercado (REST) e atualizações em tempo real (WebSocket)."""
from decimal import Decimal
from typing import Literal

import jwt
from fastapi import Depends, FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from . import engine, sharding
from .auth import User, current_user, user_from_token
from .bus import INSTANCE, EventBus, publish
from .db import transaction
import time

from fastapi import Request, Response

from .observability import count_event, log_event, record_request, snapshot
from .realtime import ConnectionManager

app = FastAPI(title="market-service")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000"],
    allow_methods=["*"],
    allow_headers=["*"],
)
manager = ConnectionManager()
bus = EventBus(manager)


@app.on_event("startup")
async def start_bus():
    await bus.start()


@app.middleware("http")
async def measure(request: Request, call_next):
    """Mede latência e status de cada requisição HTTP (usado em /metrics)."""
    t0 = time.perf_counter()
    response = await call_next(request)
    route = request.scope.get("route")
    record_request(request.method, route.path if route else request.url.path, response.status_code,
                   (time.perf_counter() - t0) * 1000)
    return response


@app.get("/metrics")
def metrics():
    """Métricas do serviço em JSON (sem autenticação: só agregados, sem dados de usuários)."""
    data = snapshot()
    data["instance"] = INSTANCE
    data["assets"] = sharding.owned_by(INSTANCE)             # ativos cujo engine esta instância possui
    data["owners"] = sharding.OWNERS
    try:
        with transaction() as cur:
            cur.execute("SELECT 1")
        data["database"] = True
    except Exception:
        data["database"] = False
    data["online_users"] = len(bus.online_users())          # todas as instâncias
    data["local_connections"] = len(manager.online_users())  # só nesta
    return data


class OrderRequest(BaseModel):
    symbol: str = Field(pattern=r"^[A-Z0-9]{2,10}$")
    side: Literal["BUY", "SELL"]
    price: Decimal = Field(gt=0, le=1_000_000, max_digits=10, decimal_places=2)
    quantity: int = Field(gt=0, le=100_000)


@app.exception_handler(engine.MarketError)
async def market_error_handler(_, err: engine.MarketError):
    return JSONResponse(status_code=err.status_code, content={"detail": str(err)})


@app.get("/health")
def health():
    return {"status": "ok", "instance": INSTANCE, "online": len(bus.online_users())}


@app.get("/assets")
def assets(_: User = Depends(current_user)):
    return engine.list_assets()


@app.get("/book/{symbol}")
def book(symbol: str, _: User = Depends(current_user)):
    return engine.get_book(symbol.upper())


@app.get("/portfolio")
def portfolio(user: User = Depends(current_user)):
    return engine.get_portfolio(user.id, user.username)


@app.get("/online")
def online(_: User = Depends(current_user)):
    return {"users": bus.online_users()}


@app.post("/orders", status_code=201)
async def create_order(body: OrderRequest, request: Request, response: Response, user: User = Depends(current_user)):
    # Particionamento: quem não é dona do ativo repassa à dona; se não conseguir conectar, assume (failover).
    owner = sharding.OWNERS.get(body.symbol)
    if owner and owner != INSTANCE and "x-forwarded-by" not in request.headers:
        try:
            status, payload = await run_in_threadpool(
                sharding.forward, owner, body.model_dump_json().encode(), request.headers["authorization"], INSTANCE)
            count_event("orders_forwarded")
            return Response(content=payload, status_code=status, media_type="application/json", headers={"X-Engine": owner})
        except sharding.OwnerUnreachable as err:
            count_event("failover_orders")
            log_event("FAILOVER", symbol=body.symbol, owner=owner, instance=INSTANCE, error=str(err)[:80])
    response.headers["X-Engine"] = INSTANCE
    # O engine é síncrono (banco); roda em thread para não travar o event loop.
    count_event("orders_received")
    count_event(f"orders_{body.symbol}" if body.symbol in sharding.OWNERS else "orders_other")
    result = await run_in_threadpool(
        engine.place_order, user.id, user.username, body.symbol, body.side, body.price, body.quantity
    )
    count_event("trades_executed", len(result["trades"]))
    await _publish(result)
    return {"order": next(o for o in result["orders"] if o["id"] == result["order_id"]), "trades": result["trades"]}


@app.get("/orders")
def my_orders(user: User = Depends(current_user)):
    return engine.list_orders(user.id)


@app.get("/orders/{order_id}")
def order_status(order_id: int, user: User = Depends(current_user)):
    return engine.get_order(user.id, order_id)


@app.delete("/orders/{order_id}")
async def cancel_order(order_id: int, user: User = Depends(current_user)):
    result = await run_in_threadpool(engine.cancel_order, user.id, order_id)
    await run_in_threadpool(publish, [
        {"message": {"type": "order_update", "order": result["order"]}, "users": [user.id]},
        {"message": {"type": "book_update", **result["book"]}, "users": None},
    ])
    return result["order"]


@app.get("/trades")
def my_trades(user: User = Depends(current_user)):
    return engine.list_trades(user.id)


async def _publish(result: dict):
    """Publica no barramento: livro e preço para todos, ordens para os donos, em todas as instâncias."""
    items = [{"message": {"type": "book_update", **result["book"]}, "users": None}]
    if result["trades"]:
        items.append({"message": {"type": "price_update", **result["asset"]}, "users": None})
        items += [{"message": {"type": "trade", **t}, "users": None} for t in result["trades"]]
    items += [{"message": {"type": "order_update", "order": o}, "users": [o["user_id"]]} for o in result["orders"]]
    await run_in_threadpool(publish, items)
    log_event("CLIENTS_NOTIFIED", order_id=result["order_id"], instance=INSTANCE)


@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket, token: str = Query(...)):
    try:
        user: User = user_from_token(token)
    except jwt.PyJWTError:
        await ws.close(code=4401)
        return
    await ws.accept()
    manager.add(ws, user.id, user.username)
    log_event("CLIENT_CONNECTED", user=user.username, instance=INSTANCE)
    await ws.send_json({"type": "snapshot", "assets": await run_in_threadpool(engine.list_assets)})
    await run_in_threadpool(bus.announce)
    await ws.send_json({"type": "presence", "users": bus.online_users()})
    try:
        while True:
            await ws.receive_text()  # mantém a conexão; mensagens do cliente são ignoradas
    except WebSocketDisconnect:
        pass
    finally:
        manager.remove(ws)
        log_event("CLIENT_DISCONNECTED", user=user.username, instance=INSTANCE)
        await run_in_threadpool(bus.announce)
