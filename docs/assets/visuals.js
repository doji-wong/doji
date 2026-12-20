// Custom architectural and conceptual SVG illustrations for Doji Docs.
window.VISUALS = {
  'platform-map': () => `
    <svg class="ill" viewBox="0 0 640 240" role="img" aria-label="One Python core serving Omarchy Linux, macOS 14+, and Windows in progress">
      <!-- Top three OS cards -->
      <rect x="16" y="16" width="188" height="92" rx="16" fill="#fff" stroke="#d2d2d7" stroke-width="1.2"/>
      <circle cx="34" cy="38" r="5.5" fill="#408FF4"/>
      <text x="45" y="42" font-size="13" font-weight="600" fill="#1d1d1f">Omarchy Linux</text>
      <text x="32" y="66" font-size="12" fill="#6e6e73">Hyprland · Quickshell QML</text>
      <text x="32" y="84" font-size="12" fill="#6e6e73">grim · AT-SPI · btrfs reflinks</text>
      <rect x="148" y="28" width="46" height="20" rx="10" fill="#e8f2fe"/>
      <text x="171" y="42" font-size="10.5" font-weight="600" fill="#2573d9" text-anchor="middle">Ready</text>

      <rect x="226" y="16" width="188" height="92" rx="16" fill="#fff" stroke="#d2d2d7" stroke-width="1.2"/>
      <circle cx="248" cy="38" r="6" fill="#408FF4"/>
      <text x="262" y="42" font-size="14" font-weight="600" fill="#1d1d1f">macOS 14+</text>
      <text x="242" y="66" font-size="12" fill="#6e6e73">SwiftUI · ScreenCaptureKit</text>
      <text x="242" y="84" font-size="12" fill="#6e6e73">CGEvent · APFS · Keychain</text>
      <rect x="342" y="28" width="60" height="20" rx="10" fill="#e8f2fe"/>
      <text x="372" y="42" font-size="10.5" font-weight="600" fill="#2573d9" text-anchor="middle">Ready</text>

      <rect x="436" y="16" width="188" height="92" rx="16" fill="#fff" stroke="#d2d2d7" stroke-width="1.2" stroke-dasharray="5 4"/>
      <circle cx="458" cy="38" r="6" fill="#aeaeb2"/>
      <text x="472" y="42" font-size="14" font-weight="600" fill="#6e6e73">Windows</text>
      <text x="452" y="66" font-size="12" fill="#8e8e93">Native desktop bridge</text>
      <text x="452" y="84" font-size="12" fill="#8e8e93">UI Automation · planned</text>
      <rect x="536" y="28" width="76" height="20" rx="10" fill="#f0f0f3"/>
      <text x="574" y="42" font-size="10.5" font-weight="600" fill="#6e6e73" text-anchor="middle">In progress</text>

      <!-- Connecting flow lines -->
      <path d="M110 108v26c0 10 8 16 18 16h192" fill="none" stroke="#408FF4" stroke-width="1.6" stroke-dasharray="4 4" class="a-dash"/>
      <path d="M320 108v42" fill="none" stroke="#408FF4" stroke-width="1.6" stroke-dasharray="4 4" class="a-dash"/>
      <path d="M530 108v26c0 10-8 16-18 16H320" fill="none" stroke="#c7c7cc" stroke-width="1.4" stroke-dasharray="4 4"/>

      <!-- Shared core box -->
      <rect x="92" y="156" width="456" height="68" rx="18" fill="#1d1d1f"/>
      <text x="320" y="185" font-size="15" font-weight="600" fill="#fff" text-anchor="middle">Shared Python Core (doji_linux)</text>
      <text x="320" y="206" font-size="12" fill="#a1a1a6" text-anchor="middle">HTTP/SSE :4747 · Classifier · Gate · Guard · Private Mode · File Undo · MCP · Skills</text>
    </svg>`,

  'architecture-flow': () => `
    <svg class="ill" viewBox="0 0 640 276" role="img" aria-label="Request flow from companion UI through localhost daemon, engines, safety gate, and OS desktop bridge">
      <!-- Row 1: Entry -->
      <rect x="16" y="18" width="164" height="72" rx="16" fill="#fff" stroke="#408FF4" stroke-width="1.6"/>
      <text x="98" y="46" font-size="13.5" font-weight="600" fill="#1d1d1f" text-anchor="middle">Companion UI</text>
      <text x="98" y="65" font-size="11.5" fill="#6e6e73" text-anchor="middle">QML or SwiftUI · Hotkeys</text>
      <text x="98" y="80" font-size="11" fill="#408FF4" text-anchor="middle">Dog · Pill · Whisper</text>

      <path d="M180 54h38" fill="none" stroke="#408FF4" stroke-width="1.8" stroke-dasharray="4 4" class="a-dash"/>
      <path d="M213 49l6 5-6 5" fill="none" stroke="#408FF4" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>

      <rect x="222" y="18" width="196" height="72" rx="16" fill="#1d1d1f"/>
      <text x="320" y="45" font-size="13.5" font-weight="600" fill="#fff" text-anchor="middle">Daemon (127.0.0.1:4747)</text>
      <text x="320" y="64" font-size="11.5" fill="#a1a1a6" text-anchor="middle">HTTP + SSE · 256-bit key</text>
      <text x="320" y="79" font-size="11" fill="#7bb8ff" text-anchor="middle">server.py · agent/service.py</text>

      <path d="M418 54h38" fill="none" stroke="#408FF4" stroke-width="1.8" stroke-dasharray="4 4" class="a-dash"/>
      <path d="M451 49l6 5-6 5" fill="none" stroke="#408FF4" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>

      <rect x="460" y="18" width="164" height="72" rx="16" fill="#fff" stroke="#d2d2d7" stroke-width="1.2"/>
      <text x="542" y="45" font-size="13.5" font-weight="600" fill="#1d1d1f" text-anchor="middle">Brain / Engine</text>
      <text x="542" y="64" font-size="11.5" fill="#6e6e73" text-anchor="middle">Instant · Fast · CLI · API</text>
      <text x="542" y="79" font-size="11" fill="#6e6e73" text-anchor="middle">MCP &amp; plan_router.py</text>

      <!-- Down arrow from Brain to Safety -->
      <path d="M542 90v32c0 8-6 14-14 14H320" fill="none" stroke="#408FF4" stroke-width="1.6" stroke-dasharray="4 4" class="a-dash"/>
      <path d="M320 136v14" fill="none" stroke="#408FF4" stroke-width="1.8"/>
      <path d="M315 145l5 6 5-6" fill="none" stroke="#408FF4" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>

      <!-- Row 2: Gate & Guard -->
      <rect x="82" y="154" width="476" height="46" rx="14" fill="#e8f2fe" stroke="#408FF4" stroke-width="1.3"/>
      <text x="320" y="175" font-size="13" font-weight="600" fill="#1d1d1f" text-anchor="middle">Safety Layer: Run Gate · Private Mode · Action Guard · File Undo</text>
      <text x="320" y="191" font-size="11" fill="#2573d9" text-anchor="middle">Every desktop click, key, and command checks Stop, user hands, app scope, and confirmation rules</text>

      <!-- Down arrow to OS bridge -->
      <path d="M320 200v16" fill="none" stroke="#1d1d1f" stroke-width="1.6"/>
      <path d="M315 211l5 6 5-6" fill="none" stroke="#1d1d1f" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/>

      <!-- Row 3: OS Bridge -->
      <rect x="82" y="220" width="228" height="42" rx="12" fill="#fff" stroke="#d2d2d7" stroke-width="1.2"/>
      <text x="196" y="239" font-size="12.5" font-weight="600" fill="#1d1d1f" text-anchor="middle">Linux Bridge (doji_linux/linux/)</text>
      <text x="196" y="254" font-size="11" fill="#6e6e73" text-anchor="middle">hyprctl · virtual pointer/kbd · grim · evdev</text>

      <rect x="330" y="220" width="228" height="42" rx="12" fill="#fff" stroke="#d2d2d7" stroke-width="1.2"/>
      <text x="444" y="239" font-size="12.5" font-weight="600" fill="#1d1d1f" text-anchor="middle">macOS Bridge (doji_linux/mac/)</text>
      <text x="444" y="254" font-size="11" fill="#6e6e73" text-anchor="middle">app_line.py -> Doji.app Swift helpers</text>
    </svg>`,

  'tier-routing': () => `
    <svg class="ill" viewBox="0 0 640 220" role="img" aria-label="Classifier sorting every request into instant, answer, quick, or task tier">
      <rect x="16" y="82" width="128" height="56" rx="14" fill="#1d1d1f"/>
      <text x="80" y="106" font-size="13" font-weight="600" fill="#fff" text-anchor="middle">Request</text>
      <text x="80" y="123" font-size="11" fill="#a1a1a6" text-anchor="middle">classifier.py (~0.3 ms)</text>

      <!-- Four branches -->
      <path d="M144 110c28 0 28-78 58-78" fill="none" stroke="#408FF4" stroke-width="1.6"/>
      <path d="M144 110c28 0 28-26 58-26" fill="none" stroke="#8e8e93" stroke-width="1.4"/>
      <path d="M144 110c28 0 28 26 58 26" fill="none" stroke="#8e8e93" stroke-width="1.4"/>
      <path d="M144 110c28 0 28 78 58 78" fill="none" stroke="#1d1d1f" stroke-width="1.6"/>

      <!-- Tier 1: instant -->
      <rect x="206" y="10" width="418" height="42" rx="12" fill="#e8f2fe" stroke="#408FF4" stroke-width="1.2"/>
      <text x="224" y="35" font-size="13" font-weight="700" fill="#2573d9">instant</text>
      <text x="292" y="35" font-size="12" fill="#1d1d1f">No AI call · ~0.3 ms · "volume down", "scroll up", "open firefox"</text>

      <!-- Tier 2: answer -->
      <rect x="206" y="62" width="418" height="42" rx="12" fill="#fff" stroke="#d2d2d7" stroke-width="1.2"/>
      <text x="224" y="87" font-size="13" font-weight="700" fill="#1d1d1f">answer</text>
      <text x="292" y="87" font-size="12" fill="#6e6e73">No desktop snapshot · fresh session · plain questions</text>

      <!-- Tier 3: quick -->
      <rect x="206" y="114" width="418" height="42" rx="12" fill="#fff" stroke="#d2d2d7" stroke-width="1.2"/>
      <text x="224" y="139" font-size="13" font-weight="700" fill="#1d1d1f">quick</text>
      <text x="292" y="139" font-size="12" fill="#6e6e73">Window list + screenshot when visual · fast engine or quick model</text>

      <!-- Tier 4: task -->
      <rect x="206" y="166" width="418" height="42" rx="12" fill="#fff" stroke="#1d1d1f" stroke-width="1.4"/>
      <text x="224" y="191" font-size="13" font-weight="700" fill="#1d1d1f">task</text>
      <text x="292" y="191" font-size="12" fill="#1d1d1f">Full snapshot · plan and verify · resumed session · file Undo</text>
    </svg>`,

  'safety-pipeline': () => `
    <svg class="ill" viewBox="0 0 640 168" role="img" aria-label="Four-stage safety pipeline: Run Gate, Private Mode, Action Guard, and File Undo">
      <!-- Stage 1 -->
      <rect x="14" y="24" width="138" height="118" rx="16" fill="#fff" stroke="#408FF4" stroke-width="1.6"/>
      <text x="28" y="48" font-size="11" font-weight="700" fill="#408FF4">1 · RUN GATE</text>
      <text x="28" y="68" font-size="13.5" font-weight="600" fill="#1d1d1f">Stop &amp; Hands</text>
      <text x="28" y="89" font-size="11.5" fill="#6e6e73">Escape twice halts</text>
      <text x="28" y="105" font-size="11.5" fill="#6e6e73">User input pauses</text>
      <text x="28" y="121" font-size="11.5" fill="#6e6e73">Guide locks clicks</text>

      <path d="M152 83h20" fill="none" stroke="#408FF4" stroke-width="1.8" stroke-dasharray="3 3" class="a-dash"/>
      <path d="M167 78l5 5-5 5" fill="none" stroke="#408FF4" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>

      <!-- Stage 2 -->
      <rect x="174" y="24" width="138" height="118" rx="16" fill="#fff" stroke="#d2d2d7" stroke-width="1.2"/>
      <text x="188" y="48" font-size="11" font-weight="700" fill="#6e6e73">2 · PRIVACY</text>
      <text x="188" y="68" font-size="13.5" font-weight="600" fill="#1d1d1f">Private Mode</text>
      <text x="188" y="89" font-size="11.5" fill="#6e6e73">One app only</text>
      <text x="188" y="105" font-size="11.5" fill="#6e6e73">Other windows black</text>
      <text x="188" y="121" font-size="11.5" fill="#6e6e73">Clipboard hidden</text>

      <path d="M312 83h20" fill="none" stroke="#408FF4" stroke-width="1.8" stroke-dasharray="3 3" class="a-dash"/>
      <path d="M327 78l5 5-5 5" fill="none" stroke="#408FF4" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>

      <!-- Stage 3 -->
      <rect x="334" y="24" width="138" height="118" rx="16" fill="#fff" stroke="#d2d2d7" stroke-width="1.2"/>
      <text x="348" y="48" font-size="11" font-weight="700" fill="#6e6e73">3 · GUARD</text>
      <text x="348" y="68" font-size="13.5" font-weight="600" fill="#1d1d1f">Ask or Refuse</text>
      <text x="348" y="89" font-size="11.5" fill="#6e6e73">Send, buy, delete</text>
      <text x="348" y="105" font-size="11.5" fill="#6e6e73">sudo &amp; credentials</text>
      <text x="348" y="121" font-size="11.5" fill="#6e6e73">Password prompts</text>

      <path d="M472 83h20" fill="none" stroke="#408FF4" stroke-width="1.8" stroke-dasharray="3 3" class="a-dash"/>
      <path d="M487 78l5 5-5 5" fill="none" stroke="#408FF4" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>

      <!-- Stage 4 -->
      <rect x="494" y="24" width="132" height="118" rx="16" fill="#1d1d1f"/>
      <text x="508" y="48" font-size="11" font-weight="700" fill="#7bb8ff">4 · RECOVERY</text>
      <text x="508" y="68" font-size="13.5" font-weight="600" fill="#fff">File Undo</text>
      <text x="508" y="89" font-size="11.5" fill="#a1a1a6">Instant CoW clones</text>
      <text x="508" y="105" font-size="11.5" fill="#a1a1a6">Kept for 7 days</text>
      <text x="508" y="121" font-size="11.5" fill="#a1a1a6">Ctrl/Cmd + Z reverts</text>
    </svg>`,
}
