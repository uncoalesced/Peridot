<div align="center">

# PERIDOT SOVEREIGN KERNEL

### Community hardware implementation

</div>

Peridot has only been officially tested and benchmarked on an NVIDIA RTX 5050 (8GB). CPU fallback has been validated on a Ryzen 7 250 AI with 16GB of DDR5, and it works, but there are no official CPU throughput numbers. We have not tested AMD GPUs, Intel Arc GPUs or native Linux. On non-NVIDIA hardware there is no guarantee it works out of the box.

If you try it, whether it runs at 60 t/s or dies with an out-of-memory fault, we want the telemetry, crash logs or benchmarks you are willing to share. If it breaks, tell us. If it works, prove it.

Everything below is the procedure as we understand it, maintained by the community. Log hardware-specific issues in the repository issue tracker with the `[AMD]`, `[Intel Arc]` or `[Linux]` tag.

For the standard Windows/NVIDIA install, see the [README](../../README.md#installation).

## 0. Native Linux (NVIDIA), v1.5.4

Target distributions: Debian 12, Ubuntu 22.04 LTS or newer, Arch Linux.

```text
Code:     complete
Hardware: NOT VALIDATED
```

No Linux machine with an NVIDIA GPU was available during the v1.5.4 cycle. The pathing, session detection and sensor degradation are covered by automated tests, but no GPU-accelerated inference run has been performed on Linux. Do not treat the throughput figures in `README.md` as transferable. If you boot this on Linux with a working CUDA stack, a crash log or a benchmark is equally useful.

### System dependencies

The acoustic sensor needs PortAudio and the keystroke sensor needs X11. Both degrade cleanly if missing, but you need them for the full ZAT-SCS feature set.

Debian 12 / Ubuntu 22.04+:

```bash
sudo apt-get update
sudo apt-get install -y portaudio19-dev python3-tk
```

Arch Linux:

```bash
sudo pacman -S --needed portaudio tk
```

### Wayland: ZAT-SCS runs degraded

This is expected. ZAT-SCS measures keystroke cadence through a `pynput` global hook, which is an X11 client. Wayland compositors do not expose global keyboard input to unprivileged clients, and Wayland is the default session on Ubuntu 22.04+, Fedora and most Arch desktops.

The kernel detects the session at boot and adapts instead of crashing:

| Session | Detection source | Keyboard term | P(I_t) |
|---|---|---|---|
| Windows / macOS | `sys.platform` | active | full |
| X11 | `XDG_SESSION_TYPE=x11` or `$DISPLAY` | active | full |
| Wayland | `XDG_SESSION_TYPE=wayland` or `$WAYLAND_DISPLAY` | weight = 0 | audio-only |
| Headless / TTY | neither set | weight = 0 | audio-only |

Under Wayland the interaction probability reduces to the acoustic term:

```text
P(I_t) = min(1.0, P(I_{t-1}) * e^(-lambda * dt) + w_aud * g(A))
```

Boot logs the degradation at WARNING:

```text
[ZAT-SCS] P(I_t) degraded to audio-only (session=wayland,
reason=global keyboard hook unavailable under 'wayland' session).
WEIGHT_KEY 0.45 -> 0.00.
```

Speculative preemption still fires on ambient sound, but typing alone will not warm the VRAM. Inference output is unaffected; you lose the latency optimisation and nothing else. If both sensors are missing, the kernel logs that speculative preemption is inert and falls back to normal prefill latency.

To get the full feature set, log into an X11 session. On GNOME, uncomment this line in `/etc/gdm3/custom.conf` and restart the display manager:

```text
WaylandEnable=false
```

Peridot runs correctly either way.

### Offline mode on Linux

Same as Windows. The kernel sets `HF_HUB_OFFLINE=1` and `TRANSFORMERS_OFFLINE=1` at boot regardless of `.env` contents. To fetch a model after install, use the isolated fetch path, the only part of the system allowed online:

```bash
python -m core_system.model_fetch <repo_id> <filename>
```

## 1. AMD Radeon (ROCm)

AMD support is limited to Linux with the ROCm framework. ROCm on Windows is highly experimental and not covered here.

The throughput figures are estimates. None of these cards has been tested.

| Architecture | VRAM | Validation Status | Expected Inference (t/s) |
|:--|:--:|:--:|:--:|
| RX 6600 | 8GB | Unverified | 35-42 (Est.) |
| RX 6700 XT | 12GB | Unverified | 42-50 (Est.) |
| RX 6800 XT | 16GB | Unverified | 48-55 (Est.) |
| RX 6900 XT | 16GB | Unverified | 50-58 (Est.) |
| RX 7600 | 8GB | Unverified | 38-45 (Est.) |
| RX 7700 XT | 12GB | Unverified | 45-52 (Est.) |
| RX 7800 XT | 16GB | Unverified | 52-60 (Est.) |
| RX 7900 XT | 20GB | Unverified | 58-65 (Est.) |
| RX 7900 XTX | 24GB | Unverified | 60-70 (Est.) |

Prerequisites:

- Ubuntu 22.04 LTS, Ubuntu 24.04 LTS, or Debian 12
- Kernel 5.15 or later
- AMDGPU kernel module
- Python 3.11 or 3.12

### Step 1.1: Verify hardware detection

```bash
lspci | grep -i amd
lsmod | grep amdgpu
```

### Step 1.2: Install ROCm

For Ubuntu 24.04 LTS:

```bash
wget https://repo.radeon.com/amdgpu-install/6.0/ubuntu/noble/amdgpu-install_6.0.60000-1_all.deb
sudo dpkg -i amdgpu-install_6.0.60000-1_all.deb
sudo apt update
sudo amdgpu-install --usecase=rocm
sudo usermod -a -G render,video $USER
sudo reboot
```

### Step 1.3: Verify ROCm

After the reboot, confirm the compute nodes are active:

```bash
/opt/rocm/bin/rocminfo
/opt/rocm/bin/rocm-smi
```

### Step 1.4: Clone and set up the environment

```bash
git clone https://github.com/uncoalesced/Peridot.git
cd Peridot

python -m venv venv
source venv/bin/activate

pip install --upgrade pip
```

### Step 1.5: Build the engine with HIP support

Compile the `llama-cpp-python` binding yourself so it targets ROCm:

```bash
export ROCM_PATH=/opt/rocm
export HIP_PATH=/opt/rocm

sudo apt install cmake build-essential

CMAKE_ARGS="-DLLAMA_HIPBLAS=on" pip install llama-cpp-python --no-cache-dir --force-reinstall --upgrade
```

### Step 1.6: Install dependencies and download a model

```bash
pip install -r requirements.txt

mkdir -p models

wget -O models/llama-3-8b-q4.gguf https://huggingface.co/QuantFactory/Meta-Llama-3-8B-Instruct-GGUF/resolve/main/Meta-Llama-3-8B-Instruct.Q4_K_M.gguf
```

### Step 1.7: Configure

Peridot reads its settings from environment variables, normally in `.env`. Point it at the model and set the layer count. Lower `GPU_LAYERS` if the card has less than 16GB of VRAM.

```text
ACTIVE_MODEL_NAME=llama-3-8b-q4.gguf
GPU_LAYERS=33
CONTEXT_LENGTH=4096
```

### Step 1.8: Start

```bash
export GPU_DEVICE_ORDINAL=0
export HIP_VISIBLE_DEVICES=0

python launcher.py
```

## 2. Intel Arc (Vulkan)

Intel Arc uses the Vulkan backend, which works on both Windows 11 and Linux. The throughput figures are estimates.

| Architecture | VRAM | Validation Status | Expected Inference (t/s) |
|:--|:--:|:--:|:--:|
| Arc A310 | 4GB | Unverified | 15-20 (Est.) |
| Arc A380 | 6GB | Unverified | 20-28 (Est.) |
| Arc A750 | 8GB | Unverified | 25-35 (Est.) |
| Arc A770 | 8GB | Unverified | 28-38 (Est.) |
| Arc A770 | 16GB | Unverified | 30-42 (Est.) |

### Step 2.1: Install Intel drivers and the Vulkan SDK

On Windows, install the latest Intel Arc graphics drivers and the LunarG Vulkan SDK (Runtime).

On Ubuntu 22.04+, make sure kernel 6.2 or newer is running, then install the runtime packages:

```bash
sudo apt update
sudo apt install intel-opencl-icd vulkan-tools mesa-vulkan-drivers
```

### Step 2.2: Build the engine with Vulkan support

Activate the virtual environment first.

Windows (PowerShell):

```powershell
$env:CMAKE_ARGS="-DLLAMA_VULKAN=on"

pip install llama-cpp-python --no-cache-dir --force-reinstall --upgrade
```

Linux:

```bash
sudo apt install cmake build-essential

CMAKE_ARGS="-DLLAMA_VULKAN=on" pip install llama-cpp-python --no-cache-dir --force-reinstall --upgrade
```

### Step 2.3: Configure

The same `.env` settings apply as in step 1.7. 25 layers is a reasonable starting point for 8GB Arc cards:

```text
ACTIVE_MODEL_NAME=llama-3-8b-q4.gguf
GPU_LAYERS=25
CONTEXT_LENGTH=4096
```

## 3. Folding@home on AMD and Intel

The VRAM handoff between Folding@home and inference reads free memory through NVML, which only exists for NVIDIA GPUs. Without NVML, Peridot starts and runs without VRAM arbitration. How Folding@home itself behaves on your AMD or Intel card is up to the F@H client. The setup for the Peridot side is in [`MEDICAL_RESEARCH_INTEGRATION.md`](MEDICAL_RESEARCH_INTEGRATION.md).

Expected Folding@home throughput:

- AMD RX 6600+: about 300,000 PPD (points per day)
- Intel Arc A750+: about 200,000 PPD

## 4. Submitting benchmark data

To grow the validation tables, fork the repository, update the relevant table and open a pull request.

Title the PR `Hardware Telemetry: [GPU Model]` and include:

- hardware architecture (for example AMD RX 7800 XT)
- host CPU and RAM
- OS version and kernel
- driver or ROCm build version
- sustained inference speed in t/s
- layer configuration (`GPU_LAYERS`)

## 5. RAG embeddings

The embedding model is `all-MiniLM-L6-v2`, forced to the CPU on every hardware tier, so retrieval takes no VRAM and does not interfere with the Folding@home handoff.

<div align="center">

**Engineered by uncoalesced**

</div>
