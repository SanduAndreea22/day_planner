"""Challenge ideas offered as a starting point. Texts are Zori's own."""

DURATIONS = [7, 10, 14, 21, 30, 60, 100]

PRESETS = [
    {"slug": "miscare", "name": "30 de zile de mișcare", "days": 30,
     "description": "Zece minute pe zi: o plimbare, câteva întinderi, un dans prin casă."},
    {"slug": "seara", "name": "7 zile cu seri fără telefon", "days": 7,
     "description": "După cină, telefonul pleacă din mână. Vezi ce faci cu timpul."},
    {"slug": "apa", "name": "21 de zile cu apă", "days": 21,
     "description": "Încă un pahar de apă în fiecare zi, la ora care ți se potrivește."},
    {"slug": "ordine", "name": "14 zile de ordine mică", "days": 14,
     "description": "Cinci minute pe zi pentru un singur colț: un sertar, o masă, un raft."},
    {"slug": "scris", "name": "30 de zile de scris", "days": 30,
     "description": "Câteva rânduri pe zi, doar pentru tine. Nu trebuie să sune bine."},
    {"slug": "multumire", "name": "10 zile de mulțumiri", "days": 10,
     "description": "În fiecare zi, un lucru mic pentru care ești mulțumită."},
]


def preset(slug):
    return next((p for p in PRESETS if p["slug"] == slug), None)
