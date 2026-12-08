"""Build the Android package and record its next internal version on success."""

import argparse
import os
import re
import subprocess
from pathlib import Path

from version_files import ROOT, stage_file, version_lock


VERSION_CODE = rb"(?m)^([ \t]*versionCode[ \t]*=[ \t]*configuredVersionCode\.getOrElse\()([0-9]+)(\)[ \t]*\r?$)"


def build_android(root: Path, node: str) -> None:
    """Pass an incremented code to Gradle and record it only after the APK is built."""
    config = root / "android" / "app" / "build.gradle"
    with version_lock(root):
        original = config.read_bytes()
        matches = list(re.finditer(VERSION_CODE, original))
        if len(matches) != 1:
            raise ValueError("无法唯一定位 Android versionCode。")
        start, end = matches[0].span(2)
        current = int(matches[0][2])
        if not 0 < current < 2_100_000_000:
            raise ValueError("当前 Android versionCode 无法继续递增。")
        next_code = current + 1
        updated = original[:start] + str(next_code).encode("ascii") + original[end:]
        with stage_file(config, updated) as staged:
            print(f"Android versionCode：{current} → {next_code}", flush=True)
            subprocess.run([node, str(root / "packaging" / "android.mjs"), f"--version-code={next_code}"],
                           cwd=root, check=True)
            if config.read_bytes() != original:
                raise ValueError("构建期间 Android 配置已变化，请核对生成的 APK 和当前 versionCode。")
            os.replace(staged, config)
        print(f"已保存 Android versionCode {next_code}。")


def main() -> None:
    """Run the Android build from the repository regardless of the current directory."""
    parser = argparse.ArgumentParser(description="构建 Android APK，成功后递增内部版本号。")
    parser.parse_args()
    try:
        build_android(ROOT, os.environ.get("npm_node_execpath") or "node")
    except subprocess.CalledProcessError as error:
        parser.exit(error.returncode or 1, "Android 构建失败，versionCode 未更新。\n")
    except (OSError, ValueError) as error:
        parser.exit(1, f"Android 构建流程失败：{error}\n")


if __name__ == "__main__":
    main()
