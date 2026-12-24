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

/// Dibuja en pantalla lo más nuevo que haya, lo más tarde posible antes de cada refresco.
///
/// Dibujar apenas llega un cuadro parece más rápido, pero reserva ese refresco: si 2 ms después llega el
/// cursor u otro cuadro, tendría que esperar al siguiente. Por eso se espera hasta `margen` antes del refresco
/// y ahí se toma lo último. El margen se ajusta solo según la hora real en que apareció cada imagen.
final class Pintor: NSObject {
    /// numero, recibido, descomprimido, en pantalla
    var alMostrar: ((Cuadro, Double) -> Void)?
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
    private var cursor: (textura: MTLTexture, centro: SIMD2<Float>, escala: Float)?
    private var posicion: SIMD2<Float>?
    private var punto: SIMD2<Float>?
    private var ultimaLuz: Bool?

    private var margen = 0.008
    private var refrescosExtra = 0.0
    private var aciertos = 0
    private var fallos = 0
    private var enlace: CADisplayLink?
    private var hilo: Thread?

    init?(capa: CAMetalLayer) {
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
        let h = Thread { [weak self] in
            guard let self else { return }
            let l = CADisplayLink(target: self, selector: #selector(Pintor.refresco(_:)))
            l.add(to: .current, forMode: .common)
            self.enlace = l
            while !Thread.current.isCancelled { RunLoop.current.run(mode: .default, before: .distantFuture) }
        }
        h.qualityOfService = .userInteractive
        h.name = "pintor"
        h.start()
        hilo = h
    }

    // MARK: - Entradas, desde cualquier hilo

    private func conCandado(_ f: () -> Void) {
        candado.lock()
        f()
        candado.unlock()
    }

    func cambiarTamano(_ t: CGSize) { conCandado { tamano = t; hayCambio = true } }

    func poner(_ c: Cuadro) { conCandado { cuadro = c; hayCuadro = true; hayCambio = true } }

    func vaciar() {
        conCandado {
            cuadro = nil
            hayCuadro = false
            posicion = nil
            punto = nil
            ultimaLuz = nil
        }
    }

    func moverCursor(_ p: SIMD2<Float>?) { conCandado { posicion = p; hayCambio = true } }

    func medirEn(_ p: SIMD2<Float>?) { conCandado { punto = p; ultimaLuz = nil } }

    /// `pixeles`: BGRA con alfa premultiplicado.
    func formaCursor(ancho: Int, alto: Int, centro: SIMD2<Float>, escala: Float, pixeles: Data) {
        guard ancho > 0, alto > 0, ancho <= 512, alto <= 512, pixeles.count == ancho * alto * 4 else { return }
        let d = MTLTextureDescriptor.texture2DDescriptor(pixelFormat: .bgra8Unorm, width: ancho, height: alto, mipmapped: false)
        guard let t = dispositivo.makeTexture(descriptor: d) else { return }
        pixeles.withUnsafeBytes {
            t.replace(region: MTLRegionMake2D(0, 0, ancho, alto), mipmapLevel: 0, withBytes: $0.baseAddress!, bytesPerRow: ancho * 4)
        }
        conCandado { cursor = (t, centro, escala); hayCambio = true }
    }

    // MARK: - Dibujo, en el hilo del pintor

    @objc private func refresco(_ l: CADisplayLink) {
        let periodo = l.targetTimestamp - l.timestamp
        let espera = l.targetTimestamp - margen - CACurrentMediaTime()
        if espera > 0, espera < 0.05 { Thread.sleep(forTimeInterval: espera) }
        candado.lock()
        guard hayCambio, let c = cuadro, tamano.width > 0 else { return candado.unlock() }
        let nuevo = hayCuadro
        hayCambio = false
        hayCuadro = false
        let (t, k, p, m) = (tamano, cursor, posicion, punto)
        candado.unlock()
        autoreleasepool { dibujar(c, nuevo, t, k, p, m, meta: l.targetTimestamp, periodo: periodo) }
    }

    private func textura(_ b: CVPixelBuffer, _ plano: Int, _ f: MTLPixelFormat) -> CVMetalTexture? {
        guard let cache else { return nil }
        var t: CVMetalTexture?
        CVMetalTextureCacheCreateTextureFromImage(nil, cache, b, nil, f, CVPixelBufferGetWidthOfPlane(b, plano),
                                                  CVPixelBufferGetHeightOfPlane(b, plano), plano, &t)
        return t
    }

    private func dibujar(_ c: Cuadro, _ nuevo: Bool, _ t: CGSize,
                         _ k: (textura: MTLTexture, centro: SIMD2<Float>, escala: Float)?,
                         _ p: SIMD2<Float>?, _ medir: SIMD2<Float>?, meta: Double, periodo: Double) {
        if capa.drawableSize != t { capa.drawableSize = t }
        guard let y = textura(c.imagen, 0, .r8Unorm), let uv = textura(c.imagen, 1, .rg8Unorm),
              let ty = CVMetalTextureGetTexture(y), let tuv = CVMetalTextureGetTexture(uv),
              let lienzo = capa.nextDrawable(), let orden = cola.makeCommandBuffer() else {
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
        var zona = caja(rx, ry, rw, rh)
        e.setRenderPipelineState(tuboVideo)
        e.setVertexBytes(&zona, length: 16, index: 0)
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
            e.setScissorRect(MTLScissorRect(x: Int(rx), y: Int(ry), width: Int(rw), height: Int(rh)))
            e.setRenderPipelineState(tuboCursor)
            e.setVertexBytes(&flecha, length: 16, index: 0)
            e.setFragmentTexture(k.textura, index: 0)
            e.drawPrimitives(type: .triangleStrip, vertexStart: 0, vertexCount: 4)
        }
        e.endEncoding()

        var luz: Bool?
        if nuevo, let medir { luz = brillo(c.imagen, medir) }
        let alAparecer: (Double) -> Void = { [weak self] hora in
            guard let self else { return }
            let vista = hora > 0 ? hora : meta
            self.ajustar(vista, meta, periodo)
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
        orden.addCompletedHandler { _ in _ = (y, uv); alAparecer(0) }
        #else
        lienzo.addPresentedHandler { alAparecer($0.presentedTime) }
        orden.addCompletedHandler { _ in _ = (y, uv) }  // las texturas deben vivir hasta que la GPU termine
        #endif
        orden.present(lienzo)
        orden.commit()
    }

    /// Busca el margen más corto con el que la imagen todavía alcanza a salir en su refresco.
    private func ajustar(_ vista: Double, _ meta: Double, _ periodo: Double) {
        candado.lock()
        defer { candado.unlock() }
        if vista > meta + refrescosExtra * periodo + periodo * 0.5 {
            fallos += 1
            aciertos = 0
            guard fallos >= 3 else { return }
            fallos = 0
            if margen < periodo * 0.75 {
                margen += 0.0015
            } else if refrescosExtra < 1 {  // el sistema siempre añade un refresco: no se gana nada dibujando antes
                refrescosExtra = 1
                margen = 0.006
            }
        } else {
            aciertos += 1
            if aciertos % 60 == 0 { fallos = 0 }
            if aciertos >= 900 {
                aciertos = 0
                margen = max(0.0035, margen - 0.0005)
            }
        }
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
    vertex Punto esquina(uint i [[vertex_id]], constant float4 &caja [[buffer(0)]]) {
        float2 uv = float2(i & 1, i >> 1);
        return { float4(caja.xy + uv * caja.zw, 0, 1), uv };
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
