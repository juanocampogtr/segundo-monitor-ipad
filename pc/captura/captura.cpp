// Captura un monitor y lo comprime en la tarjeta NVIDIA con el menor retraso posible.
//
//   captura.exe \\.\DISPLAY5 <mbps> <cq> [opciones]     comprime y escribe por la salida estandar
//       impulso=ms     tras cada cambio o movimiento del cursor pide a la tarjeta su velocidad maxima durante ese
//                      tiempo; si no, baja de velocidad con la pantalla quieta y el primer cambio tarda el doble
//       vivo=ms paso=ms   durante `vivo` sigue mandando la misma imagen cada `paso` (solo para experimentar)
//       preset=1..7    1 = mas rapido, 7 = mejor calidad
//   captura.exe \\.\DISPLAY5 0 0                solo captura (para probar sin tarjeta NVIDIA)
//
// Salida: tipo u8, largo u32 (big endian), contenido.
//   1 = avcC      2 = cuadro: clave u8; horas i64 (QPC) en que Windows lo presento, se tomo y quedo comprimido; H.264
// Entrada, un byte por orden:  '+' = cabe un cuadro mas    'K' = el siguiente debe ser completo    'A' = hay actividad    'Q' = salir
//
// Se despierta cuando Windows presenta una imagen, no a intervalos. Si el iPad va atrasado no comprime nada:
// espera y toma lo mas nuevo, asi que nunca se forma una cola de cuadros viejos.
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <d3d11.h>
#include <dxgi1_2.h>
#include <fcntl.h>
#include <io.h>
#include <stdio.h>
#include <stdint.h>
#include <algorithm>
#include <atomic>
#include <string>
#include <vector>
#include "nvEncodeAPI.h"

template <class T> struct Com {
    T* p = nullptr;
    ~Com() { soltar(); }
    void soltar() { if (p) { p->Release(); p = nullptr; } }
    T** operator&() { soltar(); return &p; }
    T* operator->() const { return p; }
    operator T*() const { return p; }
    Com() = default;
    Com(const Com&) = delete;
    Com& operator=(const Com&) = delete;
};

[[noreturn]] static void morir(const char* que, long codigo = 0) {
    fprintf(stderr, "Error: %s (0x%lx)\n", que, (unsigned long)codigo);
    fflush(stderr);
    ExitProcess(1);
}

static std::atomic<bool> pedirClave{false};
static std::atomic<int64_t> actividad{0};
static HANDLE cupos;

static int64_t reloj() {
    LARGE_INTEGER t;
    QueryPerformanceCounter(&t);
    return t.QuadPart;
}

static DWORD WINAPI leerOrdenes(void*) {
    HANDLE e = GetStdHandle(STD_INPUT_HANDLE);
    char b[64];
    DWORD n;
    while (ReadFile(e, b, sizeof b, &n, nullptr) && n) {
        for (DWORD i = 0; i < n; i++) {
            if (b[i] == '+') ReleaseSemaphore(cupos, 1, nullptr);
            else if (b[i] == 'K') pedirClave = true;
            else if (b[i] == 'A') actividad = reloj();
            else if (b[i] == 'Q') ExitProcess(0);
        }
    }
    ExitProcess(0);  // el programa principal se cerro
}

static void escribir(const void* datos, size_t n) {
    static HANDLE s = GetStdHandle(STD_OUTPUT_HANDLE);
    const char* p = (const char*)datos;
    while (n) {
        DWORD k;
        if (!WriteFile(s, p, (DWORD)n, &k, nullptr)) ExitProcess(0);
        p += k;
        n -= k;
    }
}

static void mandar(uint8_t tipo, const std::vector<uint8_t>& a) {
    static std::vector<uint8_t> todo;
    uint32_t n = (uint32_t)a.size();
    todo.assign({tipo, uint8_t(n >> 24), uint8_t(n >> 16), uint8_t(n >> 8), uint8_t(n)});
    todo.insert(todo.end(), a.begin(), a.end());
    escribir(todo.data(), todo.size());
}

static void agregar(std::vector<uint8_t>& a, int64_t v) {
    for (int i = 7; i >= 0; i--) a.push_back(uint8_t(v >> (8 * i)));
}

