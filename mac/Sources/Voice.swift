import AppKit
import AudioToolbox
import AVFoundation
import CoreMedia
import ScreenCaptureKit

/// The microphone, open only while the user talks to Doji. What it hears goes straight to the core and is kept nowhere.
/// (doji_linux/mac/microphone.py is the other end.)
final class Microphone: @unchecked Sendable {
    /// The number of the recording and a bit of sound: 16 kHz, one channel, 16 bits.
    var heard: (Int, Data) -> Void = { _, _ in }
    private static let most = 65.0   // the core ends a recording after a minute (linux/stt.py); this is for when it can't
    private let words: Words
    private let queue = DispatchQueue(label: "doji.microphone", qos: .userInteractive)
    private let opening = DispatchSemaphore(value: 1), lock = NSLock()
    private var recording: AudioQueueRef?, number = 0, ended = 0

    init(_ words: Words) { self.words = words }

    static var allowed: AVAuthorizationStatus { AVCaptureDevice.authorizationStatus(for: .audio) }
    /// macOS asks the user, the first time.
    static func ask() { AVCaptureDevice.requestAccess(for: .audio) { _ in } }

    func start(_ wanted: Int) throws {
        switch Self.allowed {
        case .authorized: break
        case .notDetermined: Self.ask(); throw No(words.t("mac.allowMicrophone"))
        default: throw No(words.t("mac.microphoneClosed"))
        }
        // An earlier try still hangs in macOS's sound service.
        guard opening.wait(timeout: .now() + 0.5) == .success else { throw No(words.t("mac.microphoneStuck")) }
        defer { opening.signal() }
        stop(wanted - 1)
        if over(wanted) { return }
        var format = AudioStreamBasicDescription(mSampleRate: 16000, mFormatID: kAudioFormatLinearPCM, mFormatFlags: kLinearPCMFormatFlagIsSignedInteger | kLinearPCMFormatFlagIsPacked,
                                                 mBytesPerPacket: 2, mFramesPerPacket: 1, mBytesPerFrame: 2, mChannelsPerFrame: 1, mBitsPerChannel: 16, mReserved: 0)
        var made: AudioQueueRef?
        let done = AudioQueueNewInputWithDispatchQueue(&made, &format, 0, queue) { [weak self] from, buffer, _, _, _ in
            if buffer.pointee.mAudioDataByteSize > 0 { self?.heard(wanted, Data(bytes: buffer.pointee.mAudioData, count: Int(buffer.pointee.mAudioDataByteSize))) }
            AudioQueueEnqueueBuffer(from, buffer, 0, nil)
        }
        guard done == noErr, let made else { throw No(words.t("mac.noMicrophone")) }
        for _ in 0..<6 {
            var buffer: AudioQueueBufferRef?
            if AudioQueueAllocateBuffer(made, 1024, &buffer) == noErr, let buffer { AudioQueueEnqueueBuffer(made, buffer, 0, nil) }   // 32 ms each
        }
        guard AudioQueueStart(made, nil) == noErr else { AudioQueueDispose(made, true); throw No(words.t("mac.noMicrophone")) }
        lock.lock()
        let late = wanted <= ended
        if !late { (recording, number) = (made, wanted) }
        lock.unlock()
        if late { AudioQueueDispose(made, true); return }
        DispatchQueue.global().asyncAfter(deadline: .now() + Self.most) { [weak self] in self?.stop(wanted) }
    }

    /// Ends this recording and every older one. The key may come up before the microphone is open.
    func stop(_ upTo: Int) {
        lock.lock()
        ended = max(ended, upTo)
        let old = number <= upTo ? recording : nil
        if old != nil { recording = nil }
        lock.unlock()
        if let old { AudioQueueStop(old, true); AudioQueueDispose(old, true) }
    }
    private func over(_ wanted: Int) -> Bool { lock.lock(); defer { lock.unlock() }; return wanted <= ended }

    /// The core has gone. The next one counts from one again.
    func forget() {
        stop(.max)
        lock.lock(); (number, ended) = (0, 0); lock.unlock()
    }
}

/// System or per-app desktop audio on macOS 14+ via ScreenCaptureKit, for CourseWatcher (doji_linux/mac/audio.py).
/// Streams 16 kHz mono signed 16-bit PCM over AppLine without needing BlackHole or any virtual audio driver.
final class SystemAudio: NSObject, SCStreamOutput, @unchecked Sendable {
    var heard: (Int, Data) -> Void = { _, _ in }
    private let queue = DispatchQueue(label: "doji.sysaudio", qos: .userInitiated)
    private let lock = NSLock()
    private var stream: SCStream?
    private var number = 0, ended = 0

    func start(_ wanted: Int, pid: pid_t = 0) throws {
        guard Allowed.pictures else { throw No("Screen Recording permission is required to capture system audio.") }
        stop(wanted - 1)
        if over(wanted) { return }

        final class Box: @unchecked Sendable { var content: SCShareableContent?; var error: Error? }
        let done = DispatchSemaphore(value: 0), box = Box()
        Task.detached {
            do { box.content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: false) }
            catch { box.error = error }
            done.signal()
        }
        guard done.wait(timeout: .now() + 3.0) == .success else { throw No("Timed out opening ScreenCaptureKit audio.") }
        if let err = box.error { throw err }
        guard let content = box.content, let display = content.displays.first else { throw No("No display available for system audio capture.") }

