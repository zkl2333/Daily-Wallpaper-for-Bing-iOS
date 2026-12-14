import AppIntents
import Foundation
import UIKit
import UniformTypeIdentifiers

enum ShortcutCanvasPreset: String, AppEnum {
    case iphonePortrait
    case iphoneDuoCover
    case iphoneDuoUnfolded
    case ipad4K

    static var typeDisplayRepresentation: TypeDisplayRepresentation {
        TypeDisplayRepresentation(name: "Device Canvas")
    }

    static var caseDisplayRepresentations: [ShortcutCanvasPreset: DisplayRepresentation] {
        [
            .iphonePortrait: DisplayRepresentation(
                title: "Phone Portrait (1290×2796)",
                subtitle: "19.5:9 full-bleed portrait"
            ),
            .iphoneDuoCover: DisplayRepresentation(
                title: "Foldable Cover (1398×2034)",
                subtitle: "5.4-inch folded outer display ratio"
            ),
            .iphoneDuoUnfolded: DisplayRepresentation(
                title: "Foldable Unfolded (2670×1878)",
                subtitle: "7.6-inch 14.2:10 unfolded inner display"
            ),
            .ipad4K: DisplayRepresentation(
                title: "Tablet Full 4K UHD (3840×2160)",
                subtitle: "Crisp 4K widescreen for portrait & landscape"
            )
        ]
    }

    var canvasMode: IosDeviceCanvasMode {
        switch self {
        case .iphonePortrait: return .iphoneStandard
        case .iphoneDuoCover: return .iphoneDuoCover
        case .iphoneDuoUnfolded: return .iphoneDuoInner
        case .ipad4K: return .ipadPro4K
        }
    }
}

struct FetchDailyBingWallpaperIntent: AppIntent {
    static var title: LocalizedStringResource = "Get Today's Featured Wallpaper"

    static var description = IntentDescription(
        "Downloads today's UHD Bing wallpaper tailored to your device screen, ready to connect directly to the Set Wallpaper Photo action."
    )

    static var openAppWhenRun: Bool = false

    @Parameter(title: "Device Canvas", default: .iphonePortrait)
    var canvas: ShortcutCanvasPreset

    @Parameter(title: "Frosted Blur (Home Screen)", default: false)
    var frostedBlur: Bool

    func perform() async throws -> some IntentResult & ReturnsValue<IntentFile> {
        let settings = SharedStorage.loadSettings()
        let item = try await SharedBingService.shared.fetchToday(
            region: settings.region,
            uiLanguage: settings.language
        )
        _ = SharedStorage.upsertCatalog([item])

        let mode = canvas.canvasMode
        let masterImage = try await SharedBingService.shared.loadOrDownloadImage(
            for: item,
            prefer4K: mode.prefers4KMaster
        )

        let adjustments = StudioAdjustments(
            canvasMode: mode,
            horizontalPan: 0.0,
            blurRadius: frostedBlur ? 14.0 : 0.0,
            dimAmount: frostedBlur ? 0.16 : 0.0
        )

        let rendered = ImageStudioProcessor.renderWallpaper(
            source: masterImage,
            adjustments: adjustments,
            maxPreviewDimension: nil
        )

        guard let jpegData = rendered.jpegData(compressionQuality: 0.95) else {
            throw PhotoSaveError.encodingFailed
        }

        let file = IntentFile(
            data: jpegData,
            filename: "BingDaily_\(item.date)_\(mode.rawValue).jpg",
            type: .jpeg
        )
        return .result(value: file)
    }
}

struct DailyWallpaperShortcutsProvider: AppShortcutsProvider {
    static var appShortcuts: [AppShortcut] {
        AppShortcut(
            intent: FetchDailyBingWallpaperIntent(),
            phrases: [
                "Get today's wallpaper from \(.applicationName)",
                "Fetch daily wallpaper with \(.applicationName)"
            ],
            shortTitle: "Today's Wallpaper",
            systemImageName: "photo.on.rectangle.angled"
        )
    }
}
