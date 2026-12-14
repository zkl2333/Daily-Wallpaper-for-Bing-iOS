import CoreGraphics
import Foundation

enum AppInfo {
    static let displayName = "Daily Wallpaper for Bing"
    static let version = "1.0.0"
    static let githubRepoUrl = "https://github.com/biner6-coder/Daily-Wallpaper-for-Bing-iOS"
    static let privacyPolicyUrl = "https://github.com/biner6-coder/Daily-Wallpaper-for-Bing-iOS/blob/main/PRIVACY.md"
    static let sharedSuiteName = "group.com.zkl2333.dailywallpaper"
}

/// Four hardware-tailored export & preview aspect ratios covering iPhone, iPhone Duo (Folded & Unfolded), and iPad.
enum IosDeviceCanvasMode: String, Codable, CaseIterable, Identifiable {
    case iphoneStandard = "iPhoneStandard"
    case iphoneDuoCover = "iPhoneDuoCover"
    case iphoneDuoInner = "iPhoneDuoInner"
    case ipadPro4K = "iPadPro4K"

    var id: String { rawValue }

    /// Exact target pixel dimensions for crisp point-to-point wallpaper export.
    var targetPixelSize: CGSize {
        switch self {
        case .iphoneStandard:
            // Super Retina XDR 19.5:9 portrait
            return CGSize(width: 1290, height: 2796)
        case .iphoneDuoCover:
            // iPhone Duo 5.4" outer cover screen (1398 x 2034, ~10:14.5)
            return CGSize(width: 1398, height: 2034)
        case .iphoneDuoInner:
            // iPhone Duo 7.6" unfolded inner display (2670 x 1878 landscape / 14.2:10 wide canvas)
            return CGSize(width: 2670, height: 1878)
        case .ipadPro4K:
            // Full 4K UHD widescreen (3840 x 2160) for crisp iPad rotation
            return CGSize(width: 3840, height: 2160)
        }
    }

    var previewAspectRatio: CGFloat {
        let sz = targetPixelSize
        return sz.width / sz.height
    }

    /// Whether this canvas benefits from downloading the 4K UHD landscape master rather than 1080x1920 portrait.
    var prefers4KMaster: Bool {
        switch self {
        case .iphoneStandard, .iphoneDuoCover:
            return false
        case .iphoneDuoInner, .ipadPro4K:
            return true
        }
    }

    func titleKey() -> String {
        switch self {
        case .iphoneStandard: return "CanvasIphoneTitle"
        case .iphoneDuoCover: return "CanvasDuoCoverTitle"
        case .iphoneDuoInner: return "CanvasDuoInnerTitle"
        case .ipadPro4K: return "CanvasIpadTitle"
        }
    }

    func descKey() -> String {
        switch self {
        case .iphoneStandard: return "CanvasIphoneDesc"
        case .iphoneDuoCover: return "CanvasDuoCoverDesc"
        case .iphoneDuoInner: return "CanvasDuoInnerDesc"
        case .ipadPro4K: return "CanvasIpadDesc"
        }
    }

    static func detectDefault(isPadIdiom: Bool, widthPts: CGFloat, heightPts: CGFloat) -> IosDeviceCanvasMode {
        let minSide = max(1.0, min(widthPts, heightPts))
        let maxSide = max(widthPts, heightPts)
        let ratio = maxSide / minSide

        // iPhone Duo unfolded inner screen (~7.6", ~1.42 aspect, minSide >= 620pt)
        if minSide >= 600 && ratio < 1.48 && !isPadIdiom {
            return .iphoneDuoInner
        }
        // iPad
        if isPadIdiom || minSide >= 700 {
            return .ipadPro4K
        }
        // iPhone Duo folded outer cover screen (~5.4", ~1.45 aspect vs standard iPhone ~2.16)
        if ratio < 1.65 {
            return .iphoneDuoCover
        }
        return .iphoneStandard
    }
}

