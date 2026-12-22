"""The "question of the day": one per date, the same for everyone, never random,
so reloading the page does not change it. Written for this app."""

QUESTIONS = [
    "Ce lucru mic ți-a făcut ziua mai bună?",
    "Ce te-a făcut să zâmbești azi?",
    "De ce ești mândră în ultima vreme?",
    "Ce ai vrea să lași în urmă?",
    "Ce ai nevoie mai mult în săptămâna asta?",
    "Cui i-ai mulțumi azi, și pentru ce?",
    "Ce ai făcut azi doar pentru tine?",
    "Cum ți-ai dori să arate dimineața perfectă?",
    "Ce ți-a luat azi mai multă energie decât ai crezut?",
    "Ce ai învățat despre tine în ultima vreme?",
    "Ce te-ar face să te simți ușurată chiar acum?",
    "Care a fost cel mai liniștit moment al zilei?",
    "Ce ai amânat și de fapt contează pentru tine?",
    "Ce ai spune unei prietene aflate în locul tău?",
    "Ce înseamnă o zi bună pentru tine, în trei cuvinte?",
    "Ce ai vrea să faci mai des?",
    "Ce ai vrea să faci mai rar?",
    "Ce grijă ți-e cel mai greu să o lași deoparte?",
    "Ce loc te face să te simți acasă?",
    "Ce ți-ar plăcea să ți se spună mai des?",
    "Ce ai făcut azi mai bine decât ieri?",
    "Despre ce ai vrea să-ți aduci aminte peste un an?",
    "Ce te-a surprins plăcut în ultima vreme?",
    "Ce limite ai avut azi și ai respectat?",
    "Ce îți dă curaj când ți-e greu?",
    "Ce persoană ți-a făcut bine în ultima vreme?",
    "Ce vrei să începi, chiar și foarte mic?",
    "Ce ai mâncat azi care ți-a prins bine?",
    "Ce ți-ai dori să fi știut acum un an?",
    "Cum ți-ai descrie starea de azi ca pe vremea de afară?",
    "Ce îți place la tine și nu spui prea des?",
    "Ce ai vrea să sărbătorești, oricât de mărunt ar fi?",
]


def question_for(day):
    return QUESTIONS[day.toordinal() % len(QUESTIONS)]
