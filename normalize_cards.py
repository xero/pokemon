#!/usr/bin/env python3
"""Re-fetch raw card data, normalize it, rewrite cards.csv.

Normalizations applied:
  * "Pokmon" / "Pokemon" -> "Pokémon"; "Poke Ball" -> "Poké Ball"
  * "Ability —" -> "Ability:"  (source uses both)
  * Trainer subtypes always prefixed "Trainer - "; Energy as "Energy - Basic/Special"
  * Whitespace collapsed, stray punctuation spacing tidied
  * Redundant card-number suffix stripped from name (moved to card_number)
  * type_hp_stage split into atomic card_type / hp / stage, compound kept
  * regulation_mark and standard_legal resolved per printing, not per set
  * owned carried over from product-ids.tsv as 1 or 0
  * the Bling Deck prints in bling-ids.tsv written to bling.csv, same columns
    with the set code their deck table uses in place of owned
  * attacks, weakness, resistance, and retreat cost carried through; the
    description field holds only the Ability, so attacks are where most of
    a card's printed text actually lives
"""
import csv, html, json, re, subprocess, sys, time
from pathlib import Path

ROOT = Path(__file__).parent
ASSETS = ROOT / "assets"
ASSETS.mkdir(exist_ok=True)
RAW = ROOT / "raw-cards.json"
API = "https://mp-search-api.tcgplayer.com/v1/search/request?q=&isList=false"
CDN = "https://tcgplayer-cdn.tcgplayer.com/product/{id}_in_1000x1000.jpg"
# A phone browser, not curl's default or a bare "Mozilla/5.0".
UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_6 like Mac OS X) AppleWebKit/605.1.15 "
      "(KHTML, like Gecko) Version/26.0 Mobile/15E148 Safari/604.1")

# id / url / owned. owned is 1 unless someone marked the card 0, which is what
# puts it on the pull list. The # lines at the top of the file are its notes.
rows = [l.split("\t") for l in (ROOT / "product-ids.tsv").read_text().splitlines()
        if l.strip() and not l.startswith("#")]
pid_to_url = {int(float(r[0])): r[1] for r in rows}
pid_owned = {int(float(r[0])): "0" if len(r) > 2 and r[2].strip() == "0" else "1"
             for r in rows}
ids = list(pid_to_url)

# The Bling Deck prints: id / url / "TWM 211", the set code and number a deck's
# Copies table names them by. add_bling.py writes the seed. They become
# bling.csv rather than rows in cards.csv, because cards.csv is ownership and
# these are neither owned nor wanted; only the deck pages read bling.csv.
BLING_SEED = ROOT / "bling-ids.tsv"
bling_seed = [l.split("\t") for l in (BLING_SEED.read_text(encoding="utf-8").splitlines()
                                       if BLING_SEED.exists() else [])
              if l.strip() and not l.startswith("#")]
bling_ids = [(int(float(r[0])), r[1], r[2].split(" ")[0].strip())
             for r in bling_seed if len(r) > 2]


def fetch(chunk):
    body = json.dumps({
        "algorithm": "sales_synonym_v2", "from": 0, "size": len(chunk),
        "filters": {"term": {"productLineName": ["pokemon", "pokemon-japan"], "productId": chunk},
                    "range": {}, "match": {}},
        "listingSearch": {"context": {"cart": {}},
                          "filters": {"term": {}, "range": {},
                                      "exclude": {"channelExclusion": 0}}},
        "context": {"cart": {}, "shippingCountry": "US"},
        "sort": {"field": "product-sorting-name", "order": "asc"}})
    out = subprocess.run(["curl", "-s", API, "-H", "Content-Type: application/json",
                          "-A", UA, "-d", body, "--max-time", "40"],
                         capture_output=True, text=True).stdout
    return json.loads(out)["results"][0]["results"]


products = {}
if RAW.exists():
    products = {int(k): v for k, v in json.loads(RAW.read_text()).items()}

# top up rather than all-or-nothing: adding one card to the seed should cost one
# request, not a refetch of everything already cached.
every = list(dict.fromkeys(ids + [b[0] for b in bling_ids]))
todo = [i for i in every if i not in products]
if todo:
    print(f"  {len(products)} cached, fetching {len(todo)}", file=sys.stderr)
    for i in range(0, len(todo), 40):
        for p in fetch(todo[i:i + 40]):
            products[int(float(p["productId"]))] = p
        print(f"  fetched {len(products)}/{len(every)}", file=sys.stderr)
        time.sleep(1.0)
    RAW.write_text(json.dumps({str(k): v for k, v in products.items()}))


