"""Gli avvisi: crearli, controllarli, fermarli (docs/automations/WATCHES_DESIGN.md).

Un controllo alla volta in tutto il processo (`LOCK`): lo scheduler delle automazioni chiama `tick` ogni minuto, «Controlla
adesso» passa dalla stessa strada. Nelle ore di silenzio (`quiet`) si controlla lo stesso, ma partono solo le allerte. Nei log vanno l'id dell'avviso e l'esito, mai argomenti, risultati o titoli."""
import logging
import random
import threading
import time
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from app.automations.watches import detail, judge, notice, quiet, sources, store
from app.automations.watches.items import (
    EMPTY,
    LIST,
    STATE,
    Item,
    Reading,
    alert_level,
    is_price,
    number_of,
    numeric_fields,
    read,
)
from app.core.local_time import local_date
from app.llm import providers
from app.security import approvals, flows
from app.security.flows import Label, Tag

logger = logging.getLogger("watches")

MAX_ACTIVE = 30
DAYS, MAX_DAYS = 90, 365
MAX_EVERY_MINUTES = 30 * 24 * 60
NOTICES_PER_DAY = 5
FAILURES_TO_TELL = 3
FIRST_RETRY_MINUTES = 60
JITTER = 0.1
JUDGE_RETRY = timedelta(minutes=5)
MODEL_WAIT = timedelta(hours=12)
OLD = timedelta(days=7)
CREATION_WAIT_SECONDS = 60.0
CREATION_JUDGE_SECONDS = 30.0
BY_HAND_JUDGE_SECONDS = 20.0
CHECKS_PER_TICK = 10
JUDGED_PER_CHECK = 8
OPENED_PER_CHECK = 4  # voci da aprire: sono richieste in più alla fonte
INVALID_ANSWERS = 3
SILENT_SOURCE = timedelta(days=3)
SHOWN = 10
TOO_LONG = "la pagina è troppo lunga per valutarla con una condizione a parole"
PHONE = "telegram"

BELOW, ABOVE = "below", "above"
LOCK = threading.Lock()


class WatchError(Exception):
    """Un rifiuto, con un codice e lo stato HTTP per la pagina. `untrusted`: il messaggio cita la fonte."""

    def __init__(self, message: str, code: str = "invalid", status: int = 422, *, untrusted: bool = False):
        super().__init__(message)
        self.message, self.code, self.status, self.untrusted = message, code, status, untrusted


@dataclass(frozen=True)
class Order:
    """Ciò che si vuole tenere d'occhio, già con i tipi giusti."""
    what: str
    tool: str
    args: Mapping[str, Any]
    field: str = ""
    op: str = ""
    value: Optional[float] = None
    currency: str = "EUR"
    condition: str = ""
    every_minutes: Optional[int] = None
    days: int = DAYS


def _now() -> datetime:
    return datetime.now(timezone.utc)


def every_text(minutes: int) -> str:
    for size, one, many in ((1440, "giorno", "giorni"), (60, "ora", "ore"), (1, "minuto", "minuti")):
        if minutes % size == 0:
            count = minutes // size
            return f"ogni {one}" if count == 1 else f"ogni {count} {many}"
    return f"ogni {minutes} minuti"


def rule_text(watch: Mapping[str, Any]) -> str:
    """La condizione in parole; vuota se conta ogni novità."""
    number = (f"{notice.field_name(watch['field'])} {'sotto' if watch['op'] == BELOW else 'sopra'} {notice.number(watch['value'])}"
              f"{' ' + notice.money(watch['currency']) if is_price(watch['field']) else ''}" if watch["op"] else "")
    return "; ".join(filter(None, (number, notice.clean(watch["condition"], 300))))


# --- Creazione --------------------------------------------------------------------------------------

def _same(order: Order) -> Optional[Dict[str, Any]]:
    wanted = (order.tool, dict(order.args), order.field, order.op, order.value, order.currency, order.condition)
    return next((w for w in store.all_watches() if w["status"] == store.ACTIVE
                 and (w["tool"], w["args"], w["field"], w["op"], w["value"], w["currency"], w["condition"]) == wanted), None)


def precheck(order: Order) -> str:
    """Ciò che si può dire prima di chiedere una conferma. Restituisce l'impronta del server."""
    if not order.what:
        raise WatchError("Manca `what`: che cosa vuole sapere l'utente, in parole semplici.")
    try:
        server_key = sources.check(order.tool, order.args)
    except sources.SourceProblem as e:
        raise WatchError(f"L'avviso non si può creare: {e.reason}") from None
    if order.tool == sources.SEARCH and not order.condition:
        raise WatchError("Una ricerca web trova sempre pagine diverse: di' in `condition` che cosa deve dire una pagina per essere la "
                         "novità che l'utente aspetta.", "condition_needed")
    if not _same(order) and sum(w["status"] == store.ACTIVE for w in store.all_watches()) >= MAX_ACTIVE:
        raise WatchError(f"Ci sono già {MAX_ACTIVE} avvisi attivi: prima bisogna fermarne uno.", "too_many", 409)
    return server_key


