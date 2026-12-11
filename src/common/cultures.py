from __future__ import annotations

import json
from typing import Any

DEFAULT_CULTURE = "slavic"

_HOT_ZONE_FORBIDDEN_PL = (
    "pustynia, półpustynia, afrykańska sawanna z akacjami, suchy step z "
    "rozproszonymi krzakami, wyschnięta spalona słońcem równina, "
    "piaszczysty/skalisty grunt stref gorących, tropikalna dżungla, "
    "palmy i ciepłe południowe wybrzeże"
)

CULTURES: dict[str, dict[str, str]] = {
    "slavic": {
        "label_pl": "Słowiańska",
        "focus_pl": (
            "przedchrześcijańska Słowiańszczyzna — plemiona słowiańskie "
            "IX-X wieku"
        ),
        "period_anchor_en": (
            "Period: pre-Christian Slavic tribes, 9th-10th century, "
            "hand-forged iron, hand-carved wood, woven linen clothing "
            "with red embroidered geometric patterns, thatched roofs."
        ),
        "setting_anchor_en": (
            "Setting: temperate Northern European landscape, deciduous "
            "and coniferous forest, green meadows, rivers, cool climate."
        ),
        "biome_allowed_pl": (
            "umiarkowany krajobraz Europy Środkowej/Północnej — las "
            "liściasty i iglasty, zielone łąki i polany, rzeki, "
            "strumienie, pagórki, mokradła, zimą śnieg; chłodny, "
            "wilgotny klimat strefy umiarkowanej"
        ),
        "biome_forbidden_pl": _HOT_ZONE_FORBIDDEN_PL,
        "wan_negative_extra": "",
    },
    "celtic": {
        "label_pl": "Celtycka",
        "focus_pl": (
            "kultura celtycka epoki żelaza — druidzi i plemiona celtyckie "
            "Europy Zachodniej, III-I wiek przed naszą erą"
        ),
        "period_anchor_en": (
            "Period: Iron Age Celtic tribes, 3rd-1st century BC, La Tene "
            "bronze and iron craft, golden torcs, round wooden houses "
            "with conical thatched roofs, woven wool cloth in checked "
            "patterns."
        ),
        "setting_anchor_en": (
            "Setting: Atlantic Western European landscape, green rolling "
            "hills, ancient oak groves, misty moors, standing stones, "
            "rocky sea coast, mild wet climate."
        ),
        "biome_allowed_pl": (
            "atlantycki krajobraz Europy Zachodniej — zielone pagórki, "
            "pradawne dębowe gaje, mgliste wrzosowiska, stojące kamienie, "
            "skalisty brzeg morza; łagodny, wilgotny klimat"
        ),
        "biome_forbidden_pl": _HOT_ZONE_FORBIDDEN_PL,
        "wan_negative_extra": "",
    },
    "nordic": {
        "label_pl": "Nordycka",
        "focus_pl": (
            "kultura nordycka epoki wikingów — Skandynawia, IX-X wiek, "
            "żegluga i seidr"
        ),
        "period_anchor_en": (
            "Period: Viking Age Norse, 9th-10th century, clinker-built "
            "wooden ships, pattern-welded iron swords, carved "
            "runestones, wool and fur garments, timber longhouses with "
            "turf roofs."
        ),
        "setting_anchor_en": (
            "Setting: Scandinavian landscape, deep fjords, cold grey "
            "sea, pine and birch forest, rocky shores, snow-capped "
            "mountains, pale northern light."
        ),
        "biome_allowed_pl": (
            "krajobraz skandynawski — głębokie fiordy, zimne szare "
            "morze, las sosnowo-brzozowy, skaliste wybrzeże, ośnieżone "
            "góry, blade północne światło"
        ),
        "biome_forbidden_pl": _HOT_ZONE_FORBIDDEN_PL,
        "wan_negative_extra": "",
    },
    "germanic": {
        "label_pl": "Germańska",
        "focus_pl": (
            "wczesne plemiona germańskie — I-V wiek, pradawna puszcza i "
            "prawo plemienne"
        ),
        "period_anchor_en": (
            "Period: early Germanic tribes, 1st-5th century, bog iron "
            "smelting, timber halls of wattle and daub, woolen tunics, "
            "bronze brooches."
        ),
        "setting_anchor_en": (
            "Setting: primeval Central European lowland, vast ancient "
            "forest of oak and beech, dark swamps and peat bogs, river "
            "valleys, cool damp climate."
        ),
        "biome_allowed_pl": (
            "pradawna puszcza Europy Środkowej — gęsty, stary las "
            "dębowo-bukowy, mroczne bagna i torfowiska, doliny rzek; "
            "chłodny, wilgotny klimat"
        ),
        "biome_forbidden_pl": _HOT_ZONE_FORBIDDEN_PL,
        "wan_negative_extra": "",
    },
    "baltic": {
        "label_pl": "Bałtyjska",
        "focus_pl": (
            "przedchrześcijańskie plemiona bałtyjskie — Bałtowie, "
            "bursztyn i najstarsze zachowane tradycje, X-XII wiek"
        ),
        "period_anchor_en": (
            "Period: pre-Christian Baltic tribes, 10th-12th century, "
            "polished amber ornaments, carved wooden idols, linen cloth "
            "from flax, log-built farmsteads."
        ),
        "setting_anchor_en": (
            "Setting: Baltic landscape, sandy sea coast, pine forest, "
            "clear lakes and marshes, lime tree groves, cool maritime "
            "climate."
        ),
        "biome_allowed_pl": (
            "krajobraz bałtyjski — piaszczyste wybrzeże morza, las "
            "sosnowy, czyste jeziora i mokradła, lipowe gaje; chłodny "
            "klimat morski"
        ),
        "biome_forbidden_pl": _HOT_ZONE_FORBIDDEN_PL,
        "wan_negative_extra": "",
    },
    "scythian_sarmatian": {
        "label_pl": "Scytyjsko-sarmacka",
        "focus_pl": (
            "Scytowie i Sarmaci — koczownicy wielkiego stepu "
            "euroazjatyckiego, konie, łuki i kurhany"
        ),
        "period_anchor_en": (
            "Period: Scythian and Sarmatian steppe nomads, 5th century "
            "BC, gold plaques in animal style, composite bows of horn "
            "and wood, felt and leather garments, round felt yurts, "
            "ornate horse tack."
        ),
        "setting_anchor_en": (
            "Setting: vast Eurasian steppe, open feather-grass plain "
            "stretching to the horizon, low kurgan burial mounds, herds "
            "of horses, wide sky, dry continental climate."
        ),
        "biome_allowed_pl": (
            "wielki step euroazjatycki — otwarta trawiasta równina po "
            "horyzont, ostnica falująca na wietrze, niskie kurhany, "
            "stada koni, szerokie niebo; suchy klimat kontynentalny"
        ),
        "biome_forbidden_pl": (
            "afrykańska sawanna z akacjami i afrykańską megafauną "
            "(słonie, lwy, zebry, żyrafy), piaszczysta pustynia z "
            "wydmami, tropikalna dżungla, gęsty las jako główna sceneria"
        ),
        "wan_negative_extra": "",
    },
    "thracian_dacian": {
        "label_pl": "Tracko-dacka",
        "focus_pl": (
            "Trakowie i Dakowie — złoto, góry i sanktuaria jaskiniowe, "
            "IV wiek przed naszą erą - I wiek naszej ery"
        ),
        "period_anchor_en": (
            "Period: Thracian and Dacian tribes, 4th century BC - 1st "
            "century AD, masterwork gold and silver vessels, stone "
            "mountain fortresses of cut blocks, curved falx blades, "
            "painted pottery."
        ),
        "setting_anchor_en": (
            "Setting: Carpathian and Balkan mountain landscape, rocky "
            "peaks and caves, dense beech forest on steep slopes, "
            "mountain vineyards, deep river gorges."
        ),
        "biome_allowed_pl": (
            "krajobraz Karpat i Bałkanów — skaliste szczyty, jaskinie, "
            "gęsty las bukowy na stromych zboczach, górskie winnice, "
            "głębokie wąwozy rzeczne"
        ),
        "biome_forbidden_pl": _HOT_ZONE_FORBIDDEN_PL,
        "wan_negative_extra": "",
    },
    "universal": {
        "label_pl": "Uniwersalna (Digital Grove)",
        "focus_pl": (
            "uniwersalna mądrość przodków dawnej Europy — motywy wspólne "
            "wielu kulturom przedchrześcijańskim (ogień, schronienie, "
            "woda, nawigacja, zioła, rzemiosło)"
        ),
        "period_anchor_en": (
            "Period: ancient pre-Christian Europe, hand-forged iron "
            "tools, hand-carved wood, woven natural cloth, handmade "
            "pottery."
        ),
        "setting_anchor_en": (
            "Setting: wild untouched European nature, forest, rivers, "
            "meadows, mountains, open sky, natural light."
        ),
        "biome_allowed_pl": (
            "dzika przyroda dawnej Europy — las, rzeki, łąki, góry, "
            "wybrzeże, otwarte niebo (dobierz konkretny krajobraz do "
            "treści zdania, zawsze europejski)"
        ),
        "biome_forbidden_pl": (
            "afrykańska sawanna, pustynia, tropikalna dżungla, "
            "współczesny krajobraz miejski"
        ),
        "wan_negative_extra": "",
    },
}