// Recorre las unidades NAL de un flujo con marcas 00 00 01.
template <class F> static void porNal(const uint8_t* d, size_t n, F f) {
    size_t ini = SIZE_MAX, i = 0;
    while (i + 3 <= n) {
        if (d[i] == 0 && d[i + 1] == 0 && d[i + 2] == 1) {
            if (ini != SIZE_MAX) {
                size_t fin = i;
                while (fin > ini && d[fin - 1] == 0) fin--;
                f(d + ini, fin - ini);
            }
            ini = i + 3;
            i += 3;
        } else {
            i++;
        }
    }
    if (ini != SIZE_MAX && n > ini) f(d + ini, n - ini);
}

struct Captura {
    Com<ID3D11Device> disp;
    Com<ID3D11DeviceContext> ctx;
    Com<IDXGIOutput1> salida;
    Com<IDXGIOutputDuplication> dup;
    UINT ancho = 0, alto = 0;

    void abrir(const wchar_t* nombre) {
        Com<IDXGIFactory1> fab;
        if (HRESULT r = CreateDXGIFactory1(__uuidof(IDXGIFactory1), (void**)&fab); FAILED(r)) morir("CreateDXGIFactory1", r);
        for (UINT a = 0;; a++) {
            Com<IDXGIAdapter1> ad;
            if (fab->EnumAdapters1(a, &ad) != S_OK) morir("no encontre ese monitor");
            for (UINT o = 0;; o++) {
                Com<IDXGIOutput> s;
                if (ad->EnumOutputs(o, &s) != S_OK) break;
                DXGI_OUTPUT_DESC d;
                s->GetDesc(&d);
                if (wcscmp(d.DeviceName, nombre)) continue;
                HRESULT r = D3D11CreateDevice(ad, D3D_DRIVER_TYPE_UNKNOWN, nullptr, D3D11_CREATE_DEVICE_BGRA_SUPPORT,
                                              nullptr, 0, D3D11_SDK_VERSION, &disp, nullptr, &ctx);
                if (FAILED(r)) morir("D3D11CreateDevice", r);
                Com<IDXGIDevice> dx;
                if (SUCCEEDED(disp->QueryInterface(__uuidof(IDXGIDevice), (void**)&dx))) dx->SetGPUThreadPriority(7);
                if (FAILED(r = s->QueryInterface(__uuidof(IDXGIOutput1), (void**)&salida))) morir("IDXGIOutput1", r);
                if (!duplicar()) morir("DuplicateOutput");
                return;
            }
        }
    }

    // Tras un aviso de permisos o un cambio de pantalla, Windows invalida la captura; se retoma sola.
    bool duplicar() {
        for (int i = 0; i < 40; i++) {
            HRESULT r = salida->DuplicateOutput(disp, &dup);
            if (SUCCEEDED(r)) {
                DXGI_OUTDUPL_DESC d;
                dup->GetDesc(&d);
                if (d.ModeDesc.Format != DXGI_FORMAT_B8G8R8A8_UNORM) morir("formato de pantalla no compatible", d.ModeDesc.Format);
                if (ancho && (ancho != d.ModeDesc.Width || alto != d.ModeDesc.Height)) return false;
                ancho = d.ModeDesc.Width;
                alto = d.ModeDesc.Height;
                return true;
            }
            if (r == DXGI_ERROR_UNSUPPORTED) morir("DuplicateOutput no compatible", r);
            Sleep(50);
        }
        return false;
    }
};

// Lo mismo que hacen los juegos con «Reflex + Boost». Es opcional: si falla, no pasa nada.
struct Impulso {
    struct Parametros {  // NV_SET_SLEEP_MODE_PARAMS_V1, de nvapi.h
        uint32_t version = sizeof(Parametros) | 1 << 16;
        uint8_t bajoRetraso = 0, maximo = 0;
        uint32_t intervalo = 0;
        uint8_t marcas = 0, cola = 0, reservado[30] = {};
    };
    using Pedir = void*(__cdecl*)(uint32_t);
    int(__cdecl* fijar)(IUnknown*, Parametros*) = nullptr;
    IUnknown* disp = nullptr;
    bool puesto = false;