enum AppThemeMode: String, Codable, CaseIterable, Identifiable {
    case system = "System"
    case light = "Light"
    case dark = "Dark"

    var id: String { rawValue }
}

struct AppSettings: Codable, Equatable {
    var canvasMode: IosDeviceCanvasMode = .iphoneStandard
    var canvasModeInitialized: Bool = false
    var region: String = "zh-CN"
    var language: String = AppSettings.detectSystemLanguage()
    var theme: AppThemeMode = .system
    var autoCleanupEnabled: Bool = true
    var retentionDays: Int = 30

    static func detectSystemLanguage() -> String {
        let preferred = Locale.preferredLanguages.first ?? "zh-CN"
        let lower = preferred.lowercased()
        if lower.contains("zh-hant") || lower.hasPrefix("zh-tw") || lower.hasPrefix("zh-hk") || lower.hasPrefix("zh-mo") {
            return "zh-TW"
        }
        if lower.hasPrefix("zh") { return "zh-CN" }
        if lower.hasPrefix("ja") { return "ja-JP" }
        if lower.hasPrefix("ko") { return "ko-KR" }
        if lower.hasPrefix("en") { return "en-US" }
        return "zh-CN"
    }

    mutating func normalize() {
        if region.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            region = "zh-CN"
        }
        let validLangs = ["zh-CN", "zh-TW", "en-US", "ja-JP", "ko-KR"]
        if !validLangs.contains(language) {
            language = AppSettings.detectSystemLanguage()
        }
        retentionDays = min(max(retentionDays, 3), 365)
    }
}

struct WallpaperItem: Codable, Identifiable, Equatable, Hashable {
    var id: String
    var date: String
    var title: String
    var copyright: String
    var copyrightLink: String
    var region: String
    var urlBase: String
    var urlPortrait: String
    var url1080P: String
    var url4K: String
    var isFavorite: Bool = false
    var cachedPortraitName: String? = nil
    var cached4KName: String? = nil
    var fetchedAt: Date = Date()

    func displayTitle(language: String, fallback: String) -> String {
        if !title.isEmpty {
            return language == "zh-TW" ? ChineseConverter.toTraditional(title) : title
        }
        return date.isEmpty ? fallback : "\(fallback) (\(date))"
    }

    func displayCopyright(language: String) -> String {
        if copyright.isEmpty { return "" }
        return language == "zh-TW" ? ChineseConverter.toTraditional(copyright) : copyright
    }

    func preferredRemoteURL(for mode: IosDeviceCanvasMode) -> String {
        mode.prefers4KMaster ? url4K : urlPortrait
    }

    func extractAssetKey() -> String? {
        guard !urlBase.isEmpty, let range = urlBase.range(of: "OHR.", options: .caseInsensitive) else {
            return nil
        }
        let tail = String(urlBase[range.lowerBound...])
        if let uIdx = tail.firstIndex(of: "_") {
            return String(tail[..<uIdx])
        }
        if let aIdx = tail.firstIndex(of: "&") {
            return String(tail[..<aIdx])
        }
        return tail
    }
}

struct StudioAdjustments: Equatable {
    var canvasMode: IosDeviceCanvasMode = .iphoneStandard
    /// -1.0 (left) ... 0.0 (center) ... +1.0 (right)
    var horizontalPan: Double = 0.0
    /// 0.0 ... 28.0 CoreImage Gaussian blur radius
    var blurRadius: Double = 0.0
    /// 0.0 ... 0.55 black contrast overlay alpha
    var dimAmount: Double = 0.0
}

enum PreviewOverlayMode: String, CaseIterable, Identifiable {
    case clean
    case lockScreen
    case homeScreen

    var id: String { rawValue }
}

struct RegionOption: Identifiable, Hashable {
    let code: String
    let zhCN: String
    let zhTW: String
    let enUS: String
    let jaJP: String
    let koKR: String

    var id: String { code }