def accents(s):
    s = re.sub(r"\bPok[eé]?mon\b", "Pokémon", s)
    s = re.sub(r"\bPokmon\b", "Pokémon", s)
    s = re.sub(r"\bPoke Ball\b", "Poké Ball", s)
    return s


def clean_text(s):
    if not s:
        return ""
    s = re.sub(r"<[^>]+>", " ", s)
    # some rows carry wiki italics around the reminder text rather than markup
    # the tag strip above catches: Binding Mochi arrives as "do 40 more damage
    # ''(before applying Weakness and Resistance)''". two apostrophes in a row
    # never occur in real card text, so dropping them all is safe.
    s = re.sub(r"''+", "", s)
    s = html.unescape(s)
    s = s.replace("\r", " ").replace("\n", " ")
    s = accents(s)
    s = re.sub(r"\s*•\s*", " • ", s)
    s = re.sub(r"\s+", " ", s).strip()          # collapse first, so ^ anchors work
    s = re.sub(r"^Ability\s*[—–-]\s*", "Ability: ", s)
    s = re.sub(r"\s+([,.;:)])", r"\1", s)
    return s


ENERGY_TYPE = {"G": "Grass", "R": "Fire", "W": "Water", "L": "Lightning",
               "P": "Psychic", "F": "Fighting", "D": "Darkness", "M": "Metal",
               "Y": "Fairy", "N": "Dragon"}


# Upstream typos worth correcting on the way past. TCGplayer appears to run a
# letter-to-energy-symbol substitution over its own text, which turned the
# attack "Spill the Tea" into "Spi[LL] the Tea".
TEXT_FIXES = [(re.compile(r"(?<=[a-z])\[([A-Z]+)\](?=[a-z ])"), lambda m: m.group(1).lower()),
              # Dragapult ex's attack is printed "Phantom Dive"; the listing says "Drive".
              (re.compile(r"\bPhantom Drive\b"), "Phantom Dive")]

# The Japanese line spells energy out where the English line abbreviates it.
ENERGY_ABBR = {v: k for k, v in ENERGY_TYPE.items()} | {"Colorless": "C"}


def normalize_energy(s):
    """Put every attack cost in one notation.

    Three styles show up in the source for the same thing. The Japanese line
    spells energy out as "[Darkness][Darkness]". The English line abbreviates
    to "[DD]" but writes colorless as a count, so "[1RR]" and "[RC]" and "[3]"
    are all in play, and "[D1]" even puts the count second.

    Everything ends up as one bracket of letters with colorless written out as
    C per symbol, so "[1RR]" becomes "[CRR]" and "[3]" becomes "[CCC]". The
    order the source used is kept, since that is the order printed on the card.
    """
    s = re.sub(r"\[([A-Z][a-z]+)\]",
               lambda m: "[" + ENERGY_ABBR.get(m.group(1), m.group(1)) + "]", s)
    while True:                                   # [D][D] -> [DD]
        merged = re.sub(r"\[([A-Z]+)\]\[([A-Z]+)\]", r"[\1\2]", s)
        if merged == s:
            break
        s = merged
    # a digit is a count of colorless symbols, not a symbol of its own
    return re.sub(r"\[([A-Z0-9]+)\]",
                  lambda m: "[" + re.sub(r"\d", lambda d: "C" * int(d.group()),
                                         m.group(1)) + "]", s)


def clean_attack(s):
    """Tidy an attack, keeping the split between its header and its effect text.

    The source reads "[1RR] Flamethrower (50)\\r\\n<br>Discard 1 Fire Energy...",
    and that break is the only thing separating the cost and damage from the
    rules text, so it becomes " - " before the tag stripper eats it. A handful
    of cards use a bare newline with no <br> at all, which is why the tag is
    optional here.
    """
    if not s:
        return ""
    s = str(s)
    for pat, repl in TEXT_FIXES:
        s = pat.sub(repl, s)
    s = re.sub(r"\s*(?:\r?\n\s*)?<br\s*/?>\s*", " - ", s)
    s = re.sub(r"\s*\r?\n\s*", " - ", s)
    return normalize_energy(clean_text(s))


