import CoreVideo
import Foundation
import Metal
import QuartzCore
import UIKit

/// Un cuadro ya descomprimido, con la hora (reloj del iPad) de cada paso.
struct Cuadro {
    let imagen: CVPixelBuffer
    let numero: UInt32
    let recibido: Double
    let descomprimido: Double
}

/// Cómo se lleva la imagen a la pantalla. Lo elige el PC, que es donde se miden los retrasos.
struct ModoPantalla: Equatable {
    enum Tipo: UInt8 {
        case reloj = 0  // CADisplayLink
        case metal = 1  // CAMetalDisplayLink con un solo refresco de espera (iPadOS 17)
        case alLlegar = 2  // sin esperar: se dibuja apenas llega
        case inmediato = 3  // UIUpdateLink con presentación inmediata, dentro de la transacción (iPadOS 18)
        case inmediatoLibre = 4  // igual, sin transacción
    }

    var tipo = Tipo.reloj
    var margen = 0.008  // cuánto antes del límite se toma lo último
    var lienzos = 3
    var girada = false  // capa alineada con el panel, que es vertical; la imagen se gira al dibujar
    var detalle = false  // manda al PC las horas de cada cuadro
    var azar = false  // margen distinto en cada cuadro, para medir cuál alcanza
    var fijo = false  // sin ajuste automático
}

/// Horas de un cuadro dibujado, en el reloj del iPad.
struct Detalle {
    let numero: UInt32
    let dibujado, gpu, limite, meta, visto: Double
}

/// Dibuja en pantalla lo más nuevo que haya, lo más tarde posible antes de cada refresco.
///
/// Dibujar apenas llega un cuadro parece más rápido, pero reserva ese refresco: si 2 ms después llega el
/// cursor u otro cuadro, tendría que esperar al siguiente. Por eso se espera hasta `margen` antes del refresco
/// y ahí se toma lo último. El margen se ajusta solo según la hora real en que apareció cada imagen.
final class Pintor: NSObject {
    /// numero, recibido, descomprimido, en pantalla
    var alMostrar: ((Cuadro, Double) -> Void)?
    var alDetallar: ((Detalle) -> Void)?
    /// En el hilo principal, cuando hay que volver a acomodar la capa.
    var alAcomodar: (() -> Void)?
    /// claro u oscuro en el punto que se está midiendo, y cuándo apareció
    var alCambiarLuz: ((Bool, Double) -> Void)?

    private let capa: CAMetalLayer
    private let dispositivo: MTLDevice
    private let cola: MTLCommandQueue
    private let tuboVideo: MTLRenderPipelineState
    private let tuboCursor: MTLRenderPipelineState
    private var cache: CVMetalTextureCache?

    private let candado = NSLock()
    private var cuadro: Cuadro?
    private var hayCuadro = false
    private var hayCambio = false
    private var tamano = CGSize.zero
    private var giro: Float = 0
    private var cursor: (textura: MTLTexture, centro: SIMD2<Float>, escala: Float)?
    private var posicion: SIMD2<Float>?
    private var punto: SIMD2<Float>?
    private var ultimaLuz: Bool?

    private var modo = ModoPantalla()
    private var margen = 0.008
    private var tardes: [Int] = []
    private var calma = 0
    private var avisado = false
    private weak var vista: UIView?
    private var enlace: CADisplayLink?
    private var enlaceMetal: AnyObject?  // CAMetalDisplayLink
    private var actualizador: AnyObject?  // UIUpdateLink
    private var hilo: Thread!

