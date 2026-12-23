"""Nessuna libreria manda dati d'uso fuori: onnxruntime (embedding) lo fa già all'import, se non lo si spegne prima."""
import os
import subprocess
import sys


def test_importing_the_app_turns_off_onnxruntime_telemetry():
    env = {k: v for k, v in os.environ.items() if k != "ORT_DISABLE_TELEMETRY"}
    code = "import app, os; print(os.environ['ORT_DISABLE_TELEMETRY'])"
    out = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "1"
