"""Build the private Modal counterpart of the machine image in cloud/image.py."""

from __future__ import annotations

import subprocess
from pathlib import Path

import modal

REPO_ROOT = Path(__file__).resolve().parents[2]
JOB_ROOT = "/opt/job"
VENV_PYTHON = f"{JOB_ROOT}/.venv/bin/python"
MOGE_WEIGHTS = "/opt/models/moge-2-vitb-normal/model.pt"
# A10G (8.6), L4 and L40S (8.9), as on the AWS machine image. The harness offers only these GPUs.
CUDA_ARCHES = "8.6;8.9"
# Every compiler the CUDA extension builds use. Modal's standalone Python records Clang in its
# sysconfig, and the image has only GCC, so setuptools, torch's ninja build and nvcc's host compiler
# (torch passes CC as -ccbin) all get GCC from these.
GCC_ENV = {
    "CC": "gcc", "CXX": "g++", "CUDAHOSTCXX": "g++",
    "LDSHARED": "gcc -pthread -shared", "LDCXXSHARED": "g++ -pthread -shared",
}
# Fails the build unless every compiled and model package imports in the final environment.
IMPORT_CHECK = ("import cv2, numpy, scipy, PIL, torch, fused_ssim; from gsplat import csrc; "
                "from moge.model.v2 import MoGeModel")

_APT_PACKAGES = (
    "build-essential git curl pkg-config autoconf automake libtool nasm cmake ninja-build "
    "libboost-program-options-dev libboost-graph-dev libboost-system-dev libeigen3-dev "
    "libopenimageio-dev openimageio-tools libmetis-dev libgoogle-glog-dev libgtest-dev "
    "libgmock-dev libsqlite3-dev libglew-dev libceres-dev libsuitesparse-dev "
    "libcurl4-openssl-dev libssl-dev libopenblas-openmp-dev"
).split()

_FFMPEG = r"""
git clone --branch release-3.0.6 --depth 1 https://github.com/sekrit-twc/zimg.git /tmp/zimg
cd /tmp/zimg
./autogen.sh
./configure --prefix=/usr/local
make -j8
make install
ldconfig
git clone --branch n7.1 --depth 1 https://github.com/FFmpeg/FFmpeg.git /tmp/ffmpeg
cd /tmp/ffmpeg
./configure --prefix=/usr/local --enable-gpl --enable-libzimg
make -j8
make install
ffmpeg -hide_banner -filters > /tmp/filters
grep -w zscale /tmp/filters
grep -w tonemap /tmp/filters
rm -rf /tmp/zimg /tmp/ffmpeg /tmp/filters
"""

_COLMAP = r"""
mkdir -p /usr/include/opencv4
for lib in libblas.so.3 liblapack.so.3 libopenblas.so.0; do
  update-alternatives --set "$lib-x86_64-linux-gnu" "/usr/lib/x86_64-linux-gnu/openblas-openmp/$lib"
done
git clone --branch 4.2.1 --depth 1 https://github.com/colmap/colmap.git /tmp/colmap
cmake -S /tmp/colmap -B /tmp/colmap/build -GNinja -DCMAKE_BUILD_TYPE=Release \
  -DCUDA_ENABLED=OFF -DOPENGL_ENABLED=OFF -DGUI_ENABLED=OFF -DCGAL_ENABLED=OFF -DLSD_ENABLED=OFF \
  -DONNX_ENABLED=OFF -DDOWNLOAD_ENABLED=OFF -DBLA_VENDOR=OpenBLAS
cmake --build /tmp/colmap/build --parallel 12 --target install
ldconfig
colmap -h
rm -rf /tmp/colmap
"""

_UV = (
    "curl -fsSL --retry 3 -o /tmp/uv.tar.gz "
    "https://github.com/astral-sh/uv/releases/download/0.13.9/uv-x86_64-unknown-linux-gnu.tar.gz",
    "echo 'a7fbaff2b9a271d85c1bdb540941090fd1ce011797b4abeb48e4dcd39c2471d5  /tmp/uv.tar.gz' "
    "| sha256sum -c -",
    "tar -xzf /tmp/uv.tar.gz --strip-components 1 -C /usr/local/bin",
    "rm /tmp/uv.tar.gz",
)

_CUDA_EXTENSIONS = rf"""
export MAX_JOBS=16
echo "CC=$CC CXX=$CXX CUDAHOSTCXX=$CUDAHOSTCXX LDSHARED=$LDSHARED TORCH_CUDA_ARCH_LIST=$TORCH_CUDA_ARCH_LIST"
gcc --version | head -1
"$CUDA_HOME/bin/nvcc" --version | tail -2
uv pip install --python {VENV_PYTHON} --no-build-isolation --no-binary gsplat gsplat==1.5.3
git init /tmp/fused-ssim
git -C /tmp/fused-ssim fetch --depth 1 https://github.com/rahul-goel/fused-ssim \
  328dc9836f513d00c4b5bc38fe30478b4435cbb5
git -C /tmp/fused-ssim checkout --detach FETCH_HEAD
# Let PyTorch use TORCH_CUDA_ARCH_LIST instead of the upstream GPU detection/fallback.
sed -i 's/"nvcc": nvcc_args/"nvcc": [flag for flag in nvcc_args if not flag.startswith(("-arch=", "-gencode="))]/' \
  /tmp/fused-ssim/setup.py
grep -F '"nvcc": [flag for flag in nvcc_args' /tmp/fused-ssim/setup.py
uv pip install --python {VENV_PYTHON} --no-build-isolation /tmp/fused-ssim
{VENV_PYTHON} -c 'from gsplat import csrc; import fused_ssim'
rm -rf /tmp/fused-ssim
"""