    init?(capa: CAMetalLayer, vista: UIView) {
        guard let d = MTLCreateSystemDefaultDevice(), let c = d.makeCommandQueue(),
              let lib = try? d.makeLibrary(source: Pintor.programa, options: nil) else { return nil }
        func tubo(_ f: String, mezcla: Bool) -> MTLRenderPipelineState? {
            let p = MTLRenderPipelineDescriptor()
            p.vertexFunction = lib.makeFunction(name: "esquina")
            p.fragmentFunction = lib.makeFunction(name: f)
            let a = p.colorAttachments[0]!
            a.pixelFormat = .bgra8Unorm
            a.isBlendingEnabled = mezcla
            a.sourceRGBBlendFactor = .one
            a.destinationRGBBlendFactor = .oneMinusSourceAlpha
            a.sourceAlphaBlendFactor = .one
            a.destinationAlphaBlendFactor = .oneMinusSourceAlpha
            return try? d.makeRenderPipelineState(descriptor: p)
        }
        guard let v = tubo("video", mezcla: false), let k = tubo("cursor", mezcla: true) else { return nil }
        self.capa = capa
        self.vista = vista
        dispositivo = d
        cola = c
        tuboVideo = v
        tuboCursor = k
        super.init()
        CVMetalTextureCacheCreate(nil, nil, d, nil, &cache)
        capa.device = d
        capa.pixelFormat = .bgra8Unorm
        capa.framebufferOnly = true
        capa.isOpaque = true
        capa.presentsWithTransaction = false
        capa.maximumDrawableCount = 3
        capa.allowsNextDrawableTimeout = true
        hilo = Thread {
            Pintor.tiempoReal()
            RunLoop.current.add(Port(), forMode: .common)  // que el hilo siga vivo sin ningún enlace
            while !Thread.current.isCancelled { RunLoop.current.run(mode: .default, before: .distantFuture) }
        }
        hilo.qualityOfService = .userInteractive
        hilo.name = "pintor"
        hilo.start()
        arrancar()
    }

    /// Prioridad de tiempo real: despertar 1 ms tarde aquí puede costar un refresco entero.
    private static func tiempoReal() {
        let ms = { (n: Double) in UInt32(n / 1000 * pulsos) }
        var p = thread_time_constraint_policy_data_t(period: 0, computation: ms(2), constraint: ms(6), preemptible: 1)
        let n = MemoryLayout<thread_time_constraint_policy_data_t>.size / MemoryLayout<integer_t>.size
        _ = withUnsafeMutablePointer(to: &p) {
            $0.withMemoryRebound(to: integer_t.self, capacity: n) {
                thread_policy_set(pthread_mach_thread_np(pthread_self()), thread_policy_flavor_t(THREAD_TIME_CONSTRAINT_POLICY),
                                  $0, mach_msg_type_number_t(n))
            }
        }
    }

    /// Pulsos por segundo del reloj del sistema, el mismo de CACurrentMediaTime().
    private static let pulsos: Double = {
        var i = mach_timebase_info_data_t()
        mach_timebase_info(&i)
        return 1e9 * Double(i.denom) / Double(i.numer)
    }()

    private static func esperar(hasta t: Double) {
        let falta = t - CACurrentMediaTime()
        if falta > 0, falta < 0.05 { mach_wait_until(UInt64(t * pulsos)) }
    }

    // MARK: - Modo

    func cambiarModo(_ m: ModoPantalla) {
        DispatchQueue.main.async { [self] in
            parar()
            conCandado {
                modo = m
                margen = m.margen
                tardes = []
                calma = 0
                hayCambio = true
            }
            capa.maximumDrawableCount = m.lienzos
            capa.presentsWithTransaction = m.tipo == .inmediato
            alAcomodar?()
            arrancar()
        }
    }

    var girada: Bool {
        candado.lock()
        defer { candado.unlock() }
        return modo.girada
    }

    // En el hilo principal.
    private func arrancar() {
        if modo.tipo == .inmediato || modo.tipo == .inmediatoLibre, #available(iOS 18.0, *), let vista {
            MainActor.assumeIsolated {
                let l = UIUpdateLink(view: vista)
                l.addAction(to: .beforeCATransactionCommit) { [weak self] _, info in
                    guard let self else { return }
                    let limite = info.completionDeadlineTime
                    Pintor.esperar(hasta: limite - self.margenAhora())
                    self.pintar(nil, limite: limite, meta: info.estimatedPresentationTime, periodo: 1 / 60)
                }
                l.requiresContinuousUpdates = true
                l.wantsImmediatePresentation = true
                l.isEnabled = true
                actualizador = l
            }
        } else {
            perform(#selector(arrancarEnHilo), on: hilo, with: nil, waitUntilDone: true)
        }
    }