def clean_description(s):
    """Split an ability's name from its rules text.

    The source wraps the name as "<strong>Ability: Agile</strong> If this
    Pokemon has no Energy...". Once tags are stripped the two run together into
    "Agile If this Pokemon...". The <strong> is a real boundary, so it is used
    rather than guessing at where the name ends from capitalisation.

    That markup is not always well formed. One card closes the tag with a
    second <strong>, another never closes it and lets the <br> do the work, so
    the name is taken as running to whichever of those turns up first.
    """
    if not s:
        return ""
    m = re.match(r"\s*<strong>\s*(.*?)\s*"
                 r"(?:</strong>|<strong>|<br\s*/?>|\r?\n)(.*)$", str(s), re.S)
    if not m:
        return normalize_energy(clean_text(s))
    name = re.sub(r"^Ability\s*[:—–-]\s*", "", clean_text(m.group(1)))
    body = clean_text(m.group(2))
    return normalize_energy(f"{name} - {body}" if body else name)


def strip_number(name, number):
    """Remove the card number from the product name; card_number carries it.

    Handles it appearing mid-name ("Welder - 189/214 (#25 ...)") and
    zero-padded against an unpadded source value ("- 007" vs number "7").
    """
    variants = set()
    if number:
        head, _, tail = number.partition("/")
        bare = head.lstrip("0") or head
        for f in {head, bare, bare.zfill(2), bare.zfill(3)}:
            variants.add(f"{f}/{tail}" if tail else f)
            variants.add(f)
    for v in sorted(filter(None, variants), key=len, reverse=True):
        name = re.sub(r"\s*-\s*" + re.escape(v) + r"(?=\s|\(|$)", " ", name)
        name = re.sub(r"\s*\(" + re.escape(v) + r"\)", " ", name)
    name = re.sub(r"\s*-\s*SWSH\d+(?=\s|\(|$)", " ", name)
    return re.sub(r"\s+", " ", name).strip()




ENERGY_NAMES = set(ENERGY_TYPE.values()) | {"Colorless"}

# The Japanese line writes stages without spacing. Left alone they read as
# "MegaEX" in the middle of a table.
STAGE_FIX = {"megaex": "Mega ex", "mega ex": "Mega ex", "basicex": "Basic ex",
             "stage1": "Stage 1", "stage2": "Stage 2"}


def norm_rarity(v, product_line=""):
    """Tidy a rarity, and fill in the one TCGplayer leaves blank.

    "None" arrives as a literal string rather than an absent field. On the
    Japanese line the field is simply missing for ordinary cards, which is
    every card in a starter deck that is not the holo or the art rare, so
    those are Common.
    """
    s = accents(str(v or "").strip())
    if s.lower() == "none":
        s = ""
    if not s and "japan" in (product_line or "").lower():
        return "Common"
    return s


def type_from_attack(ca):
    """Fallback for the handful of old cards where TCGplayer has no cardTypeB."""
    for k in ("attack1", "attack2", "attack3", "attack4"):
        m = re.match(r"\s*\[([^\]]+)\]", str(ca.get(k) or ""))
        if m:
            for ch in m.group(1):
                if ch in ENERGY_TYPE:
                    return ENERGY_TYPE[ch]
    return ""


def expand_type_code(s):
    """Spell out TCGplayer's weakness/resistance shorthand.

    "Dx2" -> "Darkness ×2", "F-30" -> "Fighting -30", bare "W" -> "Water".
    Resistance comes back as the literal string "None" on cards that have
    none, which is not the same as the field being absent, so it is dropped
    here rather than surviving into the CSV as text.

    The Japanese product line writes the same thing out longhand instead, as
    "[Fighting] x2", so that form is folded in before the letter codes.
    """
    s = str(s or "").strip()
    if not s or s.lower() == "none":
        return ""

    def fmt(t, mult, mod):
        if mult:
            return f"{t} ×{mult}"
        if mod:
            return f"{t} {re.sub(r'\s+', '', mod)}"
        return t

    # the modifier is written the same way in all three forms
    tail = r"\s*(?:x\s*(\d+)|([+-]\s*\d+))?"
    m = re.fullmatch(r"\[([A-Za-z]+)\]" + tail, s)
    if m:
        return fmt(accents(m.group(1).strip().title()), m.group(2), m.group(3))
    m = re.fullmatch(r"([A-Z])" + tail, s)
    if m:
        return fmt(ENERGY_TYPE.get(m.group(1), m.group(1)), m.group(2), m.group(3))
    # the third form spells the type out with no brackets at all: "Darkness x2".
    # Left alone it kept the source's ASCII x while every other card showed ×.
    m = re.fullmatch(r"([A-Za-z]+)" + tail, s)
    if m and accents(m.group(1).title()) in ENERGY_NAMES:
        return fmt(accents(m.group(1).title()), m.group(2), m.group(3))
    return s


