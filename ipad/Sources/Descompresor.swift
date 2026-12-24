import CoreMedia
import QuartzCore
import VideoToolbox

/// Descomprime H.264 por hardware y entrega cada cuadro apenas está listo.
final class Descompresor {
    var alTerminar: ((Cuadro) -> Void)?
    var alFallar: (() -> Void)?

    private var sesion: VTDecompressionSession?
    private var formato: CMVideoFormatDescription?

    func configurar(_ f: CMVideoFormatDescription?) {
        cerrar()
        guard let f else { return }
        let salida: [CFString: Any] = [
            kCVPixelBufferPixelFormatTypeKey: kCVPixelFormatType_420YpCbCr8BiPlanarVideoRange,
            kCVPixelBufferMetalCompatibilityKey: true,
            kCVPixelBufferIOSurfacePropertiesKey: [CFString: Any](),
        ]
        var s: VTDecompressionSession?
        guard VTDecompressionSessionCreate(
            allocator: nil, formatDescription: f, decoderSpecification: nil,
            imageBufferAttributes: salida as CFDictionary, outputCallback: nil,
            decompressionSessionOut: &s) == noErr, let s else { return }
        VTSessionSetProperty(s, key: kVTDecompressionPropertyKey_RealTime, value: kCFBooleanTrue)
        sesion = s
        formato = f
    }

    func cerrar() {
        if let s = sesion { VTDecompressionSessionInvalidate(s) }
        sesion = nil
        formato = nil
    }

    /// `alSoltar` se llama siempre una vez, haya imagen o no: con eso el PC sabe que cabe otro cuadro.
    func descomprimir(_ datos: Data, clave: Bool, numero: UInt32, recibido: Double, alSoltar: @escaping () -> Void) {
        guard let sesion, let formato, let m = H264.muestra(datos, formato: formato, clave: clave) else { return alSoltar() }
        // Sin _1xRealTimePlayback: permite un modo de bajo consumo que tarda más en cada cuadro.
        let r = VTDecompressionSessionDecodeFrame(
            sesion, sampleBuffer: m, flags: ._EnableAsynchronousDecompression, infoFlagsOut: nil
        ) { [weak self] estado, _, imagen, _, _ in
            alSoltar()
            guard let self else { return }
            if estado == noErr, let imagen {
                self.alTerminar?(Cuadro(imagen: imagen, numero: numero, recibido: recibido, descomprimido: CACurrentMediaTime()))
            } else if estado != noErr {
                self.alFallar?()
            }
        }
        if r != noErr {  // no se acepto el cuadro: el bloque de arriba no se llama
            alSoltar()
            alFallar?()
        }
    }
}