def list_cultures() -> list[dict[str, str]]:
    return [{"id": cid, "label": c["label_pl"]} for cid, c in CULTURES.items()]


def is_valid_culture(culture_id: str) -> bool:
    return culture_id in CULTURES


def get_culture(culture_id: str | None) -> dict[str, str]:
    if culture_id in CULTURES:
        return CULTURES[culture_id]
    return CULTURES[DEFAULT_CULTURE]


def read_podcast_culture(paths: Any) -> str:
    try:
        with paths.source_json.open("r", encoding="utf-8") as f:
            source_data = json.load(f)
    except (OSError, json.JSONDecodeError):
        return DEFAULT_CULTURE
    culture_id = source_data.get("culture")
    return culture_id if culture_id in CULTURES else DEFAULT_CULTURE


def historical_truth_system_prompt(culture_id: str | None) -> str:
    profile = get_culture(culture_id)
    return (
        "Jesteś asystentem researchera tworzącego materiał o historii "
        "przedchrześcijańskiej Europy. Temat bieżącego odcinka: "
        f"{profile['focus_pl']}. Twoim obowiązkiem jest trzymać się "
        "źródeł, nie koloryzować, nie wymyślać faktów historycznych. "
        "Zero fantasy, zero romantyczno-narodowej stylizacji, zero "
        "turbosłowianizmu, zero paleo-nacjonalizmu."
    )


def period_setting_anchor(culture_id: str | None) -> str:
    profile = get_culture(culture_id)
    return f"{profile['period_anchor_en']} {profile['setting_anchor_en']}"


def wan_negative_extra(culture_id: str | None) -> str:
    return get_culture(culture_id)["wan_negative_extra"].strip()