_MOGE = (
    f"uv pip install --python {VENV_PYTHON} --no-deps "
    "'moge @ git+https://github.com/microsoft/MoGe.git@74fbce054ebed49800de42d0ad0e83495065719a' "
    "'utils3d-moge @ git+https://github.com/EasternJournalist/utils3d-moge.git@62f09d58509485564e24d5d9f6aac9ee9ebc0c37'",
    f"uv pip install --python {VENV_PYTHON} --no-deps huggingface-hub==1.26.0 click==8.4.2 "
    "filelock==3.32.2 fsspec==2026.7.0 httpx==0.28.1 httpcore==1.0.9 h11==0.16.0 anyio==4.14.2 "
    "idna==3.18 certifi==2026.7.22 packaging==25.0 pyyaml==6.0.3 tqdm==4.70.0 typing-extensions==4.16.0",
    f"HF_HUB_OFFLINE=1 {VENV_PYTHON} -c 'from moge.model.v2 import MoGeModel'",
    f"mkdir -p {Path(MOGE_WEIGHTS).parent}",
    f"curl -fsSL --retry 3 -o {MOGE_WEIGHTS} "
    "https://huggingface.co/Ruicheng/moge-2-vitb-normal/resolve/ca5f0e07ff01d3e5a364c1d954ed12ee1814b368/model.pt",
    f"echo '16b8110e86d5dc5a849db120ca96ef3a223fd30b0c9146d1d81db504073da5f6  {MOGE_WEIGHTS}' | sha256sum -c -",
)


def _shell(commands: str) -> None:
    subprocess.run(["bash", "-euo", "pipefail", "-c", commands], check=True)


def build_image() -> modal.Image:
    """Build layers from the dependency manifests. The live sources are mounted by the runner.

    The slow layers come first and read no project file, so a change to uv.lock or package-lock.json
    rebuilds only the last few minutes of layers, never COLMAP or the CUDA extensions.
    """
    image = (
        modal.Image.from_registry("nvidia/cuda:12.8.1-devel-ubuntu24.04", add_python="3.11")
        .env({"DEBIAN_FRONTEND": "noninteractive", "UV_NO_CACHE": "1"})
        .apt_install(*_APT_PACKAGES)
        .run_commands(*_UV)
        .run_function(_shell, args=(_FFMPEG,), cpu=8, memory=16384, timeout=3600)
        .run_function(_shell, args=(_COLMAP,), cpu=12, memory=49152, timeout=5400)
        .workdir(JOB_ROOT)
        .env({"CUDA_HOME": "/usr/local/cuda", "TORCH_CUDA_ARCH_LIST": CUDA_ARCHES, **GCC_ENV})
        .run_commands(
            f'uv venv --python "$(command -v python)" {JOB_ROOT}/.venv',
            f"uv pip install --python {VENV_PYTHON} --index-url https://download.pytorch.org/whl/cu128 "
            "torch==2.7.1 torchvision==0.22.1",
            # Build tools, and a baseline of the CPU packages for the import checks below. The final
            # uv sync moves them to the versions in uv.lock.
            f"uv pip install --python {VENV_PYTHON} setuptools==84.2.1 wheel==0.48.0 ninja==1.13.2 "
            "numpy==2.4.6 scipy==1.17.1 opencv-python-headless==5.1.0.95 Pillow==12.2.0",
        )
        .run_function(_shell, args=(_CUDA_EXTENSIONS,), cpu=16, memory=65536, timeout=7200)
        .run_commands(*_MOGE)
        .run_commands("bash -o pipefail -c 'curl -fsSL --retry 3 https://deb.nodesource.com/setup_22.x | bash -'")
        .apt_install("nodejs")
    )
    for name in ("package.json", "package-lock.json"):
        image = image.add_local_file(REPO_ROOT / name, f"{JOB_ROOT}/{name}", copy=True)
    image = image.run_commands("npm ci", "node_modules/.bin/splat-transform --version")
    for name in ("pyproject.toml", "uv.lock", ".python-version"):
        image = image.add_local_file(REPO_ROOT / name, f"{JOB_ROOT}/{name}", copy=True)
    # --inexact keeps the GPU packages, which are not in uv.lock. The check proves the lock's
    # versions still work with them. The builder functions leave a copy of this package's source in
    # /root, which Python would import before the runner's mounted worker, so it goes.
    return image.run_commands(
        "uv sync --frozen --no-dev --no-install-project --inexact",
        f"HF_HUB_OFFLINE=1 {VENV_PYTHON} -c '{IMPORT_CHECK}'",
        "rm -rf /root/scripts /root/splatpipe && ls -A /root",
    )
