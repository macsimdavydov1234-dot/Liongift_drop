"""Каталог подарков, кейсов, ивент-лавки. Цены в звёздах."""
from config import CASE_DROP_CAP

def rarity_for(price):
    if price >= 100_000: return "Mythic"
    if price >= 20_000: return "Legendary"
    if price >= 3_000: return "Epic"
    if price >= 700: return "Rare"
    return "Common"

_G = [  # id, emoji, name, price
    ("candy", "🍬", "Конфета", 100), ("cookie", "🍪", "Печенька", 120), ("rose", "🌹", "Роза", 150),
    ("bear", "🧸", "Мишка", 200), ("heart", "💝", "Сердце", 250), ("cake", "🎂", "Торт", 300),
    ("balloon", "🎈", "Шарик", 350), ("gift", "🎁", "Подарок", 450), ("cupcake", "🧁", "Капкейк", 550),
    ("flowers", "💐", "Букет", 700), ("champ", "🍾", "Шампанское", 900), ("trophy", "🏆", "Кубок", 1_200),
    ("ring", "💍", "Кольцо", 1_600), ("rocket", "🚀", "Ракета", 2_200), ("unicorn", "🦄", "Единорог", 3_000),
    ("hat", "🎩", "Цилиндр", 4_000), ("crystal", "🔮", "Шар судьбы", 5_500), ("guitar", "🎸", "Гитара", 7_500),
    ("lamp", "🪔", "Лампа джинна", 10_000), ("dragon", "🐉", "Дракон", 14_000), ("crown", "👑", "Корона", 20_000),
    ("gem", "💎", "Бриллиант", 28_000), ("moon", "🌙", "Луна", 38_000), ("phoenix", "🔥", "Феникс", 52_000),
    ("comet", "☄️", "Комета", 66_000), ("planet", "🪐", "Сатурн", 80_000),
    # только из апгрейдов/контрактов (> 80 000)
    ("castle", "🏰", "Замок", 120_000), ("yacht", "🛥️", "Яхта", 180_000), ("galaxy", "🌌", "Галактика", 260_000),
    ("lion", "🦁", "Золотой Лев", 380_000), ("star", "🌟", "Звезда Вечности", 500_000),
    # новогодние обычные
    ("tree", "🎄", "Ёлочка", 400), ("mitten", "🧤", "Варежки", 300), ("bell", "🔔", "Колокольчик", 600),
    ("orn", "🎇", "Бенгальский огонь", 1_000), ("sled", "🛷", "Санки", 2_500), ("snowglobe", "🔮", "Снежный шар", 6_000),
]
GIFTS = {}
for gid, e, n, p in _G:
    GIFTS[gid] = dict(id=gid, emoji=e, name=n, price=p, rarity=rarity_for(p), animated=False, anim=None)

# Анимационные подарки: anim = ключ CSS-анимации, tier 1..4 — чем выше, тем сложнее анимация
ANIMATED = [
    ("a_crystal", "❄️", "Анимация: Кристальная снежинка", 3_000, "crystal", 1),
    ("a_snowman", "⛄", "Анимация: Снеговик", 9_000, "snowman", 2),
    ("a_deer", "🦌", "Анимация: Олень в упряжке", 25_000, "deer", 3),
    ("a_santa", "🎅", "Анимация: Дед Мороз", 70_000, "santa", 4),
    # эксклюзив Зимней лавки (нет в кейсах)
    ("a_aurora", "🌌", "Анимация: Северное сияние", 40_000, "aurora", 4),
    ("a_fireworks", "🎆", "Анимация: Салют", 15_000, "fireworks", 3),
]
for gid, e, n, p, anim, tier in ANIMATED:
    GIFTS[gid] = dict(id=gid, emoji=e, name=n, price=p, rarity=rarity_for(p), animated=True, anim=anim, tier=tier)
# эксклюзивные обычные подарки лавки
GIFTS["x_iceheart"] = dict(id="x_iceheart", emoji="🩵", name="Ледяное сердце", price=5_000, rarity="Epic", animated=False, anim=None)
GIFTS["x_starfrost"] = dict(id="x_starfrost", emoji="✨", name="Звёздный иней", price=12_000, rarity="Epic", animated=False, anim=None)

def gift_by_name(name):
    name = name.strip().lower()
    for g in GIFTS.values():
        if g["id"] == name or g["name"].lower() == name:
            return g
    return None

def sell_price(g):
    return int(g["price"] * (1.0 if g["animated"] else 0.8))  # анимации продаются дороже

# ---------------- КЕЙСЫ ----------------
REG = [g for g in GIFTS.values() if not g["animated"] and not g["id"].startswith("x_")
       and g["id"] not in ("tree", "mitten", "bell", "orn", "sled", "snowglobe")]

