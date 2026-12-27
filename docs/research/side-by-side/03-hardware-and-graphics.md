# 03 · Can every operating system use the whole machine?

[Research index](README.md) · Resource policy and graphics experiments

**Any one system could borrow most of a device's unused capacity on a supported sharing path. Three simultaneously busy kernels still have one physical device between them.** A scheduler decides who runs next. A driver or hardware boundary protects memory and device state. Both are necessary.

## Start with the actual PC

The research machine reported Windows 11 Pro, an AMD Ryzen 5 3600 with six physical cores and twelve logical processors, about 31.9 GiB usable RAM, and one NVIDIA GeForce RTX 3080 with 10,240 MiB of dedicated memory in WDDM mode. The local NVIDIA driver reported 621.47. An active hypervisor was reported. These measurements do not establish device passthrough eligibility, boot integrity, or a specific game's policy.

Twelve logical processors are scheduling opportunities. Two hardware threads on one physical core share execution resources. A virtual CPU count is different again. The tested KernelWiz guest has **one virtual CPU**. Increasing a percentage cannot make its current cooperative scheduler run on six cores.

## What changes live?

| Resource | First policy to try | Hard limit or interruption |
|---|---|---|
| CPU | Schedule runnable work by latency and priority. Allow borrowing while another workload sleeps. | Adding guest CPU support is OS and platform work. The host can time-share processors even when guest topology stays fixed. |
| RAM | Keep protected minimums. Let cooperating guests return clean unused pages under pressure. | Busy or pinned pages need an owner to release them. Shrinking memory too quickly induces paging. |
| GPU execution | Queue short jobs, give interaction deadlines priority and let background jobs fill slack. | Hardware scheduling, preemption and permitted APIs vary. A long job can still delay a frame. |
| VRAM | Budget resident textures and buffers separately. Reduce optional caches first. | Idle GPU engines do not imply free video memory. Eviction can cause severe frame-time spikes. |
| Network | Share an uplink with per-environment queues and congestion controls. | Bandwidth and latency remain physical limits. Firewall and VPN policy must stay visible. |
| Audio | One mixer, independently controlled streams, explicit microphone permission. | Exclusive access can block other streams. Prefer shared mode for ordinary desktop audio. |
| Storage | One filesystem owner per writable volume, with grants to directories or documents. | Two independent writers with raw access can corrupt a volume. |
| USB and input | Hand focus to a single consumer. Share high-level services when the device supports them. | A physically attached USB device can become unavailable to the previous owner. Reassignment can reset it. |