    void abrir(IUnknown* d) {
        HMODULE m = LoadLibraryExW(L"nvapi64.dll", nullptr, LOAD_LIBRARY_SEARCH_SYSTEM32);
        auto pedir = m ? (Pedir)(void*)GetProcAddress(m, "nvapi_QueryInterface") : nullptr;
        auto iniciar = pedir ? (int(__cdecl*)())pedir(0x0150e828) : nullptr;
        if (!iniciar || iniciar()) return;
        fijar = (decltype(fijar))pedir(0xac1ca9e0);
        disp = d;
    }

    void poner(bool si) {
        if (!fijar || si == puesto) return;
        Parametros p;
        p.bajoRetraso = p.maximo = si;
        int e = fijar(disp, &p);
        if (e) {
            fprintf(stderr, "impulso no disponible (%d)\n", e);
            fflush(stderr);
            fijar = nullptr;
        }
        puesto = si;
    }
};

struct Codificador {
    NV_ENCODE_API_FUNCTION_LIST f = {NV_ENCODE_API_FUNCTION_LIST_VER};
    void* enc = nullptr;
    Com<ID3D11Texture2D> textura;
    NV_ENC_REGISTERED_PTR registrada = nullptr;
    NV_ENC_OUTPUT_PTR flujo = nullptr;
    uint32_t cuadros = 0;
    UINT ancho, alto;

    void ok(NVENCSTATUS e, const char* que) {
        if (e == NV_ENC_SUCCESS) return;
        fprintf(stderr, "NVENC: %s\n", enc && f.nvEncGetLastErrorString ? f.nvEncGetLastErrorString(enc) : "");
        morir(que, e);
    }