def _build(price, pool, rare_extra=None, boost=1.0, rtp=0.9):
    """Таблица дропа: предметы ~[0.15p .. 16p], вес ~ 1/price^a (a подбирается под RTP).
    Никогда не содержит предметов дороже CASE_DROP_CAP."""
    items = [g for g in pool if price * 0.15 <= g["price"] <= min(CASE_DROP_CAP, price * 16)]
    if rare_extra:
        items += [g for g in rare_extra if g["price"] <= CASE_DROP_CAP and g not in items]
    def mk(a):
        w = {g["id"]: (1 / g["price"] ** a) * (boost if g["price"] > price * 3 else 1) for g in items}
        tot = sum(w.values())
        return [(gid, v / tot) for gid, v in w.items()]
    lo, hi = 0.0, 6.0
    for _ in range(60):
        a = (lo + hi) / 2
        ev = sum(GIFTS[g]["price"] * p for g, p in mk(a))
        if ev > price * rtp: lo = a
        else: hi = a
    table = mk(hi)
    table.sort(key=lambda x: GIFTS[x[0]]["price"])
    return table

CASES = {}
def _case(cid, name, price, emoji, color, **kw):
    pool = kw.pop("pool", REG)
    CASES[cid] = dict(id=cid, name=name, price=price, emoji=emoji, color=color, event=kw.get("event", False),
                      cover=kw.get("cover"), table=_build(price, pool, kw.get("extra"), kw.get("boost", 1.0)))

_case("start", "Стартовый", 100, "📦", "#6b7280")
_case("bronze", "Бронзовый", 500, "🥉", "#b45309")
_case("silver", "Серебряный", 2000, "🥈", "#9ca3af")
_case("gold", "Золотой", 5000, "🥇", "#f59e0b")
_case("ruby", "Рубиновый", 10000, "❤️‍🔥", "#e11d48")
_case("elite", "Элитный", 20000, "💠", "#8b5cf6")
_case("cosmic", "Космический", 35000, "🌠", "#0ea5e9")
_case("legend", "Легендарный", 50000, "🔱", "#facc15")
NY = [GIFTS[x] for x in ("tree", "mitten", "bell", "orn", "sled", "snowglobe")]
A = {g["anim"]: g for g in GIFTS.values() if g["animated"]}
_case("ny_crystal", "Снежинка-кристалл", 1500, "❄️", "#67e8f9", event=True, cover="crystal",
      pool=REG + NY, extra=[A["crystal"]], boost=1.6)
_case("ny_snowman", "Снеговик", 4000, "⛄", "#e0f2fe", event=True, cover="snowman",
      pool=REG + NY, extra=[A["snowman"], A["crystal"]], boost=1.6)
_case("ny_deer", "Олень", 12000, "🦌", "#a16207", event=True, cover="deer",
      pool=REG + NY, extra=[A["deer"], A["snowman"]], boost=1.6)
_case("ny_santa", "Дед Мороз", 30000, "🎅", "#dc2626", event=True, cover="santa",
      pool=REG + NY, extra=[A["santa"], A["deer"]], boost=1.6)

# жёсткая проверка при импорте
for c in CASES.values():
    assert all(GIFTS[g]["price"] <= CASE_DROP_CAP for g, _ in c["table"]), c["id"]

SHOP = [  # Зимняя лавка: цена в снежинках
    ("x_iceheart", 800), ("x_starfrost", 1800), ("a_fireworks", 2500), ("a_aurora", 6000),
]
HOUSE_LEVELS = [  # (название, цена улучшения до этого уровня)
    ("Иглу", 0), ("Домик", 600), ("Дворец", 2500),
]
HOUSE_UPGRADES = {  # ключ: (название, цена, описание)
    "garland": ("Гирлянды", 300, "+снежинки с дропов"),
    "snowman": ("Снеговик", 500, "+шанс редкого лута"),
    "deer": ("Олень", 700, "скидка на ивент-кейсы"),
    "tree": ("Ёлка", 900, "+1 спин Санта-рулетки в день"),
}
WHEEL = [  # (тип, значение, вес, подпись)
    ("stars", 100, 25, "100 ⭐"), ("snow", 50, 25, "50 ❄️"), ("coal", 0, 20, "Уголёк"),
    ("stars", 500, 10, "500 ⭐"), ("snow", 200, 12, "200 ❄️"), ("gift", "tree", 5, "Ёлочка"),
    ("stars", 2000, 2, "2000 ⭐"), ("gift", "a_crystal", 1, "Анимация"),
]