# --- Standard legality -------------------------------------------------------
# The 2026-27 Standard format took effect 10 April 2026: H, I, and J are legal
# and G and everything older rotated out. Marks come from regulation-marks.json,
# which fetch_regulation.py builds, because legality is a property of the
# printing rather than of the set. Prismatic Evolutions is the proof: Flareon
# 013 carries G and Flareon ex 014 carries H, in the same set.
LEGAL_MARKS = {"H", "I", "J"}

# Temporal Forces is the earliest set to carry an H mark, so anything printed
# before it rotated out no matter what it says. This resolves the whole pre-2024
# back catalogue without needing a mark for any of it.
FIRST_H_SET_RELEASE = "2024-03-22"

# Sets with no upstream data and no help from the release date. The Trick or
# Trade bundles are Halloween promo reprints; xero confirmed they are too old to
# be legal. MEE is absent too but needs no entry: it is Basic Energy, which
# never rotates.
PRE_ROTATION_SETS = {"BTA", "TTBB", "TTBB23", "TTBB24"}

# Marks read off the physical card, for printings no upstream source carries.
# pokemontcg.io has no Japanese sets at all, so these come from the letter in
# the bottom corner of the card in hand.
# Keyed either "<SET>/<number>" for a single card or "<SET>" for a whole set.
# Cards TCGplayer carries no attack or ability text for at all. Values read off
# pokemontcg.io, which does have them. Keyed "<SET>/<number>".
MANUAL_CARDS = {
    "PAF/55": {"attack1": "[C] Allure - Draw a card.",
               "attack2": "[DC] Will-O-Wisp (20)"},
    "PAF/56": {"attack1": "[DC] Dark Slumber (40) - Your opponent's Active "
                          "Pokémon is now Asleep."},
    "PAF/8": {"card_text": "Flare Veil - Prevent all effects of attacks used by "
                           "your opponent's Pokémon done to this Pokémon. "
                           "(Damage is not an effect.)",
              "attack1": "[RR] Combustion (50)"},
    # TCGplayer ships an empty description for this one, so the ability that
    # the whole tournament deck is built on was missing. Read off the card.
    "PRE/14": {"card_text": "Tera - As long as this Pokémon is on your Bench, "
                            "prevent all damage done to this Pokémon by attacks "
                            "(both yours and your opponent's)."},
    # TCGplayer lists only Rainbow DNA here and drops the second ability. Both
    # read off the card; Tera is worded the same as on Flareon ex.
    "PRE/75": {"card_text": "Rainbow DNA - This Pokémon can evolve into any "
                            "Pokémon ex that evolves from Eevee if you play it "
                            "from your hand onto this Pokémon. (This Pokémon "
                            "can't evolve during your first turn or the turn you "
                            "play it.) Tera - As long as this Pokémon is on your "
                            "Bench, prevent all damage done to this Pokémon by "
                            "attacks (both yours and your opponent's)."},
    # TCGplayer ships "Pok?mon" in this attack, a mangled é. Read off the card.
    "30C/69": {"attack1": "[PC] Miraculous Shine - Devolve each of your "
                          "opponent's evolved Pokémon by putting the highest "
                          "Stage Evolution card on it into your opponent's "
                          "hand."},
}

