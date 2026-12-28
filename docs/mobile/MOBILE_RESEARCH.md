# Mobile and wearable clients for a self-hosted agent: research notes

Date: 2026-12-28. Notes behind [MOBILE_DESIGN.md](MOBILE_DESIGN.md). Confidence: **H** = primary/official source read; **M** = secondary source, search summary, or a sound inference from a primary one; **L** = anecdote, estimate or unconfirmed. "Est." marks my own estimate or arithmetic.

## 0. The two devices

| Device | Facts | Conf. |
|---|---|---|
| ZTE Blade A54 | Unisoc SC9863A (8x Cortex-A55, 4x1.6 + 4x1.2 GHz, 28 nm), 4 GB RAM in the common variant, Android 13, 6.6" 720x1612, 5000 mAh ([Notebookcheck](https://www.notebookcheck.net/ZTE-Blade-A54.859114.0.html), [DeviceSpecifications](https://www.devicespecifications.com/en/model/43095e2e)) | M |
| | 32 or 64-bit userspace, Go edition: **not found**. Cores are 64-bit capable. Check `adb shell getprop ro.product.cpu.abilist` and `ro.config.low_ram` | L |
| Galaxy Watch 7 | Exynos W1000 (5 cores, 3 nm), 2 GB RAM, 32 GB storage, 300 mAh (40 mm, 432x432) / 425 mAh (44 mm, 480x480) ([Samsung](https://samsung.com/us/support/answer/ANS10003275/)) | H |
| | Stable One UI 9 Watch = Wear OS 7 (Android 17) since 15 Dec 2026 in Korea, going global around 21 Dec ([Android Authority](https://www.androidauthority.com/galaxy-watch-7-one-ui-9-watch-stable-update-3746510/), [SamMobile](https://www.sammobile.com/news/galaxy-watch-7-watch-ultra-stable-one-ui-9-watch-update-goes-global/)). The watch may still be on Wear OS 6; check before targeting | M |

## 1. Wear OS app as a voice entry point

### Microphone, background, launch

| Fact | Conf. |
|---|---|
| A microphone foreground service (FGS) can only be **created while the app is visible**; from the background it throws `SecurityException`, even with battery optimisation off. Exemptions: started by a system component, a widget or notification interaction, another visible app's PendingIntent, or an app providing `VoiceInteractionService` ([Android](https://developer.android.com/develop/background-work/services/fgs/restrictions-bg-start)) | H |
| Consequence: no server push or boot can start listening. The user taps once; the FGS then keeps running with the screen off | H |
| Wear OS 7 / Android 17: playback, audio focus and volume calls from the background need a visible activity or an FGS; apps targeting API 37 need an FGS with while-in-use capability. Playback **fails silently** ([bg audio hardening](https://developer.android.com/about/versions/17/changes/bg-audio)) | H |
| Apps targeting API 37 need the `ACCESS_LOCAL_NETWORK` runtime permission for LAN addresses ([Android](https://developer.android.com/privacy-and-security/local-network-permission), [Wear 7 changes](https://developer.android.com/training/wearables/versions/7/changes)). Whether VPN/100.64.0.0/10 addresses count as "local" is not stated | H / L |

| Launch path | Status | Conf. |
|---|---|---|
| Tile | Works for third parties (Home Assistant ships an Assist tile) ([HA docs](https://www.home-assistant.io/voice_control/android/)) | H |
| Complication | Same source | H |
| Wear Widget (Wear OS 7) | New surface replacing full-screen tiles; needs targetSdk 37, alpha libraries ([docs](https://developer.android.com/training/wearables/widgets/get_started)) | H |
| Home key double press -> any app | Samsung setting ([Samsung](https://www.samsung.com/sg/support/mobile-devices/how-to-customize-the-home-key-settings-on-my-samsung-galaxy-watch/)) | M |
| Home key long press -> third-party assistant | Set the app as default digital assistant, then map the key ([HA docs](https://www.home-assistant.io/voice_control/android/); written for Wear OS 4, verify on 6/7) | M |
| Double pinch | Cannot launch a chosen app. Samsung's gesture presses the on-screen action button in apps/notifications ([search result on Samsung behaviour](https://www.droid-life.com/2024/09/16/galaxy-watch-ultra-double-pinch-gesture-new-favorite-thing/)), so a single big "talk/stop" button may work | M / L |
| Google's gesture API (`Modifier.oneHandedGesture`, Compose 1.7 beta) | Wear OS 7; currently Pixel Watch 3+ only; no app launch ([Google](https://android-developers.googleblog.com/2026/08/one-handed-gestures-wear-os.html)) | H |
| Wake word | Only the system assistant gets the low-power wake-word hardware. A third party keeps mic + CPU awake; one user measured ~7 %/h ([report](https://github.com/maplenk/grok-wear/issues/26)). Skip it | L |

### Network path to a private server

| Fact | Conf. |
|---|---|
| With Bluetooth to the phone, watch traffic is generally proxied through the phone; otherwise Wi-Fi or LTE. HTTP, TCP, UDP work. **No `android.webkit` (no WebView) on Wear OS**. For streaming, request Wi-Fi with `ConnectivityManager.requestNetwork` ([Android](https://developer.android.com/training/wearables/data/network-access)) | H |
| **No official Tailscale client on Wear OS.** The Android APK installs on a Galaxy Watch5 (Android 16 base) and crashes: no VPN service (21 Nov 2026) ([issue](https://github.com/topc-social/topc-tasks/issues/329)) | M |
| [Tailware](https://github.com/GustavoRFS/tailware): unofficial tailnet client for Wear OS, early private preview, no battery data | H (status) |
| Whether Bluetooth-proxied watch traffic goes through the **phone's** VPN is **not documented**; user reports on a forum are mixed, some failing with the VPN off and some with it on ([HA forum](https://community.home-assistant.io/t/wear-os-could-not-connect/387172?page=2)). Test it | L |
| `ChannelClient` is the official stream pipe for "voice data from the microphone"; Bluetooth preferred, Wi-Fi only if it is the only link; needs a companion phone app ([client types](https://developer.android.com/training/wearables/data/client-types)) | H |

Options, safest first: (a) **phone relay**: watch -> ChannelClient -> phone app -> WebSocket over the phone's Tailscale; (b) direct WebSocket from the watch on home Wi-Fi (LAN only); (c) a public TLS endpoint with per-device keys (works anywhere, bigger attack surface); (d) Tailscale userspace (`tsnet`) embedded in the app, experimental.

### Audio output and latency

- Built-in speaker, Bluetooth A2DP and BLE headsets/speakers are detectable; apps targeting API 35+ get the speaker in the system output switcher ([Android](https://developer.android.com/training/wearables/apps/audio)). **H**. Using a Bluetooth headset *microphone* from the watch: not verified.
- **No published end-to-end latency** for watch voice over the Bluetooth proxy was found. Anecdotes only: Home Assistant on a Galaxy Watch 8 shows its first text ~1.5 s after the mic press ([forum](https://community.home-assistant.io/t/galaxy-watch-voice-assist/950911)); with an LLM agent taking "several seconds", Home Assistant's watch app drops the spoken reply when the wrist is lowered (Galaxy Watch 7, 26 Nov 2026, "by design") ([issue 7984](https://github.com/home-assistant/android/issues/7984)). Our app must hold the FGS until playback ends. **M**

## 2. Long conversation recording on the watch

**Allowed:** a microphone FGS started from a visible screen, with the recording indicator and an ongoing notification. A commercial Wear OS recorder states it keeps recording with the screen off and across app switches, and stops at 10 % battery ([Wave help](https://help.wave.co/recording/recording-on-android-watch-wear-os)). **M**

**Battery: no published measurement for the Galaxy Watch 7.** Proxies:

| Measurement | Result | Conf. |
|---|---|---|
| Fossil Gen 5, 16 kHz audio only, recorded until empty ([arXiv 2507.12002](https://arxiv.org/html/2507.12002v2)) | 5 h 29 min (~18 %/h). 4 kHz: 6 h 54 min | H |
| Apple Watch S8 41 mm, raw audio, transfer every 5 min ([Nishiyama & Sezaki 2023](https://ubicomp-mental-health.github.io/papers/2023/Smartwatch-Based%20Sensing%20Framework%20for%20Continuous%20Data%20Collection_%20Design%20and%20Implementation.pdf)) | 16.8 h (~6 %/h) against 31.3 h idle baseline | H |
| Galaxy Watch 7, my expectation | 5-15 %/h, so 7-20 h from full; less with live radio streaming | L (Est.) |

**Codec and VAD**
- Android has an Opus encoder since Android 10 (MediaCodec; Ogg muxer) ([formats](https://developer.android.com/media/platform/supported-formats)). **H**
- RFC 7587 recommends 16-20 kbit/s for wideband speech ([RFC](https://www.rfc-editor.org/rfc/rfc7587)). **H**
- [Silero VAD](https://pypi.org/project/silero-vad/): ~2 MB, <1 ms per 30 ms chunk on one desktop-class CPU thread; check the licence file of the pinned version (sources disagree MIT vs CC BY-NC). Watch CPU cost unmeasured; WebRTC VAD is the lighter fallback. **M / L**

**Storage and offline buffer** (Est.: payload only, decimal GB, subtract ~5 % for container). Free space on a Watch 7 out of the box was not found.

| Buffer | 16 kbit/s (7.2 MB/h) | 24 kbit/s (10.8 MB/h) | Raw PCM 16 kHz/16 bit (115 MB/h) |
|---|---|---|---|
| 1 GB | 139 h | 93 h | 8.7 h |
| 2 GB | 278 h | 185 h | 17 h |
| 4 GB | 556 h | 370 h | 35 h |

Storage is not the limit; battery and privacy are. A 1 GB cap already covers more than a week at 12 h/day.

**Sync strategy (proposal):** write 1-5 minute Opus segments, each closed and named with start time and sequence; keep until the server acknowledges (hash); send to the phone by `ChannelClient`, phone stores and forwards; upload in bulk on charger or Wi-Fi; drop oldest at the cap and expire by age (e.g. 7 days).

**Samsung battery killing:** on phones One UI restricts background apps, stops wake locks in FGS and re-adds apps to sleeping lists after updates; dontkillmyapp says there is no developer-side fix and does not cover Wear OS ([dontkillmyapp](https://dontkillmyapp.com/samsung)). Remedies: app battery "Unrestricted", add to "Never sleeping apps" on the **phone** (a recorder vendor reports One UI silently blocking watch-to-phone transfers, [Wave](https://help.wave.co/recording/recording-on-android-watch-wear-os)). Behaviour on the watch itself: unknown. **M**

## 3. Where to transcribe

| Engine / place | Evidence | Verdict |
|---|---|---|
| Watch, any model | No measured RTF, RAM or battery for a Wear OS watch found | VAD only on the watch |
| Watch, Android `SpeechRecognizer` on-device | Availability and Italian pack on Wear OS unverified; check `isOnDeviceRecognitionAvailable()` ([API](https://developer.android.com/reference/android/speech/SpeechRecognizer)) | Probe once |
| Vosk `small-it-0.22` | 48 MB, ~300 MB RAM, WER 16.9-25.9 %, Apache 2.0 ([models](https://alphacephei.com/vosk/models)). Vendor *estimate* RTF ~0.68 on Snapdragon 662 ([VoxRT](https://voxrt.com/asr-comparison)) | Only realistic offline option on the phone (and in theory the watch); weak accuracy |
| Moonshine | No Italian speech-to-text ([repo](https://github.com/moonshine-ai/moonshine)) | Out |
| sherpa-onnx Whisper tiny/base/small, Galaxy S10 | RTF 0.07 / 0.13 / 0.41, **English only** ([VoicePing](https://voiceping.net/en/blog/research-offline-speech-transcription-benchmark/)) | On the A54 (A55 only) I estimate 4-8x slower: base ~0.5-1.0, small above 1 (**L**) |
| Parakeet TDT 0.6B v3 int8 | 25 European languages incl. Italian, ~640 MB; RTF 0.04 on an unnamed desktop-class CPU ([sherpa docs](https://k2-fsa.github.io/sherpa/onnx/pretrained_models/offline-transducer/nemo-transducer-models.html)) | Server candidate; too heavy for a 4 GB budget phone (Est.) |
| Nemotron 3.5 streaming 0.6B (multilingual, int8) | In sherpa-onnx since mid-2026, Android demo APKs; no Android CPU figure ([sherpa](https://k2-fsa.github.io/sherpa/onnx/nemo/nemotron-streaming.html)) | Server candidate for live captions |
| Server, Whisper large-v3-turbo / Parakeet | No published Italian RTF found; benchmark on own hardware | **Recommended** (already how the agent works) |

Battery for on-phone transcription: not published for this class of SoC. Recommendation: stream or upload audio to the server; offline, just buffer and transcribe later.

## 4. Model-generated interfaces

| Format | Status Dec 2026 / licence | Round watch | Android / iOS / web | Safety | Fit |
|---|---|---|---|---|---|
| **A2UI** | 1.0 released 11 Nov 2026 ([Google](https://developers.googleblog.com/a2ui-10-build-delightful-fast-reliable-agentic-experiences/)); Apache 2.0 ([repo](https://github.com/a2ui-project/a2ui)). AndroidX Compose renderer **1.0.0-alpha03** (2 Dec), protocol **0.9.1** ([releases](https://developer.android.com/jetpack/androidx/releases/a2ui-compose), [docs](https://developer.android.com/develop/ui/compose/agentic)) | No Wear catalog found; core is design-system agnostic, write one | Compose / SwiftUI / React, Lit, Angular, Flutter | Declarative, catalog allow-list, schema validation, no code | **Best** |
| MCP Apps | Spec stable 2026-01-26; Apache 2.0 ([repo](https://github.com/modelcontextprotocol/ext-apps)) | **No** (needs a web view) | Phone web view possible; native mobile host support unclear | Sandboxed HTML/JS: executable code | Panel/web only |
| Adaptive Cards | MIT source; schema ~1.5/1.6; renderer activity looks slow ([repo](https://github.com/microsoft/AdaptiveCards)) | No Wear renderer | Android, iOS, JS | Declarative | Weak |
| Remote Compose / Wear Widgets | alpha26 (16 Dec); AndroidX ([releases](https://developer.android.com/jetpack/androidx/releases/compose-remote), [widgets](https://developer.android.com/training/wearables/widgets/get_started)) | Yes, native | Android only | Serialised draw ops + declared actions | Glance surface later |
| Tiles (ProtoLayout) | Supported; new work steered to Widgets ([migration](https://developer.android.com/training/wearables/widgets/migration)); AndroidX | Yes | Wear only | Declarative | Static shortcut tile |
| Home Assistant cards | Web frontend; YAML-configured | No (not portable) | HA apps | Custom cards are JS | No |
| Own JSON schema | Yours | Yes | One renderer per platform | Safe if closed catalog | Viable; A2UI gives most of it |
| Sandboxed HTML | Universal | No on Wear | Phone/web/panel | Executable code from a model: highest risk | Avoid as default |

**Fit:** one server tool (`show_ui(surface, components)`) and a **small closed catalog** (title+body, big number, gauge, short list, 2-3 choice buttons, sparkline/progress). The server tells the model the surface (`round-small`, `phone`, `wide-16x9`) and caps items and text per surface; each renderer lays out. Use A2UI messages on the wire with a custom catalog; pin 0.9.1 (Compose lags 1.0). Actions return as typed events and must pass the agent's normal approval rules; never `openUrl` or anything destructive straight from a generated button. Always send a spoken/text fallback. Note the Compose artifacts require a very recent compileSdk (37.1).

## 5. App stack

| Stack | Wear OS | Shares with iOS | Verdict |
|---|---|---|---|
| Kotlin + Compose (phone, Compose for Wear OS) | First class | Nothing by itself | **Start here**, with a pure-Kotlin core module (protocol, buffering, auth) |
| Kotlin Multiplatform + Compose Multiplatform | Wear is just the Android target; watch UI stays Jetpack Wear Compose | Logic + UI; iOS stable since 1.8.0 (May 2025) ([Kotlin](https://kotlinlang.org/docs/multiplatform/supported-platforms.html)) | **Natural step 2** if the core is kept KMP-clean |
| Flutter | No official support; community plugins; tiles need native code ([plugin](https://pub.dev/packages/wear_os_tiles)) | UI + logic | Not for watch-first |
| React Native | No official support ([note](https://github.com/fabonreact/react-native-wear-connectivity)) | Logic + UI | No |
| PWA / TWA | No browser/WebView on watch; no reliable background mic | Yes | Panel and quick phone UI only |

**Linux PC tooling (Android):** Android Studio or SDK command-line tools, JDK 17+ ([JDK table](https://developer.android.com/build/jdks)), recent AGP (9.1+ for some widget tooling), KVM for emulators, wireless adb to the watch. **H/M**

**Sideloading on Android:** developer verification is enforced since 30 Sep 2026 only in Brazil, Indonesia, Singapore and Thailand; global in 2027; free limited-distribution accounts (50 devices) exist ([Google](https://developer.android.com/developer-verification)). ADB installs are reported as unaffected ([analysis](https://www.androidauthority.com/how-to-bypass-android-developer-verification-sideloading-rules-3718002/)). **H / M**

**iOS without a Mac**
- [xtool](https://github.com/xtool-org/xtool) builds, signs and installs SwiftPM apps from Linux with a free Apple ID; no simulator. **M**
- Kotlin Multiplatform **cannot** build final iOS binaries on Linux; an Apple-silicon macOS host is required ([Kotlin](https://kotlinlang.org/docs/native-target-support.html)). **H**
- CI: GitHub standard runners free for public repos; private repos spend the included $12/month at $0.062/min for macOS, ~190 min ([GitHub](https://docs.github.com/en/billing/concepts/product-billing/github-actions)). Codemagic: 250 free macOS min/month ([pricing](https://codemagic.io/pricing/)). **H**

**iOS without the App Store**

| Item | Fact | Conf. |
|---|---|---|
| Free Apple ID | 7-day profiles, 3 apps per device, 10 App IDs, 3 devices ([Apple](https://developer.apple.com/support/compare-memberships/)) | H |
| Free account capabilities | **Yes:** Background modes, App groups, Keychain sharing, HealthKit, HomeKit. **No:** Push, Siri, Time Sensitive / Communication notifications, Push to Talk, Network extensions, Personal VPN ([Apple table](https://developer.apple.com/help/account/reference/supported-capabilities-ios/)) | H |
| Live Activities, App Intents | Reported working on free signing (local updates only; widget extension uses an App ID) ([example](https://github.com/JoshuaNguyen123/deep-ios-simulator/pull/8)); Action button via Shortcuts: test | L |
| AltStore / SideStore | Refresh the 7-day signature; SideStore needs a local VPN app to refresh ([SideStore issue](https://github.com/SideStore/SideStore/issues/1237), [LocalDevVPN](https://apps.apple.com/app/id6755608044)), which will likely compete with Tailscale for the single VPN slot (inference) | M / L |
| EU alternative stores (AltStore PAL) | Exist; publishing there needs a developer membership (not verified) | L |
| Paid program | 1-year signing, push, TestFlight | M |
| Background audio | `audio` background mode is in the free set; recording must be started by the user in the foreground (platform behaviour, not re-verified today) | M |

## 6. Galaxy Watch 7 with an iPhone

| Route | What works / breaks | Conf. |
|---|---|---|
| Official | Not supported since Galaxy Watch4 | H |
| [Galaxios](https://github.com/sherifrahim/galaxios) (open source, alpha, news ~11 Dec 2026; tested by its author on Watch 7) | Watch app: notifications, calls, replies to Messages (one person), music, camera shutter. With its iPhone app (iOS 17+, sideloaded): steps/HR/sleep to Apple Health, GPS workouts, weather, calendar. Breaks: Focus control, watch-face store, sleep stages, blood pressure. **Watch apps cannot use the iPhone's internet**: own Wi-Fi/LTE only. Press coverage disagrees on replies; README is the source used | H (README claims) |
| Set up with no Android phone | Galaxios [SETUP.md](https://raw.githubusercontent.com/sherifrahim/galaxios/main/SETUP.md) documents skipping the welcome screen (tap the Wear icon ~5 times, then hold 3-4 s), Wi-Fi, adb sideload from a PC (its script is for Windows). Result: **no Google account, no Play Store**. Two users report success; Samsung says Wear OS watches cannot be used without a phone ([Samsung](https://www.samsung.com/us/support/answer/ANS10002899/)) | M |
| [Merge](https://www.merge.watch/setup/setup-samsung-galaxy-watch-without-a-phone/) | Commercial third-party, adb-based; not verified | L |
| Stay paired to the Android phone left at home, carry an iPhone | An LTE watch (or any watch on known Wi-Fi) reaches the internet by itself; calls/SMS away from the phone need LTE and carrier activation. The custom app can talk to a server **if the server is reachable without a phone VPN**. No Tailscale on the watch, so this needs option (c) or (d) of section 1 | M |
| iOS EU notification forwarding (26.3+, Live Activities 26.5) | Needs a companion iOS app from the watch maker; nothing from Samsung found ([MacRumors](https://www.macrumors.com/2025/12/15/ios-26-3-notification-forwarding/)) | M |

For our purpose the watch is a **standalone Wi-Fi/LTE client** next to an iPhone; the pairing hack only matters for notifications and calls.

## 7. Legal note (Italy)

A participant may record a conversation they take part in without telling the others; courts treat it as lawful documentary evidence ([commentary citing Sezioni Unite "Prisco"](https://www.giovannicaviglia.com/registrazione-conversazioni-tra-presenti/)), and Cass. civ. ord. 5844/2025 allows it for defence in court, used only for that purpose ([summary](https://www.anaao.it/content.php?cont=42445)). Recording others' conversations when you are not part of them can be a crime (art. 615-bis c.p. for private places; same commentary), and sharing recordings is a separate risk (GDPR household exemption limits; art. 617-septies c.p., not verified here), so an always-on watch that keeps running after you walk away is the problem case. Not legal advice. **M**

## What I would build first

1. Kotlin project: `core` (pure Kotlin, KMP-clean), `phone`, `wear` modules.
2. Phone app: device key, WebSocket call mode to the existing device API over Tailscale, speaker/Bluetooth output picker.
3. Watch app: one screen, one big talk button, tile + complication + Home double press; mic + playback FGS.
4. Watch transport behind an interface: phone relay (ChannelClient) first, direct WebSocket on home Wi-Fi second.
5. Transcription, TTS and VAD decisions stay on the server; watch VAD only to skip silence.
6. Record mode: explicit start, visible indicator, Opus 24 kbit/s segments, ack-then-delete, size and age caps.
7. UI: 4-5 component A2UI catalog, rendered on web and phone first, then a Wear Compose catalog.
8. iOS later: SwiftUI shell over the KMP core on macOS CI, after deciding on the paid membership.
Not first: wake word, on-device ASR, Wear Widgets, Watch-with-iPhone pairing.

## Things I could not verify

- A54: 32/64-bit userspace, Go edition, real ASR speed. Watch 7: ABI, free storage, installed Wear OS version.
- Any power measurement of recording or streaming on a Galaxy Watch.
- Bluetooth-proxied watch traffic through the phone's VPN; Android 17 local-network rule on VPN addresses.
- Measured end-to-end voice latency; Bluetooth headset microphone on the watch.
- On-device recognizer and Italian pack on Wear OS; Italian RTF of any model.
- Double pinch on a third-party app button; third-party default assistant on Wear OS 7, and whether it really grants the `VoiceInteractionService` microphone exemption.
- A2UI Compose renderer on Wear OS (dependencies, minSdk).
- Galaxios and Tailware: read, not tried. Action button and Live Activities on a free-signed build.
- Pages that refused fetching: GSMArena (402), Android Authority iPhone article (403), TechSpot (403), ACM Digital Library (403; author PDF used). Many search hits were low-quality blogs and were not relied on. The fetch tool summarises pages, so quotes are paraphrases.

## Three riskiest assumptions

| Assumption | Why risky | Cheap experiment on the real devices |
|---|---|---|
| The watch reaches the server away from home | No Tailscale on Wear OS; proxy-through-phone-VPN undocumented; iPhone case has no proxy at all | adb a 1-screen app: HTTPS GET + WebSocket echo to the tailnet name with (1) Bluetooth on, watch Wi-Fi off, phone Tailscale on, phone on mobile data; (2) watch Wi-Fi only; (3) Data Layer relay. Half a day |
| Recording and calls survive with screen off and are affordable | No Watch 7 data; One UI may kill or throttle; Android 17 mutes silently | FGS records Opus 2 h on the wrist, logs battery % and segment gaps every minute; repeat while streaming over Bluetooth and Wi-Fi; end with a TTS playback after wrist-down |
| Watch voice round trip is fast enough to feel like a conversation | No published numbers; proxy adds delay; Wi-Fi radio wake-up | Timestamp mic-stop -> first audio byte -> first sound for 20 turns on each transport (proxy, Wi-Fi, relay); target median under 2.5 s excluding model time |
