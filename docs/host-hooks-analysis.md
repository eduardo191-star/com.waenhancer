# WAEX host analysis: WhatsApp 2.26.47.78 and the role of framework hooks

This page answers, with an extracted host build, why WAEX needs hooks and what
role the Android framework plays in them. It was produced by downloading the
current official WhatsApp Android release and decoding it, then reading that
output against the contracts documented in
[the architecture guide](ARCHITECTURE.md) and
[the client compatibility guide](client-compatibility.md).

Observations about the host APK are from that decode only. They do not establish
that any WAEX feature works on the decoded build, and they do not replace the
device evidence policy in
[client compatibility](client-compatibility.md#evidence-required-for-a-compatibility-change).

## Method

| Step | Tool | Result |
|---|---|---|
| Fetch the official distribution page | `curl_cffi` 0.17.0, Chrome TLS impersonation | `https://www.whatsapp.com/android` exposes a direct `scontent.whatsapp.net` APK link |
| Download the APK | `curl_cffi` | 164,904,713 bytes, a single base APK (no device-specific splits) |
| Decode | APKEditor 1.4.9 (`d`) | manifest XML, resources and smali for 15 dex files |

The download happened on the day this document was added; the CDN link on the
official page rotates, so the byte size above is a snapshot, not a stable
identifier.

## Observed host facts

| Property | Value | Source |
|---|---|---|
| Package | `com.whatsapp` | decoded `AndroidManifest.xml` |
| versionName / versionCode | `2.26.47.78` / `264707849` | decoded `AndroidManifest.xml` |
| `minSdk` / `targetSdk` | 23 / 36 | decoded `AndroidManifest.xml` |
| `Application` class | `com.whatsapp.AppShell` | decoded `AndroidManifest.xml` |
| Launcher activity | `com.whatsapp.Main` | decoded `AndroidManifest.xml` |
| `appComponentFactory` | `com.whatsapp.app.shell.WaAppComponentFactory` | decoded `AndroidManifest.xml` |
| Declared components | 880 activities, 61 services, 72 receivers, 19 providers | decoded `AndroidManifest.xml` |
| Additional processes | `:account_switching`, `:app_restart`, `:npci` | decoded `AndroidManifest.xml` |
| Code size | 125,970 smali files; 6,084 under `com/whatsapp/**`; 6,325 obfuscated classes in the `X/**` root package (names such as `X/000`, `X/KLX`) | APKEditor smali output |

Two properties matter most for a hooking module:

- **The package structure is stable, the internals are not.** Top-level
  entry points (`AppShell`, `Main`, per-feature packages such as `calling`,
  `privacy`, `messageservice`, `voipcalling`) keep readable names, while most
  implementation classes and members are renamed (`X/000`-style). A module
  therefore cannot compile against host internals; it must locate them at
  runtime. This is why the implemented design uses DexKit searches and cached
  lookup results ([xposed/core/devkit](../app/src/main/java/com/waenhancer/xposed/core/devkit)
  per the architecture guide) instead of hard-coded class references.
- **Startup is framework-mediated.** The host declares a custom
  `AppComponentFactory` (`WaAppComponentFactory`, extending
  `android.app.AppComponentFactory`). The framework instantiates that class
  before any application component exists, and the factory itself forwards to
  framework methods such as `instantiateActivity`. Even the host's earliest
  code already runs inside callbacks the Android framework drives.

## Why WAEX needs hooks, and what "android and framework" means here

An Xposed module ships no patched WhatsApp code. It works only because the
loaded hook framework (LSPosed on Zygisk, per the README badge) injects the
module into the target process when Zygote forks it. Without that framework
injection, nothing in the module ever runs inside `com.whatsapp`. This is the
first, non-negotiable framework dependency.

The second dependency is the bootstrap target. Xposed hooks are in-process:
code can only be intercepted in the process where the hook was installed. WAEX
therefore hooks **Android framework classes that execute inside the WhatsApp
process** — the `Application`/`Instrumentation` lifecycle entry points — to
obtain a host `Context` and initialize before or during host startup. The
architecture guide describes exactly this: initialization runs in the target's
main process and is guarded by an atomic flag "across Application and
Instrumentation entry points". The classes hooked at bootstrap belong to the
`android` framework package, but they are hooked in the target's process, not
in `system_server`.

That distinction is the answer to the frequent "does WAEX hook System
Framework?" question: **no.** `android` (System Framework) is not a declared
target in this tree
([client compatibility](client-compatibility.md#package-scope)), and it does not
appear in the packaged [xposed_scope](../app/src/main/res/values/arrays.xml).
The declared scope is the manager itself (`com.waenhancer`, used for
activation detection) plus the WhatsApp target packages. Every feature hook is
installed against host classes inside the target process.

## What hooks WAEX implements, and what each is for

The following maps the implemented hook layers to their purpose, per the
architecture guide. It is a layer map, not an exhaustive method list; the
concrete selectors live in the feature implementations and are resolved at
runtime.

| Layer | Hooked against | Purpose |
|---|---|---|
| Entry (`MainHook`) | Xposed entry declared by `assets/xposed_init`; handles the manager package and declared WhatsApp targets | Decide whether the loaded process is a WAEX target and start initialization |
| Bootstrap lifecycle | `android.app.Application` / `android.app.Instrumentation` entry points in the target process | Capture the host `Context`, install activity tracking, hydrate preferences, report runtime state |
| Compatibility gate (`VersionGuard`) | Runs inside the target before features load | Evaluate the host `versionName` against the packaged rules; an `UNSUPPORTED` decision pauses feature initialization |
| Feature hooks (`FeatureRegistry` + `BaseFeature`) | Host classes inside the target process, located by string anchors or DexKit | Implement the user-facing features: anti-delete recovery, view-once tools, self-delete history, call recording, UI/theme customization, injected settings UI with search |
| Settings bridge (`HookProvider`, `PreferenceBridgeClient`) | Cross-process provider owned by the manager | Carry typed settings snapshots and writes between the manager and each hooked process |
| Manager-side sentinel | The module's own package (`com.waenhancer`) | Let the manager detect that the framework actually loaded the module |

The host decode explains why the feature layer must stay dynamic rather than
compiled against the host: with 6,325 renamed classes in the `X/**` root
package and renamed members throughout, a static reference to any internal
method would break on the next host update. A DexKit match identifies a
candidate; per the architecture guide it does not by itself establish that the
candidate's meaning is understood.

## Version coverage of the decoded build

The packaged built-in rules in
[arrays.xml](../app/src/main/res/values/arrays.xml) are `2.26.36.xx` through
`2.26.42.xx`. The decoded build is `2.26.47.78`, which matches none of them, so
`VersionGuard` would decide `UNSUPPORTED` and pause feature initialization on
this exact build. That is the designed behavior, not a crash: lifecycle and
diagnostic hooks may already be installed, and the manager remains available.

Admitting `2.26.47.xx` requires the evidence listed in
[client compatibility](client-compatibility.md#evidence-required-for-a-compatibility-change)
— commit/build type, host package and exact version, Android version, loaded
hook framework, signature and behavior checks of the affected methods, and
feature exercises on an authorized test account. Adding a rule without that
evidence is explicitly not a validation.

## Limits of this analysis

- One host snapshot, decoded statically. No device run, no hook registration
  check, no functional feature exercise.
- The public tree contains no host source; feature behavior on this build is
  unknown until the device-evidence policy is satisfied.
- Resource shrinking and code optimization in Release builds can change runtime
  lookup behavior even when source-level checks pass.