The CPU and memory entries have precedents in [Hyper-V scheduling](https://learn.microsoft.com/en-us/windows-server/virtualization/hyper-v/manage/manage-hyper-v-scheduler-types), [Dynamic Memory](https://learn.microsoft.com/en-us/windows-server/virtualization/hyper-v/dynamic-memory) and [UFO's research on coordinated guest and host CPU scheduling](https://www.usenix.org/conference/nsdi24/presentation/peng). The remaining distinctions are visible in [virtual switches](https://learn.microsoft.com/en-us/windows-server/virtualization/hyper-v/features-terminology), [WASAPI shared and exclusive modes](https://learn.microsoft.com/en-us/windows/win32/coreaudio/wasapi), [virtiofs](https://virtio-fs.gitlab.io/design.html) and [WSL USB attachment](https://learn.microsoft.com/en-us/windows/wsl/connect-usb). No general hot-plug guarantee follows from these examples.

## Six graphics approaches

### 1. Windows game on the existing Windows desktop

Windows owns the GPU, game window and presentation. KernelWiz stays running beside it. This removes the need to transport the game frame through KernelWiz. Compatible DXGI swapchains can sometimes present directly to the screen. A desktop overlay or additional copy can change the presentation mode. Measure the actual mode before claiming a low-latency path. [Microsoft flip model](https://learn.microsoft.com/en-us/windows/win32/direct3ddxgi/for-best-performance--use-dxgi-flip-model)

**Select first.** The current lab validated small hardware render operations while the guest was interactive. It has not tested a game swapchain, shader compilation, controller latency, VRR or HDR.

### 2. Windows and WSL 2 sharing one graphics driver

Windows and Linux clients can dynamically share the card via GPU paravirtualization. The guest side forwards requests to the host graphics stack. Mesa's D3D12 backend can translate OpenGL work. This explains why Linux can see an NVIDIA adapter through D3D12 while a separate KernelWiz VM still uses CPU rendering. [Microsoft's WSL graphics design](https://devblogs.microsoft.com/directx/directx-heart-linux/) · [WDDM GPU paravirtualization](https://learn.microsoft.com/en-us/windows-hardware/drivers/display/gpu-paravirtualization) · [Mesa D3D12](https://docs.mesa3d.org/drivers/d3d12.html)

**Keep as a control.** The public WHP processor and memory APIs alone do not install the Linux WSL graphics stack inside another guest. WSL acceleration on the same machine is insufficient evidence that a custom guest has a supported GPU interface.

### 3. Virtual graphics device for KernelWiz

Expose queues for rendering and presentation, with per-client resource IDs, explicit completion markers and limits. Compare a basic scanout buffer, accelerated 3D commands and a guest-native graphics context separately. [QEMU's virtio-gpu documentation](https://www.qemu.org/docs/master/system/devices/virtio/virtio-gpu.html) describes 2D and accelerated backends. [Mesa Venus](https://docs.mesa3d.org/drivers/venus.html) forwards Vulkan commands. [Google Gfxstream](https://github.com/google/gfxstream) provides another model for forwarding render APIs.

**Best independent research direction.** Pick the API the unmodified application actually uses. The current ShellWiz package uses OpenGL through GLX in this lab. A Vulkan demo alone will not accelerate it. An implementation needs a matching driver and presentation path, suitable host features and guest memory synchronization. Start with one original test surface. Only then substitute the graphics backend beneath the unchanged ShellWiz package.

### 4. Split the driver across the boundary

[Asahi's microVM work](https://asahilinux.org/2024/12/muvm-x11-bridging/) illustrates a guest user-space driver cooperating with a host kernel driver and integrating individual windows. It is a useful precedent for avoiding whole-card assignment. It relies on specific compatible interfaces. It supplies no general Windows NVIDIA driver for KernelWiz.

**Explore after the basic protocol.** Favor a supported public interface with a stable lifetime model. Maintain a software fallback to survive graphics-provider failure.

### 5. Whole-device assignment

Direct assignment can reduce translation and give a guest the vendor driver. The host loses ordinary use of the assigned hardware. NVIDIA's [GeForce passthrough guidance](https://nvidia.custhelp.com/app/answers/detail/a_id/5173) describes a single Windows VM on a Linux host and excludes GeForce SR-IOV. [Looking Glass](https://looking-glass.io/docs/B7/requirements/) illustrates how a guest display can be returned with additional graphics resources.

**Poor default on this PC.** There is only one reported GPU. A different host GPU, remote management console or headless design would need independent validation. We did not assign or reset any device.

### 6. Hardware-supported GPU partitions

Supported enterprise cards can provide separate functions and partitioning. Microsoft's [Hyper-V deployment support boundaries](https://learn.microsoft.com/en-us/troubleshoot/windows-server/virtualization/troubleshoot-hyper-v-gpu-assignment-partitioning-passthrough-issues) do not list this desktop configuration. NVIDIA also describes [time-sliced scheduling policies](https://docs.nvidia.com/vgpu/support/faq/deployment) for supported vGPU products. This is separate from the WSL sharing path that worked here.

**Revisit for a supported workstation or server.** Avoid putting a universal GPU percentage slider in the UI when the backend cannot enforce it.

## What an automatic ResourceWiz policy could actually promise

Treat ResourceWiz as a proposed user-facing controller. The real scheduler remains where each resource is controlled. Under the Windows-hosted design, Windows has the final say over the hardware. KernelWiz can pace its own clients, back off background work and report what happened. It cannot promise an exact fraction of the host GPU.

1. Default to work-conserving scheduling. Let active jobs use otherwise idle time.
2. Keep input, audio and the compositing deadline responsive. Avoid permanently assigning all work to a foreground process.
3. Watch frame-time percentiles, missed deadlines, queues, memory pressure and audio glitches. Enter a constrained state after persistent misses. Require sustained recovery before increasing background work.
4. Subdivide only cooperative jobs that can safely yield. Defer a batch whose estimated time plus safety margin exceeds the current spare budget.
5. Present three distinct values to the user — measured use, requested priority and any limit actually enforced. Show “unavailable” if measurement is missing. A zero reading implies a measurement.
6. On lost telemetry, return to a conservative fixed level. Never drop security, authentication or storage work to improve a utilization chart.

### Worked example

At 120 frames per second, each interval lasts about 8.33 ms. Suppose the game consumes 6.0 ms and ShellWiz needs 0.5 ms on the same serial engine. At most 1.83 ms remains before scheduling overhead and spikes. With a hypothetical 0.5 ms guard, only 1.33 ms is available. If the game suddenly needs 8.5 ms, even a complete background pause cannot meet that deadline.

This arithmetic is an illustration. Real hardware overlaps operations, and frametime depends on CPU work, memory traffic, queueing and display timing. [PilotFish](https://www.usenix.org/system/files/atc22-zhang-wei.pdf) reclaimed up to 85.1% of otherwise idle GPU time in specific cloud gaming experiments. The result refers to spare time. It does not predict gains here. For a first prototype, adjust only OsWiz-owned work using supported telemetry.

## Why display copies matter

One 2560 × 1440 surface at four bytes per pixel and 144 frames per second carries about 2.12 GB/s per full-frame copy. At 3840 × 2160 and 120 fps, that is about 3.98 GB/s. A readback and subsequent upload can double the moving payload before any overhead. Dirty rectangles, compressed frames, shared surfaces and direct presentation change the cost. These are calculated bandwidth estimates.

The product goal is to keep game frames on the native display path and measure ShellWiz separately. The [validation plan](09-delivery-and-validation.md) includes tests for frame pacing, memory pressure and device loss.

[Next — files and Steam installations](04-files-and-steam.md)