    void abrir(ID3D11Device* disp, UINT w, UINT h, unsigned mbps, unsigned cq, int preset) {
        const GUID presets[] = {NV_ENC_PRESET_P1_GUID, NV_ENC_PRESET_P2_GUID, NV_ENC_PRESET_P3_GUID, NV_ENC_PRESET_P4_GUID,
                                NV_ENC_PRESET_P5_GUID, NV_ENC_PRESET_P6_GUID, NV_ENC_PRESET_P7_GUID};
        const GUID elegido = presets[std::clamp(preset, 1, 7) - 1];
        ancho = w;
        alto = h;
        HMODULE m = LoadLibraryW(L"nvEncodeAPI64.dll");
        if (!m) morir("no hay tarjeta NVIDIA");
        auto crear = (NVENCSTATUS(NVENCAPI*)(NV_ENCODE_API_FUNCTION_LIST*))(void*)GetProcAddress(m, "NvEncodeAPICreateInstance");
        if (!crear) morir("controlador de NVIDIA muy antiguo");
        ok(crear(&f), "NvEncodeAPICreateInstance");
        NV_ENC_OPEN_ENCODE_SESSION_EX_PARAMS s = {NV_ENC_OPEN_ENCODE_SESSION_EX_PARAMS_VER};
        s.device = disp;
        s.deviceType = NV_ENC_DEVICE_TYPE_DIRECTX;
        s.apiVersion = NVENCAPI_VERSION;
        ok(f.nvEncOpenEncodeSessionEx(&s, &enc), "nvEncOpenEncodeSessionEx");

        NV_ENC_PRESET_CONFIG pre = {NV_ENC_PRESET_CONFIG_VER, {NV_ENC_CONFIG_VER}};
        ok(f.nvEncGetEncodePresetConfigEx(enc, NV_ENC_CODEC_H264_GUID, elegido,
                                          NV_ENC_TUNING_INFO_ULTRA_LOW_LATENCY, &pre), "nvEncGetEncodePresetConfigEx");
        NV_ENC_CONFIG c = pre.presetCfg;
        c.profileGUID = NV_ENC_H264_PROFILE_HIGH_GUID;
        c.gopLength = NVENC_INFINITE_GOPLENGTH;
        c.frameIntervalP = 1;
        auto& r = c.rcParams;
        r.rateControlMode = NV_ENC_PARAMS_RC_VBR;
        r.averageBitRate = 0;
        r.maxBitRate = mbps * 1000000u;
        r.vbvBufferSize = r.vbvInitialDelay = r.maxBitRate / 60;  // ningun cuadro ocupa el cable mas de su turno
        r.targetQuality = (uint8_t)cq;
        r.zeroReorderDelay = 1;
        r.enableLookahead = 0;
        r.multiPass = NV_ENC_MULTI_PASS_DISABLED;
        auto& h4 = c.encodeCodecConfig.h264Config;
        h4.idrPeriod = NVENC_INFINITE_GOPLENGTH;
        h4.level = NV_ENC_LEVEL_H264_52;
        h4.repeatSPSPPS = 0;
        h4.disableSPSPPS = 0;
        h4.outputAUD = 0;
        h4.sliceMode = 3;
        h4.sliceModeData = 1;
        auto& v = h4.h264VUIParameters;
        v.videoSignalTypePresentFlag = 1;
        v.videoFormat = NV_ENC_VUI_VIDEO_FORMAT_UNSPECIFIED;
        v.videoFullRangeFlag = 0;
        v.colourDescriptionPresentFlag = 1;
        v.colourPrimaries = NV_ENC_VUI_COLOR_PRIMARIES_BT709;
        v.transferCharacteristics = NV_ENC_VUI_TRANSFER_CHARACTERISTIC_BT709;
        v.colourMatrix = NV_ENC_VUI_MATRIX_COEFFS_BT470BG;  // asi convierte NVENC cuando recibe RGB
        v.bitstreamRestrictionFlag = 1;

        NV_ENC_INITIALIZE_PARAMS i = {NV_ENC_INITIALIZE_PARAMS_VER};
        i.encodeGUID = NV_ENC_CODEC_H264_GUID;
        i.presetGUID = elegido;
        i.tuningInfo = NV_ENC_TUNING_INFO_ULTRA_LOW_LATENCY;
        i.encodeWidth = i.darWidth = w;
        i.encodeHeight = i.darHeight = h;
        i.maxEncodeWidth = w;
        i.maxEncodeHeight = h;
        i.frameRateNum = 60;
        i.frameRateDen = 1;
        i.enablePTD = 1;
        i.encodeConfig = &c;
        ok(f.nvEncInitializeEncoder(enc, &i), "nvEncInitializeEncoder");

        D3D11_TEXTURE2D_DESC d = {};
        d.Width = w;
        d.Height = h;
        d.MipLevels = d.ArraySize = d.SampleDesc.Count = 1;
        d.Format = DXGI_FORMAT_B8G8R8A8_UNORM;
        d.BindFlags = D3D11_BIND_RENDER_TARGET;
        if (HRESULT e = disp->CreateTexture2D(&d, nullptr, &textura); FAILED(e)) morir("CreateTexture2D", e);
        NV_ENC_REGISTER_RESOURCE g = {NV_ENC_REGISTER_RESOURCE_VER};
        g.resourceType = NV_ENC_INPUT_RESOURCE_TYPE_DIRECTX;
        g.width = w;
        g.height = h;
        g.resourceToRegister = textura.p;
        g.bufferFormat = NV_ENC_BUFFER_FORMAT_ARGB;
        g.bufferUsage = NV_ENC_INPUT_IMAGE;
        ok(f.nvEncRegisterResource(enc, &g), "nvEncRegisterResource");
        registrada = g.registeredResource;
        NV_ENC_CREATE_BITSTREAM_BUFFER b = {NV_ENC_CREATE_BITSTREAM_BUFFER_VER};
        ok(f.nvEncCreateBitstreamBuffer(enc, &b), "nvEncCreateBitstreamBuffer");
        flujo = b.bitstreamBuffer;
        cabecera();
    }