def create(order: Order, tag: Tag, *, exit_capability: Optional[str] = None,
           thread_id: Optional[str] = None) -> Tuple[Dict[str, Any], Optional[Reading]]:
    """Prova la chiamata e salva l'avviso; ciò che si trova adesso conta come già visto. Se un avviso attivo è uguale
    restituisce quello, senza la prova."""
    server_key = precheck(order)
    if same := _same(order):
        return same, None
    now = _now()
    draft = {"tool": order.tool, "args": dict(order.args), "tag": tag.to_dict(), "exit_capability": exit_capability,
             "net_capability": sources.network_capability(order.tool, order.args)}
    if not LOCK.acquire(timeout=CREATION_WAIT_SECONDS):
        raise WatchError("Sto controllando un altro avviso: riprova tra un minuto.", "busy", 409)
    try:
        result = _call(draft, order.what)
    finally:
        LOCK.release()
    reading = read(result)
    if reading.error and reading.silent:  # fonti che adesso non rispondono: la loro prima risposta varrà come questa prova
        reading = replace(reading, error="")
    if reading.error:
        raise WatchError(f"L'avviso non è stato creato, perché la prova non è riuscita: {notice.clean(reading.error, 200)}",
                         "trial_failed", untrusted=True)
    if reading.shape == STATE and not (order.op or order.condition or order.tool == sources.PAGE):
        raise WatchError("Questo risultato non è un elenco di cose nuove: serve una condizione, in `condition` o con un numero.",
                         "condition_needed")
    if _too_long(order.condition, reading):
        raise WatchError(f"L'avviso non è stato creato: {TOO_LONG}.", "too_long")
    if order.op:
        _require_number(order, reading)
    kind = sources.kind_of(order.tool, reading)
    limits = sources.KINDS[kind]
    every = min(max(order.every_minutes or limits.usual, limits.least), MAX_EVERY_MINUTES)
    row = {**draft, "what": order.what, "server_key": server_key, "kind": kind,
           "shape": STATE if reading.shape == STATE else LIST, "field": order.field, "op": order.op, "value": order.value,
           "currency": order.currency, "sources": _heard({}, reading, now)[0], "condition": order.condition, "thread_id": thread_id, "every_minutes": every, "status": store.ACTIVE,
           "created_at": store.stamp(now), "expires_at": store.stamp(now + timedelta(days=min(max(order.days, 1), MAX_DAYS))),
           "next_check_at": store.stamp(_later(now, every)), "last_check_at": store.stamp(now), "last_outcome": "created",
           "last_detail": notice.clean(reading.detail, 200), "found_label": _label(draft, result)}
    if reading.shape == STATE:
        row.update(state_print=reading.state_print, state_fits=_state_now(order, reading))
    watch_id = store.insert(row)
    watch = store.get(watch_id)
    if reading.shape != STATE:
        store.save_items(watch_id, [_already_there(watch, i, now) for i in reading.items], now)
    logger.info(f"Avviso {watch_id} creato ({order.tool}, ogni {every} minuti)")
    return watch, reading


def _too_long(condition: str, reading: Reading) -> bool:
    return bool(condition) and reading.shape == STATE and len(reading.state_text) > judge.MAX_CHARS


def _value(watch: Mapping[str, Any], data: Any) -> Optional[float]:
    """Il numero della condizione. Uno della casa lo scrive un programma: «21.375» lì non è ambiguo."""
    return number_of(data, watch["field"], measure=watch["tool"] == sources.HOME)


def _unreadable(watch: Mapping[str, Any], reading: Reading) -> bool:
    """La condizione ha un numero e in tutta la risposta non se ne legge uno: non è «niente di nuovo»."""
    data = [reading.state] if reading.shape == STATE else [i.data for i in reading.items]
    return bool(watch["op"] and data) and all(_value(watch, d) is None for d in data)


def _require_number(order: Order, reading: Reading) -> None:
    if _unreadable({"op": order.op, "field": order.field, "tool": order.tool}, reading):
        known = ", ".join(f"`{notice.clean(f, 40)}`" for f in numeric_fields(reading)) or "nessuno"
        raise WatchError(f"Nei risultati non c'è un numero nel campo `{notice.clean(order.field, 40)}`. Campi con un numero: {known}.",
                         "unknown_field", untrusted=True)


