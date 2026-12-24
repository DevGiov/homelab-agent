"""La conversazione di un dispositivo: continua se l'ultima parola è recente, altrimenti ne comincia una nuova. È una
conversazione normale, con il nome del dispositivo; il legame sta con quelli dei canali (`app.channels.threads`)."""
import threading
import time

from app.channels import threads
from app.devices.registry import Device
from app.memory import thread_store

CHANNEL = "device"
CONTINUE_SECONDS = 600
_lock = threading.Lock()  # due frasi insieme non aprono due conversazioni


def current(device: Device) -> str:
    """La conversazione in cui va la prossima richiesta del dispositivo."""
    with _lock:
        thread_id = threads.current_thread(CHANNEL, device.id)
        last = thread_store.last_message_time(thread_id)
        if last is not None and time.time() - last >= CONTINUE_SECONDS:
            thread_id = threads.new_thread(CHANNEL, device.id)
        if not thread_store.get_thread_title(thread_id):
            thread_store.set_thread_title(thread_id, device.name)
        return thread_id