    void cabecera() {
        uint8_t b[1024];
        uint32_t n = 0;
        NV_ENC_SEQUENCE_PARAM_PAYLOAD q = {NV_ENC_SEQUENCE_PARAM_PAYLOAD_VER};
        q.inBufferSize = sizeof b;
        q.spsppsBuffer = b;
        q.outSPSPPSPayloadSize = &n;
        ok(f.nvEncGetSequenceParams(enc, &q), "nvEncGetSequenceParams");
        std::vector<uint8_t> sps, pps;
        porNal(b, n, [&](const uint8_t* p, size_t k) {
            if ((p[0] & 31) == 7) sps.assign(p, p + k);
            if ((p[0] & 31) == 8) pps.assign(p, p + k);
        });
        if (sps.size() < 4 || pps.empty()) morir("cabecera H.264 incompleta");
        std::vector<uint8_t> a = {1, sps[1], sps[2], sps[3], 0xFF, 0xE1, uint8_t(sps.size() >> 8), uint8_t(sps.size())};
        a.insert(a.end(), sps.begin(), sps.end());
        a.insert(a.end(), {1, uint8_t(pps.size() >> 8), uint8_t(pps.size())});
        a.insert(a.end(), pps.begin(), pps.end());
        mandar(1, a);
    }

    void comprimir(int64_t hora, int64_t tomado, bool clave) {
        NV_ENC_MAP_INPUT_RESOURCE m = {NV_ENC_MAP_INPUT_RESOURCE_VER};
        m.registeredResource = registrada;
        ok(f.nvEncMapInputResource(enc, &m), "nvEncMapInputResource");
        NV_ENC_PIC_PARAMS p = {NV_ENC_PIC_PARAMS_VER};
        p.inputBuffer = m.mappedResource;
        p.bufferFmt = m.mappedBufferFmt;
        p.inputWidth = ancho;
        p.inputHeight = alto;
        p.outputBitstream = flujo;
        p.pictureStruct = NV_ENC_PIC_STRUCT_FRAME;
        p.inputTimeStamp = p.frameIdx = cuadros++;
        if (clave) p.encodePicFlags = NV_ENC_PIC_FLAG_FORCEIDR;
        ok(f.nvEncEncodePicture(enc, &p), "nvEncEncodePicture");
        NV_ENC_LOCK_BITSTREAM l = {NV_ENC_LOCK_BITSTREAM_VER};
        l.outputBitstream = flujo;
        ok(f.nvEncLockBitstream(enc, &l), "nvEncLockBitstream");
        static std::vector<uint8_t> a;
        a.assign(1, l.pictureType == NV_ENC_PIC_TYPE_IDR);
        agregar(a, hora);
        agregar(a, tomado);
        agregar(a, reloj());
        porNal((const uint8_t*)l.bitstreamBufferPtr, l.bitstreamSizeInBytes, [&](const uint8_t* d, size_t n) {
            uint8_t t = d[0] & 31;
            if (t == 7 || t == 8 || t == 9) return;  // la cabecera ya se mando
            a.insert(a.end(), {uint8_t(n >> 24), uint8_t(n >> 16), uint8_t(n >> 8), uint8_t(n)});
            a.insert(a.end(), d, d + n);
        });
        f.nvEncUnlockBitstream(enc, flujo);
        f.nvEncUnmapInputResource(enc, m.mappedResource);
        mandar(2, a);
    }
};