def _state_now(order: Order, reading: Reading) -> Optional[int]:
    """Se lo stato di adesso soddisfa già la condizione; None se non si sa ancora."""
    value = _value({"field": order.field, "tool": order.tool}, reading.state) if order.op else None
    if order.op and not _compare(value, order.op, order.value):
        return 0
    if not order.condition:
        return int(bool(order.op))
    try:
        return int(bool(judge.judge(order.what, order.condition, reading.state_text, seconds=CREATION_JUDGE_SECONDS)[0]))
    except judge.NotJudged:
        return None


# --- Il controllo -----------------------------------------------------------------------------------

def _call(watch: Mapping[str, Any], what: str) -> Any:
    """La chiamata approvata, com'è, con i guardrail e l'audit di sempre. Un permesso che manca non si chiede da qui."""
    from app.registry.manager import get_registry_manager  # il registry importa gli avvisi

    request = approvals.granted(watch["tool"], watch["args"])
    request.command_prefix, request.flow_capability = watch["net_capability"], watch["exit_capability"]
    try:
        result = get_registry_manager().execute_tool(
            watch["tool"], dict(watch["args"]), sources.REGISTRIES, mode="watch", security_mode="normal", task=f"Avviso: {what}",
            approved_request=request, tag=Tag.from_dict(watch["tag"]))
    except Exception as e:
        logger.warning(f"Avvisi: '{watch['tool']}' non riuscito ({type(e).__name__})")
        return {"error": "lo strumento non ha risposto"}
    if isinstance(result, dict) and result.get("approval_required"):
        approvals.resolve_approval(result["request_id"], "deny", resolved_by="watch")
        return {"error": "la lettura chiede un permesso che l'avviso non ha"}
    return result


def _label(watch: Mapping[str, Any], result: Any) -> str:
    return flows.result_tag(watch["tool"], watch["args"], result).label.key


def _found_label(watch: Mapping[str, Any], result: Any) -> str:
    """L'etichetta dell'ultimo risultato. Finché aspettano voci di risultati precedenti non scende: partiranno con questa."""
    label = _label(watch, result)
    if store.items(watch["id"], store.FITS, 1) or store.items(watch["id"], store.PENDING, 1):
        label = max(Label.parse(label, Label.PRIVATE), Label.parse(watch["found_label"], Label.PRIVATE)).key
    return label


def _later(now: datetime, minutes: float) -> datetime:
    return now + timedelta(minutes=minutes * (1 + random.uniform(0, JITTER)))


def _compare(number: Optional[float], op: str, value: Optional[float]) -> bool:
    return number is not None and value is not None and (number < value if op == BELOW else number > value)


def _number_fits(watch: Mapping[str, Any], item: Item) -> Optional[bool]:
    """None se la condizione non ha un numero. Un prezzo in un'altra valuta non si confronta: passa, e il messaggio lo dice."""
    if not watch["op"]:
        return None
    value = _value(watch, item.data)
    return True if value is not None and notice.foreign(watch, item.currency) else _compare(value, watch["op"], watch["value"])


def _item_row(watch: Mapping[str, Any], item: Item, state: str, **more: Any) -> Dict[str, Any]:
    return {"key": item.key, "state": state, "title": item.title, "url": item.url, "source": item.source,
            "data": item.text if state == store.PENDING else "", "fingerprint": item.fingerprint, "currency": item.currency,
            "value": _value(watch, item.data) if watch["op"] else None, **more}


def _already_there(watch: Mapping[str, Any], item: Item, now: datetime) -> Dict[str, Any]:
    """Una voce della prima risposta di una fonte: non è una novità."""
    fits = _number_fits(watch, item) is not False
    return _item_row(watch, item, store.TOLD if fits else store.SEEN, baseline=1, told_at=store.stamp(now) if fits else None)


def _heard(known: Mapping[str, Any], reading: Reading, now: datetime) -> Tuple[Dict[str, Any], List[str], List[str]]:
    """Le fonti di una ricerca dopo questa risposta: (com'è ognuna, chi risponde per la prima volta, chi tace da troppo mentre
    le altre rispondono). Di ognuna: se ha mai risposto, quando l'ultima volta (o da quando la si aspetta), se si è già detto."""
    table = {name: dict(row) for name, row in known.items()}
    first = [name for name in reading.answered if not table.get(name, {}).get("answered")]
    for name in reading.answered:
        table[name] = {"answered": True, "at": store.stamp(now), "told": False}
    for name in reading.silent:
        table.setdefault(name, {"answered": False, "at": store.stamp(now), "told": False})
    lost = [name for name, row in table.items() if name not in reading.answered and not row["told"]
            and now - datetime.fromisoformat(row["at"]) >= SILENT_SOURCE]
    for name in lost:
        table[name]["told"] = True
    return table, first, lost


