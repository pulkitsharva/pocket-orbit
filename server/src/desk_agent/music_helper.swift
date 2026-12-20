import AppKit
import Dispatch
import Foundation

// Small read-only helper for now-playing metadata, artwork, and seeking.
// Uses the local MediaRemote framework; never launches or changes playback
// state except for the explicit "seek" command.

let mediaRemotePath = "/System/Library/PrivateFrameworks/MediaRemote.framework/MediaRemote"

func symbol<T>(_ handle: UnsafeMutableRawPointer, _ name: String, as type: T.Type) -> T? {
    guard let pointer = dlsym(handle, name) else { return nil }
    return unsafeBitCast(pointer, to: T.self)
}

func musicPID() -> Int32? {
    let apps = NSRunningApplication.runningApplications(withBundleIdentifier: "com.apple.Music")
    return apps.first?.processIdentifier
}

func nowPlayingPID(_ handle: UnsafeMutableRawPointer) -> Int32? {
    typealias Fn = @convention(c) (DispatchQueue, @escaping @convention(block) (Int32) -> Void) -> Void
    guard let fn = symbol(handle, "MRMediaRemoteGetNowPlayingApplicationPID", as: Fn.self) else { return nil }
    let semaphore = DispatchSemaphore(value: 0)
    var pid: Int32 = -1
    fn(DispatchQueue.global(qos: .userInitiated)) { value in
        pid = value
        semaphore.signal()
    }
    if semaphore.wait(timeout: .now() + 2) == .timedOut { return nil }
    return pid
}

func nowPlayingIsPlaying(_ handle: UnsafeMutableRawPointer) -> Bool? {
    typealias Fn = @convention(c) (DispatchQueue, @escaping @convention(block) (Bool) -> Void) -> Void
    guard let fn = symbol(handle, "MRMediaRemoteGetNowPlayingApplicationIsPlaying", as: Fn.self) else { return nil }
    let semaphore = DispatchSemaphore(value: 0)
    var value = false
    fn(DispatchQueue.global(qos: .userInitiated)) { playing in
        value = playing
        semaphore.signal()
    }
    if semaphore.wait(timeout: .now() + 2) == .timedOut { return nil }
    return value
}

func nowPlayingInfo(_ handle: UnsafeMutableRawPointer) -> [String: Any]? {
    typealias Fn = @convention(c) (DispatchQueue, @escaping @convention(block) (CFDictionary?) -> Void) -> Void
    guard let fn = symbol(handle, "MRMediaRemoteGetNowPlayingInfo", as: Fn.self) else { return nil }
    let semaphore = DispatchSemaphore(value: 0)
    var info: [String: Any]?
    fn(DispatchQueue.global(qos: .userInitiated)) { dictionary in
        info = dictionary as? [String: Any]
        semaphore.signal()
    }
    if semaphore.wait(timeout: .now() + 2) == .timedOut { return nil }
    return info
}

func printJSON(_ object: [String: Any]) {
    if let data = try? JSONSerialization.data(withJSONObject: object, options: []),
       let text = String(data: data, encoding: .utf8) {
        print(text)
    } else {
        print("{\"state\":\"unavailable\"}")
    }
}

func artworkDigest(_ data: Data) -> String {
    var hash: UInt64 = 14695981039346656037
    for byte in data {
        hash ^= UInt64(byte)
        hash = hash &* 1099511628211
    }
    return String(format: "%016llx", hash)
}

func deliver(_ timestamp: Any?, elapsed: Double) -> Double {
    guard let date = timestamp as? Date else { return elapsed }
    return elapsed + max(0, Date().timeIntervalSince(date))
}