    func displayName(for language: String) -> String {
        let name: String
        switch language {
        case "zh-TW": name = zhTW
        case "en-US": name = enUS
        case "ja-JP": name = jaJP
        case "ko-KR": name = koKR
        default: name = zhCN
        }
        return "\(name) (\(code))"
    }

    static let supported: [RegionOption] = [
        RegionOption(code: "zh-CN", zhCN: "中国大陆", zhTW: "中國大陸", enUS: "China Mainland", jaJP: "中国本土", koKR: "중국 본토"),
        RegionOption(code: "zh-HK", zhCN: "中国香港", zhTW: "中國香港", enUS: "Hong Kong", jaJP: "香港", koKR: "홍콩"),
        RegionOption(code: "zh-TW", zhCN: "中国台湾", zhTW: "中國台灣", enUS: "Taiwan", jaJP: "台湾", koKR: "대만"),
        RegionOption(code: "en-US", zhCN: "美国", zhTW: "美國", enUS: "United States", jaJP: "アメリカ", koKR: "미국"),
        RegionOption(code: "ja-JP", zhCN: "日本", zhTW: "日本", enUS: "Japan", jaJP: "日本", koKR: "일본"),
        RegionOption(code: "ko-KR", zhCN: "韩国", zhTW: "韓國", enUS: "South Korea", jaJP: "韓国", koKR: "대한민국"),
        RegionOption(code: "en-GB", zhCN: "英国", zhTW: "英國", enUS: "United Kingdom", jaJP: "イギリス", koKR: "영국"),
        RegionOption(code: "de-DE", zhCN: "德国", zhTW: "德國", enUS: "Germany", jaJP: "ドイツ", koKR: "독일"),
        RegionOption(code: "fr-FR", zhCN: "法国", zhTW: "法國", enUS: "France", jaJP: "フランス", koKR: "프랑스"),
        RegionOption(code: "en-CA", zhCN: "加拿大", zhTW: "加拿大", enUS: "Canada", jaJP: "カナダ", koKR: "캐나다"),
        RegionOption(code: "en-AU", zhCN: "澳大利亚", zhTW: "澳洲", enUS: "Australia", jaJP: "オーストラリア", koKR: "호주"),
        RegionOption(code: "es-ES", zhCN: "西班牙", zhTW: "西班牙", enUS: "Spain", jaJP: "スペイン", koKR: "스페인"),
        RegionOption(code: "it-IT", zhCN: "意大利", zhTW: "義大利", enUS: "Italy", jaJP: "イタリア", koKR: "이탈리아"),
        RegionOption(code: "pt-BR", zhCN: "巴西", zhTW: "巴西", enUS: "Brazil", jaJP: "ブラジル", koKR: "브라질"),
        RegionOption(code: "en-IN", zhCN: "印度", zhTW: "印度", enUS: "India", jaJP: "インド", koKR: "인도"),
        RegionOption(code: "en-WW", zhCN: "全球/国际", zhTW: "全球/國際", enUS: "Global / International", jaJP: "グローバル", koKR: "글로벌")
    ]
}

enum ChineseConverter {
    static func toTraditional(_ text: String) -> String {
        guard !text.isEmpty else { return text }
        let mutable = NSMutableString(string: text) as CFMutableString
        CFStringTransform(mutable, nil, "Hans-Hant" as CFString, false)
        return mutable as String
    }

    static func containsChinese(_ text: String) -> Bool {
        for scalar in text.unicodeScalars {
            if scalar.value >= 0x4E00 && scalar.value <= 0x9FFF {
                return true
            }
        }
        return false
    }

    static func containsCjkOrKanaOrHangul(_ text: String) -> Bool {
        for scalar in text.unicodeScalars {
            let v = scalar.value
            if (v >= 0x3000 && v <= 0x9FFF) || (v >= 0xAC00 && v <= 0xD7AF) || (v >= 0xFF01 && v <= 0xFF60) {
                return true
            }
        }
        return false
    }
}
