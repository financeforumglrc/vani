#!/usr/bin/env python3
"""Build the Deep Phone Android wrapper APK without Gradle.

Needs (once):
  * JDK 17 (JAVA_HOME)                - javac, java, keytool
  * Android SDK: platform android-34  - platforms/android-34/android.jar
  * Android SDK: build-tools 34.0.0   - aapt2, zipalign, lib/d8.jar, lib/apksigner.jar
  * ZXing core jar (3.5.3)            - --zxing PATH or android/libs/zxing-core-3.5.3.jar
                                        https://repo1.maven.org/maven2/com/google/zxing/core/3.5.3/core-3.5.3.jar

Usage:
  python android/build_apk.py [--sdk DIR] [--jdk DIR] [--zxing JAR] [--no-copy-assets]

Outputs dist/DeepPhone.apk and copies it to assets/DeepPhone.apk (so Deep serves it at /app.apk and the
installer ships it). The debug signing key lives in android/debug.keystore (gitignored) and is reused across
builds so the phone can update the app in place.
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
REPO = ROOT.parent
PKG = "com.deep.phone"
BUILD_TOOLS = "34.0.0"
PLATFORM = "android-34"
VERSION_CODE = "22"
VERSION_NAME = "0.35.0"


def run(cmd: list[str], cwd: Path | None = None, env: dict | None = None) -> str:
    print("$", " ".join(str(c) for c in cmd[:6]), "..." if len(cmd) > 6 else "")
    r = subprocess.run([str(c) for c in cmd], cwd=str(cwd) if cwd else None, env=env, capture_output=True,
                       text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        print(r.stdout[-2000:])
        print(r.stderr[-4000:])
        raise SystemExit(f"FAILED ({r.returncode}): {cmd[0]}")
    return (r.stdout or "") + (r.stderr or "")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sdk", default=os.environ.get("ANDROID_SDK_ROOT") or os.environ.get("ANDROID_HOME") or "")
    ap.add_argument("--jdk", default=os.environ.get("JAVA_HOME") or "")
    ap.add_argument("--zxing", default=str(ROOT / "libs" / "zxing-core-3.5.3.jar"))
    ap.add_argument("--no-copy-assets", action="store_true")
    a = ap.parse_args()

    sdk = Path(a.sdk) if a.sdk else Path(os.environ.get("LOCALAPPDATA", "")) / "Android" / "Sdk"
    jdk = Path(a.jdk) if a.jdk else None
    if jdk is None or not (jdk / "bin" / ("javac.exe" if os.name == "nt" else "javac")).exists():
        raise SystemExit("JDK not found: pass --jdk or set JAVA_HOME")
    exe = ".exe" if os.name == "nt" else ""
    java = jdk / "bin" / f"java{exe}"
    javac = jdk / "bin" / f"javac{exe}"
    keytool = jdk / "bin" / f"keytool{exe}"
    bt = sdk / "build-tools" / BUILD_TOOLS
    aapt2 = bt / f"aapt2{exe}"
    zipalign = bt / f"zipalign{exe}"
    d8_jar = bt / "lib" / "d8.jar"
    signer_jar = bt / "lib" / "apksigner.jar"
    android_jar = sdk / "platforms" / PLATFORM / "android.jar"
    zxing = Path(a.zxing)
    for p in (aapt2, zipalign, d8_jar, signer_jar, android_jar, zxing):
        if not p.exists():
            raise SystemExit(f"missing build dependency: {p}")
    env = dict(os.environ, JAVA_HOME=str(jdk))

    src = ROOT / "app" / "src" / "main"
    build = ROOT / "build"
    tmp = build / "tmp"
    if tmp.exists():
        shutil.rmtree(tmp)
    for d in (tmp / "gen", tmp / "classes", tmp / "dex"):
        d.mkdir(parents=True, exist_ok=True)

    # 1) resources -> compiled zip -> link with manifest -> base apk + R.java
    res_zip = tmp / "res.zip"
    run([aapt2, "compile", "--dir", src / "res", "-o", res_zip])
    base_apk = tmp / "base.apk"
    run([aapt2, "link", "-o", base_apk, "-I", android_jar, "--manifest", src / "AndroidManifest.xml",
         "-R", res_zip, "--java", tmp / "gen", "--min-sdk-version", "24", "--target-sdk-version", "34",
         "--version-code", VERSION_CODE, "--version-name", VERSION_NAME, "--auto-add-overlay"])

    # 2) compile Java (our sources + generated R.java) to Java 8 bytecode
    java_files = [str(p) for p in (src / "java").rglob("*.java")] + [str(p) for p in (tmp / "gen").rglob("*.java")]
    run([javac, "-encoding", "UTF-8", "-source", "8", "-target", "8", "-Xlint:-options", "-nowarn",
         "-classpath", f"{android_jar}{os.pathsep}{zxing}", "-d", tmp / "classes"] + java_files)

    # 3) dex classes + ZXing core (d8 takes jars, not directories)
    classes_jar = tmp / "classes.jar"
    with zipfile.ZipFile(classes_jar, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted((tmp / "classes").rglob("*.class")):
            z.write(f, f.relative_to(tmp / "classes").as_posix())
    run([java, "-cp", d8_jar, "com.android.tools.r8.D8", "--release", "--min-api", "24", "--lib", android_jar,
         "--output", tmp / "dex", classes_jar, zxing])
    dex = tmp / "dex" / "classes.dex"
    if not dex.is_file():
        raise SystemExit("d8 produced no classes.dex")

    # 4) add classes.dex into the APK, then zipalign
    unaligned = tmp / "unaligned.apk"
    shutil.copyfile(base_apk, unaligned)
    with zipfile.ZipFile(unaligned, "a", zipfile.ZIP_DEFLATED) as z:
        z.write(dex, "classes.dex")
    aligned = tmp / "aligned.apk"
    run([zipalign, "-f", "-p", "4", unaligned, aligned])

    # 5) sign (reuse android/debug.keystore so in-place updates keep working)
    ks = ROOT / "debug.keystore"
    if not ks.exists():
        run([keytool, "-genkeypair", "-keystore", ks, "-storepass", "android", "-keypass", "android",
             "-alias", "deep", "-keyalg", "RSA", "-keysize", "2048", "-validity", "10000",
             "-dname", "CN=Deep Phone, OU=Personal, O=Deep, L=Patna, C=IN"])
    dist = REPO / "dist"
    dist.mkdir(exist_ok=True)
    out = dist / "DeepPhone.apk"
    if out.exists():
        out.unlink()
    run([java, "-jar", signer_jar, "sign", "--ks", ks, "--ks-pass", "pass:android", "--key-pass", "pass:android",
         "--ks-key-alias", "deep", "--out", out, aligned])
    run([java, "-jar", signer_jar, "verify", "--verbose", out])

    # 6) sanity: manifest info + dex/zxing classes present
    badging = run([aapt2, "dump", "badging", out])
    for needle in ("package: name='com.deep.phone'", f"versionName='{VERSION_NAME}'", "application-label:'Deep'",
                   "android.permission.INTERNET", "android.permission.CAMERA", "usesCleartextTraffic"):
        if needle not in badging and needle != "usesCleartextTraffic":
            print("WARNING: badging missing", needle)
    with zipfile.ZipFile(out) as z:
        names = set(z.namelist())
        for need in ("AndroidManifest.xml", "classes.dex", "resources.arsc", "META-INF/MANIFEST.MF"):
            if need not in names:
                raise SystemExit(f"APK missing {need}")
    if not a.no_copy_assets:
        import hashlib
        import json
        sha = hashlib.sha256(out.read_bytes()).hexdigest()
        meta = {"versionName": VERSION_NAME, "versionCode": VERSION_CODE, "sha256": sha, "size": out.stat().st_size}
        shutil.copyfile(out, REPO / "assets" / "DeepPhone.apk")
        (REPO / "assets" / "DeepPhone.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
        print("copied -> assets/DeepPhone.apk + assets/DeepPhone.json")
    print(f"OK {out} ({out.stat().st_size:,} bytes) version {VERSION_NAME} ({VERSION_CODE})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
