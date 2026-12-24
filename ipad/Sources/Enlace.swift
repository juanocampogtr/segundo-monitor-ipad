import CoreMedia
import Foundation
import Network
import QuartzCore

/// Espera la conexión del PC. Solo escucha en el propio iPad (127.0.0.1), adonde llega el
/// túnel del cable USB: nadie en la red Wi-Fi puede conectarse.
final class Enlace {
    enum Estado: Equatable { case esperando, conectado, aviso(String), error(String) }

    var alCambiar: ((Estado) -> Void)?
    var medidas: () -> (ancho: Int, alto: Int) = { (2160, 1620) }

    private let video: VideoView
    private let cola = DispatchQueue(label: "enlace", qos: .userInteractive)
    private var oyente: NWListener?
    private var conexion: NWConnection?
    private let descompresor = Descompresor()
    private var esperaClave = true
    private var activo = false
    private var huboVideo = false

    init(video: VideoView) {
        self.video = video
        descompresor.alTerminar = { [weak self, weak pintor = video.pintor] c in
            pintor?.poner(c)
            self?.cola.async { self?.llegoVideo() }
        }
        descompresor.alFallar = { [weak self] in self?.cola.async { self?.pedirClave() } }
        video.pintor?.alMostrar = { [weak self] c, visto in
            var d = Data()
            d.agregar(c.numero)
            d.agregar(c.recibido)
            d.agregar(c.descomprimido)
            d.agregar(visto)
            self?.cola.async { self?.mandar(Protocolo.empacar(.tiempos, d)) }
        }
        video.pintor?.alDetallar = { [weak self] x in
            var d = Data()
            d.agregar(x.numero)
            for hora in [x.dibujado, x.gpu, x.limite, x.meta, x.visto] { d.agregar(hora) }
            self?.cola.async { self?.mandar(Protocolo.empacar(.detalle, d)) }
        }
        video.pintor?.alCambiarLuz = { [weak self] claro, visto in
            var d = Data([claro ? 1 : 0])
            d.agregar(visto)
            self?.cola.async { self?.mandar(Protocolo.empacar(.luz, d)) }
        }
    }

    private func llegoVideo() {
        guard conexion != nil, !huboVideo else { return }
        huboVideo = true
        avisar(.conectado)
    }

    private func pedirClave() {
        guard !esperaClave else { return }
        esperaClave = true
        mandar(Protocolo.empacar(.pedirClave))
    }

    func iniciar() {
        let m = medidas()
        cola.async {
            self.activo = true
            self.tamano = m
            self.escuchar()
        }
    }

    func detener() {
        cola.sync {
            activo = false
            oyente?.cancel()
            oyente = nil
            soltar()
        }
    }

    func enviar(_ toques: [Toque]) {
        guard !toques.isEmpty else { return }
        cola.async { self.mandar(Protocolo.empacar(.toques, Toque.empacar(toques))) }
    }

    // MARK: - Conexión (todo en `cola`)

    private var tamano = (ancho: 2160, alto: 1620)

    private func escuchar() {
        guard activo, oyente == nil else { return }
        let tcp = NWProtocolTCP.Options()
        tcp.noDelay = true
        let p = NWParameters(tls: nil, tcp: tcp)
        p.allowLocalEndpointReuse = true
        p.requiredLocalEndpoint = .hostPort(host: .ipv4(.loopback), port: .init(rawValue: Protocolo.puerto)!)
        do {
            let o = try NWListener(using: p)
            oyente = o
            o.stateUpdateHandler = { [weak self, weak o] estado in
                guard let self, let o, self.oyente === o else { return }
                if case .failed(let e) = estado {
                    self.avisar(.error(e.localizedDescription))
                    o.cancel()
                    self.oyente = nil
                    self.cola.asyncAfter(deadline: .now() + 1) { self.escuchar() }
                }
            }
            o.newConnectionHandler = { [weak self] in self?.aceptar($0) }
            o.start(queue: cola)
            avisar(.esperando)
        } catch {
            avisar(.error(error.localizedDescription))
            cola.asyncAfter(deadline: .now() + 1) { self.escuchar() }
        }
    }

    private func aceptar(_ nueva: NWConnection) {
        soltar()
        conexion = nueva
        nueva.stateUpdateHandler = { [weak self, weak nueva] estado in
            guard let self, let nueva, self.conexion === nueva else { return }
            switch estado {
            case .failed, .cancelled: self.terminar(nueva)
            default: break
            }
        }
        nueva.start(queue: cola)
        leerCabecera(nueva)
    }

    private func soltar() {
        let vieja = conexion
        conexion = nil
        vieja?.cancel()
        descompresor.cerrar()
        esperaClave = true
        huboVideo = false
        video.pintor?.vaciar()
    }