MANUAL_MARKS = {
    # Read off the cards themselves: Mega Gengar ex 003/021 in hand, and
    # checked again against the Art Rare Haunter 022/021. A starter deck is one
    # print run carrying one mark, so it is keyed to the set.
    "MBG": "I",
    # Surging Sparks is missing from pokemontcg.io. Every card on Bulbapedia's
    # set page carries an H, so it is keyed to the set. Scramble Switch 186/191
    # from the Mewtwo League Battle Deck is the card that needed it.
    "SSP": "H",
    # Black Bolt is missing too. Every card on Bulbapedia's set page carries an
    # I, Pokegear 3.0 084/086 included, so it is keyed to the set.
    "BLK": "I",
    # The Mega Battle Deck's Illustration Rare Haunter. Bulbapedia records no
    # mark for promos, but it is an alt-art reprint of Phantasmal Flames 055
    # (an I upstream) and its Japanese twin is the MBG Art Rare read as I
    # above. Keyed to the card, not the series: promo series outlive marks,
    # the way SVP promos span G through I.
    "MEP/27": "I",
    # The Yukihiro Tada Doublade promo, the print Fox's sword decks run.
    # pokemontcg.io has no MEP set; Limitless's card page (MEP/67) reads J,
    # the same mark as the Perfect Order 057 it reprints.
    "MEP/67": "J",
}

REG_MARKS = {}
if (ROOT / "regulation-marks.json").exists():
    REG_MARKS = json.loads((ROOT / "regulation-marks.json").read_text()).get("marks", {})


def reg_key(set_code, number):
    n = str(number or "").split("/")[0].strip()
    return f"{set_code}/{n.lstrip('0') or n}"


def legality(set_code, number, ctype, released, name="", product_line=""):
    """(regulation_mark, standard_legal) for one card.

    standard_legal answers "can this be played at our local tournaments", which
    is a stricter question than "is the mark current". Values are "yes", "no",
    "japanese", and "unknown". Unknown is deliberate: a card whose mark could
    not be resolved is not the same as one known to be illegal, and quietly
    calling it "no" would hide gaps in the lookup.
    """
    mark = (MANUAL_MARKS.get(reg_key(set_code, number))
            or MANUAL_MARKS.get(set_code)
            or REG_MARKS.get(reg_key(set_code, number), ""))

    # Language is decided before the mark. Play! Pokémon allows only English
    # cards at local and regional events in the US, whatever the mark says, so
    # a current Japanese card still cannot be played here.
    if "japan" in (product_line or "").lower():
        return mark, "japanese"

    # Basic Energy is legal from any set and carries no mark at all. Fairy is
    # the one exception, retired along with the type.
    if ctype == "Energy - Basic":
        return "", "no" if "fairy" in name.lower() else "yes"
    if mark:
        return mark, "yes" if mark in LEGAL_MARKS else "no"
    if released and released[:10] < FIRST_H_SET_RELEASE:
        return "", "no"
    if set_code in PRE_ROTATION_SETS:
        return "", "no"
    return "", "unknown"


TRAINER_SUB = {"item", "supporter", "stadium", "pokémon tool", "pokemon tool", "tool"}


def norm_type(card_type_b, hp, stage):
    t = accents((card_type_b or "").strip())
    low = t.lower().replace("trainer - ", "").strip()
    if low in TRAINER_SUB:
        sub = "Pokémon Tool" if "tool" in low else low.title()
        return f"Trainer - {sub}", "", ""
    if low in ("basic energy", "special energy"):
        return f"Energy - {low.split()[0].title()}", "", ""
    # the secret-rare Basic Energy from Sun & Moon ships as "Basic Grass
    # Energy", which the line below turned into "Energy - Basic Grass" and
    # legality() then failed to see as Basic Energy, legal from any set
    if low.startswith("basic ") and low.endswith(" energy"):
        return "Energy - Basic", "", ""
    if low.endswith(" energy"):
        return f"Energy - {low[:-7].title()}", "", ""
    st = accents(str(stage or "").strip())
    return t, str(hp or "").strip(), STAGE_FIX.get(st.lower(), st)