def _is_lesser_alert(item: Item, known: Mapping[str, Any]) -> bool:
    """Un'allerta già detta per quella zona e quel giorno, a un livello uguale o più alto."""
    alert = alert_level(item.key)
    if alert is None:
        return False
    others = (alert_level(key) for key, row in known.items() if row["state"] in (store.TOLD, store.FITS, store.PENDING))
    return any(o and o[0] == alert[0] and o[1] >= alert[1] for o in others)


def _absorb_list(watch: Dict[str, Any], reading: Reading, now: datetime, first: Sequence[str] = ()) -> None:
    """`first`: le fonti alla loro prima risposta."""
    known = {r["key"]: r for r in store.items(watch["id"])}
    too_old = datetime.fromisoformat(watch["created_at"]) - OLD
    rows = []
    for item in reading.items:
        before = known.get(item.key)
        if before and before["state"] in (store.TOLD, store.FITS):
            rows.append(before)  # si è visto anche adesso; ciò che si è detto resta com'era
            continue
        if item.source in first:
            known[item.key] = _already_there(watch, item, now)
            rows.append(known[item.key])
            continue
        number, same = _number_fits(watch, item), bool(before) and before["fingerprint"] == item.fingerprint
        if number is False or (number is None and item.at and item.at < too_old) or _is_lesser_alert(item, known):
            state = store.SEEN
        elif not watch["condition"]:
            state = store.FITS
        elif before and same and (before["judged"] or before["state"] in (store.PENDING, store.UNJUDGED)):
            rows.append(before)  # già giudicata, in attesa, o che non si è saputa valutare
            continue
        else:
            state = store.PENDING
        known[item.key] = _item_row(watch, item, state)
        rows.append(known[item.key])
    store.save_items(watch["id"], rows, now)


def _absorb_state(watch: Dict[str, Any], reading: Reading, now: datetime) -> None:
    fresh = {"state_print": reading.state_print}
    if watch["op"]:
        value = _value(watch, reading.state)
        if not _compare(value, watch["op"], watch["value"]) or not watch["condition"]:
            _state_becomes(watch, _compare(value, watch["op"], watch["value"]), "", now, value)
            store.delete_item(watch["id"], store.STATE_KEY)
            store.update(watch["id"], **fresh)
            return
    changed = reading.state_print != watch["state_print"]
    if not watch["condition"]:  # una pagina: ogni cambiamento è una novità
        if changed:
            _tell_state(watch, "", now)
    elif changed or watch["state_fits"] is None:
        row = {"key": store.STATE_KEY, "state": store.PENDING, "title": "la risposta di adesso", "data": reading.state_text,
               "fingerprint": reading.state_print, "value": _value(watch, reading.state) if watch["op"] else None}
        store.save_items(watch["id"], [row], now)
    store.update(watch["id"], **fresh)


def _state_becomes(watch: Dict[str, Any], fits: bool, why: str, now: datetime, value: Optional[float] = None) -> None:
    """Una novità solo quando la condizione diventa vera: finché lo resta non si ripete."""
    if fits and not watch["state_fits"]:
        _tell_state(watch, why, now, value)
    watch["state_fits"] = int(fits)
    store.update(watch["id"], state_fits=int(fits))


def _tell_state(watch: Mapping[str, Any], why: str, now: datetime, value: Optional[float] = None) -> None:
    page = watch["tool"] == sources.PAGE
    title = (why or ("la pagina è cambiata" if page and not rule_text(watch) else rule_text(watch)))[:300]
    for waiting in store.items(watch["id"], store.FITS):  # la stessa frase che aspetta si dice una volta, con il dato di adesso
        if waiting["title"] == title:
            store.delete_item(watch["id"], waiting["key"])
    store.save_items(watch["id"], [{
        "key": f"{store.STATE_KEY}:{now.isoformat()}", "state": store.FITS, "title": title,
        "url": str(watch["args"].get("url") or "") if page else "", "judged": 1, "value": value}], now)


