#!/bin/sh
# ==============================================================================
# Frontend entrypoint — genera /config.json con la API key iniettata a runtime.
# Questo permette di ruotare la chiave senza ricostruire l'immagine frontend.
# nginx smette di servirlo quando esiste un utente (login).
# ==============================================================================

CONFIG_PATH="/usr/share/nginx/html/config.json"

# Scrivi config.json con la API key (vuota se non impostata)
cat > "$CONFIG_PATH" <<EOF
{"apiKey":"${API_SECRET_KEY:-}"}
EOF

# Mai il valore: finirebbe nei log del contenitore
if [ -n "$API_SECRET_KEY" ]; then
  echo "[entrypoint] config.json generato con una API key"
else
  echo "[entrypoint] config.json generato senza API key"
fi

# Avvia nginx
exec nginx -g 'daemon off;'
