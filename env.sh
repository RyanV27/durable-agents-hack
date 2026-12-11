# source this (bash) to keep all tooling inside the project folder
P="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export UV_CACHE_DIR="$P/.tools/uv-cache" UV_PYTHON_INSTALL_DIR="$P/.tools/python" UV_PYTHON_PREFERENCE=only-managed
export DAPR_INSTALL_DIR="$P/.tools/dapr-cli" npm_config_cache="$P/.tools/npm-cache"
export PATH="$P/.tools/uv/bin:$P/.tools/dapr-cli:$PATH"
export DAPR_RUNTIME_PATH="$(cygpath -w "$P/.tools/dapr-runtime")"
