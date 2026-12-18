#!/usr/bin/env bash
# Локальные серверы llama.cpp на Apple Silicon. Веса остаются в .models.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p .models
cd .models
server=llama-b13375/llama-server

download() {
    local file=$1 sha=$2 url=$3
    if [[ ! -f $file ]]; then
        curl -fL --retry 4 -C - -o "$file.part" "$url"
        mv "$file.part" "$file"
    fi
    echo "$sha  $file" | shasum -a 256 -c -
}

start() {
    local name=$1 port=$2
    shift 2
    if [[ -f $name.pid ]] && kill -0 "$(cat "$name.pid")" 2>/dev/null; then
        echo "$name already running"
        return
    fi
    nohup "$server" --alias "$name" --host 127.0.0.1 --port "$port" -t 2 "$@" \
        > "$name.log" 2>&1 < /dev/null &
    local pid=$!
    echo "$pid" > "$name.pid"
    for _ in {1..120}; do
        if ! kill -0 "$pid" 2>/dev/null; then tail -30 "$name.log"; exit 1; fi
        if curl -fs "http://127.0.0.1:$port/health"; then echo " $name ready"; return; fi
        sleep 1
    done
    echo "Timeout: see .models/$name.log" >&2
    exit 1
}

case ${1:-up} in
    up|serve)
        download llama.tar.gz f69b2eb363b48b0bfa0cd24c7a7dbfd176f178a55cf76fbffa74de8af4a211c5 \
            https://github.com/ggml-org/llama.cpp/releases/download/b13375/llama-b13375-bin-macos-arm64.tar.gz
        [[ -x $server ]] || tar xzf llama.tar.gz
        download bge-m3-q8_0.gguf aa473d51f451a22f0fcf39ba3330c14bed38a385712b1113440f69df4047a173 \
            https://huggingface.co/ggml-org/bge-m3-Q8_0-GGUF/resolve/9eba04c5d75ba5a1595e45de734d36bef4e5cb98/bge-m3-q8_0.gguf
        download Qwen3-8B-Q4_K_M.gguf d98cdcbd03e17ce47681435b5150e34c1417f50b5c0019dd560e4882c5745785 \
            https://huggingface.co/Qwen/Qwen3-8B-GGUF/resolve/7c41481f57cb95916b40956ab2f0b139b296d974/Qwen3-8B-Q4_K_M.gguf
        start bge-m3 8081 -m bge-m3-q8_0.gguf --embedding --pooling cls -c 8192 -np 1
        start qwen3 8080 -m Qwen3-8B-Q4_K_M.gguf --jinja --reasoning off -c 32768 -np 4
        if [[ ${1:-up} == serve ]]; then wait; fi
        ;;
    down)
        for name in qwen3 bge-m3; do
            [[ -f $name.pid ]] || continue
            pid=$(cat "$name.pid")
            if ps -p "$pid" -o command= | grep -q "llama-server --alias $name "; then kill "$pid"; fi
        done
        ;;
    *) echo "Use up, serve or down"; exit 2 ;;
esac
