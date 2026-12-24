import AppKit
import SwiftUI

/// The menu bar critter: flails its arms while the server runs, sleeps while it does not.
struct CritterIcon: View {
    private static let frameTime = Duration.milliseconds(100)
    /// Each frame makes macOS redraw the menu bar item, and flailing all the time takes 6% of a processor core.
    private static let roundsAtOnce = 2
    private static let rest = Duration.seconds(5)

    let isAwake: Bool
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var frame = 0

    var body: some View {
        Image(nsImage: isAwake ? CritterDrawing.flailing[frame] : CritterDrawing.asleep)
            .accessibilityLabel("ClaudeCritters")
            .task(id: isAwake && !reduceMotion) {
                guard isAwake, !reduceMotion else { return }
                // Ends with an error when the task is cancelled.
                try? await flail()
            }
    }

    private func flail() async throws {
        while true {
            for step in 1...(Self.roundsAtOnce * CritterDrawing.flailing.count) {
                frame = step % CritterDrawing.flailing.count
                try await Task.sleep(for: Self.frameTime)
            }
            try await Task.sleep(for: Self.rest)
        }
    }
}

/// Simpler than the critters on the phone, because it is only 18 points high.
@MainActor
enum CritterDrawing {
    /// One round of the arms, starting with both up.
    static let flailing = (0..<frameCount).map { frame in
        let turn = 2 * .pi * Double(frame) / Double(frameCount)
        // Out of step with each other, which makes it flailing and not waving.
        return image(arms: (left: cos(turn - armOffset / 2), right: cos(turn + armOffset / 2)))
    }
    static let asleep = image(arms: nil)

    private static let frameCount = 8
    private static let armOffset = 0.6 * Double.pi

    private static let size = NSSize(width: 24, height: 18)
    private static let center = 12.0
    // Darker than the phone's lime, which cannot be seen on a light menu bar.
    private static let awakeColor = NSColor(srgbRed: 0.30, green: 0.72, blue: 0.24, alpha: 1)
    private static let asleepColor = NSColor(srgbRed: 0.52, green: 0.62, blue: 0.53, alpha: 1)
    private static let ink = NSColor(srgbRed: 0.04, green: 0.20, blue: 0.20, alpha: 1)

    private static let shoulder = (x: 4.6, y: 8.0)
    private static let armLength = 6.2
    private static let armWidth = 2.3
    /// Above horizontal, in degrees: where the arms swing around, and how far to each side.
    private static let armAngle = 35.0
    private static let armSwing = 38.0

    /// Each arm goes from -1 (down) to 1 (up). Without arms it is asleep.
    private static func image(arms: (left: Double, right: Double)?) -> NSImage {
        NSImage(size: size, flipped: false) { _ in
            let color = arms == nil ? asleepColor : awakeColor
            color.set()
            if let arms {
                drawArm(side: -1, lift: arms.left)
                drawArm(side: 1, lift: arms.right)
            }
            for x in [-3.6, 1.2] {
                NSBezierPath(roundedRect: NSRect(x: center + x, y: 0.5, width: 2.4, height: 5), xRadius: 1.2, yRadius: 1.2).fill()
            }
            NSBezierPath(roundedRect: NSRect(x: center - 5.5, y: 2.6, width: 11, height: 14), xRadius: 5.5, yRadius: 5.5).fill()
            for x in [-2.3, 2.3] {
                drawEye(x: center + x, isOpen: arms != nil)
            }
            if arms != nil {
                fillCircle(x: center, y: 6.2, radius: 1.2, ink)
            }
            return true
        }
    }

    private static func drawArm(side: Double, lift: Double) {
        let angle = (armAngle + lift * armSwing) * .pi / 180
        let start = NSPoint(x: center + side * shoulder.x, y: shoulder.y)
        let arm = NSBezierPath()
        arm.move(to: start)
        arm.line(to: NSPoint(x: start.x + side * cos(angle) * armLength, y: start.y + sin(angle) * armLength))
        arm.lineWidth = armWidth
        arm.lineCapStyle = .round
        arm.stroke()
    }

    private static func drawEye(x: Double, isOpen: Bool) {
        let y = 10.8
        guard isOpen else {
            ink.setFill()
            NSBezierPath(rect: NSRect(x: x - 1.4, y: y - 0.5, width: 2.8, height: 1)).fill()
            return
        }
        fillCircle(x: x, y: y, radius: 2, .white)
        fillCircle(x: x, y: y + 0.4, radius: 1, ink)
    }

    private static func fillCircle(x: Double, y: Double, radius: Double, _ color: NSColor) {
        color.setFill()
        NSBezierPath(ovalIn: NSRect(x: x - radius, y: y - radius, width: 2 * radius, height: 2 * radius)).fill()
    }
}
