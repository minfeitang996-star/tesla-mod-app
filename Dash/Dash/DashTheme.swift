import SwiftUI

/// 一套仪表配色。数值存 hex，渲染时转 Color，方便在设置里做色卡预览。
struct DashTheme: Identifiable {
    let id: String
    let name: String
    let bg: UInt
    let card: UInt
    let card2: UInt
    let border: UInt
    let accent: UInt
    let blue: UInt
    let text: UInt
    let text2: UInt
    let text3: UInt

    var bgColor: Color { Color(hex: bg) }
    var cardColor: Color { Color(hex: card) }
    var card2Color: Color { Color(hex: card2) }
    var borderColor: Color { Color(hex: border) }
    var accentColor: Color { Color(hex: accent) }
    var blueColor: Color { Color(hex: blue) }
    var textColor: Color { Color(hex: text) }
    var text2Color: Color { Color(hex: text2) }
    var text3Color: Color { Color(hex: text3) }

    var red: Color { Color(hex: 0xFF6B6B) }
    var yellow: Color { Color(hex: 0xFFD93D) }
}

enum DashThemes {
    static let all: [DashTheme] = [
        DashTheme(id: "neon", name: "霓虹绿",
                  bg: 0x08080F, card: 0x111827, card2: 0x1A1F35, border: 0x1E293B,
                  accent: 0x00D4AA, blue: 0x4DABF7,
                  text: 0xE2E8F0, text2: 0x94A3B8, text3: 0x475569),
        DashTheme(id: "ice", name: "冰蓝",
                  bg: 0x040A12, card: 0x0C1929, card2: 0x12263A, border: 0x1B3450,
                  accent: 0x38BDF8, blue: 0x6366F1,
                  text: 0xE6F1FF, text2: 0x93B4D1, text3: 0x4A6A8A),
        DashTheme(id: "ember", name: "橙焰",
                  bg: 0x110806, card: 0x1D100B, card2: 0x2A1710, border: 0x3B2118,
                  accent: 0xFF7A3C, blue: 0xFFC15A,
                  text: 0xFFEDE3, text2: 0xD0A493, text3: 0x7A5748),
        DashTheme(id: "violet", name: "紫电",
                  bg: 0x0A0614, card: 0x160F2A, card2: 0x21163C, border: 0x2E2050,
                  accent: 0xA78BFA, blue: 0xF472B6,
                  text: 0xF1EAFF, text2: 0xB8A6D9, text3: 0x6B5A8E),
        DashTheme(id: "mono", name: "极简黑白",
                  bg: 0x000000, card: 0x0D0D0D, card2: 0x181818, border: 0x262626,
                  accent: 0xE5E7EB, blue: 0x9CA3AF,
                  text: 0xFFFFFF, text2: 0xA3A3A3, text3: 0x525252)
    ]

    static func theme(_ id: String) -> DashTheme {
        all.first { $0.id == id } ?? all[0]
    }
}
