# Sintesi vocale con Piper (GPL-3.0), in un'immagine a parte: il resto del progetto è Apache-2.0 e le parla solo via HTTP
FROM python:3.12-slim

RUN pip install --no-cache-dir piper-tts==1.9.2

# Le voci stanno nell'immagine: nessun download a runtime. Elenco: https://huggingface.co/rhasspy/piper-voices
ARG TTS_VOICES="it_IT-paola-medium it_IT-riccardo-x_low"
RUN mkdir /voices && python -m piper_tts.download_voices --download-dir /voices $TTS_VOICES

# onnxruntime manda a Microsoft dati d'uso già all'import, salvo questa variabile
ENV ORT_DISABLE_TELEMETRY=1
COPY server.py /srv/server.py
USER nobody
EXPOSE 8092
CMD ["python", "/srv/server.py"]
