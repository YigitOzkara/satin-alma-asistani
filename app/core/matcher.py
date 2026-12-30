"""Sıkı yapı malzemesi başlık eşleştirme ve güven skoru (confidence_score) hesabı."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Dict, List, Set, Tuple

from app.core.normalizer import fold_tr
from app.models import MaterialItem

MIN_WINNER_CONFIDENCE = 0.70

_STOP_WORDS: Set[str] = {
    "ve", "ile", "icin", "veya", "adet", "paket", "kutu", "koli", "torba",
    "kova", "tip", "tipi", "sinif", "standart", "urun", "malzeme", "ml",
    "cm", "mm", "kg", "gr", "m2", "lt", "l", "m", "renk", "seciniz",
}

_MODIFIER_WORDS: Set[str] = {
    "standart", "beyaz", "siyah", "gri", "seffaf", "mat", "parlak", "yeni",
    "tip", "sinif", "genel", "amacli", "antibakteriyel", "derzli", "acik",
    "koyu", "natural", "saten", "duz", "klasik", "eko", "eco", "pro",
}

_TOKEN_RE = re.compile(r"[a-z0-9]+(?:[x.,][a-z0-9]+)?")
_DIM_RE = re.compile(r"\b\d+(?:[x.,]\d+)?\b")

# Kullanıcı sorgusunda açıkça geçmiyorsa başlıkta bulunması aksesuar/yan ürün sayılan kökler
ACCESSORY_STEMS: Set[str] = {
    # Bağlantı / montaj elemanları
    "dubel", "vida", "civata", "somun", "pul", "civi", "aski", "kelepce", "kanca",
    "klips", "aparat", "tutucu", "montaj", "tapa",
    # Alet / uç / sarf
    "kalip", "tabanca", "bicak", "testere", "matkap", "kesici", "delici",
    "delme", "panc", "karot", "lokma", "zimpara", "mala", "spatul", "spatula",
    "raspa", "firca", "pense", "makas", "soyucu", "anahtar", "terazi",
    # Temizleyici / dekor / alakasız e-ticaret gürültüsü
    "sokucu", "temizleyici", "temizleme", "tiner", "etiket", "folyo",
    "sticker", "gorunumlu", "desenli", "mama", "oyuncak", "sehpa",
    "koltuk", "sandalye", "pisuvar", "rezervuar", "tarak", "grese",
}

# Çok kelimeli negatif ifadeler (kullanıcı sorgusunda yoksa elenir)
_NEGATIVE_PHRASES: Tuple[str, ...] = (
    "duvar kagidi",
    "parke alti",
    "ses yalitimi 3mm",
    "gorunumlu",
    "tugla duvar montaj",
    "alcipan duvar ici",
    "sıcak silikon tabanca",
    "sicak silikon tabanca",
    "kum ve mama",
)

# Malzeme bazlı zorunlu ana kelime ve ek negatif aksesuar kökleri
MATERIAL_RULES: Dict[str, Dict[str, Set[str]]] = {
    "tugla": {
        "required": {"tugla", "briket", "gazbeton", "ytong", "blok"},
        "negative": {
            "dubel", "vida", "civi", "kalip", "panel", "folyo", "sticker",
            "pisuvar", "montaj", "bicak", "matkap", "panc", "delme", "karot",
        },
    },
    "cimento": {
        "required": {"cimento"},
        "negative": {
            "kalip", "kova", "bicak", "testere", "fiber", "tezgah",
            "porselen", "seramik", "gorunumlu", "efekt", "sokucu", "boya",
        },
    },
    "demir": {
        "required": {"demir", "nervurlu", "profil"},
        "negative": {
            "aski", "kelepce", "bicak", "testere", "kesici", "boya",
            "dubel", "vida", "kanca", "raf", "sehpa", "masa", "dolap",
        },
    },
    "profil": {
        "required": {"profil"},
        "negative": {
            "aski", "kelepce", "bicak", "kesici", "vida", "dubel",
            "sehpa", "masa",
        },
    },
    "boya": {
        "required": {"boya", "astar"},
        "negative": {
            "firca", "rulo", "tabanca", "sokucu", "bant", "tiner",
            "tepsi", "izgara", "karistirici", "tulum",
        },
    },
    "seramik": {
        "required": {"seramik", "fayans", "granit", "porselen", "karo"},
        "negative": {
            "kesici", "bicak", "elmas", "matkap", "delici", "kama",
            "takoz", "vantuz", "mala", "temizleyici", "yapistirici",
            "derz", "tezgah",
        },
    },
    "fayans": {
        "required": {"seramik", "fayans", "granit", "porselen", "karo"},
        "negative": {
            "kesici", "bicak", "elmas", "matkap", "delici", "kama",
            "takoz", "vantuz", "mala", "temizleyici", "yapistirici",
            "derz", "tezgah",
        },
    },
    "granit": {
        "required": {"seramik", "fayans", "granit", "porselen", "karo"},
        "negative": {
            "kesici", "bicak", "elmas", "matkap", "delici", "kama",
            "takoz", "vantuz", "mala", "temizleyici", "yapistirici",
            "derz", "tezgah",
        },
    },
    "alcipan": {
        "required": {"alcipan", "levha", "plaka"},
        "negative": {
            "vida", "dubel", "bant", "zimpara", "makine", "kesici",
            "testere", "rezervuar", "kapak", "mudahale", "aski",
            "agraf", "profil",
        },
    },
    "alci": {
        "required": {"alci", "saten", "siva"},
        "negative": {
            "mala", "spatul", "spatula", "kova", "kalip", "zimpara",
            "vida", "bant", "kesici",
        },
    },
    "silikon": {
        "required": {"silikon", "mastik"},
        "negative": {
            "tabanca", "mum", "tutkal", "raspa", "bicak", "sokucu",
            "temizleyici", "tarak", "mama", "mat", "kalip", "gres", "yag",
        },
    },
    "mastik": {
        "required": {"silikon", "mastik"},
        "negative": {
            "tabanca", "mum", "tutkal", "raspa", "bicak", "sokucu",
            "temizleyici", "tarak", "mama", "mat", "kalip", "gres", "yag",
        },
    },
    "parke": {
        "required": {"parke", "laminat", "lamine"},
        "negative": {
            "silte", "kapron", "supurgelik", "kesici", "temizleyici",
            "cila", "bant", "takoz", "civi", "vida",
        },
    },
    "laminat": {
        "required": {"parke", "laminat", "lamine"},
        "negative": {
            "silte", "kapron", "supurgelik", "kesici", "temizleyici",
            "cila", "bant", "takoz", "civi", "vida",
        },
    },
    "boru": {
        "required": {"boru", "pimas"},
        "negative": {
            "kelepce", "aski", "kesici", "makas", "kaynak", "anahtar",
            "kapi", "pencere",
        },
    },
    "kablo": {
        "required": {"kablo", "nym", "ttr", "antigron", "nymhy"},
        "negative": {
            "kanal", "kelepce", "bag", "soyucu", "pense", "makas",
            "klips", "etiket", "aplik", "lamba", "avize",
        },
    },
    "yalitim": {
        "required": {"yalitim", "xps", "eps", "mantolama", "izocam"},
        "negative": {"dubel", "file", "bant", "bicak", "kesici", "mala"},
    },
    "xps": {
        "required": {"yalitim", "xps", "eps", "mantolama"},
        "negative": {"dubel", "file", "bant", "bicak", "kesici", "mala"},
    },
    "eps": {
        "required": {"yalitim", "xps", "eps", "mantolama"},
        "negative": {"dubel", "file", "bant", "bicak", "kesici", "mala"},
    },
}


# Bilinen Türkçe ünsüz yumuşaması / iyelik düzeltmeleri
_STEM_OVERRIDES: Dict[str, str] = {
    "dubeli": "dubel", "dubelleri": "dubel", "dubeller": "dubel",
    "civisi": "civi", "civileri": "civi", "civiler": "civi",
    "panci": "panc", "panclari": "panc", "karotu": "karot",
    "vidasi": "vida", "vidalari": "vida", "vidalar": "vida",
    "bicagi": "bicak", "bicaklari": "bicak",
    "kalibi": "kalip", "kaliplari": "kalip",
    "kovasi": "kova", "kovalari": "kova",
    "kelepcesi": "kelepce", "kelepceleri": "kelepce",
    "askisi": "aski", "askilari": "aski",
    "tabancasi": "tabanca", "tabancalari": "tabanca",
    "fircasi": "firca", "fircalari": "firca",
    "boyasi": "boya", "boyalari": "boya",
    "borusu": "boru", "borulari": "boru",
    "alcisi": "alci", "alcilari": "alci",
    "levhasi": "levha", "levhalari": "levha",
    "tuglasi": "tugla", "tuglalari": "tugla",
    "demiri": "demir", "demirleri": "demir",
    "kablosu": "kablo", "kablolari": "kablo",
    "harci": "harc", "harclari": "harc",
    "yalitimi": "yalitim", "yalitimlari": "yalitim",
    "seramigi": "seramik", "seramikleri": "seramik",
    "parkesi": "parke", "parkeleri": "parke",
    "silikonu": "silikon", "silikonize": "silikon",
    "mastigi": "mastik",
    "cimentosi": "cimento", "cimentosu": "cimento",
    "kapagi": "kapak", "kapaklari": "kapak",
    "tutucusu": "tutucu",
    "kesicisi": "kesici",
    "sokucusu": "sokucu",
    "temizleyicisi": "temizleyici",
    "spatulasi": "spatula",
    "malasi": "mala",
    "rulosu": "rulo",
    "testere": "testere", "testeresi": "testere",
    "matkabi": "matkap",
    "pensesi": "pense",
    "makasi": "makas",
    "soyucusu": "soyucu",
    "anahtari": "anahtar",
    "civata": "civata", "civatasi": "civata",
    "somunu": "somun",
    "kancasi": "kanca",
    "banti": "bant",
    "tineri": "tiner",
    "tezgahi": "tezgah",
    "rezervuari": "rezervuar",
    "pisuvari": "pisuvar",
    "supurgeligi": "supurgelik",
    "silte": "silte", "siltesi": "silte",
    "gres": "gres",
    "yagi": "yag",
}


def _stem_tr(token: str) -> str:
    """Türkçe yapı terimleri için hafif kök bulma (katlanmış ASCII token üzerinde)."""
    t = fold_tr(token)
    if t in _STEM_OVERRIDES:
        return _STEM_OVERRIDES[t]

    if len(t) <= 3:
        return t

    # Çoğul eki -lar / -ler
    if len(t) > 5 and t.endswith(("lari", "leri")):
        t = t[:-4]
    elif len(t) > 5 and t.endswith(("lar", "ler")):
        t = t[:-3]

    # İyelik / belirtme ekleri
    if len(t) > 5 and t.endswith(("sini", "sini", "sunu", "si", "su")):
        if t.endswith(("sini", "sunu")):
            t = t[:-4]
        else:
            t = t[:-2]
    elif len(t) > 5 and t.endswith(("igi", "agi", "ugu")):
        t = t[:-3] + "k"
    elif len(t) > 4 and t.endswith(("i", "u")) and not t.endswith(("yapi", "kapi", "cati", "alci", "aski", "boru", "rulo", "kuru", "kutu")):
        t = t[:-1]

    # Yumuşama düzeltmesi
    if len(t) > 4 and t.endswith("b") and t in {"kalib", "matkab"}:
        t = t[:-1] + "p"
    elif len(t) > 4 and t.endswith("c") and t in {"harc"}:
        pass
    elif len(t) > 4 and t.endswith("g") and t in {"seramig", "mastig"}:
        t = t[:-1] + "k"

    return _STEM_OVERRIDES.get(t, t)


def _tokenize_raw(text: str) -> List[str]:
    folded = fold_tr(text)
    return [t for t in _TOKEN_RE.findall(folded) if len(t) > 1 and t not in _STOP_WORDS]


def _stem_set(text: str) -> Set[str]:
    return {_stem_tr(t) for t in _tokenize_raw(text)}


def _core_stems(raw_name: str) -> Set[str]:
    stems: Set[str] = set()
    for t in _tokenize_raw(raw_name):
        if _DIM_RE.fullmatch(t) or re.match(r"^\d+", t):
            continue
        if t in _MODIFIER_WORDS:
            continue
        st = _stem_tr(t)
        if st and st not in _MODIFIER_WORDS and len(st) > 1:
            stems.add(st)
    return stems


@dataclass
class MatchAssessment:
    confidence: float
    is_rejected: bool
    reason: str = ""


def assess_material_match(
    item: MaterialItem,
    product_title: str,
    unit_compatible: bool = True,
) -> MatchAssessment:
    """Yapı malzemesi eşleşmesini sıkı ana kelime ve anti-aksesuar kurallarıyla değerlendirir."""
    if not product_title or not product_title.strip():
        return MatchAssessment(0.0, True, "Ürün başlığı boş.")

    query_full = f"{item.raw_name} {item.brand_spec}".strip()
    query_fold = fold_tr(query_full)
    title_fold = fold_tr(product_title)

    query_stems = _stem_set(query_full)
    raw_core = _core_stems(item.raw_name)
    all_q_stems = raw_core | _stem_set(item.brand_spec)
    title_stems = _stem_set(product_title)

    if not raw_core:
        raw_core = query_stems
    if not raw_core or not title_stems:
        return MatchAssessment(0.0, True, "Yeterli malzeme anahtar kelimesi yok.")

    # 1) Ana ürün kelimesi kontrolü (en az 1 ana kök başlıkta bulunmalı)
    # Özel: 'alcipan' -> 'alci levha' gibi kurallı eşdeğerler hariç overlap aranır
    core_overlap = raw_core & title_stems
    active_rule_keys = [k for k in MATERIAL_RULES if k in raw_core]
    if "alcipan" in raw_core and "alci" in active_rule_keys:
        active_rule_keys.remove("alci")

    # 2) Çok kelimeli negatif ifade kontrolü
    for phrase in _NEGATIVE_PHRASES:
        if phrase in title_fold and phrase not in query_fold:
            return MatchAssessment(
                0.10,
                True,
                f"Aksesuar/yan ürün elendi: '{phrase}'.",
            )

    # 3) Malzeme-özel zorunlu kelime & negatif aksesuar kontrolü
    for rule_key in active_rule_keys:
        rule = MATERIAL_RULES[rule_key]
        required = rule["required"]
        if not (title_stems & required):
            # Çok kelimeli istisna: alci levha / tas yunu / cam yunu
            phrase_ok = False
            if rule_key == "alcipan" and ("alci levha" in title_fold or "alci plaka" in title_fold):
                phrase_ok = True
            elif rule_key in {"yalitim", "xps", "eps"} and (
                "tas yunu" in title_fold or "cam yunu" in title_fold
            ):
                phrase_ok = True
            if not phrase_ok:
                return MatchAssessment(
                    0.0,
                    True,
                    f"Ana ürün kelimesi başlıkta bulunamadı (beklenen: {rule_key}).",
                )

        # Kullanıcının kendisi istemediyse negatif aksesuarları ele
        neg_hits = (title_stems & rule["negative"]) - query_stems
        if neg_hits:
            neg = sorted(neg_hits)[0]
            return MatchAssessment(
                0.10,
                True,
                f"Aksesuar/yan ürün elendi: {neg}.",
            )

    if not core_overlap and not active_rule_keys:
        return MatchAssessment(
            0.0,
            True,
            "Ana ürün kelimesi başlıkta bulunamadı.",
        )

    # 4) Genel aksesuar/alet/dekor gürültü filtresi (sorguda yoksa ele)
    global_neg_hits = (title_stems & ACCESSORY_STEMS) - query_stems
    if global_neg_hits:
        neg = sorted(global_neg_hits)[0]
        return MatchAssessment(
            0.10,
            True,
            f"Aksesuar/yan ürün elendi: {neg}.",
        )

    # 5) Eğer alçıpan istendiyse ve ürün sadece 'alci' ise ama 'levha'/'plaka'/'alcipan' yoksa ele
    if "alcipan" in raw_core and not (
        "alcipan" in title_stems
        or "alci levha" in title_fold
        or "alci plaka" in title_fold
    ):
        return MatchAssessment(
            0.0,
            True,
            "Ana ürün kelimesi başlıkta bulunamadı (alçıpan levha).",
        )

    # 6) Skor hesabı
    core_recall = len(core_overlap) / len(raw_core) if raw_core else 0.0
    full_recall = len(all_q_stems & title_stems) / len(all_q_stems) if all_q_stems else 0.0

    # Ölçü / ebat uyumu bonusu
    q_dims = set(_DIM_RE.findall(query_fold))
    t_dims = set(_DIM_RE.findall(title_fold))
    if q_dims:
        dim_bonus = 0.12 * (len(q_dims & t_dims) / len(q_dims))
    else:
        dim_bonus = 0.06

    # Marka/özellik uyumu bonusu
    if item.brand_spec:
        b_stems = _stem_set(item.brand_spec)
        if b_stems:
            brand_bonus = 0.10 * (len(b_stems & title_stems) / len(b_stems))
        else:
            brand_bonus = 0.05
    else:
        brand_bonus = 0.05

    score = 0.52 * core_recall + 0.24 * full_recall + dim_bonus + brand_bonus

    # Alt tip çakışması: 'ic cephe' istendi, 'dis cephe' geldi (ikisi birden yazmıyorsa)
    conflict_note = ""
    if "ic cephe" in query_fold and "dis cephe" in title_fold and "ic cephe" not in title_fold:
        score = min(score, 0.55)
        conflict_note = "İç/dış cephe çakışması (güven skoru sınırlandı)."
    elif "dis cephe" in query_fold and "ic cephe" in title_fold and "dis cephe" not in title_fold:
        score = min(score, 0.55)
        conflict_note = "Dış/iç cephe çakışması (güven skoru sınırlandı)."

    if not unit_compatible:
        score *= 0.65

    final_score = round(max(0.05, min(0.99, score)), 2)
    return MatchAssessment(final_score, False, conflict_note)


def compute_confidence(
    item: MaterialItem,
    product_title: str,
    unit_compatible: bool = True,
) -> float:
    """Geriye dönük uyumlu 0.0–1.0 arası güven skoru sarmalayıcısı."""
    return assess_material_match(item, product_title, unit_compatible=unit_compatible).confidence