    private func parar() {
        if #available(iOS 18.0, *), let l = actualizador as? UIUpdateLink { MainActor.assumeIsolated { l.isEnabled = false } }
        actualizador = nil
        perform(#selector(pararEnHilo), on: hilo, with: nil, waitUntilDone: true)
    }

    @objc private func pararEnHilo() {
        enlace?.invalidate()
        enlace = nil
        if #available(iOS 17.0, *) { (enlaceMetal as? CAMetalDisplayLink)?.invalidate() }
        enlaceMetal = nil
    }

    @objc private func arrancarEnHilo() {
        if modo.tipo == .alLlegar { return }
        if modo.tipo == .metal, #available(iOS 17.0, *) {
            let l = CAMetalDisplayLink(metalLayer: capa)
            l.preferredFrameLatency = 1
            l.delegate = self
            l.add(to: .current, forMode: .common)
            enlaceMetal = l
            return
        }
        let l = CADisplayLink(target: self, selector: #selector(refresco(_:)))
        l.add(to: .current, forMode: .common)
        enlace = l
    }

    // MARK: - Entradas, desde cualquier hilo

    private func conCandado(_ f: () -> Void) {
        candado.lock()
        f()
        candado.unlock()
    }

    /// `giro`: 0, o hacia qué lado se gira la imagen (1 = a la derecha) porque la capa está girada al revés.
    func cambiarTamano(_ t: CGSize, giro g: Float) {
        capa.drawableSize = g == 0 ? t : CGSize(width: t.height, height: t.width)
        conCandado { tamano = t; giro = g }
        cambio()
    }

    func poner(_ c: Cuadro) {
        conCandado { cuadro = c; hayCuadro = true }
        cambio()
    }

    private func cambio() {
        var ya = false
        conCandado {
            hayCambio = true
            ya = modo.tipo == .alLlegar && !avisado
            if ya { avisado = true }
        }
        if ya { perform(#selector(ahoraMismo), on: hilo, with: nil, waitUntilDone: false) }
    }

    func vaciar() {
        conCandado {
            cuadro = nil
            hayCuadro = false
            posicion = nil
            punto = nil
            ultimaLuz = nil
        }
    }

    func moverCursor(_ p: SIMD2<Float>?) {
        conCandado { posicion = p }
        cambio()
    }

    func medirEn(_ p: SIMD2<Float>?) { conCandado { punto = p; ultimaLuz = nil } }

    /// `pixeles`: BGRA con alfa premultiplicado.
    func formaCursor(ancho: Int, alto: Int, centro: SIMD2<Float>, escala: Float, pixeles: Data) {
        guard ancho > 0, alto > 0, ancho <= 512, alto <= 512, pixeles.count == ancho * alto * 4 else { return }
        let d = MTLTextureDescriptor.texture2DDescriptor(pixelFormat: .bgra8Unorm, width: ancho, height: alto, mipmapped: false)
        guard let t = dispositivo.makeTexture(descriptor: d) else { return }
        pixeles.withUnsafeBytes {
            t.replace(region: MTLRegionMake2D(0, 0, ancho, alto), mipmapLevel: 0, withBytes: $0.baseAddress!, bytesPerRow: ancho * 4)
        }
        conCandado { cursor = (t, centro, escala) }
        cambio()
    }

    // MARK: - Dibujo

    private func margenAhora() -> Double {
        candado.lock()
        defer { candado.unlock() }
        return modo.azar ? Double.random(in: 0.0005 ... 0.0145) : margen
    }

    @objc private func refresco(_ l: CADisplayLink) {
        Pintor.esperar(hasta: l.targetTimestamp - margenAhora())
        pintar(nil, limite: l.targetTimestamp, meta: l.targetTimestamp, periodo: l.targetTimestamp - l.timestamp)
    }

    @objc private func ahoraMismo() {
        conCandado { avisado = false }
        let t = CACurrentMediaTime()
        pintar(nil, limite: t, meta: t, periodo: 1 / 60)
    }

    private func pintar(_ lienzo: CAMetalDrawable?, limite: Double, meta: Double, periodo: Double) {
        candado.lock()
        guard hayCambio, let c = cuadro, tamano.width > 0 else { return candado.unlock() }
        let nuevo = hayCuadro
        hayCambio = false
        hayCuadro = false
        let (t, g, k, p, m, d) = (tamano, giro, cursor, posicion, punto, modo)
        candado.unlock()
        autoreleasepool { dibujar(c, nuevo, t, g, k, p, m, d, lienzo, limite: limite, meta: meta, periodo: periodo) }
    }

    private func textura(_ b: CVPixelBuffer, _ plano: Int, _ f: MTLPixelFormat) -> CVMetalTexture? {
        guard let cache else { return nil }
        var t: CVMetalTexture?
        CVMetalTextureCacheCreateTextureFromImage(nil, cache, b, nil, f, CVPixelBufferGetWidthOfPlane(b, plano),
                                                  CVPixelBufferGetHeightOfPlane(b, plano), plano, &t)
        return t
    }

    private func dibujar(_ c: Cuadro, _ nuevo: Bool, _ t: CGSize, _ g: Float,
                         _ k: (textura: MTLTexture, centro: SIMD2<Float>, escala: Float)?,
                         _ p: SIMD2<Float>?, _ medir: SIMD2<Float>?, _ modo: ModoPantalla, _ dado: CAMetalDrawable?,
                         limite: Double, meta: Double, periodo: Double) {
        let dibujado = CACurrentMediaTime()
        guard let y = textura(c.imagen, 0, .r8Unorm), let uv = textura(c.imagen, 1, .rg8Unorm),
              let ty = CVMetalTextureGetTexture(y), let tuv = CVMetalTextureGetTexture(uv),
              let lienzo = dado ?? capa.nextDrawable(), let orden = cola.makeCommandBuffer() else {
            conCandado { hayCambio = true; if nuevo { hayCuadro = true } }
            return
        }
        let pase = MTLRenderPassDescriptor()
        pase.colorAttachments[0].texture = lienzo.texture
        pase.colorAttachments[0].loadAction = .clear
        pase.colorAttachments[0].clearColor = MTLClearColor(red: 0, green: 0, blue: 0, alpha: 1)
        pase.colorAttachments[0].storeAction = .store
        guard let e = orden.makeRenderCommandEncoder(descriptor: pase) else { return }

        let ancho = Double(CVPixelBufferGetWidth(c.imagen)), alto = Double(CVPixelBufferGetHeight(c.imagen))
        let tw = Double(t.width), th = Double(t.height)
        let escala = min(tw / ancho, th / alto)  // de píxel del video a píxel de la pantalla
        let rw = (ancho * escala).rounded(), rh = (alto * escala).rounded()
        let rx = ((tw - rw) / 2).rounded(), ry = ((th - rh) / 2).rounded()
        // Rectángulos en coordenadas de Metal: x, y de la esquina superior izquierda, ancho y alto.
        func caja(_ x: Double, _ y: Double, _ w: Double, _ h: Double) -> SIMD4<Float> {
            let x0 = Float(x / tw * 2 - 1), y0 = Float(1 - y / th * 2)
            let w0 = Float(w / tw * 2), h0 = Float(-h / th * 2)
            return SIMD4<Float>(x0, y0, w0, h0)
        }
        var zona = caja(rx, ry, rw, rh), giro = g
        e.setRenderPipelineState(tuboVideo)
        e.setVertexBytes(&zona, length: 16, index: 0)
        e.setVertexBytes(&giro, length: 4, index: 1)
        let matriz = CVBufferCopyAttachment(c.imagen, kCVImageBufferYCbCrMatrixKey, nil) as? String
        let es709 = matriz == (kCVImageBufferYCbCrMatrix_ITU_R_709_2 as String)
        var k709 = es709 ? SIMD2<Float>(0.2126, 0.0722) : SIMD2<Float>(0.299, 0.114)
        e.setFragmentBytes(&k709, length: 8, index: 0)
        e.setFragmentTexture(ty, index: 0)
        e.setFragmentTexture(tuv, index: 1)
        e.drawPrimitives(type: .triangleStrip, vertexStart: 0, vertexCount: 4)
        if let k, let p {
            let f = Double(k.escala) * escala
            // Al píxel entero, para que la flecha se vea nítida.
            let px = rx + Double(p.x) * rw, py = ry + Double(p.y) * rh
            let x = (px - Double(k.centro.x) * f).rounded(), y = (py - Double(k.centro.y) * f).rounded()
            var flecha = caja(x, y, Double(k.textura.width) * f, Double(k.textura.height) * f)
            // El cursor no se sale del video. Con la capa girada, ese recorte también gira.
            let corte: (x: Double, y: Double, w: Double, h: Double) = g == 0 ? (rx, ry, rw, rh)
                : g > 0 ? (th - ry - rh, rx, rh, rw) : (ry, tw - rx - rw, rh, rw)
            e.setScissorRect(MTLScissorRect(x: Int(corte.x), y: Int(corte.y), width: Int(corte.w), height: Int(corte.h)))
            e.setRenderPipelineState(tuboCursor)
            e.setVertexBytes(&flecha, length: 16, index: 0)
            e.setFragmentTexture(k.textura, index: 0)
            e.drawPrimitives(type: .triangleStrip, vertexStart: 0, vertexCount: 4)
        }
        e.endEncoding()

        var luz: Bool?
        if nuevo, let medir { luz = brillo(c.imagen, medir) }
        let gpu = Hora()
        let alAparecer: (Double) -> Void = { [weak self] hora in
            guard let self else { return }
            #if targetEnvironment(simulator)
            let vista = meta
            #else
            let vista = hora
            #endif
            if modo.detalle {
                self.alDetallar?(Detalle(numero: nuevo ? c.numero : 0, dibujado: dibujado, gpu: gpu.valor,
                                         limite: limite, meta: meta, visto: hora))
            }
            guard vista > 0 else { return self.reponer(c, nuevo, periodo) }
            if modo.tipo != .alLlegar, !modo.fijo, !modo.azar { self.ajustar(vista, meta, periodo) }
            if nuevo { self.alMostrar?(c, vista) }
            if let luz {
                var cambio = false
                self.conCandado {
                    cambio = self.ultimaLuz != luz
                    self.ultimaLuz = luz
                }
                if cambio { self.alCambiarLuz?(luz, vista) }
            }
        }
        #if targetEnvironment(simulator)
        orden.addCompletedHandler { o in
            _ = (y, uv)
            gpu.valor = o.gpuEndTime
            alAparecer(0)
        }
        #else
        lienzo.addPresentedHandler { alAparecer($0.presentedTime) }
        orden.addCompletedHandler { o in
            _ = (y, uv)  // las texturas deben vivir hasta que la GPU termine
            gpu.valor = o.gpuEndTime
        }
        #endif
        if modo.tipo == .inmediato {
            orden.commit()
            orden.waitUntilScheduled()
            lienzo.present()
        } else {
            orden.present(lienzo)
            orden.commit()
        }
    }

    private final class Hora { var valor = 0.0 }

    /// El sistema descartó el dibujo porque la gráfica terminó tarde: se repite en el siguiente refresco, con más margen.
    private func reponer(_ c: Cuadro, _ nuevo: Bool, _ periodo: Double) {
        conCandado {
            if !modo.fijo, !modo.azar { margen = min(periodo * 0.85, margen + 0.0005) }
            calma = 0
            guard cuadro != nil else { return }
            hayCambio = true
            if nuevo, cuadro?.numero == c.numero { hayCuadro = true }
        }
    }

    /// Busca el margen más corto con el que la imagen todavía alcanza a salir en su refresco. Algunas formas de
    /// presentar siempre añaden refrescos: se compara contra lo que esta forma logra habitualmente, no contra cero.
    private func ajustar(_ vista: Double, _ meta: Double, _ periodo: Double) {
        candado.lock()
        defer { candado.unlock() }
        tardes.append(max(0, Int(((vista - meta) / periodo).rounded())))
        guard tardes.count >= 40 else { return }
        let habitual = (0 ... 4).first { n in tardes.filter { $0 == n }.count >= 8 } ?? 0
        if tardes.filter({ $0 > habitual }).count > 2 {
            margen = min(periodo * 0.85, margen + 0.001)
            calma = 0
        } else {
            calma += 1
            if calma >= 20 {
                margen = max(0.0025, margen - 0.0005)
                calma = 0
            }
        }
        tardes = []
    }

    private func brillo(_ b: CVPixelBuffer, _ p: SIMD2<Float>) -> Bool? {
        CVPixelBufferLockBaseAddress(b, .readOnly)
        defer { CVPixelBufferUnlockBaseAddress(b, .readOnly) }
        guard let base = CVPixelBufferGetBaseAddressOfPlane(b, 0) else { return nil }
        let w = CVPixelBufferGetWidthOfPlane(b, 0), h = CVPixelBufferGetHeightOfPlane(b, 0)
        let x = min(w - 1, max(0, Int(p.x * Float(w)))), y = min(h - 1, max(0, Int(p.y * Float(h))))
        return base.load(fromByteOffset: y * CVPixelBufferGetBytesPerRowOfPlane(b, 0) + x, as: UInt8.self) > 125
    }

    // Se compila al abrir la app: así GitHub no necesita las herramientas de Metal.
    private static let programa = """
    #include <metal_stdlib>
    using namespace metal;
    struct Punto { float4 pos [[position]]; float2 uv; };
    vertex Punto esquina(uint i [[vertex_id]], constant float4 &caja [[buffer(0)]], constant float &giro [[buffer(1)]]) {
        float2 uv = float2(i & 1, i >> 1);
        float2 p = caja.xy + uv * caja.zw;
        if (giro != 0) p = giro * float2(p.y, -p.x);
        return { float4(p, 0, 1), uv };
    }
    constexpr sampler suave(filter::linear, address::clamp_to_edge);
    fragment float4 video(Punto p [[stage_in]], texture2d<float> luma [[texture(0)]],
                          texture2d<float> color [[texture(1)]], constant float2 &k [[buffer(0)]]) {
        float y = (luma.sample(suave, p.uv).r - 16.0 / 255) * 255 / 219;
        float2 c = (color.sample(suave, p.uv).rg - 128.0 / 255) * 255 / 224;
        float r = y + 2 * (1 - k.x) * c.y;
        float b = y + 2 * (1 - k.y) * c.x;
        float g = (y - k.x * r - k.y * b) / (1 - k.x - k.y);
        return float4(saturate(float3(r, g, b)), 1);
    }
    fragment float4 cursor(Punto p [[stage_in]], texture2d<float> t [[texture(0)]]) {
        return t.sample(suave, p.uv);
    }
    """
}

@available(iOS 17.0, *)
extension Pintor: CAMetalDisplayLinkDelegate {
    func metalDisplayLink(_ link: CAMetalDisplayLink, needsUpdate u: CAMetalDisplayLink.Update) {
        Pintor.esperar(hasta: u.targetTimestamp - margenAhora())
        pintar(u.drawable, limite: u.targetTimestamp, meta: u.targetPresentationTimestamp, periodo: 1 / 60)
    }
}