        let filter: SCContentFilter
        if pid > 0, let app = content.applications.first(where: { $0.processID == pid }) {
            filter = SCContentFilter(display: display, including: [app], exceptingWindows: [])
        } else {
            let ownPid = ProcessInfo.processInfo.processIdentifier
            let own = content.applications.filter { $0.processID == ownPid }
            filter = SCContentFilter(display: display, excludingApplications: own, exceptingWindows: [])
        }

        let cfg = SCStreamConfiguration()
        cfg.capturesAudio = true
        cfg.sampleRate = 16000
        cfg.channelCount = 1
        cfg.excludesCurrentProcessAudio = true
        cfg.width = 2
        cfg.height = 2
        cfg.minimumFrameInterval = CMTime(value: 1, timescale: 1)

        let made = SCStream(filter: filter, configuration: cfg, delegate: nil)
        try made.addStreamOutput(self, type: .audio, sampleHandlerQueue: queue)

        final class StartBox: @unchecked Sendable { var error: Error? }
        let startDone = DispatchSemaphore(value: 0), startBox = StartBox()
        made.startCapture { err in startBox.error = err; startDone.signal() }
        guard startDone.wait(timeout: .now() + 3.0) == .success else { throw No("Timed out starting system audio capture.") }
        if let err = startBox.error { throw err }

        lock.lock()
        let late = wanted <= ended
        if !late { (stream, number) = (made, wanted) }
        lock.unlock()
        if late { made.stopCapture { _ in } }
    }

    func stop(_ upTo: Int) {
        lock.lock()
        ended = max(ended, upTo)
        let old = number <= upTo ? stream : nil
        if old != nil { stream = nil }
        lock.unlock()
        old?.stopCapture { _ in }
    }

    func forget() {
        stop(.max)
        lock.lock(); (number, ended) = (0, 0); lock.unlock()
    }

    private func over(_ wanted: Int) -> Bool { lock.lock(); defer { lock.unlock() }; return wanted <= ended }

    func stream(_ stream: SCStream, didOutputSampleBuffer sampleBuffer: CMSampleBuffer, of type: SCStreamOutputType) {
        guard type == .audio, sampleBuffer.isValid else { return }
        lock.lock()
        let activeNumber = (self.stream === stream) ? self.number : 0
        lock.unlock()
        guard activeNumber > 0 else { return }
        guard let desc = CMSampleBufferGetFormatDescription(sampleBuffer),
              let asbd = CMAudioFormatDescriptionGetStreamBasicDescription(desc)?.pointee else { return }
        var blockBuffer: CMBlockBuffer?
        var abl = AudioBufferList(mNumberBuffers: 1, mBuffers: AudioBuffer(mNumberChannels: 1, mDataByteSize: 0, mData: nil))
        let status = CMSampleBufferGetAudioBufferListWithRetainedBlockBuffer(
            sampleBuffer,
            bufferListSizeNeededOut: nil,
            bufferListOut: &abl,
            bufferListSize: MemoryLayout<AudioBufferList>.size,
            blockBufferAllocator: nil,
            blockBufferMemoryAllocator: nil,
            flags: kCMSampleBufferFlag_AudioBufferList_Assure16ByteAlignment,
            blockBufferOut: &blockBuffer
        )
        guard status == noErr, let rawPtr = abl.mBuffers.mData, abl.mBuffers.mDataByteSize > 0 else { return }
        let byteCount = Int(abl.mBuffers.mDataByteSize)
        if (asbd.mFormatFlags & kAudioFormatFlagIsFloat) != 0 && asbd.mBitsPerChannel == 32 {
            let count = byteCount / MemoryLayout<Float>.size
            let floats = rawPtr.bindMemory(to: Float.self, capacity: count)
            var pcm = [Int16](repeating: 0, count: count)
            for i in 0..<count {
                let f = floats[i]
                guard f.isFinite else { continue }
                let clamped = max(-1.0, min(1.0, f))
                pcm[i] = Int16((clamped * 32767.0).rounded())
            }
            let out = pcm.withUnsafeBytes { Data($0) }
            if !out.isEmpty { heard(activeNumber, out) }
        } else if asbd.mBitsPerChannel == 16 {
            heard(activeNumber, Data(bytes: rawPtr, count: byteCount))
        }
    }
}

/// How loud the user talks, 0 to 1. On its own, because it changes fifteen times a second and only the dog follows it.
@MainActor final class Loudness: ObservableObject { @Published var level = 0.0 }

/// Doji's own small sounds. macOS plays them for the app, at the volume of sound effects and only if the user wants those. One at
/// a time goes out: a sound service that is stuck then costs the sounds and nothing else.
final class Chimes: @unchecked Sendable {
    private let queue = DispatchQueue(label: "doji.chimes", qos: .userInitiated)
    private let lock = NSLock()
    private var busy = false, last = -1.0
    private var known: [String: SystemSoundID] = [:]   // only used on the queue

    func play(_ path: String) {
        let now = ProcessInfo.processInfo.systemUptime
        lock.lock()
        let free = !busy && now - last > 0.04
        if free { busy = true; last = now }
        lock.unlock()
        guard free else { return }
        queue.async { [self] in
            var id = known[path] ?? 0
            if id == 0, AudioServicesCreateSystemSoundID(URL(fileURLWithPath: path) as CFURL, &id) == noErr { known[path] = id }
            if id != 0 { AudioServicesPlaySystemSound(id) }
            lock.lock(); busy = false; lock.unlock()
        }
    }
}
