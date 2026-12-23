import UIKit

final class PantallaController: UIViewController {
    private let video = VideoView()
    private(set) lazy var enlace = Enlace(video: video)
    private let espera = UIView()
    private let titulo = UILabel()
    private let detalle = UILabel()

    private static let pasos = """
    1.  Conecta el iPad al PC con el cable.
    2.  Si aparece «¿Confiar en este ordenador?», toca Confiar.
    3.  Abre Segundo Monitor en el PC.
    """

    override var prefersStatusBarHidden: Bool { true }
    override var prefersHomeIndicatorAutoHidden: Bool { true }
    override var preferredScreenEdgesDeferringSystemGestures: UIRectEdge { .all }
    override var supportedInterfaceOrientations: UIInterfaceOrientationMask { .landscape }

    override func viewDidLoad() {
        super.viewDidLoad()
        view.backgroundColor = .black
        video.frame = view.bounds
        video.autoresizingMask = [.flexibleWidth, .flexibleHeight]
        view.addSubview(video)
        armarEspera()

        let nativa = UIScreen.main.nativeBounds.size
        let medidas = (ancho: Int(max(nativa.width, nativa.height)), alto: Int(min(nativa.width, nativa.height)))
        enlace.medidas = { medidas }
        enlace.alCambiar = { [weak self] in self?.pintar($0) }
        video.alTocar = { [weak self] in self?.enlace.enviar($0) }
        pintar(.esperando)
    }

    private func armarEspera() {
        espera.frame = view.bounds
        espera.autoresizingMask = [.flexibleWidth, .flexibleHeight]
        espera.backgroundColor = UIColor(named: "Fondo")
        view.addSubview(espera)

        titulo.font = UIFontMetrics(forTextStyle: .largeTitle).scaledFont(for: .systemFont(ofSize: 34, weight: .bold))
        titulo.adjustsFontForContentSizeCategory = true
        titulo.textColor = .white
        titulo.numberOfLines = 0
        titulo.accessibilityIdentifier = "titulo"
        detalle.adjustsFontForContentSizeCategory = true
        detalle.numberOfLines = 0

        let pila = UIStackView(arrangedSubviews: [titulo, detalle])
        pila.axis = .vertical
        pila.spacing = 20
        pila.translatesAutoresizingMaskIntoConstraints = false
        espera.addSubview(pila)
        NSLayoutConstraint.activate([
            pila.centerYAnchor.constraint(equalTo: espera.centerYAnchor),
            pila.leadingAnchor.constraint(equalTo: espera.layoutMarginsGuide.leadingAnchor, constant: 72),
            pila.widthAnchor.constraint(lessThanOrEqualToConstant: 640),
            pila.trailingAnchor.constraint(lessThanOrEqualTo: espera.layoutMarginsGuide.trailingAnchor),
        ])
    }

    private func pintar(_ estado: Enlace.Estado) {
        let conectado = estado == .conectado
        espera.isHidden = conectado
        // Que no se bloquee mientras se usa como monitor.
        UIApplication.shared.isIdleTimerDisabled = conectado
        switch estado {
        case .conectado: return
        case .esperando: escribir("Listo para conectar", Self.pasos)
        case .aviso(let texto): escribir("Falta un paso en el PC", texto)
        case .error(let texto): escribir("No se pudo abrir la conexión", "Se reintenta solo. \(texto)")
        }
    }

    private func escribir(_ t: String, _ d: String) {
        titulo.text = t
        let parrafo = NSMutableParagraphStyle()
        parrafo.lineSpacing = 6
        parrafo.paragraphSpacing = 6
        parrafo.headIndent = 28
        detalle.attributedText = NSAttributedString(string: d, attributes: [
            .font: UIFont.preferredFont(forTextStyle: .title3),
            .foregroundColor: UIColor(white: 0.78, alpha: 1), .paragraphStyle: parrafo,
        ])
    }
}
