"""voice_roles.py — 角色 → 音色自动匹配 (edge-tts)

根据角色描述自动挑选最合适的中文音色 + 语速 + 音量。
用法:
    python voice_roles.py "温柔的女大学生" "你好呀，今天想聊点什么？"
    python voice_roles.py "东北大叔" "哎呀妈呀，这不巧了嘛！"
    python voice_roles.py --list          # 列出内置角色库
"""
import argparse
import re
import sys

# ── 内置角色库 ───────────────────────────────────────────
# 每个角色: (音色, 语速, 音量, 一句话人设)
ROLES = {
    # 女声
    "温柔女生": ("zh-CN-XiaoxiaoNeural", "+0%", "+0%", "晓晓: 温柔知性, 日常对话最自然"),
    "守岸人": ("zh-CN-XiaoxiaoNeural", "-10%", "-5%", "晓晓放缓: 空灵温柔, 海潮般的静谧感"),
    "活泼女生": ("zh-CN-XiaoyiNeural", "+10%", "+0%", "晓伊: 活泼灵动, 聊天打趣"),
    "东北大姐": ("zh-CN-liaoning-XiaobeiNeural", "+5%", "+5%", "小北: 东北口音, 豪爽热情"),
    "陕西大姐": ("zh-CN-shaanxi-XiaoniNeural", "+0%", "+0%", "小妮: 陕西口音, 朴实亲切"),
    "台湾女生": ("zh-TW-HsiaoChenNeural", "+0%", "+0%", "曉臻: 台湾腔, 软糯可爱"),
    "粤语女生": ("zh-HK-HiuGaaiNeural", "+0%", "+0%", "曉佳: 粤语, 港风十足"),
    "港风女生": ("zh-HK-HiuMaanNeural", "+0%", "+0%", "曉曼: 香港腔普通话, 精致职场感"),
    # 男声
    "阳光男生": ("zh-CN-YunxiNeural", "+5%", "+0%", "云希: 阳光活泼, 邻家少年"),
    "播音大叔": ("zh-CN-YunyangNeural", "-5%", "+5%", "云扬: 沉稳磁性, 新闻播音腔"),
    "热血男声": ("zh-CN-YunjianNeural", "+10%", "+5%", "云健: 激情澎湃, 体育解说风"),
    "可爱男声": ("zh-CN-YunxiaNeural", "+15%", "+0%", "云夏: 软萌可爱, 少年感"),
    "台湾男生": ("zh-TW-YunJheNeural", "+0%", "+0%", "雲哲: 台湾腔, 温文尔雅"),
    "粤语男声": ("zh-HK-WanLungNeural", "+0%", "+0%", "雲龍: 粤语, 沉稳"),
}

# 关键词 → 角色 (匹配时按顺序, 前面的优先)
ROLE_KEYWORDS = [
    (["东北", "豪爽", "热情", "大爷", "大叔"], "东北大姐"),
    (["陕西", "朴实", "接地气"], "陕西大姐"),
    (["台湾", "湾湾", "软萌"], "台湾女生"),
    (["粤语", "港风", "香港", "广东"], "粤语女生"),
    (["播音", "新闻", "沉稳", "磁性", "大叔", "成熟", "厚重"], "播音大叔"),
    (["热血", "激情", "体育", "燃", "战斗"], "热血男声"),
    (["可爱", "软萌", "少年", "正太", "小正太"], "可爱男声"),
    (["阳光", "活泼", "邻家", "少年", "弟弟"], "阳光男生"),
    (["台湾男", "温文"], "台湾男生"),
    (["守岸人", "鸣潮", "海浪", "空灵", "静谧", "漂泊者"], "守岸人"),
    (["温柔", "知性", "姐姐", "御姐", "淑女"], "温柔女生"),
    (["活泼", "灵动", "妹妹", "萝莉", "元气"], "活泼女生"),
    (["港风", "职场", "精致"], "港风女生"),
]


def match_role(description: str) -> str:
    """根据角色描述匹配最合适的角色名。"""
    desc = description.strip()
    for keywords, role in ROLE_KEYWORDS:
        for kw in keywords:
            if kw in desc:
                return role
    return "温柔女生"  # 默认


def get_voice(role_name: str):
    """获取角色的 (音色, 语速, 音量, 人设)。"""
    if role_name in ROLES:
        return ROLES[role_name]
    # 模糊匹配 (部分匹配)
    for name, cfg in ROLES.items():
        if role_name in name or name in role_name:
            return cfg
    return ROLES["温柔女生"]


def speak_as(role_name: str, text: str):
    """以指定角色朗读文本。返回 (ok, msg)。"""
    import voice_tts
    voice, rate, volume, desc = get_voice(role_name)
    path = voice_tts.speak(text, voice=voice, rate=rate, volume=volume)
    if path:
        return True, f"[{role_name}] ({desc}) 朗读完成"
    return False, f"[{role_name}] 朗读失败"


def main():
    ap = argparse.ArgumentParser(description="角色→音色 语音朗读")
    ap.add_argument("role", help="角色描述, 如: 温柔女生 / 东北大叔 / 活泼萝莉")
    ap.add_argument("text", nargs="?", default="你好呀，我是你的人工智能助手", help="要朗读的文本")
    ap.add_argument("--list", action="store_true", help="列出内置角色库")
    args = ap.parse_args()

    if args.list:
        for name, (voice, rate, volume, desc) in ROLES.items():
            print(f"  {name:8s} → {voice}  {desc}")
        return

    role = match_role(args.role)
    ok, msg = speak_as(role, args.text)
    print(msg)


if __name__ == "__main__":
    main()
