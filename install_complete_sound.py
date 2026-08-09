"""install_complete_sound.py — 安装「任务完成」提示音到 Clawd on Desk 桌宠

把 assets/complete.mp3 复制到 Clawd 的声音覆盖目录, 并写入主题配置,
使 Clawd 在每次任务完成时播放该提示音。

用法:
    python install_complete_sound.py            # 安装 (默认音色)
    python install_complete_sound.py --custom    # 用自定义音频 (assets/complete_custom.mp3)
"""
import argparse
import json
import os
import shutil
import sys

if sys.stdout and hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HERE = os.path.dirname(os.path.abspath(__file__))

# Clawd on Desk 用户数据目录 (按平台)
def clawd_user_data_dir() -> str:
    if sys.platform == "win32":
        return os.path.join(os.environ.get("APPDATA", ""), "clawd-on-desk")
    if sys.platform == "darwin":
        return os.path.join(os.path.expanduser("~"), "Library", "Application Support", "clawd-on-desk")
    return os.path.join(os.environ.get("XDG_CONFIG_HOME", os.path.expanduser("~/.config")), "clawd-on-desk")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--custom", action="store_true", help="使用自定义音频 assets/complete_custom.mp3")
    args = ap.parse_args()

    theme_id = "clawd"
    sound_name = "complete"
    src = os.path.join(HERE, "assets", "complete_custom.mp3" if args.custom else "complete.mp3")
    if not os.path.isfile(src):
        print(f"✗ 找不到提示音文件: {src}")
        print("  请先生成: python voice_tts.py \"任务完成\" --no-play 再复制到 assets/complete.mp3")
        return 1

    user_data = clawd_user_data_dir()
    if not os.path.isdir(user_data):
        print(f"✗ 找不到 Clawd 用户数据目录: {user_data}")
        return 1

    # 1. 复制音频到覆盖目录
    overrides_dir = os.path.join(user_data, "sound-overrides", theme_id)
    os.makedirs(overrides_dir, exist_ok=True)
    dst = os.path.join(overrides_dir, "complete.mp3")
    shutil.copyfile(src, dst)
    print(f"✓ 提示音已复制: {dst}")

    # 2. 写入主题配置
    prefs_path = os.path.join(user_data, "clawd-prefs.json")
    if os.path.isfile(prefs_path):
        with open(prefs_path, encoding="utf-8") as f:
            prefs = json.load(f)
    else:
        prefs = {}
    prefs.setdefault("themeOverrides", {}).setdefault(theme_id, {})
    prefs["themeOverrides"][theme_id]["sounds"] = {
        sound_name: {"file": "complete.mp3", "originalName": "任务完成"}
    }
    with open(prefs_path, "w", encoding="utf-8") as f:
        json.dump(prefs, f, ensure_ascii=False, indent=2)
    print(f"✓ 主题配置已更新: {prefs_path}")

    print("\n⚠  请重启 Clawd on Desk 使配置生效 (任务完成时会播放新提示音)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
