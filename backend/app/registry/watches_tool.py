"""Registry degli avvisi (docs/automations/WATCHES_DESIGN.md, 7): «avvisami quando…», «quali avvisi ho?», «smetti».

Il modello dà uno strumento di sola lettura con i suoi argomenti e una condizione; il resto lo fa `watches.service`. Gli
argomenti di `watch_create` escono verso lo strumento controllato (`flows.destination_for_tool`), quindi la conferma copre anche
quell'uscita."""
import json
from typing import Any, Dict, List, Mapping, Optional

from app.automations.watches import notice, service, sources, store
from app.automations.watches.items import STATE, Reading, currency_code, parse_number
from app.core.local_time import local_date, local_iso
from app.memory import chat_modes
from app.registry.base import BaseToolRegistry
from app.security import flows, memory_disclosure
from app.security.flows import Label, Tag
from app.security.provenance import Caller, caller_var

CREATE, LIST, STOP = "watch_create", "watch_list", "watch_stop"
DELETE, RESUME = "watch_delete", "watch_resume"  # solo per annullare
SHOWN = 3
# Chi cerca a parole trova anche altro: per «ThinkPad T480» tastiere, docking station e altri modelli
SAME_THING = "è proprio ciò che l'utente cerca, non un accessorio, un ricambio o altro"
UNKNOWN_TAG = flows.tag_of(Label.PRIVATE, "avviso senza etichetta")


