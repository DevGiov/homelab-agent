import os

# onnxruntime (embedding) manda a Microsoft dati d'uso già all'import, salvo questa variabile: va messa prima di importarlo
os.environ.setdefault("ORT_DISABLE_TELEMETRY", "1")
