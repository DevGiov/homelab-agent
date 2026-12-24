# Trascrizione sulla sola CPU: llama-server (MIT) con Cohere Transcribe 2.0 Nano (Apache-2.0). Versioni fisse e verificate, tutto
# nell'immagine: nessun download a runtime. API: POST /v1/audio/transcriptions, come OpenAI
FROM debian:trixie-slim AS fetch
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl
WORKDIR /fetch

ARG LLAMA_BUILD=b13678
ARG LLAMA_SHA256=8b2d4ac1c4d03bf7b31e847bc091919c155cc63f5ec5f1d0d744651b6c680316
RUN curl -fsSL -o llama.tar.gz "https://github.com/ggml-org/llama.cpp/releases/download/$LLAMA_BUILD/llama-$LLAMA_BUILD-bin-ubuntu-x64.tar.gz" \
    && echo "$LLAMA_SHA256  llama.tar.gz" | sha256sum -c - \
    && mkdir llama && tar xzf llama.tar.gz -C llama --strip-components=1 \
    && find llama -type f ! -name 'lib*' ! -name llama-server ! -name 'LICENSE*' -delete

ARG MODEL_REPO=ggml-org/cohere-transcribe-2.0-nano-GGUF
ARG MODEL_REVISION=b136349f147af4160b079e667e00601eda37a4a8
RUN mkdir models \
    && for f in cohere-transcribe-2.0-nano-Q8_0.gguf mmproj-cohere-transcribe-2.0-nano-Q8_0.gguf; do \
         curl -fsSL -o "models/$f" "https://huggingface.co/$MODEL_REPO/resolve/$MODEL_REVISION/$f" || exit 1; done \
    && printf '%s\n' \
         "f74c2d3aad7fd4d21a35d4f073c52f773174f23f08e45714310defbc5ca711b7  models/cohere-transcribe-2.0-nano-Q8_0.gguf" \
         "8d63b09ac86cea21f190e35a3e7dabd0a1357499590fa9c7984c6e72c51ef90c  models/mmproj-cohere-transcribe-2.0-nano-Q8_0.gguf" \
       | sha256sum -c -

FROM debian:trixie-slim
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 libssl3t64 && rm -rf /var/lib/apt/lists/*
COPY --from=fetch /fetch/llama /opt/llama
COPY --from=fetch /fetch/models /models
ENV LD_LIBRARY_PATH=/opt/llama
USER nobody
EXPOSE 8093
CMD ["/opt/llama/llama-server", "--host", "0.0.0.0", "--port", "8093", "--alias", "cohere-transcribe-2.0-nano", \
     "-m", "/models/cohere-transcribe-2.0-nano-Q8_0.gguf", "--mmproj", "/models/mmproj-cohere-transcribe-2.0-nano-Q8_0.gguf", \
     "-np", "1", "--no-webui", "--no-slots"]