    private func terminar(_ c: NWConnection) {
        guard conexion === c else { return }
        soltar()
        avisar(.esperando)
    }

    private func avisar(_ e: Estado) { DispatchQueue.main.async { self.alCambiar?(e) } }

    private func mandar(_ datos: Data) {
        conexion?.send(content: datos, completion: .contentProcessed { _ in })
    }

    private func leerCabecera(_ c: NWConnection) {
        c.receive(minimumIncompleteLength: 5, maximumLength: 5) { [weak self] datos, _, _, error in
            guard let self, self.conexion === c else { return }
            guard error == nil, let datos, datos.count == 5 else { return self.terminar(c) }
            let n = Int(datos.enteroBE(en: 1))
            guard n <= Protocolo.maximo else { return self.terminar(c) }
            let tipo = datos[datos.startIndex]
            if n == 0 {
                self.recibir(tipo, Data())
                return self.leerCabecera(c)
            }
            c.receive(minimumIncompleteLength: n, maximumLength: n) { [weak self] cuerpo, _, _, error in
                guard let self, self.conexion === c else { return }
                guard error == nil, let cuerpo, cuerpo.count == n else { return self.terminar(c) }
                self.recibir(tipo, cuerpo)
                self.leerCabecera(c)
            }
        }
    }

    private func recibir(_ tipo: UInt8, _ datos: Data) {
        switch Protocolo.DelPC(rawValue: tipo) {
        case .hola:
            let saludo: [String: Any] = ["version": Protocolo.version, "ancho": tamano.ancho, "alto": tamano.alto,
                                         "capacidades": ["cursor", "tiempos", "modos", "repone"]]
            if let json = try? JSONSerialization.data(withJSONObject: saludo) {
                mandar(Protocolo.empacar(.hola, json))
            }
        case .config:
            let f = H264.formato(avcC: datos)
            if let f {
                video.cambiarMedida(CMVideoFormatDescriptionGetPresentationDimensions(f, usePixelAspectRatio: false, useCleanAperture: true))
            }
            descompresor.configurar(f)
            esperaClave = true
        case .cuadro:
            guard datos.count > 5 else { return }
            let ahora = CACurrentMediaTime()
            let numero = datos.enteroBE(en: 0)
            var recibo = Data()
            recibo.agregar(numero)
            let confirmar = Protocolo.empacar(.recibido, recibo)
            let clave = datos[datos.startIndex + 4] != 0
            if clave { esperaClave = false }
            guard !esperaClave else { return mandar(confirmar) }
            // Se confirma al terminar de descomprimir: así el PC manda al ritmo que este iPad puede.
            let de = conexion
            descompresor.descomprimir(datos.dropFirst(5), clave: clave, numero: numero, recibido: ahora) { [weak self] in
                self?.cola.async {
                    guard let self, self.conexion === de else { return }
                    self.mandar(confirmar)
                }
            }
        case .cursor:
            guard datos.count == 9 else { return }
            let visible = datos[datos.startIndex] != 0
            video.pintor?.moverCursor(visible ? SIMD2(datos.realBE(en: 1), datos.realBE(en: 5)) : nil)
        case .forma:
            guard datos.count > 12 else { return }
            video.pintor?.formaCursor(
                ancho: datos.cortoBE(en: 0), alto: datos.cortoBE(en: 2),
                centro: SIMD2(Float(datos.cortoBE(en: 4)), Float(datos.cortoBE(en: 6))),
                escala: datos.realBE(en: 8), pixeles: Data(datos.dropFirst(12)))
        case .reloj:
            var d = datos
            d.agregar(CACurrentMediaTime())
            mandar(Protocolo.empacar(.reloj, d))
        case .medir:
            guard datos.count == 9 else { return }
            video.pintor?.medirEn(datos[datos.startIndex] != 0 ? SIMD2(datos.realBE(en: 1), datos.realBE(en: 5)) : nil)
        case .modo:
            guard datos.count == 7, let tipo = ModoPantalla.Tipo(rawValue: datos[datos.startIndex]) else { return }
            let b = datos[datos.startIndex + 6]
            video.pintor?.cambiarModo(ModoPantalla(
                tipo: tipo, margen: Double(min(15, max(0.5, datos.realBE(en: 1)))) / 1000,
                lienzos: datos[datos.startIndex + 5] == 2 ? 2 : 3,
                girada: b & 1 != 0, detalle: b & 2 != 0, azar: b & 4 != 0, fijo: b & 8 != 0))
        case .aviso:
            huboVideo = false
            avisar(.aviso(String(decoding: datos, as: UTF8.self)))
        case nil:
            break
        }
    }
}
