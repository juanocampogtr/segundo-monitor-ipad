import AVFoundation
import UIKit

/// Muestra el video y convierte los toques y el Apple Pencil en mensajes para el PC.
final class VideoView: UIView {
    var alTocar: (([Toque]) -> Void)?

    override class var layerClass: AnyClass { AVSampleBufferDisplayLayer.self }
    private var capa: AVSampleBufferDisplayLayer { layer as! AVSampleBufferDisplayLayer }
    private lazy var capaVideo = capa  // se usa fuera del hilo principal; la capa lo permite

    private let candado = NSLock()
    private var medida = CGSize.zero

    private var ids: [ObjectIdentifier: UInt8] = [:]
    private var ultimoLapiz: TimeInterval = 0

    override init(frame: CGRect) {
        super.init(frame: frame)
        backgroundColor = .black
        isMultipleTouchEnabled = true
        isAccessibilityElement = true
        accessibilityIdentifier = "video"
        accessibilityLabel = "Pantalla del PC"
        capa.videoGravity = .resizeAspect
        _ = capaVideo
    }

    required init?(coder: NSCoder) { fatalError() }

    func vaciar() { capaVideo.flushAndRemoveImage() }

    /// Devuelve false si el decodificador falló y hace falta empezar en un cuadro completo.
    func mostrar(_ m: CMSampleBuffer) -> Bool {
        if capaVideo.status == .failed || capaVideo.requiresFlushToResumeDecoding {
            capaVideo.flush()
            return false
        }
        if let f = CMSampleBufferGetFormatDescription(m) {
            let d = CMVideoFormatDescriptionGetPresentationDimensions(f, usePixelAspectRatio: false, useCleanAperture: true)
            candado.lock()
            medida = d
            candado.unlock()
        }
        capaVideo.enqueue(m)
        return true
    }

    private var zona: CGRect {
        candado.lock()
        defer { candado.unlock() }
        return medida.width > 0 ? AVMakeRect(aspectRatio: medida, insideRect: bounds) : bounds
    }

    // MARK: - Toques

    override func touchesBegan(_ t: Set<UITouch>, with e: UIEvent?) { procesar(t, .baja) }
    override func touchesEnded(_ t: Set<UITouch>, with e: UIEvent?) { procesar(t, .sube) }
    override func touchesCancelled(_ t: Set<UITouch>, with e: UIEvent?) { procesar(t, .cancela) }

    override func touchesMoved(_ t: Set<UITouch>, with e: UIEvent?) {
        // El Pencil entrega varios puntos por cuadro; se mandan todos para que el trazo salga suave.
        for lapiz in t where lapiz.type == .pencil {
            for punto in e?.coalescedTouches(for: lapiz) ?? [lapiz] { procesar([lapiz], .mueve, medido: punto) }
        }
        procesar(t.filter { $0.type != .pencil }, .mueve)
    }

    private func procesar(_ toques: Set<UITouch>, _ fase: Toque.Fase, medido: UITouch? = nil) {
        let r = zona
        guard r.width > 0, r.height > 0 else { return }
        var salida: [Toque] = []
        for t in toques {
            let lapiz = t.type == .pencil
            if lapiz { ultimoLapiz = t.timestamp }
            let llave = ObjectIdentifier(t)
            if fase == .baja {
                // Mientras se escribe con el Pencil, la palma apoyada no cuenta.
                if !lapiz, t.timestamp - ultimoLapiz < 0.5 { continue }
                guard ids.count < 10, let libre = (UInt8(1) ... 10).first(where: { !ids.values.contains($0) }) else { continue }
                ids[llave] = libre
            }
            guard let id = ids[llave] else { continue }
            if fase == .sube || fase == .cancela { ids[llave] = nil }
            let m = medido ?? t
            let p = lapiz ? m.preciseLocation(in: self) : m.location(in: self)
            var ix = 0.0, iy = 0.0
            if lapiz, m.altitudeAngle > 0.01 {
                let plano = 1 / tan(m.altitudeAngle), azimut = m.azimuthAngle(in: self)
                ix = atan(cos(azimut) * plano) * 180 / .pi
                iy = atan(sin(azimut) * plano) * 180 / .pi
            }
            salida.append(Toque(
                id: id, lapiz: lapiz, fase: fase,
                x: (p.x - r.minX) / r.width, y: (p.y - r.minY) / r.height,
                presion: lapiz && m.maximumPossibleForce > 0 ? m.force / m.maximumPossibleForce : 0.5,
                inclinacionX: ix, inclinacionY: iy))
        }
        if !salida.isEmpty { alTocar?(salida) }
    }
}
