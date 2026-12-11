"""地图资源分布图：内置图片清单 + 名称/序号匹配。"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class ResourceMap:
    key: str
    cn: str
    en: str
    image: str
    aliases: tuple[str, ...] = field(default_factory=tuple)
    note: str = ""

    def title(self) -> str:
        return f"{self.cn} {self.en}".strip()


# 顺序就是 /资源 列表里的编号：先免费图（孤岛+5 张免费 DLC），再付费 DLC，最后自定义图
MAPS: tuple[ResourceMap, ...] = (
    ResourceMap(
        "island", "孤岛", "The Island", "island.png",
        ("孤岛", "island", "theisland", "岛屿", "初始岛"),
        "图例在左：蓝圈=水晶，黄点=金属，深黄=富金属，紫点=黑曜石，黑点=油，粉点=二氧化硅珍珠",
    ),
    ResourceMap(
        "center", "中心岛", "The Center", "center.jpg",
        ("中心岛", "thecenter", "center", "中央岛"),
        "点位密集处就是资源密集区：左上环形火山带金属/黑曜石，右上雪山水晶多，中部绿区稀有花与纤维",
    ),
    ResourceMap(
        "ragnarok", "仙境", "Ragnarok", "ragnarok.png",
        ("仙境", "ragnarok", "rag", "仙镜"),
        "左侧中文图例：水晶 / 金属 / 富金属 / 水下金属 / 黑曜石 / 油岩 / 油脉 / 水脉 / "
        "二氧化硅珍珠 / 黑珍珠 / 原盐 / 罗卡特 / 萨沃特 / 稀有花 / 硫 / 黏土 / 仙人掌，另有三色方尖碑",
    ),
    ResourceMap(
        "valguero", "瓦格罗", "Valguero", "valguero.png",
        ("瓦格罗", "瓦尔盖罗", "valguero", "val"),
        "左下角图例：黑曜石、油、含硅珍珠、硫磺、生盐；其余密集点为金属/水晶",
    ),
    ResourceMap(
        "crystal", "水晶岛", "Crystal Isles", "crystal.png",
        ("水晶岛", "crystalisles", "crystal", "水晶"),
        "左侧图例：紫点=黑曜石，蓝点=水晶，黄点=金属，绿点=稀有花/宝石",
    ),
    ResourceMap(
        "lostisland", "迷失岛", "Lost Island", "lostisland.jpg",
        ("迷失岛", "lostisland", "lost", "迷失"),
        "左侧已是中文图例：黑珍珠、仙人掌、黏土、水晶、金属、富金属、水下金属、"
        "蓝/绿/红方尖碑、黑曜石、油岩、油脉、稀有花、罗卡特、盐、萨沃特、硅珍珠、硫磺、水脉",
    ),
    ResourceMap(
        "fjordur", "峡湾", "Fjordur", "fjordur.jpg",
        ("峡湾", "fjordur", "fjord", "峡湾dlc"),
        "左侧已是中文图例：蓝宝石、红宝石、绿宝石、水晶矿、金属矿、富金属矿、黑曜石矿、"
        "油岩、油脉、气脉、元素矿、元素碎片、稀有花、角质、仙人掌、河石、罗卡特、萨沃特、盐矿、硅矿、硫磺矿",
    ),
    ResourceMap(
        "scorched", "焦土", "Scorched Earth", "scorched.jpg",
        ("焦土", "scorched", "scorchedearth", "焦土地图"),
        "图上已是中文：青点=水脉，黑点=单油脉，深棕点=双油脉，白点=盐矿，黄点=硫磺矿；"
        "金属和水晶这张没标，得另查",
    ),
    ResourceMap(
        "aberration", "畸变", "Aberration", "aberration.jpg",
        ("畸变", "aberration", "ab", "畸变dlc"),
        "左侧中文图例：水晶 / 金属 / 富金属 / 黑曜石 / 二氧化硅珍珠 / 油岩石 / 黑珍珠 / "
        "聚合物 / 元素矿石 / 角蛋白 / 蓝宝石 / 绿宝石 / 红宝石",
    ),
    ResourceMap(
        "extinction", "灭绝", "Extinction", "extinction.png",
        ("灭绝", "extinction", "ext", "灭绝dlc"),
        "城市区/沙漠穹顶/雪原穹顶分开看，白点在穹顶内，黑点=元素矿与富金属",
    ),
    ResourceMap(
        "taenia", "泰尼亚", "TaeniaStella", "",
        ("泰尼亚", "taenia", "taeniastella", "泰尼亚地图"),
        "泰尼亚是自定义图，网上没有公开的资源分布图。"
        "让服主或管理员截一张图发群里，我再把它加进机器人。",
    ),
)

MAPS_BY_KEY = {m.key: m for m in MAPS}


def has_image(m: ResourceMap) -> bool:
    return bool(m.image)


def find(text: str) -> ResourceMap | None:
    """按序号或名字找图。"""
    t = (text or "").strip().lower()
    if not t:
        return None
    if t.isdigit():
        i = int(t)
        if 1 <= i <= len(MAPS):
            return MAPS[i - 1]
        return None
    for m in MAPS:
        if t == m.key or t == m.cn.lower() or t == m.en.lower():
            return m
    for m in MAPS:
        for a in m.aliases:
            if a.lower() == t:
                return m
    # 允许"仙境图""孤岛资源"这类带尾巴的写法
    for m in MAPS:
        if t.startswith(m.cn) or t.startswith(m.en.lower()):
            return m
        for a in m.aliases:
            if t.startswith(a.lower()):
                return m
    return None


def list_text() -> str:
    lines = [f"地图资源分布（共 {len(MAPS)} 张，发 /资源 序号 或 /资源 地图名）"]
    for i, m in enumerate(MAPS, 1):
        tag = "" if has_image(m) else "（暂没图）"
        lines.append(f"{i}. {m.cn} {m.en}{tag}")
    lines.append("例：/资源 6  或  /资源 迷失岛")
    return "\n".join(lines)