def _settle_pending(watch: Dict[str, Any], now: datetime, seconds: float) -> bool:
    """Il giudizio del modello su ciò che aspetta, una voce per volta e al più `JUDGED_PER_CHECK`, in `seconds` in tutto. False
    se ne resta: si riprova tra poco, senza ripetere la ricerca. Una risposta non valida conta solo per la sua voce."""
    ends, blocked, opened = time.monotonic() + seconds, False, 0

    def counted(opener: judge.Opener) -> judge.Opener:
        def run(sees: bool) -> Optional[judge.Opened]:
            nonlocal opened
            opened += 1
            return opener(sees)
        return run

    for item in store.items(watch["id"], store.PENDING, JUDGED_PER_CHECK):
        left = ends - time.monotonic()
        if left <= 0 or opened >= OPENED_PER_CHECK:
            break
        opener = detail.opener(watch, item["key"])
        try:
            fits, why = judge.judge(watch["what"], watch["condition"], item["data"], seconds=left,
                                    opener=counted(opener) if opener else None)
        except judge.NotJudged as e:
            attempts = item["attempts"] + (not e.waiting)
            store.tried(watch["id"], item["key"], now, attempts, store.UNJUDGED if attempts >= INVALID_ANSWERS else store.PENDING)
            if e.waiting:
                blocked = True
                break
            continue
        if item["key"] == store.STATE_KEY:
            store.delete_item(watch["id"], store.STATE_KEY)
            _state_becomes(watch, fits, why, now, item["value"])
        else:
            store.set_state(watch["id"], [item["key"]], store.FITS if fits else store.SEEN, judged=1)
    waiting = bool(store.items(watch["id"], store.PENDING, 1))
    since = (watch["waiting_since"] or store.stamp(now)) if blocked else None
    store.update(watch["id"], next_judge_at=store.stamp(now + JUDGE_RETRY) if waiting else None, waiting_since=since)
    if not since:
        _over(watch, "no_model")
    elif now - datetime.fromisoformat(since) >= MODEL_WAIT and not watch["trouble_told"]:
        _trouble(watch, "no_model", notice.no_model(watch, int(MODEL_WAIT.total_seconds() // 3600)), now)
    return not waiting


def _notify(watch: Mapping[str, Any], text: str, tag: Tag, withheld: str) -> None:
    """Nell'app il numero cresce sempre; poi Telegram, se c'è. Se non risponde lo dice la pagina: riprovare potrebbe voler
    dire mandarlo due volte."""
    store.add_unread(watch["id"])
    try:
        from app.channels.hub import get_hub

        hub = get_hub()
        hub.notify(PHONE, None, text, tag, run_id=watch["id"], withheld=withheld, link=hub.watches_link())
        failed = 0
    except Exception as e:
        logger.warning(f"Avviso {watch['id']}: messaggio non consegnato ({type(e).__name__})")
        failed = 1
    store.update(watch["id"], undelivered=failed)


def _own_tag(watch: Mapping[str, Any]) -> Tag:
    return Tag.from_dict(watch["tag"])


def _found_tag(watch: Mapping[str, Any]) -> Tag:
    """L'etichetta di un messaggio che cita la fonte: gli argomenti e l'ultimo risultato."""
    label = (store.get(watch["id"]) or watch)["found_label"]
    return flows.join(_own_tag(watch), flows.tag_of(label, f"tool:{watch['tool']}", untrusted=True))


def _night(watch: Mapping[str, Any], now: datetime) -> bool:
    """Ore di silenzio; non per chi ha premuto «Controlla adesso», che è sveglio."""
    return not watch.get("by_hand") and quiet.covers(now)


def _say(watch: Mapping[str, Any], kind: str, text: str, tag: Tag, now: datetime, **changes: Any) -> None:
    """Un messaggio che non è una novità: subito, o alla fine delle ore di silenzio. `changes`: ciò che cambia nell'avviso
    con lui."""
    if _night(watch, now):
        store.hold(watch["id"], kind, text, tag.to_dict(), **changes)
        return
    if changes:
        store.update(watch["id"], **changes)
    _notify(watch, text, tag, notice.WITHHELD_TROUBLE)


def _trouble(watch: Dict[str, Any], kind: str, text: str, now: datetime) -> None:
    watch["trouble_told"] = 1
    _say(watch, kind, text, _own_tag(watch), now, trouble_told=1)


def _over(watch: Dict[str, Any], kind: str) -> None:
    """Un guaio finito prima che lo si potesse dire: non si dice, e il prossimo si può dire."""
    if store.drop_held(watch["id"], kind):
        watch["trouble_told"] = 0
        store.update(watch["id"], trouble_told=0)


def _spent(watch: Mapping[str, Any], now: datetime) -> int:
    """Quanti messaggi di novità sono partiti oggi."""
    return watch["notices"] if watch["notices_day"] == local_date(now) else 0


def _deliver(watch: Dict[str, Any], now: datetime, *, last: bool = False) -> int:
    """Un messaggio per tutto ciò che c'è da dire, entro il limite del giorno; `last`: l'avviso si chiude, e il limite non vale.
    Nelle ore di silenzio partono solo le allerte. Si segna «detto» prima di mandarlo."""
    ready = store.items(watch["id"], store.FITS)
    if _night(watch, now):
        ready = [i for i in ready if alert_level(i["key"])]
    current = store.get(watch["id"])
    if not ready or current is None or current["status"] == store.PAUSED:
        return 0
    sent = _spent(current, now)
    if sent >= NOTICES_PER_DAY and not last:
        return 0
    store.set_state(watch["id"], [i["key"] for i in ready], store.TOLD, told_at=store.stamp(now))
    store.update(watch["id"], notices_day=local_date(now), notices=sent + 1)
    _notify(current, notice.found(watch, ready), _found_tag(watch), notice.WITHHELD)
    return len(ready)


def _release(now: datetime) -> None:
    """Ciò che aspettava la fine del silenzio, o il giorno dopo per il limite dei messaggi: parte adesso, se si può."""
    for watch in store.waiting():
        try:
            closed = watch["status"] in (store.HALTED, store.EXPIRED)
            if _deliver(watch, now, last=closed) and watch["last_outcome"] in ("capped", "quiet"):
                store.update(watch["id"], last_outcome="found")
            if _night(watch, now):
                continue
            for message in store.held(watch["id"]):
                if store.drop_held(watch["id"], message["kind"]):  # tolto prima di mandarlo: mai due volte
                    _notify(watch, message["text"], Tag.from_dict(message["tag"]), notice.WITHHELD_TROUBLE)
        except Exception as e:
            logger.error(f"Avviso {watch['id']}: messaggi in attesa non mandati ({type(e).__name__})")


def _close(watch: Dict[str, Any], text: str, now: datetime, status: str, **changes: Any) -> None:
    """L'avviso si chiude: prima ciò che è pronto, fuori dal limite, poi perché. I guai di prima non contano più."""
    _deliver(watch, now, last=True)
    store.drop_held(watch["id"])
    _say(watch, status, text, _own_tag(watch), now, status=status, last_outcome=status, **changes)


def _halt(watch: Dict[str, Any], reason: str, now: datetime) -> None:
    logger.info(f"Avviso {watch['id']} fermato")
    _close(watch, notice.halted(watch, reason), now, store.HALTED, reason=reason, last_detail="")


def _failed(watch: Dict[str, Any], detail: str, now: datetime) -> None:
    failures = watch["failures"] + 1
    wait = max(min(watch["every_minutes"], FIRST_RETRY_MINUTES * 2 ** min(failures - 1, 10)),
               min(sources.KINDS[watch["kind"]].least, watch["every_minutes"]))
    store.update(watch["id"], failures=failures, last_outcome="failed", last_detail=notice.clean(detail, 200),
                 next_check_at=store.stamp(_later(now, wait)))
    if failures >= FAILURES_TO_TELL and not watch["trouble_told"]:
        _trouble(watch, "failing", notice.failing(watch, failures), now)


def _check(watch: Dict[str, Any], now: datetime, seconds: float = judge.WAIT_SECONDS) -> None:
    """Un controllo intero. Chi chiama tiene `LOCK`."""
    store.update(watch["id"], last_check_at=store.stamp(now))
    try:
        server_key = sources.check(watch["tool"], watch["args"])
    except sources.SourceProblem as e:
        return _failed(watch, "lo strumento adesso non c'è", now) if e.gone else _halt(watch, e.reason, now)
    if server_key != watch["server_key"]:
        return _halt(watch, "dietro lo strumento adesso c'è un altro servizio", now)
    needed = sources.exit_needed(watch["tool"], watch["args"], _own_tag(watch))
    if needed and needed != watch["exit_capability"]:
        return _halt(watch, "la fonte non può più ricevere i dati di questa ricerca", now)
    try:  # il risultato lo legge solo il modello di casa, anche se il predefinito è un altro
        with providers.use_provider(providers.fallback_provider_name()):
            result = _call(watch, watch["what"])
        reading = read(result)
        store.update(watch["id"], found_label=_found_label(watch, result))
    except Exception as e:
        logger.warning(f"Avviso {watch['id']}: controllo non riuscito ({type(e).__name__})")
        reading = Reading(error="lo strumento non ha risposto")
    if store.get(watch["id"]) is None:
        return None  # eliminato durante la lettura
    if not reading.error and reading.shape != EMPTY and reading.shape != watch["shape"]:
        reading = Reading(error="la fonte risponde in una forma diversa da prima")
    if not reading.error and watch["shape"] == STATE and reading.shape == EMPTY:
        reading = Reading(error="nella risposta manca il dato da controllare")
    if not reading.error and _unreadable(watch, reading):
        reading = Reading(error=f"nella risposta non si legge il numero da controllare ({notice.field_name(watch['field'])})")
    if not reading.error and _too_long(watch["condition"], reading):
        reading = Reading(error=TOO_LONG)
    if reading.error:
        return _failed(watch, reading.error, now)

    _over(watch, "failing")
    if watch["shape"] == STATE:
        _absorb_state(watch, reading, now)
    else:
        table, first, lost = _heard(watch["sources"], reading, now)
        _absorb_list(watch, reading, now, first)
        store.save_sources(watch["id"], table)
        for name in reading.answered:
            store.drop_held(watch["id"], f"silent:{name}")  # ha risposto prima che si dicesse che taceva
        for name in lost:
            _say(watch, f"silent:{name}", notice.silent_source(watch, name, SILENT_SOURCE.days), _found_tag(watch), now)
        if first and not reading.detail:
            reading = replace(reading, detail=f"prima risposta di {', '.join(first)}: ciò che c'era conta come già visto")
    kind = sources.kind_of(watch["tool"], reading if reading.items else None) if watch["kind"] != "unofficial" else watch["kind"]
    every = max((store.get(watch["id"]) or watch)["every_minutes"], sources.KINDS[kind].least)
    store.update(watch["id"], failures=0, kind=kind, every_minutes=every, next_check_at=store.stamp(_later(now, every)),
                 last_detail=notice.clean(reading.detail, 200))
    _conclude(watch, now, seconds)
    return None


def _conclude(watch: Dict[str, Any], now: datetime, seconds: float) -> None:
    judged = _settle_pending(watch, now, seconds)
    if judged and watch["trouble_told"]:
        store.update(watch["id"], trouble_told=0)
    if _deliver(watch, now):
        outcome = "found"
    elif store.items(watch["id"], store.FITS, 1):
        capped = _spent(store.get(watch["id"]) or watch, now) >= NOTICES_PER_DAY
        outcome = "quiet" if _night(watch, now) and not capped else "capped"
    else:
        outcome = "nothing" if judged else "waiting_model"
    store.update(watch["id"], last_outcome=outcome)
    logger.info(f"Avviso {watch['id']}: {outcome}")


def _step(now: datetime) -> bool:
    """Una cosa da fare. False se non c'era niente."""
    if watch := store.next_expired(now):
        _close(watch, notice.expired(watch), now, store.EXPIRED)
        return True
    if watch := store.next_due(now):
        _guarded(_check, watch, now, judge.WAIT_SECONDS)
        return True
    if watch := store.next_to_judge(now):
        _guarded(_conclude, watch, now, judge.WAIT_SECONDS)
        return True
    return False


def _guarded(work: Any, watch: Dict[str, Any], now: datetime, seconds: float) -> None:
    """Un errore imprevisto non deve ripetersi a ogni minuto né fermare gli altri avvisi."""
    try:
        work(watch, now, seconds)
    except Exception as e:
        logger.error(f"Avviso {watch['id']}: errore imprevisto ({type(e).__name__})")
        store.update(watch["id"], next_judge_at=None)
        _failed({**watch, **(store.get(watch["id"]) or {})}, "errore imprevisto", now)


def tick(now: Optional[datetime] = None) -> int:
    """Il giro dello scheduler: ciò che aspettava di partire, poi gli avvisi da controllare, uno dopo l'altro. Niente
    durante una chiamata a voce."""
    if not LOCK.acquire(blocking=False):
        return 0
    try:
        done = 0
        if not judge.in_call():
            _release(now or _now())
        while done < CHECKS_PER_TICK and not judge.in_call() and _step(now or _now()):
            done += 1
        return done
    finally:
        LOCK.release()


# --- Dalla pagina e dalla chat ----------------------------------------------------------------------

def existing(watch_id: str) -> Dict[str, Any]:
    watch = store.get(watch_id)
    if watch is None:
        raise WatchError("L'avviso non c'è più.", "not_found", 404)
    return watch


def check_now(watch_id: str) -> Dict[str, Any]:
    watch, now = existing(watch_id), _now()
    if watch["status"] != store.ACTIVE:
        raise WatchError("L'avviso è fermo: prima riprendilo.", "not_active", 409)
    if judge.in_call():
        raise WatchError("C'è una chiamata a voce in corso: riprova quando finisce.", "in_call", 409)
    if watch["last_check_at"]:
        ready = datetime.fromisoformat(watch["last_check_at"]) + timedelta(minutes=sources.KINDS[watch["kind"]].by_hand)
        if now < ready:
            minutes = max(1, round((ready - now).total_seconds() / 60))
            raise WatchError(f"Controllato da poco: riprova tra {minutes} minut{'o' if minutes == 1 else 'i'}.", "too_soon", 429)
    if not LOCK.acquire(blocking=False):
        raise WatchError("Sto già controllando un avviso: riprova tra poco.", "busy", 409)
    try:
        _guarded(_check, {**watch, "by_hand": True}, now, BY_HAND_JUDGE_SECONDS)
    finally:
        LOCK.release()
    return existing(watch_id)


def pause(watch_id: str) -> Dict[str, Any]:
    watch = existing(watch_id)
    if watch["status"] == store.ACTIVE:
        store.update(watch_id, status=store.PAUSED)
        store.drop_held(watch_id)
    return existing(watch_id)


def resume(watch_id: str) -> Dict[str, Any]:
    """Riparte con la chiamata di prima, se si può ancora fare. Uno scaduto riparte con una scadenza nuova; uno fermato
    perché il servizio è un altro accetta quello di adesso: lo decide chi lo riprende."""
    watch, now = existing(watch_id), _now()
    if watch["status"] == store.ACTIVE:
        return watch
    try:
        server_key = sources.check(watch["tool"], watch["args"])
    except sources.SourceProblem as e:
        raise WatchError(f"L'avviso non può ripartire: {e.reason}", "source_problem", 409) from None
    needed = sources.exit_needed(watch["tool"], watch["args"], _own_tag(watch))
    if needed and needed != watch["exit_capability"]:
        raise WatchError("L'avviso non può ripartire: la fonte non può ricevere questi dati. Creane uno nuovo.", "flow_denied", 409)
    if sum(w["status"] == store.ACTIVE for w in store.all_watches()) >= MAX_ACTIVE:
        raise WatchError(f"Ci sono già {MAX_ACTIVE} avvisi attivi.", "too_many", 409)
    if datetime.fromisoformat(watch["expires_at"]) <= now:
        renew(watch_id)
    # Non subito: la fonte può essere stata letta un minuto fa
    soonest = datetime.fromisoformat(watch["last_check_at"] or watch["created_at"]) + timedelta(minutes=watch["every_minutes"])
    store.drop_held(watch_id)  # «fermato» o «scaduto» detto adesso non sarebbe più vero
    store.update(watch_id, status=store.ACTIVE, reason="", server_key=server_key, failures=0, trouble_told=0,
                 next_check_at=store.stamp(max(soonest, now)))
    return existing(watch_id)


def renew(watch_id: str) -> Dict[str, Any]:
    existing(watch_id)
    store.update(watch_id, expires_at=store.stamp(_now() + timedelta(days=DAYS)))
    return existing(watch_id)


def change_every(watch_id: str, minutes: int) -> Dict[str, Any]:
    watch = existing(watch_id)
    least = sources.KINDS[watch["kind"]].least
    if not least <= minutes <= MAX_EVERY_MINUTES:
        raise WatchError(f"Per questa fonte il controllo più frequente è {every_text(least)}, il più raro ogni 30 giorni.", "bad_interval")
    last = datetime.fromisoformat(watch["last_check_at"] or watch["created_at"])
    store.update(watch_id, every_minutes=minutes, next_check_at=store.stamp(_later(last, minutes)))
    return existing(watch_id)


def delete(watch_id: str) -> None:
    if not store.delete(watch_id):
        raise WatchError("L'avviso non c'è più.", "not_found", 404)


def running() -> bool:
    """Lo scheduler che fa girare gli avvisi è acceso."""
    from app.automations.scheduler import get_scheduler

    return get_scheduler().is_running


def _shown(watch: Mapping[str, Any], item: Mapping[str, Any]) -> Dict[str, Any]:
    return {"title": notice.clean(item["title"], 200), "url": item["url"] if notice.host(item["url"]) else "",
            "site": notice.host(item["url"]) or notice.clean(item["source"], 60), "value": item["value"],
            "currency": notice.money(item["currency"]), "other_currency": notice.foreign(watch, item["currency"]),
            "told_at": item["told_at"], "at_creation": bool(item["baseline"])}


def found_items(watch: Mapping[str, Any], limit: Optional[int] = None) -> List[Dict[str, Any]]:
    """Le voci già dette, dalla più recente: almeno tutte quelle dell'ultimo messaggio. `at_creation`: c'erano già alla prima
    risposta della loro fonte."""
    limit = limit or max(SHOWN, store.last_told(watch["id"]))
    return [_shown(watch, i) for i in store.items(watch["id"], store.TOLD, limit)]


def _held_until(watch: Mapping[str, Any]) -> str:
    """La fine delle ore di silenzio, se sono in corso e qualcosa la aspetta."""
    if watch["status"] == store.PAUSED or not quiet.covers(_now()):
        return ""
    return quiet.end() if store.items(watch["id"], store.FITS, 1) or store.held(watch["id"]) else ""


def view(watch: Mapping[str, Any]) -> Dict[str, Any]:
    """Un avviso per la pagina."""
    keys = ("id", "tool", "args", "status", "every_minutes", "created_at", "expires_at", "next_check_at", "last_check_at",
            "last_outcome", "failures", "unread")
    return {**{k: watch[k] for k in keys}, "what": notice.clean(watch["what"], 160), "rule": rule_text(watch),
            "field": notice.field_name(watch["field"]), "reason": watch["reason"], "last_detail": watch["last_detail"],
            "min_minutes": sources.KINDS[watch["kind"]].least, "undelivered": bool(watch["undelivered"]),
            "waiting": len(store.items(watch["id"], store.PENDING)), "found": found_items(watch), "held_until": _held_until(watch),
            "unjudged": [_shown(watch, i) for i in store.items(watch["id"], store.UNJUDGED, SHOWN)]}