func run() -> Int32 {
    let args = CommandLine.arguments
    guard let handle = dlopen(mediaRemotePath, RTLD_NOW) else {
        printJSON(["state": "unavailable"])
        return 0
    }
    guard args.count >= 2 else {
        printJSON(["state": "unavailable"])
        return 2
    }
    if args[1] == "seek" {
        guard args.count == 3, let position = Double(args[2]), position.isFinite, position >= 0 else {
            printJSON(["ok": false, "error": "invalid_position"])
            return 2
        }
        guard let music = musicPID(), let current = nowPlayingPID(handle), current == music else {
            printJSON(["ok": false, "error": "not_music"])
            return 0
        }
        typealias SeekFn = @convention(c) (Double) -> Void
        guard let seek = symbol(handle, "MRMediaRemoteSetElapsedTime", as: SeekFn.self) else {
            printJSON(["ok": false, "error": "unsupported"])
            return 0
        }
        seek(position)
        printJSON(["ok": true])
        return 0
    }
    if args[1] != "nowplaying" {
        printJSON(["state": "unavailable"])
        return 2
    }
    var artworkOut: String?
    if let index = args.firstIndex(of: "--artwork-out"), index + 1 < args.count {
        artworkOut = args[index + 1]
    }
    guard let music = musicPID(), let pid = nowPlayingPID(handle), pid != 0, pid == music else {
        printJSON(["state": "stopped", "playing": false])
        return 0
    }
    let playing = nowPlayingIsPlaying(handle) ?? false
    guard let info = nowPlayingInfo(handle) else {
        printJSON(["state": playing ? "playing" : "stopped", "playing": playing])
        return 0
    }
    func string(_ key: String) -> String {
        if let value = info[key] as? String { return value }
        return ""
    }
    let title = string("kMRMediaRemoteNowPlayingInfoTitle")
    let artist = string("kMRMediaRemoteNowPlayingInfoArtist")
    let album = string("kMRMediaRemoteNowPlayingInfoAlbum")
    let duration = (info["kMRMediaRemoteNowPlayingInfoDuration"] as? NSNumber)?.doubleValue ?? 0
    let elapsedValue = (info["kMRMediaRemoteNowPlayingInfoElapsedTime"] as? NSNumber)?.doubleValue ?? 0
    let rate = (info["kMRMediaRemoteNowPlayingInfoPlaybackRate"] as? NSNumber)?.doubleValue ?? (playing ? 1 : 0)
    let timestamp = info["kMRMediaRemoteNowPlayingInfoTimestamp"]
    var elapsed = deliver(timestamp, elapsed: elapsedValue)
    if playing && rate <= 0 { elapsed = elapsedValue }
    if duration > 0 { elapsed = min(max(elapsed, 0), duration) }
    var supportsSeeking = true
    if let value = info["kMRMediaRemoteNowPlayingInfoSupportsSeeking"] as? NSNumber {
        supportsSeeking = value.boolValue
    }
    let unique: String
    if let number = info["kMRMediaRemoteNowPlayingInfoUniqueIdentifier"] as? NSNumber {
        unique = number.stringValue
    } else {
        unique = string("kMRMediaRemoteNowPlayingInfoUniqueIdentifier")
    }
    let artworkData = info["kMRMediaRemoteNowPlayingInfoArtworkData"] as? Data
    let artworkAvailable = artworkData.map { !$0.isEmpty } ?? false
    let artworkHash = artworkAvailable ? artworkDigest(artworkData!) : ""
    var artworkSaved = false
    var artworkMime = ""
    if let path = artworkOut, let data = artworkData, !data.isEmpty {
        let bytes = [UInt8](data.prefix(4))
        if bytes.count >= 3 && bytes[0] == 0xFF && bytes[1] == 0xD8 {
            artworkMime = "image/jpeg"
        } else if bytes.count >= 4 && bytes[0] == 0x89 && bytes[1] == 0x50 && bytes[2] == 0x4E && bytes[3] == 0x47 {
            artworkMime = "image/png"
        } else {
            artworkMime = "application/octet-stream"
        }
        do {
            try data.write(to: URL(fileURLWithPath: path), options: [.atomic])
            artworkSaved = true
        } catch {
            artworkSaved = false
        }
    }
    var result: [String: Any] = [
        "state": playing ? "playing" : "paused",
        "playing": playing,
        "title": title,
        "artist": artist,
        "album": album,
        "duration": duration,
        "elapsed": elapsed,
        "rate": rate,
        "can_seek": supportsSeeking && duration > 0,
        "unique_id": unique,
        "artwork_available": artworkAvailable,
        "artwork_digest": artworkAvailable ? artworkHash : NSNull(),
        "artwork_saved": artworkSaved,
    ]
    if artworkSaved { result["artwork_mime"] = artworkMime }
    printJSON(result)
    return 0
}

exit(run())