int wmain(int argc, wchar_t** argv) {
    if (argc < 4) morir("faltan argumentos");
    _setmode(_fileno(stdout), _O_BINARY);
    unsigned mbps = _wtoi(argv[2]), cq = _wtoi(argv[3]);
    auto opcion = [&](const wchar_t* nombre, int falta) {
        const size_t n = wcslen(nombre);
        for (int i = 4; i < argc; i++)
            if (!wcsncmp(argv[i], nombre, n) && argv[i][n] == L'=') return _wtoi(argv[i] + n + 1);
        return falta;
    };
    const int vivo = opcion(L"vivo", 0), paso = opcion(L"paso", 8), impulso = opcion(L"impulso", 0);
    // Windows 11 frena los programas que estan en segundo plano, y este siempre lo esta.
    PROCESS_POWER_THROTTLING_STATE plena = {PROCESS_POWER_THROTTLING_CURRENT_VERSION,
                                            PROCESS_POWER_THROTTLING_EXECUTION_SPEED | 0x4 /* IGNORE_TIMER_RESOLUTION */, 0};
    SetProcessInformation(GetCurrentProcess(), ProcessPowerThrottling, &plena, sizeof plena);
    SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
    SetThreadPriority(GetCurrentThread(), THREAD_PRIORITY_TIME_CRITICAL);
    cupos = CreateSemaphoreW(nullptr, 0, 1000, nullptr);
    CreateThread(nullptr, 0, leerOrdenes, nullptr, 0, nullptr);

    static Captura cap;
    static Codificador cod;
    cap.abrir(argv[1]);
    fprintf(stderr, "capturando %ux%u\n", cap.ancho, cap.alto);
    fflush(stderr);
    if (mbps) cod.abrir(cap.disp, cap.ancho, cap.alto, mbps, cq, opcion(L"preset", 2));
    static Impulso fuerza;
    if (mbps && impulso) fuerza.abrir(cap.disp);

    // Quien marca el ritmo es el iPad, que da cupo al terminar de descomprimir. Este minimo es solo un seguro:
    // medido en una RTX 4060, un tope de 120 por segundo subia la espera de 2,9 a 5,7 ms.
    LARGE_INTEGER frec, t;
    QueryPerformanceFrequency(&frec);
    int64_t ultimo = 0;
    const int64_t minimo = frec.QuadPart * 45 / 10000;
    HANDLE pausa = CreateWaitableTimerExW(nullptr, nullptr, 0x2 /* CREATE_WAITABLE_TIMER_HIGH_RESOLUTION */, TIMER_ALL_ACCESS);

    bool primero = true, hayImagen = false;
    int repasos = 0;
    int64_t hora = 0, tomado = 0;
    for (;;) {
        WaitForSingleObject(cupos, INFINITE);  // hay lugar para un cuadro mas
        QueryPerformanceCounter(&t);
        if (int64_t falta = ultimo + minimo - t.QuadPart; falta > 0 && pausa) {
            LARGE_INTEGER en;
            en.QuadPart = -(falta * 10000000 / frec.QuadPart);
            if (SetWaitableTimer(pausa, &en, 0, nullptr, nullptr, FALSE)) WaitForSingleObject(pausa, 20);
        }
        for (bool listo = false; !listo;) {
            DXGI_OUTDUPL_FRAME_INFO info = {};
            Com<IDXGIResource> rec;
            // Con la imagen quieta se repasa dos veces, para afinar lo que quedo muy comprimido al moverse.
            const int64_t quieto = (reloj() - actividad) * 1000 / frec.QuadPart;
            const bool despierto = vivo && hayImagen && quieto < vivo;
            if (impulso) fuerza.poner(quieto < impulso);
            // Se asoma seguido aunque nada cambie, para enterarse pronto de que el cursor se movio.
            HRESULT r = cap.dup->AcquireNextFrame(despierto ? paso : hayImagen && repasos < 2 ? 60 : vivo || impulso ? 30 : 250, &info, &rec);
            if (r == DXGI_ERROR_WAIT_TIMEOUT) {
                if (hayImagen && (pedirClave || despierto || repasos < 2)) {
                    repasos++;
                    hora = tomado = 0;  // no es una imagen nueva: no cuenta para medir
                    listo = true;
                }
                continue;
            }
            if (r == DXGI_ERROR_ACCESS_LOST || r == DXGI_ERROR_INVALID_CALL) {
                cap.dup.soltar();
                if (!cap.duplicar()) morir("cambio la pantalla", r);
                continue;
            }
            if (FAILED(r)) morir("AcquireNextFrame", r);
            if (info.LastPresentTime.QuadPart || !hayImagen) {  // si es 0, solo se movio el cursor
                tomado = actividad = reloj();
                if (cod.enc) {
                    Com<ID3D11Texture2D> t;
                    rec->QueryInterface(__uuidof(ID3D11Texture2D), (void**)&t);
                    cap.ctx->CopyResource(cod.textura, t);
                }
                hora = info.LastPresentTime.QuadPart;
                hayImagen = listo = true;
                repasos = 0;
            }
            cap.dup->ReleaseFrame();
        }
        QueryPerformanceCounter(&t);
        ultimo = t.QuadPart;
        if (cod.enc) {
            cod.comprimir(hora, tomado, pedirClave.exchange(false) || primero);
        } else {
            std::vector<uint8_t> a(1, primero);
            agregar(a, hora);
            agregar(a, tomado);
            agregar(a, reloj());
            mandar(2, a);
        }
        primero = false;
    }
}
