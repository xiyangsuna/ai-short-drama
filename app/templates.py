"""题材模板包（G4）：新项目从模板起项，不从空白开始。

每个模板含：故事骨架、角色卡原型（草稿，未锁定）、首集剧本结构。
首集第一场必须是「开头铺垫」——先交代人物日常/处境，再进冲突
（规矩：剧情要有开头，不能上来很突兀）。模板生成内容全程标注
engine="template"，不冒充 LLM/rule 创作。
"""

from __future__ import annotations

TEMPLATES: list[dict] = [
    {
        "id": "haomen-nixi",
        "name": "豪门逆袭",
        "genre": "豪门逆袭",
        "summary": "受尽轻视的小人物实为豪门继承人，身份揭晓后逐层反击",
        "characters": [
            {"name": "沈知遥", "appearance": "26岁，清秀，黑发低马尾",
             "costume": "朴素针织衫", "voice": "温和女声", "seed": 101},
            {"name": "陆承渊", "appearance": "32岁，轮廓分明，眼神锐利",
             "costume": "深灰西装", "voice": "低沉男声", "seed": 102},
            {"name": "沈曼", "appearance": "28岁，妆容精致，卷发",
             "costume": "红色连衣裙", "voice": "尖利女声", "seed": 103},
        ],
        "episode1": {
            "episode": 1,
            "hook": "开场铺垫：沈知遥在咖啡馆打工的日常一镜，交代她节俭、善良与处境",
            "conflict": "沈曼当众羞辱沈知遥，逼她下跪道歉",
            "twist": "陆承渊出面，称沈知遥是陆家要找的人",
            "ending_hook": "结尾钩子：陆承渊递出一份亲子鉴定报告，黑屏",
            "scenes": [
                {"scene": 1, "location": "咖啡馆", "action": "沈知遥擦桌子迎客",
                 "lines": ["沈知遥：您好，欢迎光临，老样子吗？",
                           "沈知遥：（旁白）这样的日子，我过了三年。"]},
                {"scene": 2, "location": "咖啡馆", "action": "沈曼推门进来泼咖啡",
                 "lines": ["沈曼：一个服务员，也配姓沈？", "沈知遥：姐，我只是打工。"]},
                {"scene": 3, "location": "咖啡馆", "action": "陆承渊推门走到两人中间",
                 "lines": ["陆承渊：找了三年的人，原来在这里。"]},
            ],
        },
    },
    {
        "id": "chongsheng-fuchou",
        "name": "重生复仇",
        "genre": "重生复仇",
        "summary": "含冤而死后重生回到关键节点，带着记忆一步步清算旧账",
        "characters": [
            {"name": "苏挽月", "appearance": "24岁，眉眼冷艳，长发",
             "costume": "黑色风衣", "voice": "清冷女声", "seed": 201},
            {"name": "顾景行", "appearance": "30岁，斯文，眼镜",
             "costume": "藏青大衣", "voice": "温润男声", "seed": 202},
            {"name": "苏晴", "appearance": "22岁，甜美笑容，双马尾",
             "costume": "粉色毛衣", "voice": "甜腻女声", "seed": 203},
        ],
        "episode1": {
            "episode": 1,
            "hook": "开场铺垫：苏挽月在旧宅整理遗物，闪回交代前世结局与重生时刻",
            "conflict": "苏晴假意亲近，暗中设计夺走苏挽月的项目",
            "twist": "苏挽月凭前世记忆提前布下证据，反将一军",
            "ending_hook": "结尾钩子：顾景行认出她手腕上的旧疤，神色骤变",
            "scenes": [
                {"scene": 1, "location": "旧宅书房", "action": "苏挽月抚摸旧照片",
                 "lines": ["苏挽月：（旁白）上一世，我死在这一天。",
                           "苏挽月：既然重来，这账要一笔笔算清。"]},
                {"scene": 2, "location": "公司走廊", "action": "苏晴挽住苏挽月手臂",
                 "lines": ["苏晴：姐姐，项目的事就交给我吧。", "苏挽月：好啊，我等着看。"]},
                {"scene": 3, "location": "会议室", "action": "苏挽月打开投影展示证据",
                 "lines": ["苏挽月：这份数据，昨晚就已经备案了。"]},
            ],
        },
    },
    {
        "id": "tianchong",
        "name": "甜宠",
        "genre": "甜宠",
        "summary": "合约婚姻/邻里日常起步，冷面男主在小事里一点点破防",
        "characters": [
            {"name": "姜小满", "appearance": "23岁，圆脸，丸子头",
             "costume": "黄色卫衣", "voice": "元气女声", "seed": 301},
            {"name": "傅时晏", "appearance": "29岁，高个，表情淡漠",
             "costume": "黑色衬衫", "voice": "冷淡男声", "seed": 302},
        ],
        "episode1": {
            "episode": 1,
            "hook": "开场铺垫：姜小满搬家进新小区，抱着纸箱在楼道里认门牌号",
            "conflict": "姜小满认错门，把外卖放进傅时晏家，被当场抓包",
            "twist": "傅时晏没有发火，反而帮她把箱子搬上楼",
            "ending_hook": "结尾钩子：姜小满发现新邻居就是明天要见的相亲对象",
            "scenes": [
                {"scene": 1, "location": "小区楼道", "action": "姜小满抱着纸箱数门牌",
                 "lines": ["姜小满：1202……就是这层了吧？",
                           "姜小满：（旁白）新生活，从今天开始。"]},
                {"scene": 2, "location": "傅时晏家门口", "action": "姜小满把外卖放进门内",
                 "lines": ["傅时晏：你在我家，放什么？", "姜小满：对不起对不起，走错了！"]},
                {"scene": 3, "location": "楼道", "action": "傅时晏弯腰搬起纸箱",
                 "lines": ["傅时晏：几楼？我帮你搬。"]},
            ],
        },
    },
]


def get_template(template_id: str) -> dict | None:
    return next((t for t in TEMPLATES if t["id"] == template_id), None)
