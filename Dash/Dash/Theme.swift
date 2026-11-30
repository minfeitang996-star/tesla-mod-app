import SwiftUI

// MARK: - 配色（深色科技风，区别于固件网页的一套干净卡片体系）

enum AppTheme {
    static let bg      = Color(hex: 0x0A0A1A)
    static let card    = Color(hex: 0x111827)
    static let card2   = Color(hex: 0x1A1F35)
    static let border  = Color(hex: 0x1E293B)
    static let accent  = Color(hex: 0x00D4AA)
    static let blue    = Color(hex: 0x4DABF7)
    static let yellow  = Color(hex: 0xFFD93D)
    static let red     = Color(hex: 0xFF6B6B)
    static let text    = Color(hex: 0xE2E8F0)
    static let text2   = Color(hex: 0x94A3B8)
    static let text3   = Color(hex: 0x475569)
}

extension Color {
    init(hex: UInt) {
        self.init(red: Double((hex >> 16) & 0xFF) / 255.0,
                  green: Double((hex >> 8) & 0xFF) / 255.0,
                  blue: Double(hex & 0xFF) / 255.0)
    }
}

// MARK: - 状态胶囊

enum PillTone {
    case on, off, warn
}

struct Pill: View {
    let text: String
    let tone: PillTone

    var body: some View {
        HStack(spacing: 5) {
            Circle().fill(color).frame(width: 6, height: 6)
            Text(text)
        }
        .font(.system(size: 12, weight: .semibold))
        .padding(.horizontal, 10)
        .padding(.vertical, 4)
        .background(color.opacity(0.14), in: Capsule())
        .foregroundColor(color)
    }

    private var color: Color {
        switch tone {
        case .on: return AppTheme.accent
        case .off: return AppTheme.text3
        case .warn: return AppTheme.red
        }
    }
}

// MARK: - 卡片

struct AppCard<Content: View>: View {
    var icon: String? = nil
    var tint: Color = AppTheme.blue
    var title: String? = nil
    var trailing: AnyView? = nil
    @ViewBuilder var content: Content

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            if let title = title {
                HStack(spacing: 8) {
                    if let icon = icon {
                        Text(icon)
                            .font(.system(size: 13, weight: .bold))
                            .frame(width: 28, height: 28)
                            .background(tint.opacity(0.14), in: RoundedRectangle(cornerRadius: 8))
                            .foregroundColor(tint)
                    }
                    Text(title)
                        .font(.system(size: 12, weight: .semibold))
                        .foregroundColor(AppTheme.text2)
                        .textCase(.uppercase)
                        .tracking(0.07)
                    Spacer()
                    if let trailing = trailing { trailing }
                }
            }
            content
        }
        .padding(16)
        .background(AppTheme.card, in: RoundedRectangle(cornerRadius: 16))
        .overlay(RoundedRectangle(cornerRadius: 16).stroke(AppTheme.border, lineWidth: 1))
    }
}

// MARK: - 指标小格

struct StatTile: View {
    let value: String
    let label: String
    var tone: Color = AppTheme.text

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(value)
                .font(.system(size: 17, weight: .bold, design: .rounded))
                .foregroundColor(tone)
                .lineLimit(1)
            Text(label)
                .font(.system(size: 11))
                .foregroundColor(AppTheme.text3)
        }
        .padding(12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(AppTheme.card2, in: RoundedRectangle(cornerRadius: 10))
    }
}
