import Foundation

/// Mensajes entre el PC y el iPad: tipo (1 byte) + longitud (4 bytes, big endian) + contenido.
/// Si cambias algo aquí, cambia también pc/segundo_monitor/protocolo.py.
enum Protocolo {
    static let puerto: UInt16 = 24680
    static let version = 1
    static let maximo = 32 * 1024 * 1024

    enum DelPC: UInt8 { case hola = 0x01, config = 0x02, cuadro = 0x03, aviso = 0x04, cursor = 0x05, forma = 0x06, reloj = 0x07, medir = 0x08, modo = 0x09 }
    enum DelIPad: UInt8 { case hola = 0x10, toques = 0x11, recibido = 0x12, pedirClave = 0x13, tiempos = 0x14, reloj = 0x15, luz = 0x16, detalle = 0x17 }

    static func empacar(_ tipo: DelIPad, _ datos: Data = Data()) -> Data {
        var salida = Data([tipo.rawValue])
        salida.agregar(UInt32(datos.count))
        salida.append(datos)
        return salida
    }
}

struct Toque {
    enum Fase: UInt8 { case baja = 0, mueve, sube, cancela }

    var id: UInt8
    var lapiz: Bool
    var fase: Fase
    var x: Double  // 0...1
    var y: Double
    var presion: Double
    var inclinacionX: Double  // grados
    var inclinacionY: Double

    static func empacar(_ toques: [Toque]) -> Data {
        var d = Data([UInt8(toques.count)])
        for t in toques {
            d.append(contentsOf: [t.id, t.lapiz ? 1 : 0, t.fase.rawValue])
            d.agregar(escalar(t.x))
            d.agregar(escalar(t.y))
            d.agregar(escalar(t.presion))
            d.append(UInt8(bitPattern: Int8(max(-90, min(90, t.inclinacionX.rounded())))))
            d.append(UInt8(bitPattern: Int8(max(-90, min(90, t.inclinacionY.rounded())))))
        }
        return d
    }

    private static func escalar(_ v: Double) -> UInt16 { UInt16((max(0, min(1, v)) * 65535).rounded()) }
}

extension Data {
    mutating func agregar<T: FixedWidthInteger>(_ v: T) {
        Swift.withUnsafeBytes(of: v.bigEndian) { append(contentsOf: $0) }
    }

    mutating func agregar(_ v: Double) { agregar(v.bitPattern) }

    func realBE(en posicion: Int) -> Float { Float(bitPattern: enteroBE(en: posicion)) }

    func cortoBE(en posicion: Int) -> Int { Int(self[startIndex + posicion]) << 8 | Int(self[startIndex + posicion + 1]) }

    func enteroBE(en posicion: Int) -> UInt32 {
        self[startIndex + posicion ..< startIndex + posicion + 4].reduce(0) { $0 << 8 | UInt32($1) }
    }
}
