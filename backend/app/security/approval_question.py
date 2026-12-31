"""La domanda di una richiesta di approvazione, in parole semplici (docs/security/APPROVALS_UX_CONTRACT.md, 2).

La scrive il codice, non un modello: chi decide deve leggere ciò che partirà davvero. I valori vengono dagli argomenti della
chiamata, che possono portare testo di altri: stanno tra virgolette, su una riga e accorciati.
"""
from typing import Any, Callable, Dict, Mapping, Optional
from urllib.parse import urlsplit

MAX_VALUE_CHARS = 90


def _value(value: Any) -> str:
    text = " ".join(str(value if value is not None else "").replace("«", "").replace("»", "").split())
    return text if len(text) <= MAX_VALUE_CHARS else text[:MAX_VALUE_CHARS].rstrip() + "…"


def _quoted(args: Mapping[str, Any], *names: str) -> str:
    """Il primo argomento presente fra `names`, tra virgolette; vuoto se non ce n'è."""
    for name in names:
        text = _value(args.get(name))
        if text:
            return f"«{text}»"
    return ""


def _host(args: Mapping[str, Any]) -> str:
    try:
        return _value(urlsplit(str(args.get("url") or args.get("image_url") or "")).hostname)
    except ValueError:
        return ""


def _page(args: Mapping[str, Any]) -> str:
    host = _host(args)
    return f"Leggo una pagina di {host}?" if host else "Leggo una pagina web?"


def _titled(verb: str, what: str) -> Callable[[Mapping[str, Any]], str]:
    def text(args: Mapping[str, Any]) -> str:
        title, year = _quoted(args, "title", "series_title", "name", "slug"), _value(args.get("year"))
        season, episode = _value(args.get("season") or args.get("season_number")), _value(args.get("episode") or args.get("episode_number"))
        extra = ", ".join(filter(None, (year, f"stagione {season}" if season else "", f"episodio {episode}" if episode else "")))
        return f"{verb} {what}{' ' + title if title else ''}{f' ({extra})' if extra else ''}?"
    return text


def _command(where: Callable[[Mapping[str, Any]], str]) -> Callable[[Mapping[str, Any]], str]:
    return lambda args: f"Eseguo questo comando {where(args)}?"


def _guest(verb: str) -> Callable[[Mapping[str, Any]], str]:
    def text(args: Mapping[str, Any]) -> str:
        guest = _value(args.get("vmid") or args.get("container") or args.get("name"))
        return f"{verb} container{' ' + guest if guest else ''}?"
    return text


def _home(verb: str) -> Callable[[Mapping[str, Any]], str]:
    def text(args: Mapping[str, Any]) -> str:
        name = _value(args.get("name"))
        area = _value(args.get("area") or args.get("floor"))
        target = f"«{name}»" if name else f"tutto in «{area}»" if area else "i dispositivi di casa"
        return f"{verb} {target}?"
    return text


def _light(args: Mapping[str, Any]) -> str:
    changes = ", ".join(filter(None, (
        f"colore {_value(args['color'])}" if args.get("color") else "",
        f"luminosità {_value(args['brightness'])}%" if args.get("brightness") is not None else "",
        f"temperatura {_value(args['temperature'])}" if args.get("temperature") else "")))
    return f"{_home('Regolo')(args)[:-1]}{': ' + changes if changes else ''}?"


def _simple(verb: str, what: str, *names: str) -> Callable[[Mapping[str, Any]], str]:
    def text(args: Mapping[str, Any]) -> str:
        value = _quoted(args, *names)
        return f"{verb} {what}{' ' + value if value else ''}?"
    return text


# Nome del tool senza il prefisso del server MCP -> la domanda
QUESTIONS: Dict[str, Callable[[Mapping[str, Any]], str]] = {
    "http_get": _page,
    "inspect_image": lambda a: f"Guardo un'immagine di {_host(a)}?" if _host(a) else "Guardo un'immagine dal web?",
    "web_search": _simple("Cerco", "sul web", "query"),
    "exec_lxc_command": _command(lambda a: f"nel container {_value(a.get('vmid'))}".rstrip()),
    "exec_host_command": _command(lambda a: "sull'host Proxmox"),
    "python_interpreter": lambda a: "Eseguo questo codice?",
    "download_film": _titled("Scarico", "il film"),
    "download_season": _titled("Scarico", "la serie"),
    "download_episode": _titled("Scarico", "l'episodio"),
    "download_anime_episode": _titled("Scarico", "l'episodio"),
    "follow_series": _titled("Seguo", "la serie"),
    "unfollow_series": _titled("Smetto di seguire", "la serie"),
    "cancel_download": lambda a: "Annullo il download?",
    "HassTurnOn": _home("Accendo"),
    "HassTurnOff": _home("Spengo"),
    "HassLightSet": _light,
    "GetLiveContext": lambda a: f"Leggo dalla casa lo stato di «{_value(a['name'])}»?" if a.get("name") else "Leggo lo stato della casa?",
    "start_container": _guest("Avvio il"),
    "stop_container": _guest("Fermo il"),
    "update_lxc_resources": _guest("Cambio le risorse del"),
    "resize_lxc_disk": _guest("Allargo il disco del"),
    "create_lxc_snapshot": _guest("Faccio uno snapshot del"),
    "rollback_lxc_snapshot": _guest("Riporto a uno snapshot il"),
    "calendar_create_event": _simple("Creo", "l'evento", "summary", "title"),
    "calendar_update_event": _simple("Modifico", "l'evento", "summary", "title"),
    "calendar_delete_event": _simple("Elimino", "l'evento dal calendario", "summary", "title"),
    "calendar_delete_calendar": _simple("Elimino", "un calendario con i suoi eventi", "name"),
    "trip_to_calendar": lambda a: "Metto il viaggio in calendario?",
    "trip_to_phone": lambda a: "Mando il viaggio sul telefono, su Telegram?",
    "background_task_note": lambda a: "Aggiungo una nota al lavoro in background?",
    "background_task_stop": lambda a: "Annullo il lavoro in background?",
    "start_external_task": _simple("Affido", "il lavoro a un agente di programmazione", "executor", "cli"),
    "note_add": _simple("Segno", "l'appunto", "text"),
    "create_custom_automation": _simple("Creo", "l'automazione", "name"),
    "create_automation_from_template": _simple("Creo", "l'automazione", "name", "template_id"),
    "update_automation": _simple("Modifico", "l'automazione", "name"),
    "watch_create": _simple("Tengo d'occhio", "questa cosa e ti avviso:", "what"),
    "watch_stop": lambda a: "Fermo l'avviso?",
    "project_set_plan": lambda a: "Salvo il piano del progetto?",
}

def question(tool_name: str, args: Optional[Mapping[str, Any]], command_preview: Optional[str] = None) -> str:
    """La domanda per una chiamata. Un'azione su una cosa della casa ha già la sua frase nell'anteprima."""
    args = args if isinstance(args, Mapping) else {}
    server, _, short = (tool_name or "").rpartition("__")
    if short == "things_act" and command_preview:
        return f"{_value(command_preview).rstrip('.?')}?"
    build = QUESTIONS.get(short)
    if build is not None:
        try:
            return build(args)
        except (TypeError, ValueError, KeyError):
            pass  # argomenti di una forma inattesa: la domanda generica
    where = f" di {server.split('__')[0]}" if server else ""
    return f"Uso {short or 'un tool'}{where}?"
