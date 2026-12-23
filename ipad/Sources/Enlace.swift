import CoreMedia
import Foundation
import Network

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
    private var formato: CMVideoFormatDescription?
    private var esperaClave = true
    private var activo = false
    private var huboVideo = false

    init(video: VideoView) { self.video = video }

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
        formato = nil
        esperaClave = true
        huboVideo = false
        video.vaciar()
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
            let saludo: [String: Any] = ["version": Protocolo.version, "ancho": tamano.ancho, "alto": tamano.alto]
            if let json = try? JSONSerialization.data(withJSONObject: saludo) {
                mandar(Protocolo.empacar(.hola, json))
            }
        case .config:
            formato = H264.formato(avcC: datos)
            esperaClave = true
            video.vaciar()
        case .cuadro:
            guard datos.count > 5 else { return }
            var recibo = Data()
            recibo.agregar(datos.enteroBE(en: 0))
            let clave = datos[datos.startIndex + 4] != 0
            if clave { esperaClave = false }
            if let formato, !esperaClave,
               let muestra = H264.muestra(datos.dropFirst(5), formato: formato, clave: clave) {
                if video.mostrar(muestra) {
                    if !huboVideo {
                        huboVideo = true
                        avisar(.conectado)
                    }
                } else {
                    esperaClave = true
                    mandar(Protocolo.empacar(.pedirClave))
                }
            }
            mandar(Protocolo.empacar(.recibido, recibo))
        case .aviso:
            huboVideo = false
            avisar(.aviso(String(decoding: datos, as: UTF8.self)))
        case nil:
            break
        }
    }
}
