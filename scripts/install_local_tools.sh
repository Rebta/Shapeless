#!/usr/bin/env bash
# User-local installer (zero sudo) for cava (PipeWire FFT) and llama-server (CUDA sm_86 RTX 3050).
set -euo pipefail

BUILD_ROOT="/tmp/smart-widgets-tools-build"
PREFIX="${HOME}/.local"
BIN_DIR="${PREFIX}/bin"
JOBS="$(nproc)"

mkdir -p "${BUILD_ROOT}" "${BIN_DIR}"

echo "=== [1/2] Installing cava (PipeWire) -> ${BIN_DIR}/cava ==="
if [[ ! -x "${BIN_DIR}/cava" ]]; then
    rm -rf "${BUILD_ROOT}/cava"
    git clone --depth 1 https://github.com/karlstav/cava.git "${BUILD_ROOT}/cava"
    pushd "${BUILD_ROOT}/cava" >/dev/null
    ./autogen.sh
    ./configure --prefix="${PREFIX}"
    make -j"${JOBS}"
    make install
    popd >/dev/null
fi
"${BIN_DIR}/cava" -v

echo "=== [2/2] Building llama-server (CUDA sm_86 for RTX 3050 Mobile) -> ${BIN_DIR}/llama-server ==="
if [[ ! -x "${BIN_DIR}/llama-server" ]]; then
    rm -rf "${BUILD_ROOT}/llama.cpp"
    git clone --depth 1 https://github.com/ggml-org/llama.cpp.git "${BUILD_ROOT}/llama.cpp"
    pushd "${BUILD_ROOT}/llama.cpp" >/dev/null
    export PATH="/opt/cuda/bin:${PATH}"
    export CUDA_HOME="/opt/cuda"
    if cmake -B build -G Ninja \
        -DCMAKE_BUILD_TYPE=Release \
        -DBUILD_SHARED_LIBS=OFF \
        -DGGML_CUDA=ON \
        -DCMAKE_CUDA_ARCHITECTURES=86 \
        -DCMAKE_CUDA_FLAGS="-allow-unsupported-compiler" \
        -DLLAMA_BUILD_SERVER=ON \
        -DLLAMA_BUILD_TESTS=OFF \
        -DLLAMA_BUILD_EXAMPLES=OFF \
        -DLLAMA_CURL=OFF \
        && cmake --build build --target llama-server -j"${JOBS}"; then
        install -m 755 build/bin/llama-server "${BIN_DIR}/llama-server"
    else
        echo "CUDA build hit compiler mismatch; falling back to Vulkan GPU build..."
        rm -rf build
        cmake -B build -G Ninja \
            -DCMAKE_BUILD_TYPE=Release \
            -DBUILD_SHARED_LIBS=OFF \
            -DGGML_VULKAN=ON \
            -DLLAMA_BUILD_SERVER=ON \
            -DLLAMA_BUILD_TESTS=OFF \
            -DLLAMA_BUILD_EXAMPLES=OFF \
            -DLLAMA_CURL=OFF
        cmake --build build --target llama-server -j"${JOBS}"
        install -m 755 build/bin/llama-server "${BIN_DIR}/llama-server"
    fi
    popd >/dev/null
fi
"${BIN_DIR}/llama-server" --version

echo "=== Cleaning temporary build directory ==="
rm -rf "${BUILD_ROOT}"
echo "ALL_LOCAL_TOOLS_INSTALLED"

