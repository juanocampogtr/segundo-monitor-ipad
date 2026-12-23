import CoreMedia
import Foundation

enum H264 {
    /// Lee SPS y PPS del registro avcC (ISO 14496-15).
    static func formato(avcC: Data) -> CMVideoFormatDescription? {
        let b = [UInt8](avcC)
        guard b.count > 6, b[0] == 1 else { return nil }
        var i = 5
        var conjuntos: [[UInt8]] = []
        for mascara in [UInt8(0x1F), 0xFF] {
            guard i < b.count else { return nil }
            let cuantos = b[i] & mascara
            i += 1
            for _ in 0 ..< cuantos {
                guard i + 2 <= b.count else { return nil }
                let n = Int(b[i]) << 8 | Int(b[i + 1])
                i += 2
                guard n > 0, i + n <= b.count else { return nil }
                conjuntos.append(Array(b[i ..< i + n]))
                i += n
            }
        }
        guard conjuntos.count >= 2 else { return nil }
        let punteros = conjuntos.map { c -> UnsafeMutablePointer<UInt8> in
            let p = UnsafeMutablePointer<UInt8>.allocate(capacity: c.count)
            p.initialize(from: c, count: c.count)
            return p
        }
        defer { punteros.forEach { $0.deallocate() } }
        var salida: CMVideoFormatDescription?
        CMVideoFormatDescriptionCreateFromH264ParameterSets(
            allocator: nil, parameterSetCount: conjuntos.count,
            parameterSetPointers: punteros.map { UnsafePointer($0) },
            parameterSetSizes: conjuntos.map(\.count),
            nalUnitHeaderLength: Int32(b[4] & 3) + 1, formatDescriptionOut: &salida)
        return salida
    }

    static func muestra(_ datos: Data, formato: CMVideoFormatDescription, clave: Bool) -> CMSampleBuffer? {
        var bloque: CMBlockBuffer?
        let n = datos.count
        guard CMBlockBufferCreateWithMemoryBlock(
            allocator: nil, memoryBlock: nil, blockLength: n, blockAllocator: nil, customBlockSource: nil,
            offsetToData: 0, dataLength: n, flags: kCMBlockBufferAssureMemoryNowFlag,
            blockBufferOut: &bloque) == noErr, let bloque else { return nil }
        let copiado = datos.withUnsafeBytes {
            CMBlockBufferReplaceDataBytes(with: $0.baseAddress!, blockBuffer: bloque, offsetIntoDestination: 0, dataLength: n)
        }
        guard copiado == noErr else { return nil }
        var muestra: CMSampleBuffer?
        var largo = n
        var tiempo = CMSampleTimingInfo(duration: .invalid, presentationTimeStamp: CMClockGetTime(CMClockGetHostTimeClock()),
                                        decodeTimeStamp: .invalid)
        guard CMSampleBufferCreateReady(
            allocator: nil, dataBuffer: bloque, formatDescription: formato, sampleCount: 1,
            sampleTimingEntryCount: 1, sampleTimingArray: &tiempo, sampleSizeEntryCount: 1,
            sampleSizeArray: &largo, sampleBufferOut: &muestra) == noErr, let muestra else { return nil }
        if let lista = CMSampleBufferGetSampleAttachmentsArray(muestra, createIfNecessary: true),
           CFArrayGetCount(lista) > 0 {
            let d = unsafeBitCast(CFArrayGetValueAtIndex(lista, 0), to: CFMutableDictionary.self)
            // Sin cola de reproducción: cada cuadro se muestra apenas se decodifica.
            poner(d, kCMSampleAttachmentKey_DisplayImmediately, true)
            poner(d, kCMSampleAttachmentKey_NotSync, !clave)
        }
        return muestra
    }

    private static func poner(_ d: CFMutableDictionary, _ llave: CFString, _ valor: Bool) {
        CFDictionarySetValue(d, Unmanaged.passUnretained(llave).toOpaque(),
                             Unmanaged.passUnretained(valor ? kCFBooleanTrue! : kCFBooleanFalse!).toOpaque())
    }
}