class WatchesRegistry(BaseToolRegistry):
    @property
    def name(self) -> str:
        return "watches"

    def get_tools(self) -> List[Dict[str, Any]]:
        return [{
            "name": CREATE,
            "description": "Tiene d'occhio una cosa e avvisa l'utente quando succede o compare («avvisami se…», «dimmi quando esce…», "
                           "«fammi sapere se scende sotto…»). Ripete ogni tanto una chiamata di sola lettura: scegli lo strumento che "
                           "darebbe la risposta adesso (annunci, voli, articoli, allerte, una pagina, una cosa di casa) e passalo in "
                           "`tool` con i suoi `arguments`. La prova la fa da sé: non chiamare prima quello strumento, se sai già "
                           "gli argomenti. Non per un orario fisso (calendario) né per un lavoro con più passi (automazioni).",
            "parameters": {"type": "object", "properties": {
                "what": {"type": "string", "description": "Che cosa vuole sapere l'utente, in una frase breve: «ThinkPad T480 sotto "
                                                          "200 euro»."},
                "tool": {"type": "string", "description": "Il nome completo dello strumento, com'è nel tuo elenco: "
                                                          "«scout__shop_search», «web_search»."},
                "arguments": {"type": "object", "description": "Gli argomenti di quello strumento. Se ha un ordinamento, prima i più "
                                                               "recenti. Niente date già passate."},
                "field": {"type": "string", "description": "Solo per un limite su un numero: il nome del campo nei risultati, per "
                                                           "esempio «price». Con `below` o `above`."},
                "below": {"type": "number", "description": "Avvisa se `field` è sotto questo numero."},
                "above": {"type": "number", "description": "Avvisa se `field` è sopra questo numero."},
                "currency": {"type": "string", "description": "La valuta del limite, solo se l'utente ne dice una che non è l'euro: «USD»."},
                "condition": {"type": "string", "description": "Solo se serve altro che la ricerca e il numero non dicono, in parole: "
                                                               "«in buone condizioni», anche se si capisce solo dalle foto di un annuncio. Necessaria per uno stato o una previsione: "
                                                               "«prevista neve». Vuota: conta ogni novità."},
                "every_hours": {"type": "number", "description": "Ogni quante ore controllare, solo se l'utente lo dice."},
                "days": {"type": "integer", "description": f"Per quanti giorni, solo se l'utente lo dice (di base {service.DAYS})."},
            }, "required": ["what", "tool", "arguments"]},
        }, {
            "name": LIST,
            "description": "Gli avvisi dell'utente («quali avvisi ho?», «che cosa stai tenendo d'occhio?», «hai trovato qualcosa?»): che "
                           "cosa, ogni quanto, ultimo controllo, che cosa hanno trovato.",
            "parameters": {"type": "object", "properties": {}},
        }, {
            "name": STOP,
            "description": "Ferma un avviso («smetti di avvisarmi»). Si può riprendere o eliminare dalla pagina Automazioni.",
            "parameters": {"type": "object", "properties": {
                "watch_id": {"type": "string", "description": f"L'id dell'avviso, da `{LIST}`. Lascialo vuoto se non lo sai: con un "
                                                              "avviso solo basta, con più d'uno ricevi l'elenco."}}},
        }]

    def internal_tools(self) -> List[Dict[str, Any]]:
        parameters = {"type": "object", "properties": {"watch_id": {"type": "string"}}, "required": ["watch_id"]}
        return [{"name": DELETE, "description": "Elimina un avviso appena creato.", "parameters": parameters},
                {"name": RESUME, "description": "Fa ripartire un avviso fermato.", "parameters": parameters}]

    def cannot_run(self, tool_name: str, args: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        if tool_name != CREATE:
            return None
        try:
            service.precheck(order_of(args))
        except service.WatchError as e:
            return _error(e)
        return None

    def execute_tool(self, tool_name: str, args: Dict[str, Any]) -> Any:
        try:
            if tool_name == CREATE:
                return _create(args)
            if tool_name == LIST:
                return _list()
            if tool_name == STOP:
                return _stop(str(args.get("watch_id") or "").strip())
            if tool_name == DELETE:
                service.delete(str(args.get("watch_id")))
                return {"status": "deleted"}
            if tool_name == RESUME:
                service.resume(str(args.get("watch_id")))
                return {"status": "resumed"}
        except service.WatchError as e:
            return _error(e)
        return {"error": f"Tool '{tool_name}' non gestito dal registry watches."}


def _error(problem: service.WatchError) -> Dict[str, Any]:
    return {"error": problem.message, "code": problem.code, **({"untrusted": True} if problem.untrusted else {})}


# --- Creazione --------------------------------------------------------------------------------------

def _hours(value: Any) -> Optional[int]:
    hours = parse_number(value)
    return max(1, round(hours * 60)) if hours and hours > 0 else None


def order_of(args: Mapping[str, Any]) -> service.Order:
    """Gli argomenti del modello con i tipi giusti. Solleva `WatchError` se non si capiscono."""
    _, watched = flows.watched_call(args)
    if watched is None:
        raise service.WatchError("`arguments` deve essere un oggetto con gli argomenti dello strumento.")
    name = str(args.get("field") or "").strip()
    limits = {op: args[op] for op in (service.BELOW, service.ABOVE) if args.get(op) not in (None, "")}
    if len(limits) > 1:
        raise service.WatchError("Usa `below` o `above`, non tutti e due.")
    if bool(name) != bool(limits):
        raise service.WatchError("Per un limite su un numero servono `field` e uno tra `below` e `above`; altrimenti lasciali vuoti.")
    op = next(iter(limits), "")
    value = parse_number(limits[op]) if op else None
    if op and value is None:
        raise service.WatchError(f"`{op}` deve essere un numero.")
    currency = currency_code(args.get("currency") or "EUR")
    if not currency:
        raise service.WatchError("`currency` è un codice di tre lettere, come USD; lasciala vuota per l'euro.")
    days = parse_number(args.get("days"))
    tool, condition = str(args.get("tool") or "").strip(), " ".join(str(args.get("condition") or "").split())[:300]
    if not condition and tool != sources.SEARCH and isinstance(watched.get("query"), str):
        condition = SAME_THING
    return service.Order(what=notice.clean(args.get("what"), 160), tool=tool, args=sources.newest_first(tool, watched),
                         field=name[:60], op=op, value=value, currency=currency, condition=condition,
                         every_minutes=_hours(args.get("every_hours")), days=int(days) if days and days >= 1 else service.DAYS)


def _tag_of(args: Mapping[str, Any]) -> Tag:
    """L'etichetta di ciò che l'avviso manderà fuori ogni volta e scriverà nei messaggi: quella del turno. Se a renderla
    riservata sono solo parti ricordate che il testo non rivela, vale quella senza di loro (SENSITIVITY_DESIGN, 9.8)."""
    caller = caller_var.get() or Caller()
    if not caller.tagged:
        return UNKNOWN_TAG
    tag = flows.current_call_tag()
    lower = flows.Destination("watch", "channel", tag.label_without_memory)
    text = {k: args[k] for k in ("what", "tool", "arguments", "condition") if args.get(k)}
    if (tag.label_without_memory < tag.label and memory_disclosure.can_relax(tag, lower)
            and memory_disclosure.memory_not_disclosed(tag, lower, text, caller.request, provenance=caller.provenance)):
        return flows.without_memory_tag(tag)
    return Tag(tag.label, tag.untrusted, tag.reasons)


def _create(args: Dict[str, Any]) -> Dict[str, Any]:
    order, tag = order_of(args), _tag_of(args)
    needed = sources.exit_needed(order.tool, order.args, tag)
    if needed and tag is UNKNOWN_TAG:
        raise service.WatchError("Non so più da dove vengono questi dati: chiedi di nuovo l'avviso.", "unknown_label", 409)
    # Se la destinazione non può riceverli, qui si arriva solo dopo il "Sì" a quell'uscita (registry.manager)
    thread_id = None if chat_modes.incognito_turn() else chat_modes.current_conversation()
    watch, reading = service.create(order, tag, exit_capability=needed, thread_id=thread_id)
    until = local_date(watch["expires_at"])
    out: Dict[str, Any] = {"status": "exists" if reading is None else "created", "watch_id": watch["id"], "what": watch["what"],
                           "every": service.every_text(watch["every_minutes"]), "until": until}
    label = Tag.from_dict(watch["tag"])
    if reading is None:
        out["message"] = f"C'è già un avviso uguale: controlla {out['every']}, fino al {until}."
    else:
        found = _now_found(watch, reading)
        label = flows.join(label, Tag(Label.parse(watch["found_label"], Label.PRIVATE),
                                      bool(reading.items or reading.state or reading.silent)))
        out.update(found, message=f"Avviso creato: controlla {out['every']}, fino al {until}. {found.pop('told')}{_not_yet(order, reading)}")
        if order.every_minutes and watch["every_minutes"] > order.every_minutes:
            out["message"] += " Più spesso di così questa fonte non si può controllare."
    if not service.running():
        out["message"] += " Attenzione: lo scheduler delle automazioni è spento, quindi per ora non controlla. Si accende dalle impostazioni."
    return {**out, "sensitivity": label.label.key, "untrusted": label.untrusted}


def _not_yet(order: service.Order, reading: Reading) -> str:
    """Ciò che la prova non ha potuto dire."""
    said = ""
    if reading.silent:
        names = ", ".join(notice.clean(n, 40) for n in reading.silent)
        said += f" Adesso non ha risposto: {names}. Ciò che c'è alla sua prima risposta conterà come già visto."
    if order.op and reading.shape != STATE and not reading.items:
        said += f" Non ho potuto verificare il campo «{notice.field_name(order.field)}», perché adesso non ci sono risultati."
    return said


def _now_found(watch: Mapping[str, Any], reading: Reading) -> Dict[str, Any]:
    if reading.shape == STATE:
        fits = watch["state_fits"]
        if not watch["op"] and not watch["condition"]:
            return {"told": "Avvisa quando la pagina cambia."}
        now = {1: "è già vera", 0: "non è vera"}.get(fits, "non si è ancora potuta valutare")
        return {"told": f"Adesso la condizione {now}. Avvisa quando diventa vera."}
    present = [notice.clean(i["title"]) for i in store.items(watch["id"], store.TOLD)][::-1]
    if not present:
        return {"told": "Adesso non c'è niente che vada bene. Avvisa quando compare."}
    count = "ce n'è già uno" if len(present) == 1 else f"ce ne sono già {len(present)}"
    unchecked = ", senza averne controllato la condizione" if watch["condition"] else ""
    return {"now": present[:SHOWN], "told": f"Adesso {count} (i primi in `now`{unchecked}): avvisa solo per quelli nuovi."}


# --- Elenco e stop ----------------------------------------------------------------------------------

def _visible() -> List[Dict[str, Any]]:
    """Gli avvisi che si vedono da questa conversazione, come i task e gli appunti."""
    return [w for w in store.all_watches() if chat_modes.visible(w["thread_id"])]


OUTCOMES = {"created": "appena creato", "found": "ha trovato qualcosa", "nothing": "niente di nuovo", "failed": "non riuscito, si riprova",
            "waiting_model": "risultati da valutare: aspetta il modello locale", "capped": "novità in attesa: limite di messaggi del giorno", "quiet": "novità in attesa: ore di silenzio",
            "halted": "fermato", "expired": "scaduto"}
STATUSES = {store.ACTIVE: "attivo", store.PAUSED: "in pausa", store.HALTED: "fermato", store.EXPIRED: "scaduto"}


def _row(watch: Mapping[str, Any]) -> Dict[str, Any]:
    found = [i["title"] for i in service.found_items(watch, SHOWN) if not i["at_creation"]]
    tag = Tag.from_dict(watch["tag"])
    if found:
        tag = flows.join(tag, Tag(Label.parse(watch["found_label"], Label.PRIVATE), True))
    row = {"watch_id": watch["id"], "what": watch["what"], "status": STATUSES[watch["status"]],
           "every": service.every_text(watch["every_minutes"]), "until": local_date(watch["expires_at"]),
           "last_check": local_iso(watch["last_check_at"]), "last_outcome": OUTCOMES.get(watch["last_outcome"], "")}
    row.update({k: v for k, v in (("rule", service.rule_text(watch)), ("reason", watch["reason"]), ("found", found)) if v})
    return {**row, "sensitivity": tag.label.key, "untrusted": tag.untrusted}


def _list() -> Dict[str, Any]:
    from app.agent.llm_calls import recall_destination  # llm_calls dipende dal registry

    destination, rows, withheld = recall_destination(), [], 0
    for watch in _visible():
        row = _row(watch)
        if destination is not None and not flows.can_flow(Tag(Label.parse(row["sensitivity"])), destination).allowed:
            withheld += 1
            continue
        rows.append(row)
    out: Dict[str, Any] = {"watches": rows}
    if withheld:
        out["note"] = f"{withheld} avvisi esclusi: il provider di questo turno non può riceverli. Si vedono in Automazioni, scheda Avvisi."
    elif not rows:
        out["note"] = "Nessun avviso."
    return out


def _stop(watch_id: str) -> Dict[str, Any]:
    active = [w for w in _visible() if w["status"] == store.ACTIVE]
    watch = next((w for w in active if w["id"] == watch_id), None) if watch_id else active[0] if len(active) == 1 else None
    if watch is None:
        if not active:
            return {"error": "Non ci sono avvisi attivi.", "code": "not_found"}
        problem = "Nessun avviso attivo con questo id" if watch_id else "Gli avvisi attivi sono più d'uno: chiedi all'utente quale, o usa l'id"
        return {**_list(), "error": f"{problem}. Gli attivi sono in `watches`.", "code": "which_one"}
    service.pause(watch["id"])
    tag = Tag.from_dict(watch["tag"])
    return {"status": "stopped", "watch_id": watch["id"], "what": watch["what"], "sensitivity": tag.label.key, "untrusted": tag.untrusted,
            "message": "Avviso fermato. Si può riprendere dalla pagina Automazioni, scheda Avvisi."}


def approval_preview(args: Mapping[str, Any]) -> str:
    """Ciò che la conferma approva: la chiamata esatta che partirà ogni volta, la condizione e il ritmo."""
    try:
        order = order_of(args)
    except service.WatchError:
        return json.dumps(dict(args), ensure_ascii=False, default=str)[:1500]
    kind = sources.KINDS[sources.kind_of(order.tool)]
    every = service.every_text(max(order.every_minutes or kind.usual, kind.least))
    rule = service.rule_text({"op": order.op, "field": order.field, "value": order.value, "currency": order.currency,
                              "condition": order.condition})
    return "\n".join([
        f"Strumento: {order.tool}",
        f"Argomenti: {json.dumps(order.args, ensure_ascii=False)}",
        f"Avvisa se: {rule or 'compare qualcosa di nuovo'}",
        f"Controlla: {every} o più di rado, per {min(order.days, service.MAX_DAYS)} giorni"])
