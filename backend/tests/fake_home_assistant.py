"""Un Home Assistant finto per i test: un server HTTP e WebSocket vero su 127.0.0.1, con una casa inventata.

Come quello vero dà gli stati e i servizi per REST e le aree solo per WebSocket. `/api/template` non c'è: per un utente
non amministratore risponde 401."""
import socket
import threading
import time
from typing import Any, Dict, List, Optional

import uvicorn
from fastapi import FastAPI, Request, WebSocket
from fastapi.responses import JSONResponse, RedirectResponse

TOKEN = "gettone-inventato-123"

# (dominio, servizio) -> stato dopo il comando
EFFECTS = {("cover", "open_cover"): "open", ("cover", "close_cover"): "closed", ("lock", "lock"): "locked",
           ("lock", "unlock"): "unlocked", ("switch", "turn_on"): "on", ("switch", "turn_off"): "off",
           ("light", "turn_on"): "on", ("light", "turn_off"): "off"}


class FakeHome:
    def __init__(self) -> None:
        self.states: Dict[str, Dict[str, Any]] = {}
        self.entities: Dict[str, Dict[str, Any]] = {}
        self.areas = [{"area_id": "ext", "name": "esterno"}, {"area_id": "kit", "name": "cucina"},
                      {"area_id": "bed", "name": "camera da letto"}]
        self.devices = [{"id": "dev_kit", "area_id": "kit"}]
        self.commands: List[Dict[str, Any]] = []
        self.requests: List[str] = []
        self.ignore_commands = False
        self.act_status = 200
        self.act_delay = 0.0
        self.redirect_to: Optional[str] = None
        # Il registratore: statistiche per entità (come le dà il WebSocket) e cronologia degli stati (REST)
        self.statistics: Dict[str, List[Dict[str, Any]]] = {}
        self.statistics_fail = False
        self.history: Dict[str, List[Dict[str, Any]]] = {}
        self.queries: List[Dict[str, Any]] = []
        self.app = self._build()
        self._sock = socket.socket()
        self._sock.bind(("127.0.0.1", 0))
        self.url = f"http://127.0.0.1:{self._sock.getsockname()[1]}"
        self._server = uvicorn.Server(uvicorn.Config(self.app, log_level="error", lifespan="off"))
        threading.Thread(target=self._server.run, kwargs={"sockets": [self._sock]}, daemon=True).start()
        while not self._server.started:
            time.sleep(0.01)

    def stop(self) -> None:
        self._server.should_exit = True

    # --- la casa ---------------------------------------------------------------------------------------------

    def add(self, entity_id: str, state: str, name: Optional[str] = None, area: Optional[str] = None,
            identity: Optional[str] = "auto", members: Optional[List[str]] = None, **attributes: Any) -> None:
        if members is not None:
            attributes["entity_id"] = members
        self.states[entity_id] = {"entity_id": entity_id, "state": state,
                                  "attributes": {"friendly_name": name or entity_id, **attributes}}
        if identity:
            self.entities[entity_id] = {"id": f"reg_{entity_id}" if identity == "auto" else identity,
                                        "entity_id": entity_id, "area_id": area, "device_id": None}

    def remove(self, entity_id: str) -> None:
        self.states.pop(entity_id, None)
        self.entities.pop(entity_id, None)

    def set(self, entity_id: str, state: Optional[str] = None, members: Optional[List[str]] = None,
            **attributes: Any) -> None:
        if members is not None:
            attributes["entity_id"] = members
        if state is not None:
            self.states[entity_id]["state"] = state
        self.states[entity_id]["attributes"].update(attributes)

    # --- il server ---------------------------------------------------------------------------------------------

    def _build(self) -> FastAPI:
        app = FastAPI()

        def refused(request: Request) -> bool:
            self.requests.append(f"{request.method} {request.url.path}")
            return request.headers.get("authorization") != f"Bearer {TOKEN}"

        @app.get("/api/states")
        def states(request: Request):
            if refused(request):
                return JSONResponse({"message": "no"}, 401)
            if self.redirect_to:
                return RedirectResponse(self.redirect_to)
            return list(self.states.values())

        @app.get("/api/states/{entity_id}")
        def state(entity_id: str, request: Request):
            if refused(request):
                return JSONResponse({"message": "no"}, 401)
            return self.states.get(entity_id) or JSONResponse({"message": "no"}, 404)

        @app.get("/api/history/period/{start}")
        def history(start: str, request: Request):
            if refused(request):
                return JSONResponse({"message": "no"}, 401)
            params = dict(request.query_params)
            self.queries.append({"type": "history", "start": start, **params})
            found = self.history.get(params.get("filter_entity_id"))
            return [found] if found else []

        @app.post("/api/services/{domain}/{service}")
        def call(domain: str, service: str, body: Dict[str, Any], request: Request):
            if refused(request):
                return JSONResponse({"message": "no"}, 401)
            time.sleep(self.act_delay)
            self.commands.append({"service": f"{domain}.{service}", **body})
            if not self.ignore_commands:
                after = EFFECTS.get((domain, service))
                if after:
                    self.set(body["entity_id"], after)
                if service == "set_temperature":
                    self.set(body["entity_id"], temperature=body["temperature"])
            return JSONResponse([], self.act_status)

        @app.websocket("/api/websocket")
        async def socket_api(ws: WebSocket):
            await ws.accept()
            await ws.send_json({"type": "auth_required"})
            if (await ws.receive_json()).get("access_token") != TOKEN:
                await ws.send_json({"type": "auth_invalid"})
                return await ws.close()
            await ws.send_json({"type": "auth_ok"})
            lists = {"area": self.areas, "device": self.devices, "entity": list(self.entities.values())}
            try:
                while True:
                    message = await ws.receive_json()
                    if message["type"] == "recorder/statistics_during_period":
                        self.queries.append(message)
                        if self.statistics_fail == "closed":
                            return await ws.close()
                        found = {i: self.statistics[i] for i in message["statistic_ids"] if i in self.statistics}
                        refused_command = {"success": False, "error": {"code": "unknown_command"}}
                        await ws.send_json({"id": message["id"], "type": "result",
                                            **(refused_command if self.statistics_fail else {"success": True, "result": found})})
                        continue
                    name = message["type"].removeprefix("config/").removesuffix("_registry/list")
                    await ws.send_json({"id": message["id"], "type": "result", "success": True, "result": lists[name]})
            except Exception:
                return None

        return app
