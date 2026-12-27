// Hardware-only offscreen control on the native Windows host.
// No desktop capture, injected input, window hooks, network or filesystem I/O.
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <d3d11.h>
#include <dxgi.h>
#include <wrl/client.h>
#include <cstdio>
#include <cstdlib>

using Microsoft::WRL::ComPtr;

static void check(HRESULT hr, const char* operation) {
    if (FAILED(hr)) {
        std::fprintf(stderr, "%s failed (0x%08lx)\n", operation, static_cast<unsigned long>(hr));
        std::exit(2);
    }
}

int main() {
    ComPtr<ID3D11Device> device;
    ComPtr<ID3D11DeviceContext> context;
    D3D_FEATURE_LEVEL level{};
    check(D3D11CreateDevice(nullptr, D3D_DRIVER_TYPE_HARDWARE, nullptr, 0,
                            nullptr, 0, D3D11_SDK_VERSION, device.GetAddressOf(),
                            &level, context.GetAddressOf()), "hardware device");
    ComPtr<IDXGIDevice> dxgi;
    ComPtr<IDXGIAdapter> adapter;
    DXGI_ADAPTER_DESC desc{};
    check(device.As(&dxgi), "DXGI");
    check(dxgi->GetAdapter(adapter.GetAddressOf()), "get adapter");
    check(adapter->GetDesc(&desc), "adapter description");
    char name[512]{};
    if (!WideCharToMultiByte(CP_UTF8, 0, desc.Description, -1,
                             name, sizeof(name), nullptr, nullptr)) return 3;

    D3D11_TEXTURE2D_DESC info{};
    info.Width = info.Height = 64;
    info.MipLevels = info.ArraySize = info.SampleDesc.Count = 1;
    info.Format = DXGI_FORMAT_R8G8B8A8_UNORM;
    info.BindFlags = D3D11_BIND_RENDER_TARGET;
    ComPtr<ID3D11Texture2D> texture, staging;
    ComPtr<ID3D11RenderTargetView> view;
    check(device->CreateTexture2D(&info, nullptr, texture.GetAddressOf()), "render target");
    check(device->CreateRenderTargetView(texture.Get(), nullptr, view.GetAddressOf()), "view");
    info.Usage = D3D11_USAGE_STAGING;
    info.BindFlags = 0;
    info.CPUAccessFlags = D3D11_CPU_ACCESS_READ;
    check(device->CreateTexture2D(&info, nullptr, staging.GetAddressOf()), "readback");
    std::printf("HARDWARE %s feature=0x%x\n", name, static_cast<unsigned>(level));
    std::fflush(stdout);

    // One byte from the local test driver requests one batch. EOF stops the probe.
    unsigned total = 0;
    for (int c; (c = std::getchar()) != EOF;) {
        if (c != 'p' || total >= 1024) return 4;
        for (unsigned step = 0; step < 32; ++step) {
            const float color[] = {float(step & 1), float((step >> 1) & 1),
                                   float((step >> 2) & 1), 1.0f};
            context->ClearRenderTargetView(view.Get(), color);
            context->CopyResource(staging.Get(), texture.Get());
            D3D11_MAPPED_SUBRESOURCE mapped{};
            check(context->Map(staging.Get(), 0, D3D11_MAP_READ, 0, &mapped), "map");
            bool matches = true;
            for (unsigned y = 0; y < info.Height; ++y) {
                auto row = static_cast<const unsigned char*>(mapped.pData) + y * mapped.RowPitch;
                for (unsigned x = 0; x < info.Width * 4; ++x) {
                    if (row[x] != static_cast<unsigned char>(color[x % 4] * 255)) matches = false;
                }
            }
            context->Unmap(staging.Get(), 0);
            if (!matches) return 5;
            ++total;
        }
        std::printf("VERIFIED %u\n", total);
        std::fflush(stdout);
    }
    return total ? 0 : 6;
}
