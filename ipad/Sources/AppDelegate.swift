import UIKit

@main
final class AppDelegate: UIResponder, UIApplicationDelegate {}

final class SceneDelegate: UIResponder, UIWindowSceneDelegate {
    var window: UIWindow?
    private let pantalla = PantallaController()

    func scene(_ scene: UIScene, willConnectTo session: UISceneSession, options: UIScene.ConnectionOptions) {
        guard let escena = scene as? UIWindowScene else { return }
        let ventana = UIWindow(windowScene: escena)
        ventana.overrideUserInterfaceStyle = .dark
        ventana.rootViewController = pantalla
        ventana.makeKeyAndVisible()
        window = ventana
    }

    // iPadOS congela la red de las apps en segundo plano: se cierra y se vuelve a abrir.
    func sceneWillEnterForeground(_ scene: UIScene) { pantalla.enlace.iniciar() }
    func sceneDidEnterBackground(_ scene: UIScene) { pantalla.enlace.detener() }
}
