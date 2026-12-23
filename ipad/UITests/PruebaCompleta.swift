import XCTest

/// La app corre en el simulador mientras el programa del PC le transmite una imagen de prueba.
final class PruebaCompleta: XCTestCase {
    func testRecibeVideoYEnviaToques() {
        let app = XCUIApplication()
        app.launch()
        XCTAssertTrue(app.staticTexts["titulo"].waitForExistence(timeout: 20))
        foto("1-espera")
        let titulo = app.staticTexts["titulo"]
        let fin = Date().addingTimeInterval(60)
        while titulo.exists && titulo.isHittable && Date() < fin { usleep(300_000) }
        XCTAssertFalse(titulo.exists && titulo.isHittable, "nunca llegó el video")
        sleep(3)
        foto("2-video")
        let centro = app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.5))
        centro.tap()
        centro.press(forDuration: 0.1, thenDragTo: app.coordinate(withNormalizedOffset: CGVector(dx: 0.7, dy: 0.6)))
        XCUIDevice.shared.press(.home)
        sleep(2)
        app.activate()
        sleep(8)
        XCTAssertFalse(titulo.exists && titulo.isHittable, "no se reconectó al volver")
        foto("3-reconectado")
    }

    private func foto(_ nombre: String) {
        let a = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
        a.name = nombre
        a.lifetime = .keepAlways
        add(a)
    }
}