def build_record(pid, url):
    """One printing's row, from its cached product. Both seeds come
    through here, so a bling print reads exactly like a card we own."""
    p = products.get(pid)
    slug = re.sub(r"^.*?/pokemon(?:-japan)?/", "", url)
    card_slug = slug.split("/")[-1]
    ca = (p.get("customAttributes") or {}) if p else {}

    number = str(ca.get("number") or "").strip()
    name = accents((p.get("productName") or "").strip())
    name = strip_number(name, number)

    ctb = ca.get("cardTypeB")
    if not ctb:
        # The Japanese product line has no cardTypeB at all and instead puts the
        # energy type straight into cardType, where English puts "Pokemon".
        for c in ca.get("cardType") or []:
            if accents(str(c).title()) in ENERGY_NAMES:
                ctb = accents(str(c).title())
                break
    if not ctb:
        # Japanese Trainers put the whole "Trainer - Item" string in cardType,
        # which the energy check above steps straight past. Without this they
        # came out with no card_type at all and the collection page tried to
        # render Prime Catcher as a Pokemon.
        for c in ca.get("cardType") or []:
            if str(c).startswith(("Trainer", "Energy")):
                ctb = accents(str(c))
                break
    if not ctb and "Pokemon" in (ca.get("cardType") or []):
        ctb = type_from_attack(ca)
        if ctb:
            print(f"  note: derived type {ctb!r} from attack cost for {name}", file=sys.stderr)
    ctype, hp, stage = norm_type(ctb, ca.get("hp"), ca.get("stage"))
    mark, legal = legality(p.get("setCode") if p else "", number, ctype,
                           ca.get("releaseDate") or "", name,
                           (p.get("productLineName") or "") if p else "")
    ths = " / ".join(x for x in (ctype, hp, stage) if x)

    img_name = f"{pid}_{card_slug}.jpg"
    if not (ASSETS / img_name).exists():
        rc = subprocess.run(["curl", "-s", "-f", "-A", UA, "-o", str(ASSETS / img_name),
                             CDN.format(id=pid), "--max-time", "40"]).returncode
        if rc != 0:
            print(f"  WARNING: image download failed for {name}", file=sys.stderr)
            img_name = ""
        else:
            print(f"  downloaded {img_name}", file=sys.stderr)

    record = {
        "name": name,
        "set_name": accents((p.get("setName") or "").strip()),
        "card_number": number,
        "rarity": norm_rarity(p.get("rarityName"),
                              p.get("productLineName")) if p else "",
        "product_line": (p.get("productLineName") or "") if p else "",
        "card_type": ctype,
        "hp": hp,
        "stage": stage,
        "type_hp_stage": ths,
        "card_text": clean_description(ca.get("description")),
        "attack1": clean_attack(ca.get("attack1")),
        "attack2": clean_attack(ca.get("attack2")),
        "attack3": clean_attack(ca.get("attack3")),
        "attack4": clean_attack(ca.get("attack4")),
        "weakness": expand_type_code(ca.get("weakness")),
        "resistance": expand_type_code(ca.get("resistance")),
        "retreat_cost": str(ca.get("retreatCost") or "").strip(),
        "regulation_mark": mark,
        "standard_legal": legal,
        "image_file": img_name,
        "source_url": url,
    }
    record.update(MANUAL_CARDS.get(reg_key(p.get("setCode") if p else "", number), {}))
    return record


records = []
for pid in ids:
    record = build_record(pid, pid_to_url[pid])
    record["owned"] = pid_owned.get(pid, "1")
    records.append(record)

records.sort(key=lambda r: (r["set_name"], r["name"]))
cols = ["name", "set_name", "card_number", "rarity", "product_line",
        "card_type", "hp", "stage",
        "type_hp_stage", "card_text", "attack1", "attack2", "attack3", "attack4",
        "weakness", "resistance", "retreat_cost",
        "regulation_mark", "standard_legal",
        "image_file", "owned", "source_url"]
with open(ROOT / "cards.csv", "w", newline="", encoding="utf-8") as f:
    w = csv.DictWriter(f, fieldnames=cols, lineterminator="\n")
    w.writeheader()
    w.writerows(records)

print(f"rows={len(records)} owned={sum(r['owned'] == '1' for r in records)} "
      f"pull={sum(r['owned'] == '0' for r in records)}")

# bling.csv: the same columns, with the deck table's set code in place of
# owned, so a deck page finds a print by the code and number its table uses
# without knowing that TCGplayer calls Limitless's SUM "SM01".
bling = []
for pid, url, code in bling_ids:
    record = build_record(pid, url)
    record["code"] = code
    bling.append(record)
bling.sort(key=lambda r: (r["set_name"], r["name"], r["card_number"]))
bling_cols = ["name", "code"] + [c for c in cols[1:] if c != "owned"]
with open(ROOT / "bling.csv", "w", newline="", encoding="utf-8") as f:
    w = csv.DictWriter(f, fieldnames=bling_cols, lineterminator="\n")
    w.writeheader()
    w.writerows(bling)
print(f"bling={len(bling)}")
