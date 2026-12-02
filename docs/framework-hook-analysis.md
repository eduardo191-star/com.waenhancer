# WAEX framework hook analysis against the latest official WhatsApp APK

This document answers issue #1: why WaEnhancer X needs hooks into Android and the
Xposed framework to work, which framework-level hooks it implements, and what each
one is for. The analysis is grounded in two verifiable artifacts:

1. The latest official WhatsApp APK, downloaded with `curl_cffi` from
   `https://www.whatsapp.com/android` (the official direct-download link served by
   `scontent.whatsapp.net`) and extracted with
   [APKEditor](https://github.com/REAndroid/APKEditor) V1.4.3.
2. The public WAEX sources referenced by [ARCHITECTURE.md](ARCHITECTURE.md). This
   checkout is a documentation mirror without `app/src/main/java`; hook source
   references below point to the upstream tree at
   `WaEnhancerX/WaEnhancerX` (`app/src/main/java/com/waenhancer/...`).

Reproduction commands are listed at the end.

## What the extracted APK shows

| Property | Value (verified from the extracted APK) |
|---|---|
| Package | `com.whatsapp` |
| Version name | `2.26.47.78` |
| Version code | `264707849` |
| Declared application class | `com.whatsapp.AppShell` |
| `minSdk` / `targetSdk` | 23 / 36 (compiled against SDK 37) |
| Dex files | 15 (`classes.dex` … `classes15.dex`) |
| Smali files total | 125,970 |
| Smali files under obfuscated `X/…` packages | 114,497 (~91%) |
| Smali files under `com/whatsapp/…` | 6,084 |

Two facts from this extraction drive WAEX's hook design:

- **The host is almost fully obfuscated.** Roughly nine out of ten classes live in
  single-letter `X/…` packages (`X/005`, `X/00J`, …). Class and method names are
  not stable identifiers, so WAEX cannot simply `findAndHookMethod` on a named
  WhatsApp method. This is why
  [DexSearchEngine.java](https://github.com/WaEnhancerX/WaEnhancerX/blob/master/app/src/main/java/com/waenhancer/xposed/core/devkit/DexSearchEngine.java)
  wraps `DexKitBridge` (native library `dexkit`) for runtime, signature-based
  class/method discovery, backed by the caches in
  `xposed/core/devkit` (`DexCacheManager`, `DexNegativeLookupCache`).
- **The declared `Application` class is a shell, not a stable hook target.**
  `com.whatsapp.AppShell` extends the obfuscated class `LX/005` and delegates to
  `com.whatsapp.app.shell.AbstractAppShellDelegate` implementing the
  `com.whatsapp.app.shell.ApplicationLike` interface (both verified present in the
  extracted smali). Hooking "the app's Application class" by name would be fragile;
  WAEX therefore hooks the *framework* lifecycle that every `Application` passes
  through, plus the app's own shell delegate as a third fallback.

## Why framework hooks are required at all

WhatsApp is closed-source and obfuscated; WAEX is a non-root-repack module. The
only way to run code inside the target process without modifying the APK is the
Xposed API provided by the hooking framework (LSPosed/Zygisk, minimum API 102 per
the module manifest). That API is only reachable through framework-defined entry
points:

- `IXposedHookLoadPackage.handleLoadPackage` — invoked per package as its classes
  load; WAEX uses it to branch on `android`, its own package, and the WhatsApp
  target allowlist (`DeclaredWhatsAppTargets`/`WhatsAppPackageDetector`).
- `IXposedHookZygoteInit` — zygote-stage initialization.
- `XposedBridge.hookAllMethods` / `XposedHelpers.findAndHookMethod` — the actual
  method instrumentation used everywhere else.

Everything WAEX does — privacy, anti-revoke, UI customization, automation — is a
method hook installed through these framework entry points while the host process
runs unmodified.

## Framework-level hooks implemented by MainHook

[MainHook.java](https://github.com/WaEnhancerX/WaEnhancerX/blob/master/app/src/main/java/com/waenhancer/xposed/MainHook.java)
implements `IXposedHookLoadPackage`, `IXposedHookZygoteInit` and installs the
following hooks itself, before any feature runs:

| Hook target (framework / host) | Where | Purpose |
|---|---|---|
| `android.os.Process#start` (hooked in the `android`/system-server package) | System framework, debug builds only | When the starting process name is a WhatsApp target, read `KEY_FORCE_TARGET_DEBUGGABLE` and OR `Zygote.DEBUG_ENABLE_JDWP` (flag `1`) into the runtime flags so a JDWP debugger can attach. |
| `com.android.server.am.ProcessList#startProcessLocked` | System framework, debug builds only | Same debuggable enforcement: walks the arguments, finds the `ProcessRecord` (via its `info` field) or a direct `ApplicationInfo`, and sets `ApplicationInfo.FLAG_DEBUGGABLE` for WhatsApp packages. |
| `com.android.server.am.ActivityManagerService#startProcessLocked` and `AMS$LocalService#startProcess` | System framework, debug builds only | Redundant system-server paths for the same `FLAG_DEBUGGABLE` enforcement, covering Android versions where the call moves between AMS and `ProcessList`. |
| `com.waenhancer…ModuleStatus#isModuleActive` (own package) | Manager process | Replaced with a constant `true` sentinel so the manager UI can prove the module is actually loaded by the framework. |
| `android.app.Application#onCreate` (own package) | Manager process | Records the active Xposed API version (`XposedBridge.getXposedVersion()`) and the detected framework name into the public prefs store for the diagnostics UI. |
| `android.app.ContextImpl#checkMode` (own package) | Manager process | Returns `null` to bypass the Android 7+ `MODE_WORLD_READABLE` restriction so legacy preference reads keep working. |
| `android.app.Application#attach(Context)` (target) | WhatsApp process | The earliest stable point with a live `Context`: optionally sets `FLAG_DEBUGGABLE` and enables WebView debugging, builds the `PreferenceBridgeClient` and awaits its first sync, and installs `PropsOverrideHook` for MobileConfig/props overrides before app code runs. |
| `android.app.Application#onCreate` (target) | WhatsApp process | First of three redundant initialization entry points (`applicationInitializer`), needed because `AppShell`'s late-init pattern can route startup differently per build. |
| `android.app.Instrumentation#callApplicationOnCreate(Application)` (target) | WhatsApp process | Second redundant entry point: catches the creation call even if `Application.onCreate` itself was overridden away by the shell. |
| `com.whatsapp.app.shell.AbstractAppShellDelegate#onCreate` (target) | WhatsApp process | Third redundant entry point, on the class verified present in the extracted APK; this is the app-specific anchor for the shell-delegate startup path. |

All three target entry points share one `initializeTargetFromContext` consumer
guarded by an atomic `TARGET_INITIALIZED` flag, so initialization happens at most
once regardless of which entry point fires first. Initialization then installs
`ActivityTracker` on the `Application`, registers the preference-change and
restart broadcast receivers, runs `VersionGuard.verifyAndGuard`, and only on a
supported decision constructs `FeatureRegistry` and calls `initializeAll()`.

## Feature-level hooks and their dispatch

[FeatureRegistry.java](https://github.com/WaEnhancerX/WaEnhancerX/blob/master/app/src/main/java/com/waenhancer/xposed/core/FeatureRegistry.java)
contains 62 `registerFeature(...)` calls grouped by area (Privacy, Conversation,
Customization, Media, Homescreen, Automation) plus licensing-gated entries; each
feature extends `BaseFeature` and registers its own Xposed callbacks. Two shared
framework-side mechanisms keep that scalable:

- [ViewHookDispatcher.java](https://github.com/WaEnhancerX/WaEnhancerX/blob/master/app/src/main/java/com/waenhancer/xposed/core/ViewHookDispatcher.java)
  installs **one process-wide hook per hot `View` method** (attach, detach,
  `setFlags`) and dispatches to registered feature owners. Without it, every UI
  feature would add its own hook to methods called thousands of times per frame.
- The preference bridge (`xposed/bridge`, provider authority
  `com.waenhancer.hookprovider`) feeds settings from the manager into the target
  process; `XSharedPreferences` provides the pre-attach snapshot that
  `Application.attach` consumes.

## Compatibility finding from this analysis

The extracted latest official client is **2.26.47.78**. The version rules packaged
upstream (`universal_supported_versions` in `arrays.xml`) currently top out at
`2.26.46.xx`; this documentation mirror's copy tops out at `2.26.42.xx`. A user
installing the current Play-store-era APK with this module therefore hits
`VersionGuard` → `UNSUPPORTED`: lifecycle and diagnostic hooks install, but the
feature registry does not initialize (see
[client-compatibility.md](client-compatibility.md)). Per that document, extending
the array is a claim that requires device acceptance testing; it is reported here
as a finding, not silently changed.

Note also that the system-framework hooks above are gated on
`BuildConfig.IS_DEBUG_VARIANT` and on the `android` package being loaded, while
the module's `xposed_scope` (both in this mirror and upstream) does **not**
declare `android` (System Framework). In release builds these hooks are inert; in
debug builds they only fire if the user manually adds System Framework to the
module's LSPosed scope.

## Reproduction

```bash
pip install curl_cffi
python3 - <<'EOF'
from curl_cffi import requests
import re
page = requests.get("https://www.whatsapp.com/android", impersonate="chrome").text
url = re.findall(r'href="([^"]+apk[^"]*)"', page, re.I)[0].replace("&amp;", "&")
open("WhatsApp.apk", "wb").write(requests.get(url, impersonate="chrome").content)
EOF
curl -sL -o APKEditor.jar \
  https://github.com/REAndroid/APKEditor/releases/download/V1.4.3/APKEditor-1.4.3.jar
java -jar APKEditor.jar d -i WhatsApp.apk -o extracted
```

Environment used: `curl_cffi` 0.17.0, OpenJDK 25, APKEditor V1.4.3; the APK
downloaded was 164,904,713 bytes and decoded to the figures quoted above.
